"""The generation strategy a job runs under: its identity and its request contract.

OWNER EXPERIMENT (2026-10-16): `three_stage` is the production contract (ASSESS,
AUTHOR, VERIFY: dispatch_budget.GENERATION_STAGES) and stays the default for every
request that does not name a strategy. `single_llm` is an EXPERIMENT: one
generative request authors the complete plan and its four presentations from
the case and the registry rows retrieved for it; the independent VERIFY request
is kept as the readiness judge (fail closed: nothing unverified is presented as
verified) and is counted separately from the arm's generation calls.

THE STRATEGY IS IDENTITY, NOT A FLAG. It is named by the request (so it is part
of the request hash: an identical case under another strategy is never answered
by the other strategy's plan), persisted on the job row and on every call row,
consulted by the recorder before anything is dispatched, and read back by the
job read and the review screen. It is admitted only where the owner allows the
experiment: a staging deployment, for the synthetic patients listed in
PLAN_GENERATION_EXPERIMENT_PATIENT_IDS. Everywhere else the request is refused
with a typed reason and nothing is recorded or dispatched.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from .dispatch_budget import GENERATION_STAGES

THREE_STAGE = "three_stage"
SINGLE_LLM = "single_llm"
STRATEGIES: tuple[str, ...] = (THREE_STAGE, SINGLE_LLM)
DEFAULT_STRATEGY = THREE_STAGE

# The one generative request of the experiment arm. Named by its own stage so
# it is never disguised as ASSESS or AUTHOR in the ledger or on the screen.
SINGLE_REQUEST_STAGE = "author_complete_plan_single_request"
VERIFY_STAGE = "verify_complete_artifact"

# The stages a job of each strategy may dispatch, each at most once (the
# recorder refuses any other stage and any repeat, exactly as for three_stage).
STAGES_BY_STRATEGY: dict[str, tuple[str, ...]] = {
    THREE_STAGE: GENERATION_STAGES,
    SINGLE_LLM: (SINGLE_REQUEST_STAGE, VERIFY_STAGE),
}

# The arm's GENERATION requests: what the experiment compares. VERIFY is the
# shared, independent judge in both arms and is reported beside, never inside.
GENERATION_REQUESTS_BY_STRATEGY: dict[str, int] = {THREE_STAGE: 2, SINGLE_LLM: 1}

STAGING = "staging"


class StrategyNotAuthorized(ValueError):
    """A typed refusal: the request named a strategy this deployment or patient may not run."""

    def __init__(self, code: str, detail: str) -> None:
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class StrategyContract:
    name: str
    stages: tuple[str, ...]
    generation_requests: int

    @property
    def physical_call_cap(self) -> int:
        return len(self.stages)


def contract_for(strategy: str | None) -> StrategyContract:
    name = strategy or DEFAULT_STRATEGY
    if name not in STAGES_BY_STRATEGY:
        raise StrategyNotAuthorized("GENERATION_STRATEGY_UNKNOWN", f"unknown generation strategy {name!r}")
    return StrategyContract(name, STAGES_BY_STRATEGY[name], GENERATION_REQUESTS_BY_STRATEGY[name])


def allowed_experiment_patients(value: Any) -> frozenset[int]:
    """PLAN_GENERATION_EXPERIMENT_PATIENT_IDS as integers; malformed entries are ignored, never widened."""
    if isinstance(value, (list, tuple, set, frozenset)):
        items: Iterable[Any] = value
    else:
        items = str(value or "").replace(";", ",").split(",")
    out: set[int] = set()
    for item in items:
        text = str(item).strip()
        if text.isdigit():
            out.add(int(text))
    return frozenset(out)


def resolve_strategy(requested: str | None, *, patient_id: Any, deployment: str | None,
                     allowed_patients: Iterable[int] | frozenset[int]) -> str:
    """The strategy this request runs under, or a typed refusal.

    - nothing requested, or `three_stage`: the production contract, everywhere;
    - `single_llm`: only on a STAGING deployment and only for an allow-listed
      synthetic patient (both decided server-side; a client flag, a badge or a
      hostname is never enough);
    - anything else: refused as unknown.
    """
    name = requested or DEFAULT_STRATEGY
    if name not in STRATEGIES:
        raise StrategyNotAuthorized("GENERATION_STRATEGY_UNKNOWN", f"unknown generation strategy {name!r}")
    if name == THREE_STAGE:
        return THREE_STAGE
    if deployment != STAGING:
        raise StrategyNotAuthorized(
            "GENERATION_STRATEGY_NOT_AUTHORIZED",
            f"{name} runs only on a staging deployment (this process declares {deployment or 'undeclared'!r})",
        )
    try:
        patient = int(patient_id)
    except (TypeError, ValueError):
        raise StrategyNotAuthorized("GENERATION_STRATEGY_NOT_AUTHORIZED", f"{name} needs an allow-listed patient") from None
    if patient not in frozenset(allowed_patients):
        raise StrategyNotAuthorized(
            "GENERATION_STRATEGY_NOT_AUTHORIZED",
            f"patient {patient} is not allow-listed for {name} (PLAN_GENERATION_EXPERIMENT_PATIENT_IDS)",
        )
    return SINGLE_LLM


def stages_for(strategy: str | None) -> tuple[str, ...]:
    return contract_for(strategy).stages
