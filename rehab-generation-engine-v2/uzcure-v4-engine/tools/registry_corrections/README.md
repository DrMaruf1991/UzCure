# Guarded production registry corrections

## Offline candidate preparation

`build_candidate.py` packages V13 source-scoped reconciliation, V15 mechanical
PR87 corrections, and V19 automatic-bibliography authority corrections separately
from deployment. It requires explicit SHA-256 pins for the registry JSONL, audit JSON,
both lineage CSVs, and a release-expectations JSON. It parses the verified byte
snapshots, refuses duplicate registry identities before indexing, preserves the
11 workflow/media fields and verified instruction fingerprints, and uses
exceptions for release gates even under `python -O`.

Run `python -m tools.registry_corrections.build_candidate --help` (or execute the
file directly). Required path flags are `--registry-jsonl`, `--astra-json`,
`--historical-csv`, `--v5-csv`, `--expectations`, and `--out-dir`; their digest
flags are `--registry-sha256`, `--astra-sha256`, `--historical-sha256`,
`--v5-sha256`, and `--expectations-sha256`. Obtain pins from reviewed immutable
inputs; a checksum computed from an untrusted input does not establish clinical
authority.

The expectations object requires exactly `population_after`,
`modified_rows_count`, `duplicates_safely_retired`,
`duplicates_retained_active`, `lineage_rows`, `remediated_scope_rows`, and
`passthrough_rows`. When their optional ledgers are supplied, exact
`pr87_remediation_counts` and `auto_bibliography_counts` are also required. Population fields are `total`,
`active`, `offerable`, `active_pending_review`, `inactive`,
`active_verified_videos`, `specialties`, and `min_offerable_per_specialty`.
Lineage fields are `clinical_metadata`, `registry_v5`, and `v5_only`.
All values are explicit nonnegative integer counts; no release population is
hardcoded into the transformation or loader.

Only after every validation passes does the CLI write a private temporary sibling
directory, then atomically publish a **new** output directory. Existing output
directories—including empty ones and concurrent publishers—are never replaced.
The parent directory must exist. Windows and Linux support the atomic no-replace
publish; unsupported platforms fail closed. Outputs are `candidate.jsonl`,
`manifest.json`, and `duplicates.json`; metadata carries hashes and relative
artifact names, not workstation paths. This is atomic publication, not a claim
of power-loss durability for directory metadata.

`clinical_semantics.py` implements the maintained V13 source-scoped reconciliation. `legacy_factory.py` contains only the exact historical
`MODALITY_RULES`, `classify_modality`, and `SPEC_REST_RPE` definitions needed to
recognize previously generated material. It never imports or executes historical
enrichment/remediation scripts. Exact source hashes are recorded in
`candidate.SOURCE_PROVENANCE`. These historical fingerprints are not new clinical
evidence. Independent clinical approval of any candidate remains separate from
reproducible packaging; candidate clinical authority is not established by these tooling tests.

The original 10,539-row V11 packaging comparison matched every canonical row;
that historical result does not describe the current full-population V19 release. Output uses portable LF endings, so its byte hash equals the LF-normalized
frozen artifact rather than the Windows CRLF artifact. Committed tests use only
tiny synthetic records; no production registry dump is included.

## Applying guarded corrections

`transaction.py` applies a reviewed, content-bound correction manifest to the
existing PostgreSQL registry. It does not fetch evidence, approve exercises or
decide a clinical dose. Run it with the backend runtime's existing `psycopg2`
dependency, inside the coordinated production release after its backup and
generation-drain checks. Do not use the historical expansion scripts as a new
production migration. There is no staging or preview deployment workflow here.

Each manifest entry records the exercise ID, database row ID, original revision,
complete clinical before/after digests and exact changed values. Supply a list or
a file-backed reiterable of these entries. A one-shot generator is rejected.
The executor validates the full manifest before writing, then checks every
entry again during application. Changing the manifest between passes rolls the
transaction back.

The executor owns an idle, non-autocommit connection and commits the whole batch
or rolls it back. Registry and relationship-table locks prevent concurrent
writers. The existing production revision trigger must be enabled. Every
written row, its revision and attribution are checked again after all immediate
constraints have run. Changes to other rows or graph records abort the batch.
An exact release retry applies no updates; mixed or unrelated revisions fail.

Approval, activity, governance, progression links, media URLs and media-review
fields belong to their existing review workflows and cannot be changed by this
data correction. Verified instruction/name content is also protected. Original
registry snapshots and historical plans remain unchanged.

The operational verification used captured production table/trigger definitions
on isolated PostgreSQL 16.15 with `fsync=on`: a last-row exception rolled back
all 10,539 corrections; a successful application updated each row once; an
identical retry applied zero. All 14,123 captured graph records were retained.
These tests establish transaction behavior, not clinical approval of a candidate
registry. Release the final data only after its source-fidelity checks pass and
its exact candidate/manifest hashes are recorded.

`pinned_lineage.py` loads the two historical CSV inputs through explicit paths
and expected SHA-256 digests. It verifies and parses the same bytes, rejects
missing or malformed sources, and returns immutable tables with source
receipts. Candidate builders must load these inputs before creating outputs;
missing lineage is an error, never an empty table or an inferred directory.
The loader preserves recorded values without deciding their current clinical
validity. Reconciliation must still respect newer task-specific instructions.


### V13 source-revision and population boundary

The maintained CLI also requires `--revision-ledger-json`, `--revision-ledger-sha256`,
`--instruction-content-dir`, `--remediation-scope-json`, and `--remediation-scope-sha256`.
The ledger verifies each referenced original source file, exact source record, decision,
and four locale digests. Authorized current instructions or old-guard drift fail the
whole build before publishing. The scope pins each pre-correction clinical row hash.
Unknown origins and identity collisions fail; explicitly declared passthrough source
registries remain unchanged without a clinical validation claim. Duplicate decisions
cannot cross the remediation scope. Release expectations additionally require
`remediated_scope_rows` and `passthrough_rows`; counts are release data, not algorithm constants.

The source lineage and scope inputs must be supplied explicitly with hashes. Historical
factory reproduction remains in the packaged `legacy_factory.py`; no historical generator
is imported from a workstation or ambient Python path. Outputs are published atomically,
without overwriting an existing directory, only after every preservation and expectation
check succeeds. Publishing files does not apply data changes or deploy anything.

Example invocation (all paths and hashes are explicit release inputs; run from the engine root):

```text
python -B tools/registry_corrections/build_candidate.py
  --registry-jsonl INPUT/registry.jsonl --registry-sha256 REGISTRY_SHA256
  --astra-json INPUT/astra_audit.json --astra-sha256 AUDIT_SHA256
  --historical-csv INPUT/exercise_registry_clinical_metadata.csv --historical-sha256 HISTORICAL_SHA256
  --v5-csv INPUT/exercise_registry_v5_2461.csv --v5-sha256 V5_SHA256
  --revision-ledger-json INPUT/source_decision_ledger.json --revision-ledger-sha256 LEDGER_SHA256
  --instruction-content-dir INPUT/instruction-content
  --remediation-scope-json INPUT/remediation_scope.json --remediation-scope-sha256 SCOPE_SHA256
  --expectations INPUT/release_expectations.json --expectations-sha256 EXPECTATIONS_SHA256
  --out-dir OUTPUT/new-candidate
```

Join the lines for the chosen shell. `OUTPUT` must exist; `new-candidate` must not.
The source decision ledger names and pins each JSON source file relative to the
instruction-content directory. Release expectations have this exact schema (replace
all example counts with independently verified release values):

```json
{
  "population_after": {
    "total": 16591, "active": 16273, "offerable": 13966,
    "active_pending_review": 2307, "inactive": 318,
    "active_verified_videos": 957, "specialties": 37,
    "min_offerable_per_specialty": 15
  },
  "modified_rows_count": 10539,
  "duplicates_safely_retired": 0,
  "duplicates_retained_active": 60,
  "lineage_rows": {"clinical_metadata": 1473, "registry_v5": 2461, "v5_only": 988},
  "remediated_scope_rows": 10539,
  "passthrough_rows": 6052
}
```

These numbers describe the V13 reproduction only, not an evergreen acceptance rule
or clearance of the separate PR87 expansion. The scope and ledger are pinned release
inputs, not optional fallbacks. Missing input, changed source, changed locale, changed
old guard, unknown row origin, or failed preservation check aborts publication.
# Separately pinned expansion corrections

To apply the independently audited expansion corrections, supply all three
ledger paths and all three hashes together:

```text
--pr87-correction-jsonl <correction-ledger.jsonl> --pr87-correction-sha256 <sha256>
--pr87-hold-jsonl <hold-dispositions.jsonl> --pr87-hold-sha256 <sha256>
--pr87-evidence-json <evidence-dispositions.json> --pr87-evidence-sha256 <sha256>
```

The release expectations must then include `pr87_remediation_counts`, an exact
map of nonnegative integer counts matching the independently audited release.
Incomplete input bundles, source-row drift, changed ledger bytes, or mismatched
counts stop the build before publication. Existing approval, media, identity and
source-instruction preservation checks still apply.

The legacy `passthrough_rows` field counts rows outside the original remediation
scope. With expansion ledgers supplied, only their explicitly authorized changes
are applied to those rows. The manifest records this distinction and each ledger
hash. Rows without an audited source remain unchanged and are counted separately;
neither their preservation nor a successful build establishes clinical validity.
The current source handoff lacks nine Wave 22 modules covering 482 rows.

This command only builds an offline artifact. It does not update a database,
change review decisions, deploy a release, or replace production verification.

### V19 automatic bibliography and historical grade boundary

The automatic-bibliography bundle adds four all-or-none flags:
`--pr87-auto-bib-jsonl`, `--pr87-auto-bib-sha256`,
`--pr87-auto-bib-manifest-json`, and `--pr87-auto-bib-manifest-sha256`.
Its reviewed historical or fresh-baseline manifest must bind the exact ledger.
The loader checks source-row, instruction, assignment and individual bibliography
record hashes, unique PMID membership, contiguous audit indices and population
coverage. Raw JSONL line hashes are computed from the same verified capture bytes
and passed through to the applier; inputs are never reopened for parsing.

This repair only accepts `unqualified_automatic_assignment`. Caller-authored
qualification strings cannot grant clinical authority or validate the historical
grade. Stored grades, reference records and their original provenance remain
available for audit; the prescribing projection withholds their automatic direct
grade and bibliography claims. Missing or malformed optional grade dispositions
cannot override an explicit automatic-origin witness. Independent nonautomatic
guideline grades and case-specific retrieval remain separate.

The separately pinned PR87 mechanical bundle remains required when applying its
mechanical corrections. Rows outside that mechanical source ledger receive only
the automatic bibliography changes; missing Wave22 constructor sources never
justify inferred numeric, instruction or clinical-profile edits. Fresh captures
must preserve unrelated alias/media/workflow changes and use freshly reviewed
content-bound ledgers; changing a checksum alone is not evidence adjudication.

The V19 candidate was independently checked on the full 16,591-row fresh capture,
including the 482 rows without constructor source. These are release-specific
verification counts, not hardcoded population rules or new clinical approval.
