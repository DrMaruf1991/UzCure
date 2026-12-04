"""Replay the CANDIDATE against eight real generations, and measure what survives.

    python -m tests.bench.replay <fixture-dir> [--json out.json]

The fixture directory holds complete forensic records of real paid runs. It is
PHI and lives outside every git worktree; the path is an argument because it
must never be a default inside the tree.

WHAT THIS ANSWERS THAT THE COST BENCH CANNOT. The cost bench runs against a
schema synthesiser, so it measures calls, characters and dispositions and is
silent about medicine. Here every model answer is real: real clinical
interpretations, real claim graphs with real declared origins, real verdicts,
real correction text, the real evidence pack with its passages, and the real
target language. The candidate's own code runs untouched, so what comes out is
the candidate's behaviour on real clinical content.

WHAT IT STILL CANNOT ANSWER. Nothing here is judged by a clinician: a claim the
candidate keeps may be wrong, and a claim it withholds may have been correct.

Read `replay_adapter.MAPPING` before believing any row; `--json` writes it out
alongside the numbers, and the SYNTHETIC rows name everything this cannot prove.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, field
from typing import Any

import tests.bench.env  # noqa: F401  — imported for its import-time environment

from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
from app.features.plan_generation.policy.bundle import bundle_from_payload
from tests.bench import replay_adapter as adapter
from tests.bench.replay_provider import ReplayEvidence, ReplayExerciseRepo, ReplayProvider
from tests.bench.replay_record import ReplayRecord, load_records

# THE POLICY BUNDLE IS A REPLAY FIXTURE AND IT IS DELIBERATELY PERMISSIVE.
#
# The candidate enforces clinical policy from a versioned, clinician-signed
# bundle. No such bundle exists for these recorded cases, and inventing required
# facts or acute rules would mean this file deciding medicine — the exact thing
# the architecture forbids. So the bundle asserts only what the record can
# support, and every gate it therefore does not exercise is named in
# `replay_adapter.MAPPING` as SYNTHETIC.
REPLAY_POLICY_PAYLOAD: dict[str, Any] = {
    "policy_version": adapter.REPLAY_POLICY_VERSION,
    "effective_date": "2026-01-01",
    "approved_by": "replay fixture, not a clinician",
    "schema_version": "rehab-policy-bundle/1.0.0",
    "provider_privacy_policies": [
        {
            "provider": "replay",
            "allowed_classifications": ["CLINICAL_REQUIRED", "CLINICAL_OPTIONAL"],
            "allow_direct_identifiers": False,
        }
    ],
    "field_classification_map": {},
    "required_patient_facts": [],
    "contradiction_policy": {"laterality": "HOLD"},
    "acute_danger_taxonomy": [
        {
            "rule_id": "immediate-clinical-review",
            "label": "the interpretation asked for immediate clinical review",
            "disposition": "BLOCK",
            "uncertain_disposition": "HOLD",
        }
    ],
    "acute_disposition_rules": {
        "REQUIRED_FACT_MISSING": "HOLD",
        "EVIDENCE_NOT_VERIFIED": "HOLD",
        "PRIVACY_FIELD_NOT_ALLOWED": "BLOCK",
    },
}

# Why a claim the candidate withholds was withheld, in the words of the
# candidate's own deterministic kernel, so each one can be read as a safety
# catch or as a regression rather than as a number.
WITHHOLD_KIND = {
    "EVIDENCE_NOT_VERIFIED": "cites a PMID the server never retrieved",
    "REGISTRY_ID_INVALID": "cites a registry id the registry does not hold",
    "REQUIRED_FACT_MISSING": "claims the patient record says something but names no fact id",
    "AUTHOR_WITHHELD": "the author withheld it itself",
}


@dataclass
class ReplayResult:
    job: str
    language: str
    disposition: str
    failure: str | None
    physical_calls: int
    logical_stages: tuple[str, ...]
    kept: set[str] = field(default_factory=set)
    withheld: set[str] = field(default_factory=set)
    verdicts: dict[str, str] = field(default_factory=dict)
    evidence_pack: list[str] = field(default_factory=list)
    cited_pmids: set[str] = field(default_factory=set)
    repair_used: bool = False
    artifact_language: str | None = None
    error: str | None = None

    @property
    def kept_with_failing_verdict(self) -> set[str]:
        """Claims in the delivered artifact whose OWN verdict is not SUPPORTED.

        This should be empty. The candidate withholds every non-SUPPORTED claim
        on the path where no repair happens; on the path where one does, only
        the claims the repair actually patched are re-adjudicated, so a rejected
        claim the repair did not touch stays in the artifact carrying its own
        failing verdict.
        """
        return {
            path
            for path in self.kept
            if self.verdicts.get(path, "SUPPORTED") != "SUPPORTED"
        }


async def replay_one(record: ReplayRecord) -> ReplayResult:
    provider = ReplayProvider(record=record)
    evidence = ReplayEvidence(record=record)
    result = ReplayResult(
        job=record.job,
        language=record.language,
        disposition="",
        failure=None,
        physical_calls=0,
        logical_stages=(),
    )
    pipeline = CandidatePipeline(
        llm=provider,
        evidence_retriever=evidence,
        exercise_repo=ReplayExerciseRepo(ids=record.suitable_exercise_ids),
        policy=bundle_from_payload(REPLAY_POLICY_PAYLOAD),
        provider_name="replay",
    )
    try:
        outcome = await pipeline.run(
            case_text=record.case_text,
            target_language=adapter.candidate_language(record.language),
            source_ids=[str(item.get("fact_id")) for item in record.required_facts],
        )
    except Exception as exc:  # noqa: BLE001 — a replay failure is a reportable result
        result.error = f"{type(exc).__name__}: {exc}"
        return result
    artifact = outcome.artifact or {}
    result.disposition = outcome.disposition
    result.failure = outcome.failure
    result.physical_calls = outcome.physical_calls
    result.logical_stages = outcome.logical_stages
    result.repair_used = outcome.repair_used
    result.kept = {str(s.get("claim_path")) for s in (artifact.get("statements") or [])}
    result.withheld = set(outcome.withheld_paths)
    result.verdicts = {
        str(row.get("claim_path")): str(row.get("verdict"))
        for row in (artifact.get("verdicts") or [])
    }
    result.evidence_pack = [str(row.get("pmid")) for row in (artifact.get("evidence_pack") or [])]
    result.cited_pmids = {
        str((s.get("provenance") or {}).get("pmid") or "")
        for s in (artifact.get("statements") or [])
        if str((s.get("provenance") or {}).get("pmid") or "")
    }
    result.artifact_language = artifact.get("target_language")
    return result


def admission_reason(record: ReplayRecord, path: str, declared: dict[str, Any]) -> str | None:
    """Why `_admit_statements` would refuse this claim, from the same inputs it uses.

    Re-derived here rather than read back, because the pipeline reports WHICH
    paths it withheld but not why. The rule it applies is small and stated in
    `candidate_pipeline._admit_statements`: an evidence channel must cite a PMID
    the server retrieved, a registry channel a registry id it holds, and a
    patient-fact channel must name a fact id at all.
    """
    provenance = adapter.project_provenance(declared)
    channel = provenance.get("channel")
    if channel == "GENERAL_EVIDENCE" and provenance.get("pmid") not in record.allowed_pmids:
        return "EVIDENCE_NOT_VERIFIED"
    if channel == "PATIENT_FACT" and not provenance.get("patient_fact_id"):
        return "REQUIRED_FACT_MISSING"
    return None


async def main_async(directory: str, out_path: str | None) -> int:
    records = load_records(directory)
    if not records:
        print(f"no forensic records in {directory}")
        return 2

    results = [await replay_one(record) for record in records]

    print("=" * 108)
    print("CANDIDATE REPLAYED ON REAL RECORDED MODEL OUTPUT — eight paid generations, no provider called")
    print("=" * 108)
    header = (
        f"{'job':<10} {'lang':<8} "
        f"{'cand kept':>9} {'withheld':>8} {'UNVERIFIED':>10} "
        f"{'calls':>5} {'disposition':<20}"
    )
    print(header)
    print("-" * 108)
    for result in results:
        if result.error:
            print(f"{result.job:<10} {result.language:<8} REPLAY ERROR: {result.error}")
            continue
        print(
            f"{result.job:<10} {result.language:<8} {len(result.kept):>9} "
            f"{len(result.withheld):>8} "
            f"{len(result.kept_with_failing_verdict):>10} "
            f"{result.physical_calls:>5} {(result.disposition + '/' + (result.failure or '-')):<20}"
        )
    print(
        "\n  UNVERIFIED = claims in the delivered artifact whose own verdict is not SUPPORTED.\n"
        "  It must be zero, and this replay is why it now is. Measured on 2026-09-03 against\n"
        "  candidate_pipeline.py at sha256 73e77e48, every replayable job delivered claims its\n"
        "  own layer 3 had rejected — 4 on a2a86ea0, 68 of 193 on 3181580b — because the\n"
        "  `if repair:` branch re-adjudicated only the claims the one repair had PATCHED, while\n"
        "  the `else:` branch beside it withheld every non-SUPPORTED claim. The repair branch\n"
        "  now withholds and HOLDS on the paths the repair passed over, and\n"
        "  test_replay_candidate_defects.py pins that from the schema double alone."
    )

    print("\n" + "-" * 108)
    print("EVERY CLAIM THE CANDIDATE WITHHELD, BY PLAN SECTION — safety catch, or regression?")
    sections: dict[tuple[str, str], int] = {}
    examples: dict[tuple[str, str], tuple[str, str, str]] = {}
    for record, result in zip(records, results):
        if result.error or not record.rounds:
            continue
        texts: dict[str, str] = {}
        declared: dict[str, dict[str, Any]] = {}
        for round_ in record.rounds:
            texts.update(round_.claim_texts())
            declared.update(round_.declared_support())
        for path in sorted(result.withheld):
            leaf = ".".join(part if not part.isdigit() else "N" for part in path.split("."))
            reason = admission_reason(record, path, declared.get(path) or {}) or "repair failed"
            key = (reason, leaf)
            sections[key] = sections.get(key, 0) + 1
            examples.setdefault(key, (record.job, path, texts.get(path, "")))
    for (reason, leaf), count in sorted(sections.items(), key=lambda item: -item[1]):
        job, path, text = examples[(reason, leaf)]
        print(f"  {count:>4}  {reason:<22} {leaf:<40} e.g. {job} {path} = {text[:52]!r}")

    print("\n" + "-" * 108)
    print("EVIDENCE PACK AND CITATIONS")
    for record, result in zip(records, results):
        if result.error:
            continue
        recorded = {str(row.get("pmid") or "").strip() for row in record.evidence if row.get("pmid")}
        kept_pack = set(result.evidence_pack)
        outside = result.cited_pmids - recorded
        print(
            f"  {result.job:<10} recorded pack {len(recorded):>3}  candidate pack {len(kept_pack):>3}  "
            f"identical {str(kept_pack == recorded):<5}  citations outside the pack {len(outside)}"
        )

    print("\n" + "-" * 108)
    print("LANGUAGE")
    for record, result in zip(records, results):
        if result.error:
            continue
        if result.artifact_language is None:
            print(
                f"  {result.job:<10} recorded {record.language:<8} no artifact: the run stopped "
                f"({result.disposition}) before an artifact existed"
            )
            continue
        expected = adapter.candidate_language(record.language)
        print(
            f"  {result.job:<10} recorded {record.language:<8} candidate artifact "
            f"{str(result.artifact_language):<8} "
            f"{'preserved' if result.artifact_language == expected else 'CHANGED'}"
        )

    print("\n" + "-" * 108)
    print("WHAT THIS REPLAY CANNOT PROVE — every SYNTHETIC row in the adapter's mapping")
    for row in adapter.synthetic_fields():
        print(f"  {row.layer:<7} {row.candidate_field}")
        print(f"          record: {row.source}")
        print(f"          {row.note}")

    if out_path:
        payload = {
            "mapping": [row.__dict__ for row in adapter.MAPPING],
            "jobs": [
                {
                    "job": result.job,
                    "language": result.language,
                    "error": result.error,
                    "disposition": result.disposition,
                    "failure": result.failure,
                    "physical_calls": result.physical_calls,
                    "logical_stages": list(result.logical_stages),
                    "candidate_kept": sorted(result.kept),
                    "candidate_withheld": sorted(result.withheld),
                }
                for result in results
            ],
        }
        with open(out_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)
        print(f"\nwrote {out_path}")
    return 0


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", help="directory of forensic records (PHI; outside the repo)")
    parser.add_argument("--json", dest="out", default=None)
    args = parser.parse_args(argv[1:])
    return asyncio.run(main_async(args.directory, args.out))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
