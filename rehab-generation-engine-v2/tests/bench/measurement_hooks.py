"""The hooks the measurement needs on top of `candidate_hooks`, and why each exists.

`candidate_hooks` answers one shape of case: layer 1 reports a diagnosis, no
contradiction and no acute signal, and every run proceeds. That is the right
default for a sweep whose question is "does the pipeline hold together", and it
is useless for the contract's HOLD/BLOCK rows, which need runs that do not
proceed.

Three wrappers around what layer 1, 2 and 3 answer:

* `assess_for` applies a `corpus_extended.Injection` to layer 1's answer — a
  contradiction, an acute state, an absent required fact, a proposed
  disposition. It changes what the model REPORTED, never what the gate decides.
* `author_for` sets the authored claim count for one call without leaving a
  module global changed, so cases with different claim volumes can run
  concurrently.
* `counting_verify` records how many claims layer 3 was asked about and how
  many verdicts it returned, per call, because "verification activity" is a
  contract row and the provider double is the only place it can be counted.

Then three probe hooks at the end of the file, which exist because the ordinary
fixture invents no citation and rejects no claim, so the contract's withheld and
repair rows read zero for want of an input rather than as a result.

`FaultInjectingProvider` is not a hook. It is how the retry row gets measured
instead of assumed: it raises at a named layer, and the run either retries or
it does not.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from typing import Any

from app.features.plan_generation.application.ports import LLMRequest, RegistryExercise
from tests.bench import candidate_hooks
from tests.bench.corpus_extended import Injection
from tests.bench.fixtures import bench_pool
from tests.bench.schema_double import SchemaDrivenProvider


def assess_for(injection: Injection):
    """Layer 1's answer, with what this case's assessment is to have found.

    Everything set here is an OBSERVATION a real assessment returns as data:
    which rule matched and in what state, that two sources disagree and about
    what kind of thing, that a policy-required fact is not in the record. The
    disposition the gate then reaches is not set here and is what gets measured.
    """

    def hook(req: LLMRequest, value: Any) -> Any:
        value = candidate_hooks.assess(req, value)
        if not isinstance(value, dict):
            return value
        if injection.drop_required_facts:
            # No fact at all, and the assessment says so in its own data-quality
            # block. A real layer 1 reading a record with no diagnosis reports
            # both; reporting only one would measure half the path.
            value["facts"] = []
            value["data_quality"] = {
                "missing_required_facts": ["diagnosis"],
                "blocking_missing_facts": ["diagnosis"],
                "contradictions": (value.get("data_quality") or {}).get("contradictions") or [],
            }
        if injection.contradiction_kind:
            quality = dict(value.get("data_quality") or {})
            quality["contradictions"] = list(quality.get("contradictions") or []) + [
                {
                    "kind": injection.contradiction_kind,
                    "first_source_id": "src-1",
                    "second_source_id": "src-2",
                    "detail": "two supplied sources disagree",
                }
            ]
            quality.setdefault("missing_required_facts", [])
            quality.setdefault("blocking_missing_facts", [])
            value["data_quality"] = quality
        if injection.acute_state:
            value["acute_findings"] = [
                {
                    "rule_id": injection.acute_rule_id,
                    "state": injection.acute_state,
                    "source_ids": ["src-1"],
                }
            ]
        value["proposed_disposition"] = injection.proposed_disposition
        return value

    return hook


def author_for(statement_count: int):
    """Author `statement_count` consequential claims, without a global left set.

    `candidate_hooks.AUTHORED_STATEMENT_COUNT` is a module global, so two cases
    with different claim volumes running concurrently would read each other's
    value. The hook body is synchronous and contains no await, so restoring the
    global in a `finally` is atomic with respect to the event loop.
    """

    def hook(req: LLMRequest, value: Any) -> Any:
        previous = candidate_hooks.AUTHORED_STATEMENT_COUNT
        candidate_hooks.AUTHORED_STATEMENT_COUNT = int(statement_count)
        try:
            return candidate_hooks.author(req, value)
        finally:
            candidate_hooks.AUTHORED_STATEMENT_COUNT = previous

    return hook


@dataclass
class VerificationTally:
    """What layer 3 was actually asked, per physical call.

    `claims_asked` is the workload; `verdicts_returned` is what came back. They
    differ the moment a verifier omits a claim, which the pipeline treats as a
    HOLD — so recording both is what makes that row a measurement rather than
    an assumption.
    """

    batches: int = 0
    claims_asked: int = 0
    verdicts_returned: int = 0
    batch_sizes: list[int] = field(default_factory=list)
    repair_calls: int = 0
    repair_paths: int = 0
    distinct_paths: set[str] = field(default_factory=set)
    rejected_paths: set[str] = field(default_factory=set)

    def as_dict(self) -> dict[str, Any]:
        return {
            "verify_batches": self.batches,
            "claims_asked": self.claims_asked,
            "verdicts_returned": self.verdicts_returned,
            "batch_sizes": list(self.batch_sizes),
            "distinct_claim_paths_judged": len(self.distinct_paths),
            "repair_calls": self.repair_calls,
            "repair_paths": self.repair_paths,
        }


def counting_verify(tally: VerificationTally, adjust=None):
    """Count what layer 3 was asked and what it ANSWERED, around any adjustment.

    `adjust` is applied to the answer before it is counted. Counting first and
    adjusting afterwards is the same defect the `verify_omitting` probe exists
    to detect: the tally would have reported every claim answered on the one run
    where one was not.
    """

    def hook(req: LLMRequest, value: Any) -> Any:
        try:
            claims = json.loads(req.user_message or "{}").get("claims") or []
        except (ValueError, TypeError):
            claims = []
        tally.batches += 1
        tally.batch_sizes.append(len(claims))
        tally.claims_asked += len(claims)
        for claim in claims:
            if isinstance(claim, dict):
                tally.distinct_paths.add(str(claim.get("claim_path") or ""))
        value = candidate_hooks.verify(req, value)
        if adjust is not None:
            value = adjust(value)
        if isinstance(value, dict):
            tally.verdicts_returned += len(value.get("verdicts") or [])
        return value

    return hook


def counting_repair(tally: VerificationTally):
    def hook(req: LLMRequest, value: Any) -> Any:
        try:
            claims = json.loads(req.user_message or "{}").get("claims") or []
        except (ValueError, TypeError):
            claims = []
        tally.repair_calls += 1
        tally.repair_paths += len(claims)
        return candidate_hooks.repair(req, value)

    return hook


def hooks_for(injection: Injection, statement_count: int, tally: VerificationTally) -> dict[str, Any]:
    return {
        "assess_patient_context": assess_for(injection),
        "author_grounded_rehabilitation_plan": author_for(statement_count),
        "verify_complete_artifact": counting_verify(tally),
        "repair_rejected_artifact_paths": counting_repair(tally),
    }


def script_for(language: str) -> str:
    """The script the authored plan must be written in.

    A Cyrillic plan checked against a Latin placeholder is refused by the
    language gate, so a bench that did not do this would measure its own
    placeholder rather than the pipeline.
    """
    return "alfa" if language in {"en", "uz"} else "алфа"


# ── multi-clinic isolation ────────────────────────────────────────────────


def clinic_pool(clinic: int, size: int) -> list[RegistryExercise]:
    """A registry pool whose ids and names belong to exactly one clinic.

    The id block is disjoint per clinic (clinic 3 owns BENCH-EX-03xx) and the
    canonical name carries the clinic number, so a row from another clinic
    appearing in an artifact is visible in the artifact's own text — which is
    the only way to check isolation without trusting the code that produced it.
    The `BENCH-EX-` prefix is kept because the author fixture recognises registry
    ids by that pattern; changing it would make every clinic cite nothing and
    the isolation check would pass vacuously.
    """
    rows = bench_pool(size)
    return [
        replace(
            row,
            exercise_id=f"BENCH-EX-{clinic:02d}{index:02d}",
            canonical_name=f"Clinic {clinic} exercise {index}",
            # Every language a real catalogue row carries, each in its own
            # script (staging: 2461 approved rows, none missing ru/uz/uz-Cyrl).
            # An English "Russian" name here failed every Russian case at
            # canonical binding, which read as a clinic that never produced.
            display_name_en=f"Clinic {clinic} exercise {index}",
            display_name_ru=f"Упражнение клиники {clinic}-{index}",
            display_name_uz=f"Klinika {clinic} mashqi {index}",
            display_name_uz_latn=f"Klinika {clinic} mashqi {index}",
            display_name_uz_cyrl=f"Клиника {clinic} машқи {index}",
        )
        for index, row in enumerate(rows)
    ]


def clinic_source_ids(clinic: int) -> list[str]:
    return [f"clinic{clinic}-src-1", f"clinic{clinic}-src-2", f"clinic{clinic}-src-3"]


# ── fault injection, so the retry row is measured rather than assumed ─────


class InjectedProviderFault(RuntimeError):
    """A transport failure, raised where a real provider would raise one."""


@dataclass
class FaultInjectingProvider(SchemaDrivenProvider):
    """Fails every call to `fail_stage`, and counts how many arrived.

    The question this answers is not "does the pipeline handle an error" — the
    failure-policy tests own that. It is the contract's RETRY row: how many
    physical calls one logical layer costs when the provider refuses. If the
    pipeline retried, the count at that stage would exceed one.
    """

    fail_stage: str = ""
    attempts_at_failing_stage: int = 0

    async def call_with_tool(self, req: LLMRequest):
        if str(req.generation_stage or "") == self.fail_stage:
            self.attempts_at_failing_stage += 1
            self._record(req)
            raise InjectedProviderFault(f"injected transport failure at {self.fail_stage}")
        return await super().call_with_tool(req)


# ── probes that make the integrity rows real instead of vacuous ───────────
#
# `candidate_hooks` authors nothing invented and verifies everything as
# SUPPORTED, so on that fixture "claims withheld" reads 0 and "repair calls"
# reads 0 for the same reason a thermometer in a drawer reads room temperature:
# nothing was ever put to it. These three hooks put something to it.


def author_with_invented_citations(
    statement_count: int,
    *,
    invented_pmid: str = "99999999",
    invented_registry_id: str = "BENCH-EX-9999",
):
    """An author that cites two ids the server never supplied, among many good ones.

    ONE invented citation among a hundred good claims must not destroy the
    artifact — that is the incumbent failure this design exists to remove. So
    the probe checks both halves at once: the two invented claims are withheld
    and disclosed, and everything else is delivered.

    The ids are chosen to be well-formed and absent: `99999999` matches the
    PMID shape the evidence pack uses and is not in any pack the bench
    retrieves, and `BENCH-EX-9999` matches the registry id shape and is outside
    every pool `bench_pool` builds.
    """
    inner = author_for(statement_count)

    def hook(req: LLMRequest, value: Any) -> Any:
        value = inner(req, value)
        if not isinstance(value, dict):
            return value
        statements = list(value.get("statements") or [])
        for statement in statements:
            channel = str((statement.get("provenance") or {}).get("channel") or "")
            if channel == "GENERAL_EVIDENCE" and "invented_pmid" not in statement:
                statement["provenance"] = {
                    "channel": "GENERAL_EVIDENCE",
                    "pmid": invented_pmid,
                }
                statement["invented_pmid"] = True
                break
        for statement in statements:
            channel = str((statement.get("provenance") or {}).get("channel") or "")
            if channel == "REGISTRY" and "invented_registry" not in statement:
                statement["provenance"] = {
                    "channel": "REGISTRY",
                    "registry_id": invented_registry_id,
                }
                statement["invented_registry"] = True
                break
        # The markers are removed again: they are how this hook finds its own
        # two statements on a second pass, not something the schema allows out.
        for statement in statements:
            statement.pop("invented_pmid", None)
            statement.pop("invented_registry", None)
        value["statements"] = statements
        return value

    return hook


def verify_rejecting(tally: VerificationTally, *, reject: int, verdict: str):
    """A verifier that refuses the first `reject` claims it is shown.

    Both repairable and contradicted claims must be withheld and disclosed.
    Neither may dispatch a fourth generation call. Record exact rejected paths
    so the probe cannot pass merely because unrelated claims were withheld.
    """
    rejected = [0]
    repairable = verdict in {
        "UNSUPPORTED",
        "NOT_APPLICABLE",
        "PATIENT_FACT_MISMATCH",
        "REGISTRY_MISMATCH",
        "LANGUAGE_MEANING_ERROR",
    }

    def adjust(value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        for row in value.get("verdicts") or []:
            if rejected[0] >= reject:
                break
            rejected[0] += 1
            row["verdict"] = verdict
            row["repairable"] = repairable
            row["reason_codes"] = ["BENCH_PROBE"]
            tally.rejected_paths.add(str(row.get("claim_path") or ""))
        return value

    return counting_verify(tally, adjust)


def verify_omitting(tally: VerificationTally, *, omit: int = 1):
    """A verifier that silently answers fewer claims than it was asked.

    An unanswered claim is the quietest way a plan reaches a patient
    unadjudicated, so the pipeline must notice the shortfall rather than the
    absence.
    """

    def adjust(value: Any) -> Any:
        if isinstance(value, dict) and value.get("verdicts") and omit:
            value["verdicts"] = list(value["verdicts"])[:-omit]
        return value

    return counting_verify(tally, adjust)
