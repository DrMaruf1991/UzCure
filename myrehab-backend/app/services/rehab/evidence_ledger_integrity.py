"""Integrity verification of the evidence ledger, against what the ledger actually stores.

`evidence_ledger` holds one tamper-evident row per generated plan (app/models/evidence_ledger.py,
primary key `plan_id`, a UUID). Its integrity facts are written by the plan-generation ledger writer
(app/features/plan_generation/infrastructure/ledger_writer.write_ledger_entry) and the legacy writer
(app/services/rehab/evidence_ledger_service.create_ledger_entry) in one shape:

    ledger_signature = HMAC-SHA256(MYREHAB_SIGNING_KEY_V{signing_key_version}, plan_hash)

A right-to-erasure empties the clinical columns in place and keeps plan_hash, ledger_signature and
signing_key_version (app/db/ledger_erasure.py), so an erased row still verifies. No writer links one
row to another: `previous_plan_hash` and `chain_position` have no writer, so there is no inter-row
chain to walk, and this module does not claim one.

The previous verifier (app/services/rehab/evidence_provenance_chain.py, "v3.0 Layer 11") was written
for a ledger that never existed (`id`, `prev_ledger_id`, `prev_hash`, `evidence_type`,
`evidence_id`): it raised AttributeError on `EvidenceLedger.id` on every run, and even with an `id` its
`hasattr(entry, "prev_ledger_id")` test would have passed every row unchecked.

`verify_ledger_signatures` reads EVERY row (keyset batches over plan_id, so memory stays bounded)
and reports each row whose signature does not verify, or whose key version has no configured key.
"""
from __future__ import annotations

import hashlib
import hmac
from dataclasses import dataclass, field
from typing import Callable, Mapping

from sqlalchemy.orm import Session

BATCH = 1000


def configured_signing_keys() -> dict[int, str]:
    """The ledger signing keys by version, from Settings (the same source both writers sign with)."""
    from app.core.config import settings

    keys = {1: settings.MYREHAB_SIGNING_KEY_V1}
    v2 = getattr(settings, "MYREHAB_SIGNING_KEY_V2", None)
    if v2:
        keys[2] = v2
    return keys


def expected_signature(key: str, plan_hash: str) -> str:
    return hmac.new(key.encode("utf-8"), plan_hash.encode("utf-8"), hashlib.sha256).hexdigest()


@dataclass
class LedgerIntegrityReport:
    checked: int = 0
    bad_signature: list[str] = field(default_factory=list)
    unknown_key_version: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.bad_signature and not self.unknown_key_version

    def summary(self) -> str:
        return (f"{self.checked} rows checked; signature mismatch: {self.bad_signature[:20] or 'none'}"
                f" ({len(self.bad_signature)}); unknown key version: "
                f"{self.unknown_key_version[:20] or 'none'} ({len(self.unknown_key_version)})")


def verify_ledger_signatures(
    db: Session,
    *,
    keys: Mapping[int, str] | None = None,
    batch: int = BATCH,
    on_batch: Callable[[int], None] | None = None,
) -> LedgerIntegrityReport:
    """Verify every ledger row's signature over its plan_hash; never mutates a row."""
    from app.models.evidence_ledger import EvidenceLedger

    keys = dict(keys) if keys is not None else configured_signing_keys()
    report = LedgerIntegrityReport()
    last = None
    while True:
        query = db.query(
            EvidenceLedger.plan_id,
            EvidenceLedger.plan_hash,
            EvidenceLedger.ledger_signature,
            EvidenceLedger.signing_key_version,
        ).order_by(EvidenceLedger.plan_id)
        if last is not None:
            query = query.filter(EvidenceLedger.plan_id > last)
        rows = query.limit(batch).all()
        if not rows:
            return report
        for plan_id, plan_hash, signature, version in rows:
            report.checked += 1
            key = keys.get(version if version is not None else 1)
            if key is None:
                report.unknown_key_version.append(str(plan_id))
            elif not (plan_hash and signature
                      and hmac.compare_digest(expected_signature(key, plan_hash), signature)):
                report.bad_signature.append(str(plan_id))
        last = rows[-1][0]
        if on_batch is not None:
            on_batch(report.checked)
