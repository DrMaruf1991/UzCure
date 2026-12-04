"""Pre-call context and output estimation (G2, INV-1 / INV-12).

WHY THIS EXISTS. Until 2026-09-03 no code measured a request before paying for
it. Every budget was a constant keyed on a complexity label times a language
constant, and the need was discovered after the bill: 137d55c0 and d80a9ca7
died at exactly 24,576 and 41,778 reasoning-inclusive tokens (12,288 x {1, 1.7}
x 2) with the tool call never emitted, and the ru/uz language multipliers
(1.7 / 2.0 / 2.25, derived from registry exercise names) never matched the
measured narrative ratios (1.32-1.59) on the golden corpus (audit H3).

This module is PURE (no I/O, no settings) so it can run in unit tests, in the
offline long-case ladder and at the provider boundary alike.

What it decides, per call, from MEASUREMENT:
* the input size of the exact request (tokeniser, not chars x constant);
* the reasoning-inclusive output ceiling from the stage's measured reasoning
  share, not "visible x 2";
* whether input + ceiling fit the model's input window with headroom — and
  if not, a typed refusal BEFORE the call, never a silent cut;
* the verification batch size from the per-claim cost and the visible ceiling.

Constants below are MEASURED priors with their source; they are ceilings and
priors, never targets, and a later stage-usage ledger feed replaces them.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any


# --------------------------------------------------------------------------
# Model limits. There was no per-model limit table anywhere in the repo; the
# only per-model table was pricing (audit H3 §4.5). Values are the vendor's
# published per-model limits; `verified` is False until a live probe
# confirms them for the exact model id. The estimator therefore refuses at
# INPUT_HEADROOM_FRACTION of max_input, never at the edge.
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class ModelLimits:
    context_window: int
    max_input: int
    max_output: int
    verified: bool
    source: str


_GPT5_FAMILY = ModelLimits(
    context_window=400_000,
    max_input=272_000,
    max_output=65_536,
    verified=False,
    source="OpenAI GPT-5 family published limits; not yet probed live for this model id",
)
MODEL_LIMITS: dict[str, ModelLimits] = {
    "gpt-5.5": _GPT5_FAMILY,
    "gpt-5.4": _GPT5_FAMILY,
    "gpt-5": _GPT5_FAMILY,
}
# 272k is the GPT-5.6 long-context PRICING threshold, not its input limit.
# Published capacity is distinct from account access and actual provider
# acceptance; neither this table nor an offline transport test proves those.
# Input and output are still jointly checked with the planning headroom below.
for _model in ("gpt-5.6-sol", "gpt-5.6-terra", "gpt-5.6-luna"):
    MODEL_LIMITS[_model] = ModelLimits(
        context_window=1_050_000,
        max_input=1_050_000,
        max_output=128_000,
        verified=False,
        source=f"https://developers.openai.com/api/docs/models/{_model}; fetched 2026-09-06; account capacity not probed",
    )
MODEL_LIMITS["gpt-5.6"] = MODEL_LIMITS["gpt-5.6-sol"]
MODEL_LIMITS["gpt-6-sol"] = ModelLimits(
    context_window=1_050_000, max_input=1_050_000, max_output=128_000,
    verified=False,
    source="https://developers.openai.com/api/docs/models/gpt-6-sol; fetched 2026-09-24; full capacity not probed",
)
# Claude (PLAN_LLM_PROVIDER=anthropic). Published: 1M context window, 128K max
# output (Messages max_tokens, thinking included), full window at standard
# pricing. Not probed live for this account.
for _model in ("claude-opus-5-5", "claude-sonnet-5-5"):
    MODEL_LIMITS[_model] = ModelLimits(
        context_window=1_000_000,
        max_input=1_000_000,
        max_output=128_000,
        verified=False,
        source=(
            "https://platform.claude.com/docs/en/about-claude/models/overview and "
            "/about-claude/pricing (long context pricing); fetched 2026-10-12; account capacity not probed"
        ),
    )
# Unknown model: the most conservative row we have, flagged so /health can say so.
_UNKNOWN_LIMITS = ModelLimits(
    128_000, 100_000, 16_384, False, "unknown model id; conservative default"
)

INPUT_HEADROOM_FRACTION = 0.75  # never plan a call above 75% of the input window
WIRE_OUTPUT_CAP = 24_576  # reasoning-inclusive cap the pipeline uses (audit A-F7, C-C7)
MIN_VISIBLE_OUTPUT = 1_024

# The reasoning share reserved where no measurement names the stage and model
# (the legacy pipeline-wide figure; repair and recheck measured max 60.1% and
# 64.0%, so it is their measured need). The measured live stages are sized in
# `reasoning_share_for` below. A per-stage table keyed by twelve RETIRED stage
# names (REASONING_SHARE_PRIOR: complexity_profile, claim_grounding, ...) sat
# here for "legacy callers"; no request carries any of those stages (ledger
# C3-5 / C3-7), so it was deleted rather than labelled.
_DEFAULT_REASONING_SHARE = 0.65

# Verification: measured per-verdict visible cost (~120 tokens) plus a fixed
# envelope.
VERIFY_PER_CLAIM_VISIBLE = 120
VERIFY_FIXED_VISIBLE = 200

_CYRILLIC = re.compile(r"[Ѐ-ӿ]")


@lru_cache(maxsize=1)
def _encoder():
    try:
        import tiktoken

        return tiktoken.get_encoding("o200k_base")
    except Exception:  # noqa: BLE001 — tokeniser optional; fallback below
        return None


def count_tokens(text: str) -> int:
    """Exact o200k_base count when tiktoken is available; otherwise a script-aware
    ratio measured on the golden corpus (3.5 chars/token Latin, 2.4 Cyrillic)."""
    if not text:
        return 0
    enc = _encoder()
    if enc is not None:
        return len(enc.encode(text, disallowed_special=()))
    cyr = len(_CYRILLIC.findall(text))
    lat = len(text) - cyr
    return int(math.ceil(lat / 3.5 + cyr / 2.4))


def limits_for(model: str) -> ModelLimits:
    return MODEL_LIMITS.get(model or "", _UNKNOWN_LIMITS)


def reasoning_share_for(
    stage: str | None, model: str | None = None, reasoning_effort: str | None = None
) -> float:
    # Staging ledger 2026-09-24: 93 completed Luna assessments, low/medium
    # effort, across the four supported languages. Max observed share 25.92%;
    # reserve 30%. The unrelated legacy fallback (65%) let call364 spend
    # 63,355 output tokens against a declared 22,174 visible-token allowance.
    # Other models/stages keep their existing profile, never inherit this one.
    if (
        stage == "assess_patient_context"
        and model == "gpt-5.6-luna"
        and reasoning_effort in {"low", "medium"}
    ):
        return 0.30
    # Staging ledger 2026-09-29, completed Sol authoring calls (gpt-6-sol: 27
    # high-effort max 36.9%, 60 medium max 23.7%; gpt-5.6-sol: 57 medium max
    # 35.9%); largest completed output 19,979. Reserve 40%. The legacy 65%
    # fallback set the ceiling to visible/0.35 = 62,726 tokens and one call
    # (job 40bb1b8b) spent exactly that, 264 s, without emitting the plan; the
    # technical retry finished in 31 s. Terra authoring measured up to 62.9%
    # and keeps the existing profile.
    if stage == "author_grounded_rehabilitation_plan" and model in {"gpt-6-sol", "gpt-5.6-sol"}:
        return 0.40
    # C3-5: every key of the retired per-stage table named a retired stage, so
    # the live verifier fell to the legacy 65% and was handed visible/0.35, 2.86x
    # its need (29,258-token wire ceiling for a 10,240 need). Staging ledger
    # 2026-10-04, 21 completed Terra verify calls at medium effort: reasoning
    # max 31.1% of output, median 15.0%. Reserve 40%, as for the author.
    # Repair and recheck measured max 60.1% and 64.0% (4 calls each), so the
    # 65% fallback is their measured need and stays.
    # Preview ledger 2026-10-07, completed presentation translations at low
    # effort: reasoning max 0.2% of output (19 of 9,592 tokens). Reserve 10%.
    if stage == "translate_plan_presentations":
        return 0.10
    if (
        stage == "verify_complete_artifact"
        and model == "gpt-5.6-terra"
        and reasoning_effort in {"low", "medium"}
    ):
        return 0.40
    return _DEFAULT_REASONING_SHARE


def output_ceiling_for(
    visible_need: int,
    stage: str | None,
    model: str,
    *,
    wire_cap: int = WIRE_OUTPUT_CAP,
    reasoning_effort: str | None = None,
) -> int:
    """Reasoning-inclusive ceiling = visible / (1 - reasoning share), bounded by
    the wire cap and the model's own maximum. A ceiling, never a target.

    THE FLOOR APPLIES TO THE CEILING, NOT TO THE DECLARED NEED. Applying it to
    the need first and then dividing by the reasoning share inflates every small
    stage: `registry_targeting` declares 512 visible tokens and measures 205-282
    total output, yet 512 was floored to 1,024 and divided by 0.20 into a 5,120
    window — twenty times its measured need. On staging (build abaf766) one such
    call used every one of those 5,120 tokens in 35 seconds and never emitted
    its tool call, while its three siblings finished in ~3 seconds. A ceiling
    that large is not headroom, it is room to loop in. Floored on the ceiling,
    the same stage gets 2,560: ten times its measured output, half the runaway
    window, and a truncation reached in half the time and half the spend."""
    visible = max(int(visible_need), 0)
    # Integer arithmetic on whole percent: `512 / (1 - 0.80)` is 2560.0000000000005
    # in binary floating point, so the ceiling came out one token above the exact
    # value and the number in a test or a log could not be predicted from the
    # inputs. Percent is also the precision the measured shares actually carry.
    denominator = 100 - int(round(reasoning_share_for(stage, model, reasoning_effort) * 100))
    raw = -(-visible * 100 // max(1, denominator))
    return max(MIN_VISIBLE_OUTPUT, min(raw, wire_cap, limits_for(model).max_output))


@dataclass(frozen=True)
class ContextEstimate:
    stage: str | None
    model: str
    static_tokens: int
    dynamic_tokens: int
    user_tokens: int
    schema_tokens: int
    input_tokens: int
    visible_need: int
    reasoning_share: float
    output_ceiling: int
    max_input: int
    input_limit_with_headroom: int
    headroom_tokens: int
    fits: bool
    limits_verified: bool
    refusal_reason: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def as_log_fields(self) -> str:
        return (
            f"stage={self.stage} model={self.model} input={self.input_tokens} "
            f"static={self.static_tokens} dynamic={self.dynamic_tokens} user={self.user_tokens} "
            f"schema={self.schema_tokens} visible_need={self.visible_need} "
            f"reasoning_share={self.reasoning_share:.2f} output_ceiling={self.output_ceiling} "
            f"limit={self.input_limit_with_headroom} headroom={self.headroom_tokens} fits={self.fits} "
            f"limits_verified={self.limits_verified}"
        )


def _flatten_blocks(blocks: list[dict[str, Any]] | None, *, static: bool | None) -> str:
    out = []
    for b in blocks or []:
        is_static = b.get("static", True) is not False
        if static is None or is_static == static:
            out.append(str(b.get("text", "")))
    return "\n".join(out)


def estimate(
    *,
    stage: str | None,
    model: str,
    system_blocks: list[dict[str, Any]] | None,
    user_message: str,
    tool_schema: dict[str, Any] | None,
    visible_need: int,
    wire_cap: int = WIRE_OUTPUT_CAP,
    reasoning_effort: str | None = None,
) -> ContextEstimate:
    """Measure one request before it is sent. Pure; never raises on size."""
    import json

    static_text = _flatten_blocks(system_blocks, static=True)
    dynamic_text = _flatten_blocks(system_blocks, static=False)
    schema_text = json.dumps(tool_schema or {}, sort_keys=True, ensure_ascii=False)
    static_tokens = count_tokens(static_text)
    dynamic_tokens = count_tokens(dynamic_text)
    user_tokens = count_tokens(user_message or "")
    schema_tokens = count_tokens(schema_text)
    input_tokens = static_tokens + dynamic_tokens + user_tokens + schema_tokens
    lim = limits_for(model)
    ceiling = output_ceiling_for(
        visible_need, stage, model, wire_cap=wire_cap, reasoning_effort=reasoning_effort
    )
    limit = int(lim.max_input * INPUT_HEADROOM_FRACTION)
    headroom = limit - input_tokens - ceiling
    fits = headroom >= 0
    reason = None
    if not fits:
        reason = (
            f"stage {stage!r} needs {input_tokens} input tokens plus a {ceiling}-token output "
            f"ceiling, above the {limit}-token planning limit for {model} "
            f"({int(INPUT_HEADROOM_FRACTION * 100)}% of {lim.max_input}); the request was not sent"
        )
    return ContextEstimate(
        stage=stage,
        model=model,
        static_tokens=static_tokens,
        dynamic_tokens=dynamic_tokens,
        user_tokens=user_tokens,
        schema_tokens=schema_tokens,
        input_tokens=input_tokens,
        visible_need=max(int(visible_need), MIN_VISIBLE_OUTPUT),
        reasoning_share=reasoning_share_for(stage, model, reasoning_effort),
        output_ceiling=ceiling,
        max_input=lim.max_input,
        input_limit_with_headroom=limit,
        headroom_tokens=headroom,
        fits=fits,
        limits_verified=lim.verified,
        refusal_reason=reason,
    )
