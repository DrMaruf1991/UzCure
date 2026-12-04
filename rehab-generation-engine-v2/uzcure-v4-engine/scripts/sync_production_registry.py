"""Production host only: export canonical offerable rows, gate the change, publish atomically, verify, roll back.

The engine must bind the DIRECTORY /srv/myrehab/data/prod/uzcure-v4/registry to
/registry, with V4_REGISTRY_FILE=/registry/exercises.jsonl. Never bind a single
file: atomic replacement would leave the container reading its old inode.
No credentials or patient data leave the backend container.

What a run does, in order (any failure exits non-zero with one JSON line on stderr naming the stage):
  1. export the canonical rows (read-only transaction) and read the live engine's registry status;
  2. compare the export with the registry the engine serves now. Removed rows, any change to a safety or dose
     column of an existing row, and any other column going from a value to NULL are GATED: they are published only
     when a reviewed approval manifest names the hash of exactly that set of changes. The script never writes or
     edits a manifest, and has no numeric threshold: it does not judge whether a change is clinically acceptable;
  3. keep a durable copy of the file being replaced (exercises.jsonl.previous);
  4. export again and refuse if the canonical rows changed meanwhile;
  5. replace the file atomically (fsync file, rename, fsync directory), reload the engine, verify hash/rows/index;
  6. if reload or verification fails, restore the previous file, reload, and confirm the engine reports the
     previous hash. Exit 1 when that is confirmed; exit 3 when it cannot be confirmed (file and engine may disagree).

There is no hold flag: a refused or failed run fails again on every timer tick until the cause is resolved, and
--check (read-only: it creates, writes and locks nothing) reports the same state.

Approval manifest (default <DIRECTORY>/../registry-sync-approval.json), written by the reviewer by hand:
  {"approved_gated_diff_sha256": "<gate.gated_diff_sha256 from --check --detail>",
   "reviewed_by": "<name>", "reviewed_at": "<date>",
   "baseline_sha256": "<optional pin>", "canonical_sha256": "<optional pin>"}
"""
from __future__ import annotations

import fcntl
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from uzcure_v4.registry import EXPORT_SQL

DIRECTORY = Path('/srv/myrehab/data/prod/uzcure-v4/registry')
BACKEND = 'myrehab-prod-api-1'
ENGINE = 'uzcure-v4-prod-api'
REGISTRY_NAME = 'exercises.jsonl'
PREVIOUS_NAME = 'exercises.jsonl.previous'
MANIFEST_NAME = 'registry-sync-approval.json'
SENTINEL = 'UZCURE-REGISTRY-SYNC-RESULT:'
SAFETY_FIELDS = ('contraindications', 'precautions', 'safety_level', 'allowed_phases', 'supervision_level', 'source_enrichment')
ENRICHMENT_CONTRACT = 'registry-source-enrichment-export/1'
DOSE_FIELDS = ('default_sets', 'default_reps', 'default_hold', 'default_frequency', 'dosage_ranges', 'amount_requirement', 'dose_review')
EXIT_FAILED = 1        # nothing changed, or the change was rolled back and the rollback was confirmed
EXIT_UNCONFIRMED = 3   # the state of file and engine could not be confirmed; needs a person


class SyncError(RuntimeError):
    def __init__(self, stage, message, exit_code=EXIT_FAILED, **state):
        super().__init__(message)
        self.stage, self.exit_code, self.state = stage, exit_code, state

    def report(self):
        return {'ok': False, 'stage': self.stage, 'error': str(self), 'exit_code': self.exit_code, **self.state}


class BackendError(RuntimeError):
    """A docker/backend/engine call failed. Carries a fixed code only: never stderr, which may hold secrets."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code


class StepFailure(RuntimeError):
    pass


def backend(code, timeout=300):
    try:
        result = subprocess.run(['docker', 'exec', '-i', BACKEND, 'python', '-'], input=code, text=True,
                                encoding='utf-8', errors='replace', capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise BackendError('timeout') from None
    except OSError:
        raise BackendError('docker-unavailable') from None
    if result.returncode:
        raise BackendError(f'backend-exit-{result.returncode}')
    # Anything the backend prints while importing is ignored; only the sentinel line is the result.
    lines = [line for line in result.stdout.split('\n') if line.startswith(SENTINEL)]
    if not lines:
        raise BackendError('no-result')
    try:
        return json.loads(lines[-1][len(SENTINEL):])
    except ValueError:
        raise BackendError('unparseable-result') from None


def engine_request(path, method='GET', timeout=300):
    out = backend(f'''
import json, urllib.error, urllib.request
from app.features.plan_generation.settings import get_plan_v2_settings
s = get_plan_v2_settings()
req = urllib.request.Request(s.UZCURE_V4_URL.rstrip('/') + {path!r}, method={method!r},
    headers={{'Authorization': 'Bearer ' + s.UZCURE_V4_TOKEN}})
try:
    with urllib.request.urlopen(req, timeout={max(1.0, timeout * 0.8)!r}) as response:
        out = {{'status': response.status, 'body': json.load(response)}}
except urllib.error.HTTPError as error:
    out = {{'status': 'http-' + str(error.code)}}
except Exception as error:
    out = {{'status': type(error).__name__}}
print({SENTINEL!r} + json.dumps(out))
''', timeout)
    if not isinstance(out, dict) or out.get('status') != 200 or not isinstance(out.get('body'), dict):
        raise BackendError('engine-' + str(out.get('status') if isinstance(out, dict) else 'malformed'))
    return out['body']


def live_status():
    """The registry the engine serves now, and where the engine says it reads it from."""
    meta = engine_request('/v1/meta')
    registry = meta.get('registry')
    if (not isinstance(registry, dict) or not isinstance(registry.get('content_hash'), str)
            or not isinstance(registry.get('rows'), int) or not isinstance(registry.get('vectors_ready'), bool)):
        raise BackendError('engine-malformed-meta')
    settings = meta.get('settings')
    return (registry, settings.get('registry_source') if isinstance(settings, dict) else None,
            settings.get('registry_file') if isinstance(settings, dict) else None)


def enrichment_verified(rows, live):
    """Hash parity alone does not prove the engine consumed the source-state annotation."""
    expected = sum('source_enrichment' in row for row in rows)
    state = live.get('source_enrichment')
    if state is None:
        return expected == 0  # Existing unannotated registries remain compatible.
    return (isinstance(state, dict) and state.get('contract') == ENRICHMENT_CONTRACT
            and type(state.get('unreviewed_rows')) is int
            and type(state.get('invalid_rows')) is int
            and state['unreviewed_rows'] == expected and state['invalid_rows'] == 0)


def canonical(rows):
    """(payload, sha256) exactly as Registry.content_hash computes it; ValueError on an unusable registry."""
    if not isinstance(rows, list) or not rows or any(not isinstance(row, dict) for row in rows):
        raise ValueError('registry is empty or malformed')
    ids = [row.get('exercise_id') for row in rows]
    if any(not isinstance(value, str) or not value or value != value.strip() for value in ids):
        raise ValueError('registry has missing, non-text or whitespace-padded IDs')
    if len(ids) != len(set(ids)):
        raise ValueError('registry has duplicate IDs')
    payload = '\n'.join(json.dumps(row, sort_keys=True, ensure_ascii=False) for row in sorted(rows, key=lambda r: r['exercise_id']))
    return payload, hashlib.sha256(payload.encode('utf-8')).hexdigest()


def export_canonical():
    try:
        # ASCII-escaped on the wire so neither container nor host locale can alter the rows.
        # Delegate to the backend receipt-export helper inside one REPEATABLE READ, READ ONLY snapshot;
        # missing backend helper fails closed rather than silently dropping dose review receipts.
        rows = backend(f'''
import json
from app.db.database import SessionLocal
from app.services.registry_dose_review_export import export_canonical_rows
with SessionLocal() as db:
    rows = export_canonical_rows(db, {EXPORT_SQL!r})
    db.rollback()
print({SENTINEL!r} + json.dumps(rows))
''')
    except BackendError as error:
        raise SyncError('export', f'Canonical registry export failed ({error.code})') from None
    try:
        payload, digest = canonical(rows)
    except ValueError as error:
        raise SyncError('validate', f'Canonical registry is unusable ({error}); refusing publication') from None
    return rows, payload, digest


def read_registry(path):
    """None when the file is absent. 'rows' and 'sha256' are None when it cannot be read as a registry."""
    try:
        data = Path(path).read_bytes()
    except FileNotFoundError:
        return None
    state = {'data': data, 'bytes_sha256': hashlib.sha256(data).hexdigest(), 'rows': None, 'sha256': None}
    try:
        # Split exactly as the engine does (a text-mode file iterates on newlines only, never on U+2028 and the like).
        lines = data.decode('utf-8').replace('\r\n', '\n').replace('\r', '\n').split('\n')
        rows = [json.loads(line) for line in lines if line.strip()]
        _, state['sha256'] = canonical(rows)
        state['rows'] = rows
    except ValueError:
        pass
    return state


def serves(state, live):
    """True when this file is the registry the engine reports (the engine exposes 16 hex digits and a row count)."""
    return bool(state and state['sha256'] and state['sha256'][:16] == live['content_hash']
                and len(state['rows']) == live['rows'])


def fsync_directory(directory):
    """Make a rename inside `directory` survive a host crash. Windows cannot fsync a directory; production is Linux."""
    if os.name == 'nt':
        return
    fd = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_atomic(destination, data):
    fd, temporary = tempfile.mkstemp(prefix='.export-', dir=destination.parent)
    try:
        with os.fdopen(fd, 'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.chmod(temporary, 0o644)
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    fsync_directory(destination.parent)


def registry_diff(old_rows, new_rows):
    """What publishing new_rows would change for the rows being served, and the part that needs a reviewer."""
    def same(a, b):
        return json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)

    old = {row['exercise_id']: row for row in old_rows}
    new = {row['exercise_id']: row for row in new_rows}
    removed, added = sorted(set(old) - set(new)), sorted(set(new) - set(old))
    safety, dose, nulled, changed_fields, became_null = {}, {}, {}, {}, {}
    for exercise_id in sorted(set(old) & set(new)):
        before_row, after_row = old[exercise_id], new[exercise_id]
        for field in sorted(set(before_row) | set(after_row)):
            before, after = before_row.get(field), after_row.get(field)
            if same(before, after):
                continue
            changed_fields[field] = changed_fields.get(field, 0) + 1
            if after is None:
                became_null[field] = became_null.get(field, 0) + 1
            if field in SAFETY_FIELDS:
                safety.setdefault(exercise_id, {})[field] = {'from': before, 'to': after}
            elif field in DOSE_FIELDS:
                dose.setdefault(exercise_id, {})[field] = {'from': before, 'to': after}
            elif after is None:
                nulled.setdefault(exercise_id, []).append(field)
    gated = {'removed': removed, 'safety': safety, 'dose': dose, 'nulled': nulled}
    return {
        'required': any(gated.values()), 'gated': gated, 'added_ids': added,
        'gated_sha256': hashlib.sha256(json.dumps(gated, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest(),
        'summary': {'rows_before': len(old), 'rows_after': len(new), 'added': len(added), 'removed': len(removed),
                    'safety_rows': len(safety), 'dose_rows': len(dose), 'nulled_rows': len(nulled),
                    'changed_fields': changed_fields, 'became_null': became_null,
                    'removed_sample': removed[:20], 'added_sample': added[:20]},
    }


def evaluate_gate(diff, manifest_path, baseline_sha256, canonical_sha256):
    gate = {'required': diff['required'], 'gated_diff_sha256': diff['gated_sha256'], 'manifest': str(manifest_path)}
    if not diff['required']:
        return {**gate, 'status': 'not_required'}
    try:
        manifest = json.loads(Path(manifest_path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return {**gate, 'status': 'missing'}
    except (OSError, ValueError):
        return {**gate, 'status': 'invalid', 'reason': 'manifest cannot be read as JSON'}
    if not isinstance(manifest, dict):
        return {**gate, 'status': 'invalid', 'reason': 'manifest is not an object'}
    for key in ('approved_gated_diff_sha256', 'reviewed_by', 'reviewed_at'):
        if not isinstance(manifest.get(key), str) or not manifest[key].strip():
            return {**gate, 'status': 'invalid', 'reason': f'manifest lacks {key}'}
    gate.update(reviewed_by=manifest['reviewed_by'], reviewed_at=manifest['reviewed_at'])
    if manifest['approved_gated_diff_sha256'] != diff['gated_sha256']:
        return {**gate, 'status': 'mismatch', 'reason': 'manifest approves a different set of changes'}
    for key, actual in (('baseline_sha256', baseline_sha256), ('canonical_sha256', canonical_sha256)):
        if manifest.get(key) is not None and manifest[key] != actual:
            return {**gate, 'status': 'mismatch', 'reason': f'manifest {key} is not the current one'}
    return {**gate, 'status': 'approved'}


def describe(state, live, digest):
    if state is None:
        return {'present': False}
    return {'present': True, 'readable': state['rows'] is not None, 'sha256': state['sha256'],
            'rows': len(state['rows']) if state['rows'] is not None else None,
            'matches_live': serves(state, live), 'matches_canonical': state['sha256'] == digest}


def roll_back(directory, baseline, before, options, stage, cause):
    """Put the previous registry file back and confirm the engine serves it. Always raises."""
    destination, previous_path = directory / REGISTRY_NAME, directory / PREVIOUS_NAME
    target = baseline['sha256']
    state = {'failed_stage': stage, 'previous_sha256': target}
    try:
        stored = read_registry(previous_path)
        if stored is None or stored['sha256'] != target:
            raise OSError('the backup is missing or is not the previous live registry')
        write_atomic(destination, stored['data'])
        restored = read_registry(destination)
        if restored is None or restored['bytes_sha256'] != stored['bytes_sha256']:
            raise OSError('the restored file failed read-back verification')
    except OSError as error:
        on_disk = read_registry(destination)
        try:
            live_now = live_status()[0]
        except BackendError:
            live_now = None
        raise SyncError(
            'rollback-restore',
            f'{cause}. ROLLBACK FAILED: the previous registry file could not be restored ({error}). {destination} '
            'still holds the new, unverified registry and the next engine restart or reload will load it. '
            'Manual intervention is required.', EXIT_UNCONFIRMED, published=True, rolled_back=False,
            file_sha256=on_disk['sha256'] if on_disk else None, live=live_now, **state) from None
    last_live, last_code = None, None
    for attempt in range(1, options.rollback_attempts + 1):
        reloaded = False
        try:
            # A reload that timed out may still be running; the engine refuses a second one until it ends.
            engine_request('/v1/admin/reload-registry', 'POST', options.reload_timeout)
            reloaded = True
            last_live = live_status()[0]
        except BackendError as error:
            last_code = error.code
        if (reloaded and serves(baseline, last_live) and enrichment_verified(baseline['rows'], last_live)
                and (last_live['vectors_ready'] or not before['vectors_ready'])):
            raise SyncError(
                stage, f'{cause}. Rolled back: the previous registry file is restored and the live engine is '
                f'verified on it ({target[:16]}, {len(baseline["rows"])} rows). The canonical registry is NOT live.',
                EXIT_FAILED, published=False, rolled_back=True, live=last_live, **state)
        if attempt < options.rollback_attempts:
            time.sleep(options.rollback_wait)
    raise SyncError(
        'rollback-unconfirmed',
        f'{cause}. The previous registry file was restored and verified on disk ({target[:16]}), but after '
        f'{options.rollback_attempts} reload attempts the live engine could not be confirmed on it '
        f'(last error: {last_code}). The engine may be serving a different registry than the file. '
        'Manual intervention is required.', EXIT_UNCONFIRMED, published=False, rolled_back='unconfirmed',
        file_restored=True, live=last_live, last_error=last_code, **state)


def sync(options, check_only=False):
    directory = DIRECTORY
    destination, previous_path = directory / REGISTRY_NAME, directory / PREVIOUS_NAME
    untouched = {'published': False, 'rolled_back': False}
    try:
        mounts = json.loads(subprocess.check_output(['docker', 'inspect', ENGINE, '--format', '{{json .Mounts}}'],
                                                    text=True, encoding='utf-8', stderr=subprocess.DEVNULL, timeout=60))
    except (OSError, subprocess.SubprocessError, ValueError):
        raise SyncError('inspect', 'Could not inspect the production engine container; nothing was published',
                        **untouched) from None
    directory_bound = any(isinstance(m, dict) and m.get('Source') == str(directory) and m.get('Destination') == '/registry'
                          and m.get('RW') is False for m in mounts or [])
    if not check_only and not directory_bound:
        raise SyncError('precondition', 'Production engine needs the read-only registry directory bind before '
                        'synchronization; nothing was published', **untouched)
    try:
        rows, payload, digest = export_canonical()
        try:
            live, source, configured_file = live_status()
        except BackendError as error:
            raise SyncError('meta', f'Could not read the live engine registry status ({error.code})') from None
    except SyncError as error:
        error.args = (f'{error}; nothing was published and the live registry was not changed',)
        error.state.update(untouched)
        raise

    current, backup = read_registry(destination), read_registry(previous_path)
    live_is_canonical = live['content_hash'] == digest[:16] and live['rows'] == len(rows)
    file_is_canonical = bool(current and current['sha256'] == digest)
    # The rows being served now: needed to show what would change, and to have something to roll back to.
    baseline = current if serves(current, live) else backup if serves(backup, live) else None
    diff = registry_diff(baseline['rows'], rows) if baseline else None
    gate = (evaluate_gate(diff, options.manifest, baseline['sha256'], digest) if diff
            else {'required': None, 'status': 'no_baseline', 'manifest': str(options.manifest)})
    summary = diff['summary'] if diff else None

    if check_only:
        report = {'canonical_rows': len(rows), 'canonical_hash': digest, 'live': live, 'parity': live_is_canonical,
                  'directory_bound': directory_bound, 'registry_source': source, 'registry_file': configured_file,
                  'file': describe(current, live, digest), 'previous': describe(backup, live, digest),
                  'diff': summary, 'gate': gate}
        if options.detail and diff:
            report.update(gated_diff=diff['gated'], added_ids=diff['added_ids'])
        report['ok'] = (live_is_canonical and directory_bound and file_is_canonical
                        and source == 'file' and configured_file == '/registry/' + REGISTRY_NAME
                        and live['vectors_ready'] is True and enrichment_verified(rows, live))
        print(json.dumps(report))
        return 0 if report['ok'] else 1

    context = {'canonical_sha256': digest, 'live': live, 'diff': summary, 'gate': gate}
    if any('source_enrichment' in row for row in rows):
        capability = live.get('source_enrichment')
        if not isinstance(capability, dict) or capability.get('contract') != ENRICHMENT_CONTRACT:
            raise SyncError('precondition', 'The engine cannot preserve source-enrichment recording states. '
                            'Deploy the compatible engine before publishing annotated rows. Nothing was published',
                            **untouched, **context)
    if source != 'file':
        raise SyncError('precondition', f'The engine reports registry source {source!r}, not "file": it would not read '
                        'the published file. Nothing was published', **untouched, **context)
    if configured_file != '/registry/' + REGISTRY_NAME:
        raise SyncError('precondition', 'The engine registry_file does not match the published registry path. '
                        'Nothing was published', **untouched, **context)
    if live_is_canonical and file_is_canonical:
        if not enrichment_verified(rows, live):
            raise SyncError('verify', 'The engine source-enrichment states do not match the canonical rows. '
                            'Nothing was published', **untouched, **context)
        if not live['vectors_ready']:
            raise SyncError('verify', 'The live engine already serves the canonical registry but its search index is '
                            'not ready. Nothing was published', **untouched, **context)
        print(json.dumps({'rows': len(rows), 'sha256': digest, 'live': live, 'changed': False, 'diff': summary, 'gate': gate}))
        return 0
    # The engine already serves the canonical rows but a restart would load another file: only the file is repaired.
    repair = live_is_canonical
    if not repair:
        if baseline is None:
            raise SyncError(
                'precondition', f'{destination} is not the registry the live engine serves, and no backup of the live '
                'registry exists, so the change cannot be reviewed against it or rolled back. Nothing was published. '
                'Make the file and the engine agree (restore the file, or reload the engine), then run again',
                **untouched, **context, file=describe(current, live, digest), previous=describe(backup, live, digest))
        if gate['status'] not in ('not_required', 'approved'):
            raise SyncError(
                'gate', f'Publication refused: against the live registry the canonical export removes '
                f'{summary["removed"]} rows, changes safety columns on {summary["safety_rows"]} rows and dose columns '
                f'on {summary["dose_rows"]} rows, and sets other columns to NULL on {summary["nulled_rows"]} rows. '
                f'That needs a reviewed approval manifest at {options.manifest} for gated diff {diff["gated_sha256"]} '
                f'(manifest status: {gate["status"]}). Nothing was published; the live registry was not changed. '
                'Review the exact changes with --check --detail', **untouched, **context)

    try:
        for stale in directory.glob('.export-*'):     # left by a killed run; the lock is held
            stale.unlink()
        if current is not None and (repair or baseline is current):
            if backup is None or backup['bytes_sha256'] != current['bytes_sha256']:
                write_atomic(previous_path, current['data'])
            kept = read_registry(previous_path)
            if kept is None or kept['bytes_sha256'] != current['bytes_sha256']:
                raise OSError('backup failed read-back verification')
    except OSError as error:
        raise SyncError('backup', f'Could not keep a durable copy of the current registry file ({type(error).__name__}: '
                        f'{error}); nothing was published', **untouched, **context) from None

    # Reject concurrent change: of the canonical rows, and of the file this run is about to replace.
    try:
        _, _, second_digest = export_canonical()
    except SyncError as error:
        raise SyncError(error.stage, f'{error} on the pre-publication re-check; nothing was published',
                        **untouched, **context) from None
    now = read_registry(destination)
    if second_digest != digest:
        raise SyncError('concurrent-change', 'The canonical registry changed while this synchronization was running; '
                        'nothing was published. The next run will evaluate the new state', **untouched, **context,
                        second_canonical_sha256=second_digest)
    if (now['bytes_sha256'] if now else None) != (current['bytes_sha256'] if current else None):
        raise SyncError('concurrent-change', f'{destination} was changed by something else during this '
                        'synchronization; nothing was published', **untouched, **context)

    stage, after = 'publish', None
    try:
        if not file_is_canonical:
            write_atomic(destination, (payload + '\n').encode('utf-8'))
            written = read_registry(destination)
            if written is None or written['sha256'] != digest:
                raise StepFailure('the published file failed read-back verification')
        stage = 'reload'
        engine_request('/v1/admin/reload-registry', 'POST', options.reload_timeout)
        stage = 'verify'
        after = live_status()[0]
        if after['content_hash'] != digest[:16] or after['rows'] != len(rows):
            raise StepFailure(f'engine reports {after["content_hash"]} with {after["rows"]} rows')
        if not after['vectors_ready']:
            raise StepFailure('search index not ready')
        if not enrichment_verified(rows, after):
            raise StepFailure('source-enrichment recording states did not reach the live registry intact')
    except Exception as error:
        detail = error.code if isinstance(error, BackendError) else f'{type(error).__name__}: {error}'
        if stage == 'publish':
            now = read_registry(destination)
            if (now['bytes_sha256'] if now else None) == (current['bytes_sha256'] if current else None):
                raise SyncError('publish', f'Writing the canonical registry file failed ({detail}); the registry file '
                                'was not replaced and nothing was published', **untouched, **context) from None
        cause = {'publish': f'Writing the canonical registry file failed after it was replaced ({detail})',
                 'reload': f'The canonical registry was written to disk but the engine reload failed ({detail})',
                 'verify': 'The canonical registry was written and reloaded but the live engine did not reach '
                           f'parity/readiness ({detail})'}[stage]
        if repair:
            still_canonical = after is not None and after['content_hash'] == digest[:16] and after['rows'] == len(rows)
            raise SyncError(
                stage, f'{cause}. The engine was already serving the canonical registry and the file on disk now '
                'holds it too, so nothing was rolled back' + ('' if still_canonical or after is None else
                                                              '; the engine NO LONGER reports the canonical registry'),
                EXIT_FAILED if still_canonical or after is None else EXIT_UNCONFIRMED, published=True, rolled_back=False,
                live=after, **{k: v for k, v in context.items() if k != 'live'}) from None
        roll_back(directory, baseline, live, options, stage, cause)

    result = {'rows': len(rows), 'sha256': digest, 'live': after, 'changed': live != after, 'file_replaced': not file_is_canonical,
              'diff': summary, 'gate': gate,
              'previous_sha256': baseline['sha256'] if baseline else None, 'previous_file': str(previous_path)}
    try:
        third_digest = export_canonical()[2]
    except SyncError:
        third_digest = None
    if third_digest != digest:
        raise SyncError('canonical-moved', 'The export was published and verified live, but the canonical registry '
                        + ('changed again while it was being loaded' if third_digest else 'could not be re-read afterwards')
                        + '. The live registry is the published export and may already be behind canonical; the next '
                        'run will evaluate the new state', published=True, rolled_back=False,
                        current_canonical_sha256=third_digest, **result)
    print(json.dumps(result))
    return 0


def main(argv=None):
    global DIRECTORY
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--check', action='store_true', help='Read-only parity, mount and diff probe; publish nothing')
    parser.add_argument('--detail', action='store_true', help='With --check: print every gated change')
    parser.add_argument('--directory', help='Host registry directory; it must still be the directory the engine binds')
    parser.add_argument('--manifest', help=f'Reviewed approval manifest (default: next to the directory, {MANIFEST_NAME})')
    parser.add_argument('--reload-timeout', type=float, default=300.0, help='Seconds allowed for one engine reload')
    parser.add_argument('--rollback-attempts', type=int, default=6, help='Reload attempts when confirming a rollback')
    parser.add_argument('--rollback-wait', type=float, default=30.0, help='Seconds between those attempts')
    options = parser.parse_args(argv)
    if options.directory:
        DIRECTORY = Path(options.directory)
    options.manifest = Path(options.manifest) if options.manifest else DIRECTORY.parent / MANIFEST_NAME
    try:
        if options.check:
            return sync(options, check_only=True)
        try:
            DIRECTORY.mkdir(parents=True, exist_ok=True)
            lock_file = (DIRECTORY / '.sync.lock').open('w')
        except OSError as error:
            raise SyncError('setup', f'Could not prepare synchronization ({type(error).__name__}); '
                            'nothing was published', published=False, rolled_back=False) from None
        with lock_file as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise SyncError('lock', 'Another registry synchronization holds the lock; this run published nothing',
                                published=False, rolled_back=False) from None
            return sync(options)
    except SyncError as error:
        print(json.dumps(error.report()), file=sys.stderr)
        return error.exit_code
    except Exception as error:
        report = SyncError('internal', f'Unexpected synchronization failure ({type(error).__name__}); '
                           'the file and live registry state could not be confirmed', EXIT_UNCONFIRMED,
                           published='unknown', rolled_back='unknown')
        print(json.dumps(report.report()), file=sys.stderr)
        return report.exit_code


if __name__ == '__main__':
    sys.exit(main())
