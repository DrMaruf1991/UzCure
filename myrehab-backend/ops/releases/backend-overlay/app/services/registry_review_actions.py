"""Individual authenticated review actions; the HTTP boundary supplies the doctor.

Metadata acceptance delegates to the existing source/3 importer. Coverage records
English protocol review only and never creates an exercise or translation approval.
All writes use the caller's transaction; there is no autonomous commit here.
"""
from __future__ import annotations

import csv
from copy import deepcopy
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import tempfile
from typing import Any
from types import SimpleNamespace

import sqlalchemy as sa

from app.services import registry_metadata_review as metadata
from app.services import clinical_coverage_review as coverage
from app.services.registry_source_enrichment import is_source_enrichment_value
from app.domain.amount_requirement import INDEPENDENT_RANGE_KEYS

CONTRACT = 'registry-individual-review/1'
EVENT = 'registry.individual_review.decision'
EDITABLE = {field: (column, kind) for column, field, kind in metadata.COLUMNS}


class DecisionError(ValueError):
    def __init__(self, code: str, status: int = 409):
        super().__init__(code)
        self.code, self.status = code, status


def digest(value):
    return hashlib.sha256(metadata._canonical(value).encode()).hexdigest()


def _actor(reviewer):
    # Verified status is enforced by the canonical DB-backed HTTP dependency.
    if getattr(reviewer, 'role', None) != 'doctor' or not getattr(reviewer, 'id', None):
        raise DecisionError('VERIFIED_DOCTOR_REQUIRED', 403)
    return str(reviewer.id)


def _audit():
    return metadata._audit_table()


def history(connection, kind: str) -> dict[str, list[dict]]:
    table = _audit()
    rows = connection.execute(sa.select(table.c.id, table.c.resource_id, table.c.detail).where(
        table.c.event_type == EVENT, table.c.resource_type == 'registry_review_' + kind
    ).order_by(table.c.id)).all()
    result = {}
    for audit_id, identifier, raw in rows:
        value = json.loads(raw)
        if value.get('contract') != CONTRACT:
            raise DecisionError('UNKNOWN_REVIEW_RECEIPT')
        result.setdefault(identifier, []).append({**value, 'audit_id': audit_id})
    return result


def review_state(receipts, revision, version=None):
    if not receipts:
        return {'review_status': 'pending', 'review_decision': None, 'expected_decision_audit_id': None}
    latest = receipts[-1]
    current = (latest['result_revision'] == revision and
               (version is None or latest.get('result_version') == version))
    return {'review_status': latest['status'] if current else 'pending', 'expected_decision_audit_id': latest['audit_id'],
            'review_decision': {k: latest.get(k) for k in
                ('status', 'actor_id', 'reviewed_at', 'note', 'audit_id', 'scope')} | {'current': current}}


def _lock(connection, kind, identifier):
    connection.execute(sa.text('SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))'),
                       {'identity': 'registry.review_ui:' + kind + ':' + identifier})


def _replay(receipts, request, actor_id):
    request_hash = digest(request)
    for receipt in receipts:
        if receipt['idempotency_key'] == request['idempotency_key']:
            if receipt['request_sha256'] != request_hash or receipt['actor_id'] != actor_id:
                raise DecisionError('IDEMPOTENCY_KEY_REUSED')
            return {'status': 'replayed', 'receipt': receipt}
    return None


def _record(connection, kind, identifier, request, actor_id, revision, *, version=None, extra=None):
    detail = {'contract': CONTRACT, 'idempotency_key': request['idempotency_key'],
              'request_sha256': digest(request), 'actor_id': actor_id, 'actor_role': 'doctor',
              'reviewed_at': dt.datetime.now(dt.timezone.utc).isoformat(),
              'status': 'approved' if request['decision'] == 'approve' else 'rejected',
              'note': request.get('note'), 'result_revision': revision, 'result_version': version,
              'scope': 'existing_registry_metadata' if kind == 'metadata' else 'english_protocol_only',
              **(extra or {})}
    table = _audit()
    audit_id = connection.execute(table.insert().values(event_type=EVENT,
        resource_type='registry_review_' + kind, resource_id=identifier,
        action=detail['status'], detail=metadata._canonical(detail), success='true',
        timestamp=dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)).returning(table.c.id)).scalar_one()
    return {'status': 'recorded', 'receipt': {**detail, 'audit_id': audit_id}}


def _common(request, confirmation):
    if request.get('decision') not in ('approve', 'reject') or request.get(confirmation) is not True:
        raise DecisionError('EXPLICIT_INDIVIDUAL_REVIEW_REQUIRED', 422)
    if request['decision'] == 'reject' and not (request.get('note') or '').strip():
        raise DecisionError('REJECTION_REASON_REQUIRED', 422)


def _decision_cas(receipts, request):
    latest = receipts[-1]['audit_id'] if receipts else None
    if request.get('expected_decision_audit_id') != latest:
        raise DecisionError('REVIEW_DECISION_CHANGED')


def source_draft(row):
    eid = row['exercise_id']
    if eid not in metadata.pending_rows():
        raise DecisionError('METADATA_NOT_FOUND', 404)
    context = {key: row[key] for key in metadata.SOURCE_FIELDS}
    return {**metadata.pending_rows()[eid], 'AmountRequirement': '',
            'SourceContract': metadata.SOURCE_CONTRACT,
            'SourceContext': metadata._canonical(context), 'SourceSHA256': metadata.source_digest(context)}


def writable_fields(row):
    return [field for field in EDITABLE if row.get(field) is None or
            (field == 'dosage_ranges' and metadata.is_unreviewed_placeholder_range(row['exercise_id'], row.get(field))) or
            is_source_enrichment_value(row['exercise_id'], field, row.get(field))]


def edited_draft(base, request):
    """Validate explicit doctor edits and bind the resulting exact submitted draft."""
    draft = deepcopy(base)
    edits = request.get('proposed_values') or {}
    if not isinstance(edits, dict) or set(edits) - set(EDITABLE):
        raise DecisionError('UNSUPPORTED_METADATA_EDIT', 422)
    declaration = request.get('amount_requirement')
    if declaration not in ('required', 'not_required'):
        raise DecisionError('EXPLICIT_AMOUNT_REQUIREMENT_REQUIRED', 422)
    if 'amount_requirement' in edits and edits['amount_requirement'] != declaration:
        raise DecisionError('AMOUNT_REQUIREMENT_CONFLICT', 422)
    context = json.loads(base['SourceContext'])
    writable = writable_fields(context)
    for field, value in {**edits, 'amount_requirement': declaration}.items():
        if field not in writable and not metadata._same(context[field], value):
            raise DecisionError('FIELD_READ_ONLY:' + field, 422)
    for field, value in edits.items():
        column, kind = EDITABLE[field]
        if field == 'amount_requirement':
            continue
        if kind == 'json':
            expected = dict if field == 'dosage_ranges' else list
            if not isinstance(value, expected) or (isinstance(value, list) and
                    any(not isinstance(x, str) or not x.strip() for x in value)):
                raise DecisionError('INVALID_METADATA_EDIT:' + field, 422)
            try:
                draft[column] = metadata._canonical(value)
            except (TypeError, ValueError):
                raise DecisionError('INVALID_METADATA_EDIT:' + field, 422) from None
        else:
            if value is not None and (isinstance(value, bool) or not isinstance(value, (str, int, float))):
                raise DecisionError('INVALID_METADATA_EDIT:' + field, 422)
            draft[column] = '' if value is None else str(value)
    draft['AmountRequirement'] = declaration
    draft['DoseType'] = 'not_dosed' if declaration == 'not_required' else 'clinician_reviewed_numeric'
    draft['DoseBasis'] = 'individual_authenticated_clinical_review'
    values = metadata.values_of(draft)
    effective = {**context, **{field: value for field, value in values.items() if field in writable}}
    try:
        metadata._validate_amount(values)
        metadata._validate_amount(effective)
    except metadata.ReviewError as error:
        raise DecisionError(str(error), 422) from None
    if declaration == 'required':
        validate_numeric_amount(effective)
    return draft


def validate_numeric_amount(values):
    """Validate representation using the dose consumer's grammar, not clinical thresholds."""
    from app.features.plan_generation.application.pipeline.registry_dose_support import _interval, _number, exact_duration_bounds
    units = {'sets': 'sets', 'reps': 'reps', 'hold': 'seconds', 'hold_seconds': 'seconds',
             'hold_minutes': 'minutes', 'duration': 'minutes', 'duration_minutes': 'minutes',
             'duration_seconds': 'seconds'}
    ranges = values.get('dosage_ranges') or {}
    allowed = {base + suffix for base in units for suffix in ('', '_min', '_max')}
    allowed |= INDEPENDENT_RANGE_KEYS | {'rpe', 'rpe_min', 'rpe_max'}
    positive = False
    if set(ranges) - allowed:
        raise DecisionError('UNSUPPORTED_DOSE_RANGE_KEY', 422)
    for key, value in ranges.items():
        if value is None:
            continue
        if key == 'frequency':
            if not isinstance(value, str) or not value.strip():
                raise DecisionError('INVALID_DOSE_FREQUENCY', 422)
            continue
        base = key.removesuffix('_min').removesuffix('_max')
        bounded = key.endswith(('_min', '_max'))
        amount = base in units
        if bounded or not amount:
            number = _number(value)
            interval = (number, number) if number is not None else None
        else:
            interval = _interval(value, units[base])
        if interval is None or (amount and not base.startswith('hold') and interval[0] <= 0):
            raise DecisionError('INVALID_NUMERIC_DOSE:' + key, 422)
        positive = positive or (amount and interval[1] > 0)
    for base in {k.removesuffix('_min').removesuffix('_max') for k in ranges}:
        low, high = ranges.get(base + '_min'), ranges.get(base + '_max')
        if low is not None and high is not None and _number(low) > _number(high):
            raise DecisionError('INVERTED_DOSE_RANGE:' + base, 422)
    # Consumers merge aliases in a common dimension. Check their intersection
    # after conversion too: 10 minutes minimum and 1 second maximum conflict.
    for dimension, aliases in {
        'sets': {'sets': 1}, 'reps': {'reps': 1},
        'hold': {'hold': 1, 'hold_seconds': 1, 'hold_minutes': 60},
        'duration': {'duration': 60, 'duration_minutes': 60, 'duration_seconds': 1},
    }.items():
        lows, highs = [], []
        for alias, factor in aliases.items():
            for side, destination in (('min', lows), ('max', highs)):
                value = ranges.get(alias + '_' + side)
                if value is not None:
                    destination.append(_number(value) * factor)
            if ranges.get(alias) is not None:
                low, high = _interval(ranges[alias], units[alias])
                lows.append(low * factor); highs.append(high * factor)
        if not all(math.isfinite(x) for x in lows + highs):
            raise DecisionError('NONFINITE_DOSE_DIMENSION:' + dimension, 422)
        if lows and highs and max(lows) > min(highs):
            raise DecisionError('CONFLICTING_DOSE_ALIASES:' + dimension, 422)
    if any(k.removesuffix('_min').removesuffix('_max') in ('duration', 'duration_minutes', 'duration_seconds')
           for k, value in ranges.items() if value is not None):
        if exact_duration_bounds(SimpleNamespace(dosage_ranges=ranges, default_reps=values.get('default_reps'))) is None:
            raise DecisionError('UNREADABLE_EXACT_DURATION', 422)
    for field, unit in [('default_sets', 'sets'), ('default_reps', 'reps'), ('default_hold', 'seconds')]:
        value = values.get(field)
        if value in (None, ''):
            continue
        interval = _interval(value, unit)
        if interval is None and field == 'default_reps':
            interval = _interval(value, 'seconds', explicit_unit=True)
        if interval is None or (field != 'default_hold' and interval[0] <= 0):
            raise DecisionError('INVALID_NUMERIC_DOSE:' + field, 422)
        positive = positive or interval[1] > 0
    if not positive:
        raise DecisionError('NUMERIC_AMOUNT_REQUIRED', 422)


def _accept_metadata(connection, draft, actor_id, key, note):
    """Use the established importer, including trigger/CAS/savepoint and provenance."""
    with tempfile.TemporaryDirectory(prefix='registry-review-') as directory:
        pending_path = Path(directory) / 'pending.csv'
        review_path = Path(directory) / 'review.csv'
        with pending_path.open('w', encoding='utf-8', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(draft)); writer.writeheader(); writer.writerow(draft)
        decision = {'ExerciseID': draft['ExerciseID'], 'Decision': 'accept',
                    'DecidedBy': 'authenticated_doctor:' + actor_id,
                    'DecisionDate': dt.date.today().isoformat(), 'Note': note or '',
                    'ReviewID': 'web:' + key, 'DraftSHA256': metadata.draft_digest(draft), 'AcceptanceReviewID': ''}
        with review_path.open('w', encoding='utf-8', newline='') as handle:
            writer = csv.DictWriter(handle, fieldnames=list(decision)); writer.writeheader(); writer.writerow(decision)
        result = metadata.apply_accepted(connection, review_path=review_path, pending_path=pending_path,
                                        pending_sha256=hashlib.sha256(pending_path.read_bytes()).hexdigest())
    if result['conflict'] or result['missing_row'] or result['accepted'] != 1:
        raise DecisionError('METADATA_SOURCE_CHANGED')
    return result


def decide_metadata(connection, eid, request, reviewer):
    actor_id = _actor(reviewer); _common(request, 'confirm_review'); _lock(connection, 'metadata', eid)
    # Match the importer's advisory-before-row lock order to avoid a lock inversion.
    connection.execute(sa.text('SELECT pg_advisory_xact_lock(hashtextextended(:identity, 0))'),
                       {'identity': 'registry.metadata:' + eid})
    receipts = history(connection, 'metadata').get(eid, [])
    replay = _replay(receipts, request, actor_id)
    table = metadata._table()
    row = connection.execute(sa.select(*table.c).where(table.c.exercise_id == eid).with_for_update()).mappings().one_or_none()
    if row is None:
        raise DecisionError('METADATA_NOT_FOUND', 404)
    if replay:
        receipt = replay['receipt']
        if receipts[-1]['audit_id'] != receipt['audit_id'] or receipt['result_revision'] != metadata.source_digest(row) or receipt['result_version'] != row['version']:
            raise DecisionError('REPLAY_SOURCE_CHANGED')
        return replay
    _decision_cas(receipts, request)
    draft = source_draft(row)
    if (request['expected_version'] != row['version'] or request['expected_source_sha256'] != draft['SourceSHA256']
            or request['expected_draft_sha256'] != metadata.draft_digest(draft)):
        raise DecisionError('METADATA_SOURCE_CHANGED')
    state = review_state(receipts, draft['SourceSHA256'], row['version'])
    if state['review_status'] == 'approved':
        raise DecisionError('ACCEPTANCE_EXISTS_WITHDRAWAL_REQUIRED')
    # Also protect acceptances created by the established non-UI review path.
    previous = metadata._receipts(connection, eid)
    withdrawn = {x.get('acceptance_audit_id') for x in previous if x['decision'] == metadata.WITHDRAW}
    if any(x['decision'] == metadata.ACCEPT and x['audit_id'] not in withdrawn
           and x['row_id'] == row['id'] and x['version_after'] == row['version'] for x in previous):
        raise DecisionError('ACCEPTANCE_EXISTS_WITHDRAWAL_REQUIRED')
    extra = {'source_sha256': draft['SourceSHA256'], 'base_draft_sha256': metadata.draft_digest(draft)}
    if request['decision'] == 'approve':
        edited = edited_draft(draft, request)
        try:
            result = _accept_metadata(connection, edited, actor_id, request['idempotency_key'], request.get('note'))
        except metadata.ReviewError as error:
            raise DecisionError(str(error), 422) from None
        extra.update(accepted_draft_sha256=metadata.draft_digest(edited), accepted_draft=edited,
                     metadata_receipts=result['receipts'], fields_written=result['fields_written'],
                     preserved_existing=result['preserved_existing'])
    current = connection.execute(sa.select(*table.c).where(table.c.exercise_id == eid)).mappings().one()
    extra['effective_values'] = {field: current[field] for field in EDITABLE}
    return _record(connection, 'metadata', eid, request, actor_id, metadata.source_digest(current),
                   version=current['version'], extra=extra)


def coverage_items(connection):
    packet = coverage.load_catalogue()
    ids = {b['exercise_id'] for d in packet['drafts'] for b in d['source_bindings']}
    table = metadata._table()
    rows = {r['exercise_id']: dict(r) for r in connection.execute(sa.select(*table.c).where(table.c.exercise_id.in_(ids))).mappings()}
    projected = coverage.project_catalogue(rows)
    receipts = history(connection, 'coverage')
    for draft in projected['drafts']:
        # Bind the displayed English protocol and maintained source, plus current row versions.
        revision = digest({'catalogue_sha256': projected['catalogue_sha256'], 'draft': draft,
                           'versions': {b['exercise_id']: rows.get(b['exercise_id'], {}).get('version') for b in draft['source_bindings']}})
        draft['review_revision'] = revision
        draft.update(review_state(receipts.get(draft['draft_id'], []), revision))
        draft['approval_scope'] = 'english_protocol_only'
    return projected


def decide_coverage(connection, identifier, request, reviewer):
    actor_id = _actor(reviewer); _common(request, 'confirm_english_review'); _lock(connection, 'coverage', identifier)
    receipts = history(connection, 'coverage').get(identifier, [])
    replay = _replay(receipts, request, actor_id)
    packet = coverage.load_catalogue()
    original = next((x for x in packet['drafts'] if x['draft_id'] == identifier), None)
    if original is None:
        raise DecisionError('COVERAGE_NOT_FOUND', 404)
    ids = sorted(b['exercise_id'] for b in original['source_bindings'])
    table = metadata._table()
    connection.execute(sa.select(table.c.exercise_id).where(table.c.exercise_id.in_(ids)).order_by(table.c.exercise_id).with_for_update()).all()
    item = next(x for x in coverage_items(connection)['drafts'] if x['draft_id'] == identifier)
    if replay:
        if receipts[-1]['audit_id'] != replay['receipt']['audit_id'] or item['source_status'] != 'current' or replay['receipt']['result_revision'] != item['review_revision']:
            raise DecisionError('REPLAY_SOURCE_CHANGED')
        return replay
    _decision_cas(receipts, request)
    if item['source_status'] != 'current' or item['review_revision'] != request['expected_revision']:
        raise DecisionError('COVERAGE_SOURCE_CHANGED')
    return _record(connection, 'coverage', identifier, request, actor_id, item['review_revision'],
                   extra={'english_protocol': deepcopy(item['instructions']['en']),
                          'catalogue_sha256': coverage.CATALOGUE_SHA256,
                          'selectable': False, 'canonical_exercise_created': False,
                          'translation_approval': False, 'prescription_authority': False})
