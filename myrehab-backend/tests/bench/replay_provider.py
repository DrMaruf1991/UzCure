"""Drive the CANDIDATE pipeline with REAL recorded model output.

`SchemaDrivenProvider` answers any stage by synthesising a minimal instance of
its tool schema. That is what makes the cost bench free, and it is also why the
cost bench can say nothing about medicine: its answers are structurally valid
and clinically empty by construction.

This provider replaces the synthesiser with the record. Every answer it returns
is real model output from a real paid generation, projected into the candidate's
schema by `replay_adapter` and by nothing else. The candidate's own code — the
policy gate, the id-membership check, the batching, the deduplication, the
repair rule, the withholding — runs untouched, so what the run produces is the
candidate's behaviour on real clinical content.

WHICH RECORDED ROUND ANSWERS WHICH CALL. The real run verified, corrected, then
verified again. The candidate does the same three things, so the mapping is
positional and stated here rather than guessed: verification calls before the
repair are answered from recorded round one, the repair from the recorded
correction, and verification calls after the repair from recorded round two,
falling back to round one for any path round two never re-judged.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    EvidenceQuery,
    LLMRequest,
    LLMResponse,
    RegistryExercise,
    RegistryVocabulary,
)
from tests.bench import replay_adapter as adapter
from tests.bench.replay_record import ReplayRecord, VerificationRound


@dataclass
class ReplayEvidence:
    """The evidence pack the real run actually retrieved, with its passages.

    The record does not attribute a passage to the query that fetched it — the
    pack reaches verification as one merged list — so every query returns the
    whole pack and the pipeline's own PMID de-duplication makes that equivalent.
    Per-query attribution is therefore NOT preserved, and no claim about
    retrieval targeting may rest on this replay.
    """

    record: ReplayRecord
    retrievals: list[EvidenceQuery] = field(default_factory=list)

    async def retrieve(self, query: EvidenceQuery) -> list[EvidenceArticle]:
        self.retrievals.append(query)
        return [
            EvidenceArticle(
                pmid=str(row.get("pmid") or "").strip(),
                title=str(row.get("title") or ""),
                journal="",
                year=str(row.get("year") or ""),
                url=f"https://pubmed.ncbi.nlm.nih.gov/{row.get('pmid')}/",
                source="recorded",
                passage=str(row.get("passage") or ""),
                domain=query.domain,
            )
            for row in self.record.evidence
            if str(row.get("pmid") or "").strip()
        ]


@dataclass
class ReplayExerciseRepo:
    """The registry ids the real run's suitability stage actually returned.

    The full offered pool is stored in the record as a Python repr rather than
    JSON, so only the ids the incumbent judged suitable are parsed back. Nothing
    in the replay depends on the pool: measured across all eight records, ZERO
    of the recorded claim paths is an exercise, so no claim cites a registry id.
    """

    ids: tuple[str, ...] = ()
    logged: list[Any] = field(default_factory=list)

    async def pool_for(self, **_kwargs: Any) -> list[RegistryExercise]:
        return [
            RegistryExercise(
                exercise_id=identifier,
                canonical_name=identifier,
                display_name_uz=identifier,
                display_name_ru=identifier,
                display_name_en=identifier,
                specialty="recorded",
                body_region="recorded",
                category="recorded",
                default_sets="3",
                default_reps="10",
                contraindications=[],
                has_verified_video=False,
                video_url=None,
                video_status="not_required",
                evidence_source="recorded run",
                evidence_level="B",
            )
            for identifier in self.ids
        ]

    async def vocabulary(self) -> RegistryVocabulary:
        return RegistryVocabulary(
            specialties=("recorded",), body_systems=("recorded",), body_regions=("recorded",)
        )

    async def log_ai_suggested_many(self, *, logs: list) -> None:
        self.logged.extend(logs)


@dataclass
class ReplayCall:
    stage: str
    tool: str
    input_chars: int
    max_output_tokens: int
    claims: int = 0


class RecordExhausted(RuntimeError):
    """The candidate asked for something the record cannot answer.

    Raised rather than synthesised: a fabricated answer here would be the exact
    failure this replay exists to avoid, and a run that needs one is a run whose
    result must not be reported.
    """


@dataclass
class ReplayProvider:
    """Answers the candidate's three layers from one forensic record."""

    record: ReplayRecord
    calls: list[ReplayCall] = field(default_factory=list)
    repaired: bool = False
    unanswered_paths: list[str] = field(default_factory=list)

    def _round(self, index: int) -> VerificationRound | None:
        for round_ in self.record.rounds:
            if round_.index == index:
                return round_
        return None

    @property
    def author_round(self) -> VerificationRound:
        if not self.record.rounds:
            raise RecordExhausted(f"{self.record.job}: no verification round was ever recorded")
        return self.record.rounds[0]

    async def call_with_tool(self, req: LLMRequest) -> LLMResponse:
        stage = str(req.generation_stage or "")
        system_chars = len(json.dumps(req.system, ensure_ascii=False))
        user_chars = len(req.user_message or "")
        claims: list[dict[str, Any]] = []
        if stage in {"verify_complete_artifact", "repair_rejected_artifact_paths"}:
            try:
                payload = json.loads(req.user_message or "{}")
            except (ValueError, TypeError):
                payload = {}
            claims = list(payload.get("claims") or [])
        self.calls.append(
            ReplayCall(
                stage=stage,
                tool=str(req.tool_name or ""),
                input_chars=system_chars + user_chars,
                max_output_tokens=int(req.max_output_tokens or 0),
                claims=len(claims),
            )
        )

        if stage == "assess_patient_context":
            value = adapter.project_assessment(self.record)
        elif stage == "author_grounded_rehabilitation_plan":
            value = adapter.project_authored(self.record, self.author_round)
        elif stage == "verify_complete_artifact":
            paths = [str(claim.get("claim_path") or "") for claim in claims]
            source = self._round(2) if self.repaired else None
            primary = source or self.author_round
            known = set(primary.claim_texts())
            fallback = self.author_round
            rows: list[dict[str, Any]] = []
            for path in paths:
                round_ = primary if path in known else fallback
                if path not in round_.claim_texts():
                    self.unanswered_paths.append(path)
                    continue
                rows.extend(adapter.project_verdicts(self.record, round_, [path]))
            value = {
                "contract_version": adapter.CONTRACT_VERSION,
                "policy_version": adapter.REPLAY_POLICY_VERSION,
                "verdicts": rows,
            }
        elif stage == "repair_rejected_artifact_paths":
            self.repaired = True
            value = {
                "contract_version": adapter.CONTRACT_VERSION,
                "policy_version": adapter.REPLAY_POLICY_VERSION,
                "patches": adapter.project_patches(
                    self.record, [str(claim.get("claim_path") or "") for claim in claims]
                ),
            }
        else:
            raise RecordExhausted(f"{self.record.job}: no recorded answer for stage {stage!r}")

        text = json.dumps(value, ensure_ascii=False)
        return LLMResponse(
            tool_input=value,
            raw_text=text,
            # Token counts are the bench's own arithmetic at four characters per
            # token, never a provider report. The real token counts for the
            # incumbent are in the record; the candidate's are not measurable
            # without paying for a run.
            input_tokens=(system_chars + user_chars) // 4,
            output_tokens=max(len(text) // 4, 1),
            cache_read_tokens=0,
            cache_creation_tokens=0,
            latency_ms=0,
            model="replay-of-recorded-output",
            estimated_cost_usd=0.0,
            provider="replay",
        )

    async def preflight(self) -> dict[str, Any]:
        return {
            "ok": True,
            "transient": False,
            "model": "replay",
            "error_type": None,
            "message": "replay",
            "latency_ms": 0,
        }

    def get_status_map(self) -> dict[str, Any]:
        return {}
