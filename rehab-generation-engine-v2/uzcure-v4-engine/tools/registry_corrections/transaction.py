"""Atomic PostgreSQL registry corrections, preserving revisions, reviews and graph.

The caller supplies reviewed before/after rows from the same captured registry.
This module owns one transaction. It never approves pending records, deletes
identities, disables triggers, guesses schema types, or rewrites graph context.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from psycopg2 import extensions, sql

CLINICAL_COLUMNS = tuple("""exercise_id canonical_name display_name aliases specialty body_system
body_region category subcategory allowed_phases applicable_conditions contraindications precautions
evidence_level evidence_source safety_level default_sets default_reps default_hold default_frequency
progression_criteria video_url thumbnail_url equipment_needed supervision_level source_registry quality_score
is_active dosage_ranges equipment_materials exercise_tags video_status evidence_pmids icf_codes approval_status
next_exercise_id prerequisite_exercise_id difficulty_rank instructions video_content_sha256 video_content_review
video_managed_object_id amount_requirement clinical_profile evidence_provenance governance_tier""".split())
PROTECTED_VIDEO_COLUMNS = (
    'exercise_id', 'canonical_name', 'display_name', 'instructions', 'video_url', 'video_status',
    'video_content_sha256', 'video_content_review', 'video_managed_object_id',
)
REVIEW_WORKFLOW_COLUMNS = frozenset({
    'approval_status', 'is_active', 'governance_tier', 'next_exercise_id',
    'prerequisite_exercise_id', 'video_url', 'thumbnail_url', 'video_status',
    'video_content_sha256', 'video_content_review', 'video_managed_object_id',
})


class RegistryDriftError(RuntimeError):
    pass


def canonical_sha(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def clinical_state(row: dict) -> dict:
    missing = set(CLINICAL_COLUMNS) - row.keys()
    if missing:
        raise RegistryDriftError('Incomplete clinical row: ' + ', '.join(sorted(missing)))
    return {name: row[name] for name in CLINICAL_COLUMNS}


def make_patch(before: dict, after: dict) -> dict:
    old, new = clinical_state(before), clinical_state(after)
    if old['exercise_id'] != new['exercise_id'] or before['id'] != after['id']:
        raise RegistryDriftError('Registry identities cannot be replaced')
    if old['approval_status'] != new['approval_status']:
        raise RegistryDriftError('Clinical approval changes require their existing review workflow')
    if old['is_active'] != new['is_active']:
        raise RegistryDriftError('Retirement requires separate condition-scoped graph adjudication')
    if any(old[k] != new[k] for k in REVIEW_WORKFLOW_COLUMNS):
        raise RegistryDriftError('Governance, media and progression relationships require their review workflow')
    if old['video_status'] == 'verified' and any(old[k] != new[k] for k in PROTECTED_VIDEO_COLUMNS):
        raise RegistryDriftError('Verified video content or association changed')
    version = before['version']
    if type(version) is not int or version < 1:
        raise RegistryDriftError('A positive captured revision is required')
    return {'exercise_id': old['exercise_id'], 'row_id': before['id'], 'before_version': version,
            'before_sha': canonical_sha(old), 'after_sha': canonical_sha(new),
            'changes': {k: new[k] for k in CLINICAL_COLUMNS if old[k] != new[k]}}


def apply_patchset(connection, patches: list[dict], *, release_id: str) -> dict:
    """Commit every guarded correction or roll back all of them, including trigger effects."""
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}', release_id):
        raise ValueError('Invalid release identity')
    if connection.autocommit or connection.get_transaction_status() != extensions.TRANSACTION_STATUS_IDLE:
        raise ValueError('Requires an idle non-autocommit PostgreSQL connection')
    # A releasable manifest can contain hundreds of MB of JSON. Allow a file-backed
    # reiterable and pin each entry's digest before revisiting it in the write phase.
    if iter(patches) is patches:
        raise ValueError('Requires a reiterable manifest or sequence')
    ids = []
    fingerprints = {}
    manifest_digest = hashlib.sha256(b'[')
    with connection:
        with connection.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '5s'")
            cur.execute("SET LOCAL statement_timeout = '120s'")
            # Conflicts with every registry writer, even one not using an advisory lock.
            cur.execute('LOCK TABLE public.exercise_library, public.exercise_relationships IN SHARE ROW EXCLUSIVE MODE')
            cur.execute("SELECT count(*) FROM pg_trigger WHERE tgrelid='public.exercise_library'::regclass "
                        "AND tgname='zz_registry_review_revision' AND tgenabled IN ('O','A')")
            if cur.fetchone()[0] != 1:
                raise RegistryDriftError('Required live revision trigger absent or disabled')
            states = set()
            for patch in patches:
                if patch['before_sha'] == patch['after_sha']:
                    if patch['changes']:
                        raise RegistryDriftError('Unchanged hash carries a changed payload')
                    continue
                eid = patch['exercise_id']
                if eid in fingerprints:
                    raise RegistryDriftError('Duplicate patch identity')
                if not patch['changes'] or not set(patch['changes']).issubset(set(CLINICAL_COLUMNS) - {'exercise_id'}):
                    raise RegistryDriftError('Invalid changed columns')
                if REVIEW_WORKFLOW_COLUMNS.intersection(patch['changes']):
                    raise RegistryDriftError('Review or relationship change is outside this correction transaction')
                canonical = json.dumps(patch, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
                if ids:
                    manifest_digest.update(b',')
                manifest_digest.update(canonical)
                fingerprints[eid] = hashlib.sha256(canonical).hexdigest()
                ids.append(eid)
                cur.execute('SELECT to_jsonb(e) FROM public.exercise_library e WHERE exercise_id=%s FOR UPDATE', (eid,))
                record = cur.fetchone()
                if record is None:
                    raise RegistryDriftError('A patched identity is missing')
                row = record[0]
                if row['id'] != patch['row_id']:
                    raise RegistryDriftError('Registry row identity drift')
                digest = canonical_sha(clinical_state(row))
                if (digest == patch['after_sha'] and row['version'] == patch['before_version'] + 1
                        and row['updated_by'] == release_id):
                    if any(row[name] != value for name, value in patch['changes'].items()):
                        raise RegistryDriftError('Replay payload differs from applied content')
                    states.add('after')
                elif digest == patch['before_sha'] and row['version'] == patch['before_version']:
                    verified = make_patch(row, {**row, **patch['changes']})
                    if verified != patch:
                        raise RegistryDriftError('Patch metadata does not bind its exact reviewed values')
                    states.add('before')
                else:
                    raise RegistryDriftError('Clinical content or revision drift: ' + patch['exercise_id'])
            if len(states) > 1:
                raise RegistryDriftError('Partially applied or mixed registry revision; refusing adoption')
            cur.execute('SELECT to_jsonb(r) FROM public.exercise_relationships r ORDER BY id')
            graph_sha = canonical_sha([row[0] for row in cur.fetchall()])
            applied = 0
            if states == {'before'}:
                # Include audit metadata and detect side effects outside the reviewed patch set.
                other_rows_query = ("SELECT exercise_id, sha256(convert_to(to_jsonb(e)::text, 'UTF8')) "
                                    "FROM public.exercise_library e WHERE NOT (exercise_id=ANY(%s))")
                cur.execute(other_rows_query, (ids,))
                untouched = dict(cur.fetchall())
                written = {}

                for patch in patches:
                    if patch['before_sha'] == patch['after_sha'] and not patch['changes']:
                        continue
                    eid = patch['exercise_id']
                    if (applied >= len(ids) or eid != ids[applied]
                            or canonical_sha(patch) != fingerprints[eid]):
                        raise RegistryDriftError('Manifest changed between verification and application')
                    columns = list(patch['changes'])
                    values = {**patch['changes'], 'updated_by': release_id,
                              'change_reason': 'Reviewed registry correction ' + release_id}
                    columns += ['updated_by', 'change_reason']
                    names = sql.SQL(', ').join(map(sql.Identifier, columns))
                    statement = sql.SQL('UPDATE public.exercise_library AS e SET ({}) = '
                        '(SELECT {} FROM jsonb_populate_record(NULL::public.exercise_library, %s::jsonb)) '
                        'WHERE exercise_id=%s AND id=%s AND version=%s RETURNING to_jsonb(e)').format(names, names)
                    cur.execute(statement, (json.dumps(values, ensure_ascii=False), patch['exercise_id'],
                                            patch['row_id'], patch['before_version']))
                    if cur.rowcount != 1:
                        raise RegistryDriftError('Correction did not update exactly one row')
                    row = cur.fetchone()[0]
                    if row['version'] != patch['before_version'] + 1 or canonical_sha(clinical_state(row)) != patch['after_sha']:
                        raise RegistryDriftError('Trigger/post-write content differs from reviewed correction')
                    if row.get('updated_by') != release_id or row.get('change_reason') != values['change_reason']:
                        raise RegistryDriftError('Revision attribution differs from reviewed correction')
                    written[row['exercise_id']] = canonical_sha(row)
                    applied += 1
                cur.execute('SET CONSTRAINTS ALL IMMEDIATE')
                if applied != len(ids):
                    raise RegistryDriftError('Manifest ended before every verified correction')
                with connection.cursor(name='registry_final_rows') as final_rows:
                    final_rows.itersize = 32
                    final_rows.execute('SELECT to_jsonb(e) FROM public.exercise_library e WHERE exercise_id=ANY(%s)', (ids,))
                    final = {row['exercise_id']: canonical_sha(row) for row, in final_rows}
                if written != final:
                    raise RegistryDriftError('Patched rows changed after their reviewed updates')
                cur.execute(other_rows_query, (ids,))
                if dict(cur.fetchall()) != untouched:
                    raise RegistryDriftError('Correction modified an unpatched registry row')
            cur.execute('SELECT to_jsonb(r) FROM public.exercise_relationships r ORDER BY id')
            if canonical_sha([row[0] for row in cur.fetchall()]) != graph_sha:
                raise RegistryDriftError('Clinical relationship graph changed during a data-only correction')
    manifest_digest.update(b']')
    return {'applied': applied, 'already_applied': len(ids) - applied,
            'patchset_sha256': manifest_digest.hexdigest(), 'graph_sha256': graph_sha}
