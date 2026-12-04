"""Offline, content-pinned candidate builder. Publishing never applies a correction."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile

if __package__ in (None, ''):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from tools.registry_corrections.candidate import CandidateError, SOURCE_PROVENANCE, reconcile_candidate
    from tools.registry_corrections.pinned_lineage import PinnedSource, load_lineage_tables
    from tools.registry_corrections.source_revision_ledger import PinnedRevisionLedgerSource, load_verified_source_revision_ledger
    from tools.registry_corrections.remediation_scope import PinnedScopeSource, load_verified_remediation_scope
    from tools.registry_corrections.pr87_remediation import (
        PinnedAutoBibliographyLedger,
        PinnedPR87Ledgers,
        load_verified_auto_bibliography_ledger,
        load_verified_pr87_ledgers,
    )
else:
    from .candidate import CandidateError, SOURCE_PROVENANCE, reconcile_candidate
    from .pinned_lineage import PinnedSource, load_lineage_tables
    from .source_revision_ledger import PinnedRevisionLedgerSource, load_verified_source_revision_ledger
    from .remediation_scope import PinnedScopeSource, load_verified_remediation_scope
    from .pr87_remediation import (
        PinnedAutoBibliographyLedger,
        PinnedPR87Ledgers,
        load_verified_auto_bibliography_ledger,
        load_verified_pr87_ledgers,
    )


def read_pinned(path: Path, expected: str, role: str):
    if not isinstance(expected, str) or not re.fullmatch('[0-9a-f]{64}', expected):
        raise CandidateError(f'{role}: lowercase SHA-256 required')
    if path.is_symlink() or not path.is_file():
        raise CandidateError(f'{role}: regular input file required')
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != expected:
        raise CandidateError(f'{role}: SHA-256 mismatch')
    return raw, {'role': role, 'sha256': expected, 'bytes': len(raw)}


def validate_expectations(expectations, manifest, lineage):
    if 'pr87_remediation_counts' in manifest:
        expected_counts = expectations.get('pr87_remediation_counts') if isinstance(expectations, dict) else None
        if (not isinstance(expected_counts, dict)
                or any(type(v) is not int or v < 0 for v in expected_counts.values())
                or expected_counts != manifest['pr87_remediation_counts']):
            raise CandidateError('Exact PR87 correction population expectations required')
        expectations = {k: v for k, v in expectations.items() if k != 'pr87_remediation_counts'}
    if 'auto_bibliography_counts' in manifest:
        expected_ab = expectations.get('auto_bibliography_counts') if isinstance(expectations, dict) else None
        if (not isinstance(expected_ab, dict)
                or any(type(v) is not int or v < 0 for v in expected_ab.values())
                or expected_ab != manifest['auto_bibliography_counts']):
            raise CandidateError('Exact PR87 automatic bibliography population expectations required')
        expectations = {k: v for k, v in expectations.items() if k != 'auto_bibliography_counts'}
    required = {'population_after', 'modified_rows_count', 'duplicates_safely_retired',
                'duplicates_retained_active', 'lineage_rows', 'remediated_scope_rows', 'passthrough_rows'}
    if not isinstance(expectations, dict) or set(expectations) != required:
        raise CandidateError('Exact release expectations schema required')
    population = expectations['population_after']
    actual_population = manifest['population_after']
    lineage_counts = {'clinical_metadata': len(lineage.historical_by_id),
                      'registry_v5': len(lineage.v5_ids), 'v5_only': len(lineage.v5_only_ids)}
    if not isinstance(population, dict) or set(population) != set(actual_population):
        raise CandidateError('Exact population expectation fields required')
    if not isinstance(expectations['lineage_rows'], dict) or set(expectations['lineage_rows']) != set(lineage_counts):
        raise CandidateError('Exact lineage count expectations required')
    values = [*population.values(), *expectations['lineage_rows'].values(),
              *(expectations[key] for key in required - {'population_after', 'lineage_rows'})]
    if any(type(value) is not int or value < 0 for value in values):
        raise CandidateError('Release expectations must be nonnegative integer counts')
    if population != actual_population or expectations['lineage_rows'] != lineage_counts:
        raise CandidateError('Release population or lineage expectations do not match')
    for key in required - {'population_after', 'lineage_rows'}:
        if expectations[key] != manifest[key]:
            raise CandidateError(f'Release expectation does not match: {key}')


def publish_new_directory(source: Path, target: Path):
    """Atomic directory rename with no replacement, including a competing publisher."""
    if os.name == 'nt':
        os.rename(source, target)  # Windows refuses even an existing empty target.
    elif sys.platform.startswith('linux'):
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        rename = getattr(libc, 'renameat2', None)
        if rename is None:
            raise CandidateError('Atomic no-replace directory publishing is unavailable')
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        rename.restype = ctypes.c_int
        if rename(-100, os.fsencode(source), -100, os.fsencode(target), 1):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), str(target))
    else:
        raise CandidateError('Atomic no-replace publishing is unsupported on this platform')


def build(args):
    target = Path(args.out_dir).absolute()
    if target.exists() or target.is_symlink():
        raise CandidateError('Output already exists; overwrite is forbidden')
    if not target.parent.is_dir():
        raise CandidateError('Output parent must already exist')
    raw, registry_receipt = read_pinned(args.registry_jsonl, args.registry_sha256, 'registry')
    audit_bytes, audit_receipt = read_pinned(args.astra_json, args.astra_sha256, 'audit')
    expectations_bytes, expectation_receipt = read_pinned(args.expectations, args.expectations_sha256, 'expectations')
    lineage = load_lineage_tables(
        clinical_metadata=PinnedSource(args.historical_csv, args.historical_sha256),
        registry_v5=PinnedSource(args.v5_csv, args.v5_sha256))
    revision_ledger = load_verified_source_revision_ledger(
        ledger_source=PinnedRevisionLedgerSource(args.revision_ledger_json, args.revision_ledger_sha256),
        instruction_content_dir=args.instruction_content_dir)
    scope = load_verified_remediation_scope(PinnedScopeSource(args.remediation_scope_json, args.remediation_scope_sha256))
    pr87_values = [getattr(args, name, None) for name in (
        'pr87_correction_jsonl', 'pr87_correction_sha256', 'pr87_hold_jsonl',
        'pr87_hold_sha256', 'pr87_evidence_json', 'pr87_evidence_sha256')]
    if any(value is not None for value in pr87_values) and not all(value is not None for value in pr87_values):
        raise CandidateError('All three PR87 ledger paths and hashes are required together')
    pr87_ledgers = load_verified_pr87_ledgers(PinnedPR87Ledgers(*pr87_values)) if all(value is not None for value in pr87_values) else None
    auto_bib_values = [getattr(args, name, None) for name in (
        'pr87_auto_bib_jsonl', 'pr87_auto_bib_sha256',
        'pr87_auto_bib_manifest_json', 'pr87_auto_bib_manifest_sha256')]
    if any(value is not None for value in auto_bib_values) and not all(value is not None for value in auto_bib_values):
        raise CandidateError('All four PR87 automatic bibliography ledger/manifest paths and hashes are required together')
    auto_bib_ledger = (
        load_verified_auto_bibliography_ledger(PinnedAutoBibliographyLedger(*auto_bib_values))
        if all(value is not None for value in auto_bib_values)
        else None
    )
    # Parse the same immutable byte snapshots that were checked, never reopen inputs.
    rows = []
    raw_line_sha256_by_id = {}
    for raw_line in raw.splitlines():
        if not raw_line.strip():
            continue
        row = json.loads(raw_line.decode('utf-8-sig'))
        rows.append(row)
        eid = row.get('exercise_id')
        if isinstance(eid, str) and eid not in raw_line_sha256_by_id:
            raw_line_sha256_by_id[eid] = hashlib.sha256(raw_line).hexdigest()
    audit = json.loads(audit_bytes.decode('utf-8-sig'))
    expectations = json.loads(expectations_bytes.decode('utf-8-sig'))
    after, manifest, duplicates = reconcile_candidate(
        rows,
        audit,
        lineage,
        revision_ledger,
        scope,
        pr87_ledgers,
        auto_bib_ledger=auto_bib_ledger,
        raw_line_sha256_by_id=raw_line_sha256_by_id,
    )
    validate_expectations(expectations, manifest, lineage)
    manifest['input_receipts'] = [registry_receipt, audit_receipt, expectation_receipt,
                                  *(asdict(receipt) for receipt in lineage.receipts)]
    manifest['source_provenance'] = SOURCE_PROVENANCE
    if pr87_ledgers is not None:
        manifest['source_provenance'] = dict(SOURCE_PROVENANCE,
            pr87_algorithm='V15', pr87_module_lf_sha256=hashlib.sha256(
                Path(__file__).with_name('pr87_remediation.py').read_bytes().replace(b'\r\n', b'\n')
            ).hexdigest())
    # All input, clinical-preservation and release checks precede any output creation.
    temporary = Path(tempfile.mkdtemp(prefix='.' + target.name + '-', dir=target.parent))
    try:
        candidate = temporary / 'candidate.jsonl'
        digest = hashlib.sha256()
        with candidate.open('wb') as stream:
            for row in after:
                line = (json.dumps(row, ensure_ascii=False) + '\n').encode('utf-8')
                stream.write(line)
                digest.update(line)
            stream.flush()
            os.fsync(stream.fileno())
        manifest['candidate_sha256'] = digest.hexdigest()
        for name, data in [('manifest.json', manifest), ('duplicates.json', duplicates)]:
            with (temporary / name).open('wb') as stream:
                stream.write(json.dumps(data, ensure_ascii=False, indent=2).encode('utf-8'))
                stream.flush()
                os.fsync(stream.fileno())
        publish_new_directory(temporary, target)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)  # Only the exact newly created private directory.
    return {'candidate_sha256': manifest['candidate_sha256'], 'population_after': manifest['population_after']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('registry-jsonl', 'astra-json', 'historical-csv', 'v5-csv', 'expectations', 'out-dir', 'revision-ledger-json', 'instruction-content-dir', 'remediation-scope-json'):
        parser.add_argument('--' + flag, type=Path, required=True)
    for flag in ('registry', 'astra', 'historical', 'v5', 'expectations', 'revision-ledger', 'remediation-scope'):
        parser.add_argument('--' + flag + '-sha256', required=True)
    for flag in ('pr87-correction-jsonl', 'pr87-hold-jsonl', 'pr87-evidence-json',
                 'pr87-auto-bib-jsonl', 'pr87-auto-bib-manifest-json'):
        parser.add_argument('--' + flag, type=Path)
    for flag in ('pr87-correction-sha256', 'pr87-hold-sha256', 'pr87-evidence-sha256',
                 'pr87-auto-bib-sha256', 'pr87-auto-bib-manifest-sha256'):
        parser.add_argument('--' + flag)
    args = parser.parse_args(argv)
    print(json.dumps(build(args), sort_keys=True))


if __name__ == '__main__':
    main()
