# Publication audit — 2026-12-05

## Scope

Four pinned component snapshots were combined as normal directories. Git history was not imported. Original history is preserved separately and privately. No deployment or database operation forms part of this publication.

The old hub's all-ref history scan reported 1,749 findings, including many hash/identifier false positives. Historical patient response artifacts without an explicit synthetic provenance marker were found. That history is not part of this repository.

## Source review

- Gitleaks 8.30.1 scanned the complete publication working tree with values redacted in its private report.
- 112 generic-key findings remain as reviewed non-secret identifiers, hashes, test keys, synthetic fixture tokens and development-only fallback constants. Exact file/line hashes are recorded in `publication-scan-baseline.json`; these are not global scan exclusions.
- An additional password-literal search found three shared login literals in browser scripts/tests. Their occurrences were replaced with environment lookups or empty defaults. The live browser script fails explicitly when its account environment variables are absent. No live account was changed.
- An expired signed NHS document URL was replaced by its document endpoint, retaining the evidence reference without publishing the token suffix.
- JSON identity-field and known historical identifier checks were performed. Retained UI capture fixtures have synthetic provenance documented by their supporting test code; historical response records are excluded.
- Historical logs, audit documents/captures, document exports and visual screenshot baselines are omitted. Visual regression tests require fresh synthetic baselines; evidence-dependent historical tools need their private inputs.

This is a review of the selected source snapshot, not a certification of production access control, clinical safety or every repository's full private history. Changes to any reviewed line require a new scan and review.

## Validation

Validation results are recorded below after execution. PostgreSQL and external-service checks require separately provisioned dependencies; no live production data is used for publication testing.
