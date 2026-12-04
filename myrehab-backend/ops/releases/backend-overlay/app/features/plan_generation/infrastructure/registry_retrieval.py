"""Per-need registry lookup with conditional semantic retrieval.

Resolve exact stored exercise IDs through indexed SQL first, then complete
maintained names/aliases (Unicode casefold and whitespace normalization only).
Every need query that is not itself a stored ID is embedded, and the exact
cosine ranking precedes lexical matches. All rows remain subject to offerable,
source-language and explicit ID-exclusion contracts before any ranking.

An identity match establishes which registry record was requested, never its
clinical suitability (FIT-1). The identified row leads its need and ranked
alternatives fill the offer up to top_k: a single named row the author then
rejects left the need with nothing to choose (staging hip chair_transfer).
Author and verifier still judge every candidate against the patient context.
Partial lexical similarity is not a reason to skip semantic search; no
clinical score threshold, synonym list or disease rule is used.

CONDITION FIT (REG-1). Call 1 selects the patient's condition keys from the
registry's own condition vocabulary (`registry_targeting.condition_keywords`).
A row whose recorded `applicable_conditions` includes one of them is offered
first under the recorded evidence policy. Evidence-backed and exact-identity
positions remain governed by that policy. Within the remaining neutral positions,
missing metadata and other-condition metadata compete by meaning; missingness
is not positive evidence. Every condition fit remains named per candidate and in the audit. Each offered row records the route that
offered it (`offer_route`, RC-34): `tiered_offer` (within top_k; the route alone establishes neither scarcity nor
clinical suitability) or
`meaning_reserve` (added beside a full tiered offer for its closeness to the
need), so no cause is assumed for an other-conditions row. Rows applicable to the patient are also ranked on their
own, so a bounded ranking depth never hides them. Without any case key,
applicability is not assessed and nothing is reordered. The registry's
recorded applicability is the only clinical source read here.

Provider failures retain the lexical fallback and disclose degradation only
for queries that actually required semantic search. Query text stays out of
the audit; IDs, hashes, route counts and ranks make each decision inspectable.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from app.features.plan_generation.domain.retrieval_coverage import semantic_coverage

from app.features.plan_generation.application.ports import (
    QUERY_EMBEDDING_PURPOSE,
    EmbeddingProvider,
)
from app.features.plan_generation.application.registry_targeting import (
    TaskPhraseIndex,
    identity_words,
)
from app.features.plan_generation.infrastructure.registry_search_document import (
    PREPROCESSING_VERSION,
    PLAN_LANGUAGES,
    RegistryRowSource,
    RegistrySearchRow,
    content_sha256,
)
from app.features.plan_generation.policy.operational_policy import held

logger = logging.getLogger(__name__)

#: Reciprocal Rank Fusion constant (Cormack et al. 2009). Rank arithmetic, not a clinical value.
RRF_K = 60
#: How deep each ranking is read before fusion.
FUSION_DEPTH = held("retrieval.fusion_depth")
#: Needs one retrieval accepts: a bound on request size, not a clinical rule.
MAX_NEEDS = held("retrieval.needs")
#: Legacy compact-query policy value, retained for display consumers. Semantic
#: inputs below remain complete and use the serving model's measured windows.
MAX_QUERY_CHARS = held("retrieval.query_chars")
#: Characters of a gap re-search's meaning query: its description and the need's own phrase, each
#: bounded by MAX_QUERY_CHARS, joined by "; " (registry_refinement). Derived, not a separate limit.
QUERY_JOIN = "; "
MAX_TWO_PART_QUERY_CHARS = 2 * MAX_QUERY_CHARS + len(QUERY_JOIN)

class RegistryContextCoverageError(ValueError):
    """The complete case cannot be sent under the known embedding input contract."""

    code = "REGISTRY_CONTEXT_COVERAGE_FAILED"


def _fuse_windows(
    rankings: list[list[tuple[str, float]]], owners: list[int], queries: int
) -> list[list[tuple[str, float]]]:
    """One meaning ranking per query from its windows' rankings (embedding_windows).

    A row scores its cosine to the window of that query it matches best, so the score stays a cosine and a row
    named only late in a long case is scored by the window that carries it. Exact to FUSION_DEPTH: a row a
    window does not list scores no higher there than every row it lists. A query sent as one window keeps that
    window's ranking unchanged."""
    parts: list[list[list[tuple[str, float]]]] = [[] for _ in range(queries)]
    for ranking, owner in zip(rankings, owners):
        parts[owner].append(list(ranking))
    fused: list[list[tuple[str, float]]] = []
    for windows in parts:
        if len(windows) == 1:
            fused.append(windows[0])
            continue
        best: dict[str, float] = {}
        for ranking in windows:
            for row_id, score in ranking:
                if row_id not in best or score > best[row_id]:
                    best[row_id] = score
        fused.append(sorted(best.items(), key=lambda item: (-item[1], item[0]))[:FUSION_DEPTH])
    return fused


#: condition-fit/3 (F2-A, Fable 2, 2026-10-28): fit is judged per need against the conditions the need
#: arises from (Call 1's per-need `condition_keywords`, within the patient's keys), not the union of
#: every patient key. Under /2 a comorbidity key (atrial_fibrillation, fall_risk) made cardiac or
#: geriatric rows "applicable" for every need, so a stroke walking need was first-tier offered
#: CR_EXT_EARLY_AMBUL_001 and no other-conditions finding could fire.
#: need-scope/2 (U08, 2026-10-31): a need is judged by the keys that need states, and by nothing another need or
#: the case states. A need whose stated keys judge nothing has an empty scope, never the patient-wide keys.
#: need-scope/1 copied the union of all exercise-need keys onto each need: 19 rows turned `applicable` through a
#: sibling need on stored answers, wrist rows on knee needs among them (CHALLENGE.md R-1). When ASSESS keys a need
#: to a narrow sibling (`stroke_recovery`, 6 rows) the correction is ASSESS's. The one measured relation that retains
#: the targets (keys listed together on a need AND sharing a leading word) is refused: the leading word is name
#: inference (track ledger R-1, CHALLENGE-2 items 2-3). R-1's original target stays open until a paid ASSESS measures it.
#: /4: a row named by exact identity is never cut from its offer.
#: /5: a row the need names by exact identity and that records one of the patient's conditions is `applicable`.
#: condition-fit/4 (R05, 2026-11-06): the registry's recorded evidence orders the offer before the cosine does.
#: Measured on the four wave-1 jobs (e5-large): every offered cosine lay within 0.82-0.87, so cosine-first let
#: pediatric, palliative, burn and renal rows that record nothing fill the five slots while rows recorded for the
#: need's own condition (CR_EXT_STAIR_NEG_001 for a post-CABG stair need) or filed under a specialty ASSESS
#: selected for the patient (AMPUPROS_* for an amputee) were cut. Two tiers now: rows with recorded evidence (the
#: row records the need's OWN condition, or is filed under a specialty ASSESS selected from the registry vocabulary)
#: precede rows with none; the cosine orders within each tier. Measured on the same jobs, a third tier putting the
#: need's condition above the selected specialties offered rows recorded for a broad key far below the meaning
#: (lip and tongue strengthening for a Parkinson leg-strength need, claudication walking for an amputee's
#: pre-prosthetic gait need), so evidence selects the tier and meaning decides inside it. A patient-wide scope (a
#: need stating no keys) adds no condition tier (condition-fit/2: a comorbidity's rows never outrank the need's
#: meaning). Absent metadata is never a contraindication or positive evidence: an unrecorded row stays offerable.
#: /5: preserve evidence-backed and exact-identity positions; within the remaining neutral positions,
#: missing and nonmatching applicability compete by meaning. No change to the positive-evidence policy.
RETRIEVAL_CONTRACT_VERSION = "exact-identity-then-ranked-alternatives/5+need-scope/2+condition-fit/5+complete-need/1+meaning-reserve/1"

#: How a row's recorded applicability relates to this patient's Call 1 condition keys.
CONDITION_APPLICABLE = "applicable"
CONDITION_NOT_RECORDED = "not_recorded"
CONDITION_OTHER = "other_conditions"
CONDITION_NOT_ASSESSED = "not_assessed"
#: Which part of the offer placed a row (RC-34): the tiered top_k, or the meaning reserve beside it.
OFFER_TIERED = "tiered_offer"
OFFER_MEANING_RESERVE = "meaning_reserve"
#: Initial evidence-policy ordering; neutral candidates are reconciled by meaning below.
_CONDITION_TIER = {CONDITION_APPLICABLE: 0, CONDITION_NOT_ASSESSED: 0, CONDITION_NOT_RECORDED: 1, CONDITION_OTHER: 2}
#: Which recorded registry evidence ties a row to one need (condition-fit/4); a lower tier is offered first.
EVIDENCE_NEED_CONDITION = "need_condition_recorded"
EVIDENCE_SELECTED_SPECIALTY = "selected_specialty"
EVIDENCE_NONE = "none_recorded"
_EVIDENCE_TIER = {EVIDENCE_NEED_CONDITION: 0, EVIDENCE_SELECTED_SPECIALTY: 0, EVIDENCE_NONE: 1}


# Verified 1:1 exact semantic synonyms in the live registry vocabulary (same condition_vocab
# concept, same clinical scope, phase_hint=None). Parent keys (e.g. osteoarthritis,
# vestibular_hypofunction, bppv) and distinct subtypes/qualifiers (parkinson_plus,
# parkinsons_gait, knee_oa_mild, copd vs copd_stable) are intentionally excluded so
# retrieval never manufactures suitability.
_EXACT_CONDITION_ALIASES: dict[str, str] = {
    "parkinsons": "parkinson",
    "knee_oa": "knee_osteoarthritis",
    "hip_oa": "hip_osteoarthritis",
    "bilateral_vestibulopathy": "bilateral_vestibular_hypofunction",
}


def condition_key(value: str) -> str:
    """Identity form of a registry condition key: case and separators only, no word changed."""
    import re

    return "_".join(w for w in re.split(r"[\s_\-]+", str(value or "").casefold()) if w)


def canonical_condition_key(value: str) -> str:
    """Condition key with verified 1:1 exact synonyms resolved; never broadens parent keys."""
    key = condition_key(value)
    return _EXACT_CONDITION_ALIASES.get(key, key)


class VectorSource(Protocol):
    """Stored registry vectors.

    A source may also compare and rank where it stores the vectors (RegistryVectorStore on a pgvector
    column): `coverage(model=, version=, expected=)` -> {current, stale, missing} counts and
    `rank(model=, version=, expected=, query_vectors=, depth=)` -> (exact cosine top-`depth` per query,
    rows ranked), both over the rows whose vector was embedded from the document version in `expected`
    ({exercise_id: content hash}), or None when it cannot. Then a retrieval reads neither `vectors`
    nor `stored_hashes`; without them the hashes and current vectors are read and ranked here."""

    def vectors(self, *, model: str, version: str = PREPROCESSING_VERSION) -> dict[str, list[float]]: ...

    def stored_hashes(self, *, model: str, version: str = PREPROCESSING_VERSION) -> dict[str, str]:
        """The search-document hash each stored vector was embedded from.

        SILENT-1: a vector is current only while this equals the row's
        `content_sha256`; a stale vector describes a document that no longer
        exists and is never ranked (the row stays reachable by name)."""
        ...


@dataclass(frozen=True)
class RetrievalEligibility:
    """Which registry rows a need may retrieve for this patient.

    `plan_language`: only rows with a stored instruction in that language
    (one of PLAN_LANGUAGES) are eligible, so a candidate can always be
    delivered with its reviewed text. `exclude_ids`: rows the caller has
    already ruled out for this generation. `condition_keywords`: Call 1's
    registry condition keys for this patient; they order the offer by the
    row's recorded applicability (`condition_fit`), they exclude nothing.
    `need_condition_keywords`: per need (by index), the keys of the conditions
    that need arises from as Call 1 stated them, or None when it stated none.
    A need is judged against its own keys within the patient's (condition-fit/3):
    a row recorded only for the patient's OTHER conditions (a comorbidity the
    need does not arise from) is an other-conditions fallback for that need.
    """

    plan_language: str | None = None
    exclude_ids: frozenset[str] = frozenset()
    condition_keywords: frozenset[str] = frozenset()
    need_condition_keywords: tuple[frozenset[str] | None, ...] = ()
    #: Call 1's registry specialties for this patient (`registry_targeting.specialties`, chosen from the
    #: registry's own vocabulary). They order rows that record no condition (condition-fit/4); they exclude nothing.
    specialties: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "condition_keywords",
            frozenset(k for k in (canonical_condition_key(v) for v in self.condition_keywords) if k),
        )
        object.__setattr__(
            self, "specialties", frozenset(k for k in (condition_key(v) for v in self.specialties) if k),
        )
        object.__setattr__(self, "need_condition_keywords", tuple(
            None if keys is None else frozenset(k for k in (canonical_condition_key(v) for v in keys) if k)
            for keys in self.need_condition_keywords
        ))

    def need_scope(self, need_index: int, vocabulary: frozenset[str] | None = None) -> tuple[frozenset[str], str]:
        """(the keys need `need_index` is judged against, which scope they are).

        A need's own keys count only within the patient's: a need cannot bring a key the
        assessment did not select. A need that states none (a recorded legacy answer) keeps the
        patient-wide keys and says so in the audit. A need that states keys of which none is
        both the patient's and on a registry row (`vocabulary`) has an empty scope: its recorded
        rows stay disclosed other_conditions fallbacks. The patient-wide keys are never its
        fallback, because they hold the comorbidities its statement left out (F2-A)."""
        if not self.condition_keywords:
            return self.condition_keywords, "not_assessed"
        stated = (self.need_condition_keywords[need_index]
                  if need_index < len(self.need_condition_keywords) else None)
        if not stated:
            return self.condition_keywords, "patient_wide_need_states_none"
        own = stated & self.condition_keywords
        if not own:
            return frozenset(), "need_keys_not_in_case"
        if vocabulary is not None:
            own &= vocabulary
            if not own:
                return frozenset(), "need_keys_not_in_registry"
        return own, "need_conditions"

    def condition_fit(self, row: RegistrySearchRow, keys: frozenset[str] | None = None) -> str:
        if not self.condition_keywords:
            return CONDITION_NOT_ASSESSED
        recorded = {canonical_condition_key(c) for c in getattr(row, "applicable_conditions", ()) or ()} - {""}
        if not recorded:
            return CONDITION_NOT_RECORDED
        judged = self.condition_keywords if keys is None else keys
        return CONDITION_APPLICABLE if recorded & judged else CONDITION_OTHER

    def evidence(self, row: RegistrySearchRow, fit: str, scope: str) -> str:
        """The recorded registry evidence that ties `row` to one need (condition-fit/4).

        A row recording the need's OWN condition (scope `need_conditions`), or filed under a specialty
        Call 1 selected for this patient, carries evidence; both share the first tier and the meaning
        orders them. Under a patient-wide scope the condition fit stays a tie-break (condition-fit/2)."""
        if fit == CONDITION_APPLICABLE and scope == "need_conditions":
            return EVIDENCE_NEED_CONDITION
        if self.specialties and condition_key(getattr(row, "specialty", "") or "") in self.specialties:
            return EVIDENCE_SELECTED_SPECIALTY
        return EVIDENCE_NONE

    def admits(self, row: RegistrySearchRow) -> bool:
        if row.exercise_id in self.exclude_ids:
            return False
        if self.plan_language is not None and self.plan_language not in row.instruction_languages:
            return False
        return True


@dataclass(frozen=True)
class RetrievalCandidate:
    exercise_id: str
    canonical_name: str
    rank: int
    rrf_score: float
    vector_rank: int | None
    vector_cosine: float | None
    lexical_rank: int | None
    lexical_share: float | None
    has_verified_video: bool
    identity_match: str | None = None
    condition_fit: str = CONDITION_NOT_ASSESSED
    vector_rank_scope: str | None = None
    fit_evidence: str = EVIDENCE_NONE
    offer_route: str = OFFER_TIERED

    @property
    def provenance(self) -> tuple[str, ...]:
        return ((self.identity_match,) if self.identity_match else ()) + tuple(
            name for name, rank in (("vector", self.vector_rank), ("lexical", self.lexical_rank))
            if rank is not None
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "exercise_id": self.exercise_id,
            "rank": self.rank,
            "provenance": list(self.provenance),
            "identity_match": self.identity_match,
            "rrf_score": round(self.rrf_score, 6),
            "vector_rank": self.vector_rank,
            "vector_rank_scope": self.vector_rank_scope,
            "vector_cosine": None if self.vector_cosine is None else round(self.vector_cosine, 6),
            "lexical_rank": self.lexical_rank,
            "lexical_share": None if self.lexical_share is None else round(self.lexical_share, 6),
            "condition_fit": self.condition_fit,
            "fit_evidence": self.fit_evidence,
            "offer_route": self.offer_route,
        }


@dataclass(frozen=True)
class NeedCandidates:
    need_index: int
    query: str
    candidates: tuple[RetrievalCandidate, ...]


@dataclass(frozen=True)
class RetrievalResult:
    needs: tuple[NeedCandidates, ...]
    audit: dict[str, Any] = field(default_factory=dict)

    def candidate_ids(self) -> list[str]:
        return list(dict.fromkeys(c.exercise_id for n in self.needs for c in n.candidates))


def reciprocal_rank_fusion(rankings: list[list[str]], *, k: int = RRF_K) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for position, identifier in enumerate(ranking, start=1):
            scores[identifier] = scores.get(identifier, 0.0) + 1.0 / (k + position)
    return scores


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


class RegistryRetrievalService:
    def __init__(
        self,
        *,
        rows: RegistryRowSource,
        top_k: int,
        vectors: VectorSource | None = None,
        embedder: EmbeddingProvider | None = None,
        run_sync: Callable[[Callable[[], Any]], Any] | None = None,
        meaning_reserve: int = 0,
    ) -> None:
        if top_k < 1:
            raise ValueError("top_k must be at least 1")
        if meaning_reserve < 0:
            raise ValueError("meaning_reserve must not be negative")
        # The rows closest to the need by meaning are offered beside the tiered offer (see `retrieve`). The
        # caller states the reserve: the deployed factory passes PLAN_GENERATION_RETRIEVAL_MEANING_RESERVE; 0
        # (the default of this class) is the tiered offer alone.
        self._meaning_reserve = meaning_reserve
        self._rows = rows
        self._vectors = vectors
        self._embedder = embedder
        self._top_k = top_k
        self._run_sync = run_sync

    async def _in_thread(self, fn: Callable[[], Any]) -> Any:
        if self._run_sync is not None:
            return await self._run_sync(fn)
        from app.core.db_thread import db_in_thread

        return await db_in_thread(fn)

    def _process_current(
        self, model: str, expected: dict[str, str]
    ) -> tuple[list[str], dict[str, list[float]], int]:
        """(ids whose stored vector was embedded from exactly the document read, the vectors) - the
        process path. Each vector is read WITH the hash it was embedded from, in one statement
        (`snapshot`, IA-05): read separately, a refresh committing in between paired an old vector
        with its new hash. An older adapter without `snapshot` keeps its two reads."""
        snapshot = getattr(self._vectors, "snapshot", None)
        if snapshot is not None:
            vectors, stored = snapshot(model=model, version=PREPROCESSING_VERSION)
        else:
            stored = self._vectors.stored_hashes(model=model, version=PREPROCESSING_VERSION)
            vectors = self._vectors.vectors(model=model, version=PREPROCESSING_VERSION)
        present = sum(1 for i in expected if i in stored)
        return [i for i, digest in expected.items() if stored.get(i) == digest], vectors, present

    async def _coverage(self, model: str, expected: dict[str, str]) -> dict[str, int]:
        """Current / stale / missing vectors for the document versions this retrieval read.

        A store with `coverage` compares the versions where they are stored (counts only); otherwise
        the stored hashes are read and compared here."""
        counter = getattr(self._vectors, "coverage", None)

        def compute() -> dict[str, int]:
            if callable(counter):
                counts = counter(model=model, version=PREPROCESSING_VERSION, expected=expected)
                if counts is not None:
                    return dict(counts)
            stored = self._vectors.stored_hashes(model=model, version=PREPROCESSING_VERSION)
            present = sum(1 for i in expected if i in stored)
            current = sum(1 for i, digest in expected.items() if stored.get(i) == digest)
            return {"current": current, "stale": present - current, "missing": len(expected) - present}

        return await self._in_thread(compute)

    async def _rank(
        self, model: str, expected: dict[str, str], queries: list[str], query_vectors: list[list[float]]
    ) -> tuple[list[list[tuple[str, float]]], dict[str, int], str]:
        """Exact cosine ranking per query over the rows whose vector matches the document version read.

        A store with `rank` (RegistryVectorStore on a pgvector column) ranks in one consistent snapshot
        and transfers only the ranking; otherwise the current vectors are read and ranked here.
        Returns (rankings, the current/stale/missing partition OF THE READ THAT RANKED, where it ranked)."""
        if not queries or not query_vectors:
            raise ValueError("ranking requires at least one query vector")
        ranker = getattr(self._vectors, "rank", None)

        def compute() -> tuple[list[list[tuple[str, float]]], dict[str, int], str]:
            if callable(ranker):
                ranked = ranker(model=model, version=PREPROCESSING_VERSION, expected=expected,
                                query_vectors=query_vectors, depth=FUSION_DEPTH)
                if ranked is not None:
                    rankings, partition = ranked
                    return [list(r) for r in rankings], _partition(partition, expected), "database_exact_cosine"
            ids, stored, present = self._process_current(model, expected)
            partition = {"current": len(ids), "stale": present - len(ids), "missing": len(expected) - present}
            return _exact_cosine(ids, stored, queries, query_vectors), _partition(partition, expected),                 "process_exact_cosine"

        return await self._in_thread(compute)

    async def _windows(
        self, queries: list[str], *, complete_case: bool
    ) -> tuple[list[list[str]], dict[str, Any] | None]:
        """Each query's embedding inputs, every one within the input limit the serving side states.

        The limit and every count are the serving side's own (EmbeddingInputContract); a query that fits is
        sent whole and unchanged, a longer one in sentence-aligned windows that join back to it exactly
        (embedding_windows). All of them go in the one request a retrieval may make. The complete case is never
        truncated: what cannot be measured, or carried in that request, is refused before any embedding is
        sent. A need query (bounded by Call 1's schema) that cannot be measured is embedded as it always was,
        and says so; one that cannot be carried is left to the lexical ranking, disclosed."""
        if not queries:
            return [], None
        from app.features.plan_generation.infrastructure.embedding_provider import EmbeddingInputUnmeasurable
        from app.features.plan_generation.infrastructure.embedding_windows import WindowUnfit, fit_windows

        def unmeasured(reason: str) -> tuple[list[list[str]], dict[str, Any]]:
            if complete_case:
                raise RegistryContextCoverageError(reason)
            return [[query] for query in queries], {"state": "unmeasured", "reason": reason}

        stated = getattr(self._embedder, "input_contract", None)
        if stated is None:
            return unmeasured("Embedding model input coverage is unknown")
        try:
            contract = await stated(purpose=QUERY_EMBEDDING_PURPOSE)
            windows, tokens = await fit_windows(
                queries, limit=contract.max_input_tokens, count=contract.count, batch=contract.max_batch_inputs)
        except EmbeddingInputUnmeasurable as exc:
            return unmeasured(str(exc))
        except WindowUnfit as exc:
            if complete_case:
                raise RegistryContextCoverageError(f"The complete case cannot be carried: {exc}") from exc
            raise
        inputs = sum(len(w) for w in windows)
        if contract.max_batch_inputs is not None and inputs > contract.max_batch_inputs:
            reason = (f"{inputs} inputs exceed one request ({contract.max_batch_inputs} inputs admitted); "
                      "a retrieval sends one request")
            if complete_case:
                raise RegistryContextCoverageError(f"The complete case needs more than one request: {reason}")
            raise WindowUnfit(reason)
        return windows, {
            **contract.audit(), "state": "measured", "queries": len(queries),
            "queries_windowed": sum(1 for w in windows if len(w) > 1), "windows": inputs,
            "window_tokens": [n for counted in tokens for n in counted],
        }

    async def retrieve(
        self, needs: list[str], *, eligibility: RetrievalEligibility | None = None,
        case_context: str | None = None, identity_queries: list[str | None] | None = None,
        reserve_needs: frozenset[int] | None = None,
    ) -> RetrievalResult:
        """`reserve_needs`: the need indices whose offer takes the meaning reserve; None means every need."""
        eligibility = eligibility or RetrievalEligibility()
        if eligibility.plan_language is not None and eligibility.plan_language not in PLAN_LANGUAGES:
            raise ValueError(f"plan_language must be one of {PLAN_LANGUAGES}")
        def has_identity(i: int) -> bool:
            return bool(identity_queries and i < len(identity_queries) and str(identity_queries[i] or "").strip())

        # Preserve the whole normalized need for lexical and semantic ranking.
        # The embedding server's measured windows bound individual inputs; a
        # character slice here would erase restrictions before either search.
        queries = [" ".join(str(n).split()) for n in needs][:MAX_NEEDS]
        display_queries = list(queries)
        # IDENTITY AND MEANING MAY DIFFER (2026-10-24): a gap re-search ranks by the author's
        # description WITH the original need's words, but an exercise the author named by a stored id
        # or a maintained alias is matched on that name alone. Without identity_queries both are the query.
        identity_keys = [" ".join(str(identity_queries[i]).split()) if has_identity(i) else query
                         for i, query in enumerate(queries)]
        context = None
        context_contract = None
        if case_context is not None:
            if len(needs) != 1 or not isinstance(case_context, str) or not case_context.strip():
                raise RegistryContextCoverageError("Complete-case retrieval requires exactly one nonempty context query")
            context = " ".join(case_context.split())
            queries = [context]  # explicit mode, never inferred from a need id or string length
        timings: dict[str, float] = {}
        started = time.monotonic()
        # Resolve stored IDs by indexed SQL first. Older custom row adapters
        # without by_ids remain compatible through their full offerable read.
        by_ids = getattr(self._rows, "by_ids", None)
        direct_rows = await by_ids(list(dict.fromkeys(q for q in identity_keys if q))) if by_ids and context is None else []
        direct = {row.exercise_id: row for row in direct_rows if eligibility.admits(row)}
        full_registry_read = not all(not key or key in direct for key in identity_keys) or identity_keys != queries
        all_rows = await self._rows.rows() if full_registry_read else direct_rows
        eligible = [row for row in all_rows if eligibility.admits(row)]
        row_by_id = {row.exercise_id: row for row in eligible}
        fit = {row.exercise_id: eligibility.condition_fit(row) for row in eligible}
        # The patient-wide fit selects the condition subset the vector arm also ranks (unchanged); each
        # need's offer is ordered and labelled by its OWN fit (condition-fit/3), computed once per key set.
        vocabulary = frozenset(
            k for row in eligible for k in (canonical_condition_key(c) for c in getattr(row, "applicable_conditions", ()) or ()) if k
        ) if full_registry_read else None
        need_scopes = [eligibility.need_scope(i, vocabulary) for i in range(len(queries))]
        fit_by_keys: dict[frozenset[str], dict[str, str]] = {eligibility.condition_keywords: fit}
        for keys, _ in need_scopes:
            if keys not in fit_by_keys:
                fit_by_keys[keys] = {row.exercise_id: eligibility.condition_fit(row, keys) for row in eligible}
        applicable_ids = sorted(i for i, f in fit.items() if f == CONDITION_APPLICABLE)
        # condition-fit/4: rows filed under a specialty Call 1 selected are ranked on their own too, so the
        # bounded depth of the whole-registry ranking never hides the rows the evidence tier offers first.
        evidence_ids = sorted(set(applicable_ids) | {
            row.exercise_id for row in eligible
            if eligibility.specialties and condition_key(row.specialty or "") in eligibility.specialties})
        exact_ids = [[key] if context is None and key in row_by_id else [] for key in identity_keys]
        identities: dict[str, list[str]] = {}
        for row in eligible:
            for label in row.labels():
                identities.setdefault(" ".join(label.split()).casefold(), []).append(row.exercise_id)
        exact_names = [sorted(set(identities.get(key.casefold(), []))) if key and context is None else [] for key in identity_keys]
        exact = [ids or names for ids, names in zip(exact_ids, exact_names)]
        # FIT-1: every query that is not a stored id is ranked by meaning, the
        # name-identified ones included: their alternatives fill the offer.
        unresolved = [i for i, query in enumerate(queries) if query and not exact_ids[i]]
        timings["rows_ms"] = round((time.monotonic() - started) * 1000, 1)

        # Lexical: the registry's own identity words in four languages.
        lexical_started = time.monotonic()
        index = TaskPhraseIndex(
            [frozenset(w for label in row.labels() for w in identity_words(label)) for row in eligible]
        )
        lexical: list[list[tuple[str, float]]] = []
        for query in queries:
            shares = index.shares(query) if query else {}
            ranked = sorted(
                ((p, s) for p, s in shares.items() if s > 0),
                key=lambda item: (-item[1], eligible[item[0]].exercise_id),
            )
            lexical.append([(eligible[p].exercise_id, s) for p, s in ranked[:FUSION_DEPTH]])
        timings["lexical_ms"] = round((time.monotonic() - lexical_started) * 1000, 1)

        # Vector: exact cosine over every eligible row with a stored vector.
        vector_state = "not_configured" if unresolved else "not_needed_exact_identity"
        embedding_queries = 0
        vector_index_inspected = False
        vector_ranking: str | None = None
        vector: list[list[tuple[str, float]]] = [[] for _ in queries]
        # The same meaning ranking over only the rows recorded for this patient's conditions or filed
        # under a specialty Call 1 selected (condition-fit/4), so none of them is lost below FUSION_DEPTH.
        vector_applicable: list[list[tuple[str, float]]] = [[] for _ in queries]
        embedding_refusals: dict[int, str] = {}
        embedding_input: dict[str, Any] | None = None
        rows_with_vectors = 0
        rows_with_stale_vector = 0
        rows_without_vector = len(eligible)
        model = getattr(self._embedder, "model", None)
        if self._embedder is not None and self._vectors is not None and unresolved:
            try:
                vector_started = time.monotonic()
                # The document version this retrieval read for every eligible row: a vector is
                # current only while it was embedded from exactly that document (SILENT-1).
                expected = {row.exercise_id: content_sha256(row) for row in eligible}
                counts = await self._coverage(model, expected)
                vector_index_inspected = True
                timings["vector_index_read_ms"] = round((time.monotonic() - vector_started) * 1000, 1)
                rows_with_vectors = counts["current"]
                rows_with_stale_vector = counts["stale"]
                rows_without_vector = counts["missing"]
                if not rows_with_vectors:
                    vector_state = (
                        "only_stale_vectors_for_model" if rows_with_stale_vector else "no_stored_vectors_for_model"
                    )
                else:
                    embed_started = time.monotonic()
                    # THE ONLY TEXT THAT LEAVES THE SERVER: the need queries.
                    # Share only identical normalized query work within this
                    # retrieval. Keep every need and its attribution separate;
                    # similar wording is not proof of clinical equivalence.
                    # Egress guard (audit 2026-10-10): a need carrying an identifier
                    # shape or the patient's record name never reaches the embedding
                    # provider; that need is ranked lexically and its reason code kept.
                    from app.core.outbound_query_guard import identifier_reason

                    for position in unresolved:
                        reason = identifier_reason(queries[position])
                        if reason is not None:
                            embedding_refusals[position] = reason
                    unique_queries = list(dict.fromkeys(
                        queries[i] for i in unresolved if i not in embedding_refusals
                    ))
                    embedding_queries = len(unique_queries)
                    if embedding_refusals:
                        logger.warning(
                            "outbound_query_refused source=embedding needs=%d reasons=%s",
                            len(embedding_refusals), sorted(set(embedding_refusals.values())),
                        )
                    # Every input within the serving side's stated limit, never truncated (live job 4fa93e06).
                    windows, embedding_input = await self._windows(unique_queries, complete_case=context is not None)
                    if context is not None and unique_queries:
                        context_contract = embedding_input
                    window_texts = [text for query_windows in windows for text in query_windows]
                    window_owner = [q for q, query_windows in enumerate(windows) for _ in query_windows]
                    query_vectors = await self._embedder.embed(
                        window_texts, purpose=QUERY_EMBEDDING_PURPOSE
                    ) if window_texts else []
                    timings["query_embedding_ms"] = round((time.monotonic() - embed_started) * 1000, 1)
                    search_started = time.monotonic()
                    ranked_unique = []
                    if unique_queries:
                        ranked_windows, ranked_partition, vector_ranking = await self._rank(
                            model, expected, window_texts, query_vectors
                        )
                        ranked_unique = _fuse_windows(ranked_windows, window_owner, len(unique_queries))
                        # These counts describe the actual ranking snapshot. When
                        # all queries were refused, keep the coverage observation
                        # above and do not manufacture a ranking or its partition.
                        rows_with_vectors = ranked_partition["current"]
                        rows_with_stale_vector = ranked_partition["stale"]
                        rows_without_vector = ranked_partition["missing"]
                    by_query = dict(zip(unique_queries, ranked_unique))
                    for position in unresolved:
                        if position not in embedding_refusals:
                            vector[position] = list(by_query[queries[position]])
                    if evidence_ids and unique_queries:
                        ranked_fit_windows, _, _ = await self._rank(
                            model, {i: expected[i] for i in evidence_ids}, window_texts, query_vectors
                        )
                        ranked_fit = _fuse_windows(ranked_fit_windows, window_owner, len(unique_queries))
                        by_query_fit = dict(zip(unique_queries, ranked_fit))
                        for position in unresolved:
                            if position not in embedding_refusals:
                                vector_applicable[position] = list(by_query_fit[queries[position]])
                    timings["vector_search_ms"] = round((time.monotonic() - search_started) * 1000, 1)
                    # Every eligible row ranked by meaning, or the gap is named.
                    vector_state = "searched" if rows_with_vectors == len(eligible) else "searched_partial"
                    if not unique_queries:
                        vector_state = "egress_refused"  # every unresolved need was refused
            except RegistryContextCoverageError:
                raise  # Never truncate or silently represent an incomplete semantic context.
            except Exception as exc:  # noqa: BLE001 - lexical-only, disclosed in the audit
                vector_state = f"unavailable:{type(exc).__name__}"
                vector = [[] for _ in queries]
                vector_applicable = [[] for _ in queries]
                logger.warning("registry_retrieval_vector_unavailable reason=%s", type(exc).__name__)

        by_id = {row.exercise_id: row for row in eligible}
        results: list[NeedCandidates] = []
        for need_index, query in enumerate(queries):
            vec_ranked = [i for i, _ in vector[need_index]]
            lex_ranked = [i for i, _ in lexical[need_index]]
            fused = reciprocal_rank_fusion([r for r in (vec_ranked, lex_ranked) if r])
            # The meaning ranking orders; lexical rows the vector arm did not list follow it (a row with no
            # stored vector stays reachable). Lexical-only when no vector ranking exists. Measured 2026-10-05
            # (44 offline judged needs, not clinical validation): fusing by RRF demoted the vector arm's first row
            # below rows both arms listed; vector-first beat every RRF weighting at every k.
            # FIT-1: a stored id leads its need; a maintained-name match leads; ranked alternatives fill up
            # to top_k. RELEVANCE WITHIN FIT (2026-10-22, contract condition-fit/2): rows recorded for this
            # patient's conditions and unrecorded rows compete by THIS need's meaning (subset and global
            # cosines share one model and space; lexical-only rows follow them); rows recorded for other
            # conditions stay a disclosed fallback (REG-1). Under condition-fit/1 the patient-wide fit tier
            # sorted ahead of every score: for the RU knee-motion need, rows fitting the patient's wrist
            # condition (cosine 0.40-0.43) and a mis-keyed Osgood-Schlatter row filled the slots before any
            # unrecorded knee row could compete (Codex RU-EXACT-RETRIEVAL-TRACE). Fit and recorded safety
            # metadata (REG-3) now break ties only.
            # THE NEED NAMED THE ROW (CHALLENGE-2 item 9): `exact` is the need's own statement, so a row it names that
            # records one of this patient's conditions is no "other conditions" fallback, whichever narrow key the need
            # listed. A row recording none of them stays one: identity is never fit, and an unnamed row stays judged
            # by the need's keys (F2-A).
            need_fit = {**fit_by_keys[need_scopes[need_index][0]],
                        **{i: CONDITION_APPLICABLE for i in exact[need_index] if fit.get(i) == CONDITION_APPLICABLE}}
            leading = exact_ids[need_index]
            meaning = {**dict(vector_applicable[need_index]), **dict(vector[need_index])}
            by_meaning = sorted(meaning, key=lambda i: -meaning[i])
            ranked = [i for i in dict.fromkeys(
                [*exact_names[need_index], *by_meaning, *(i for i in lex_ranked if i not in meaning)]
            ) if i not in leading]
            position = {i: n for n, i in enumerate(ranked)}
            names = set(exact_names[need_index])
            # RECORDED EVIDENCE BEFORE COSINE (condition-fit/4, R05; see RETRIEVAL_CONTRACT_VERSION): the meaning
            # ranking decides within each evidence tier, and a fallback stays the last disclosed tier.
            evidence = {i: eligibility.evidence(by_id[i], need_fit[i], need_scopes[need_index][1]) for i in ranked}
            order = (leading + sorted(ranked, key=lambda i: (
                need_fit[i] == CONDITION_OTHER,
                0 if i in names else 1,
                _EVIDENCE_TIER[evidence[i]],
                0 if i in names else 1 if i in meaning else 2,
                -meaning[i] if i in meaning and i not in names else position[i],
                _CONDITION_TIER[need_fit[i]],
                by_id[i].safety_metadata_recorded is False,
                position[i],
            )))
            # Missing applicability is not positive evidence (condition-fit/5). Reorder only the positions
            # already occupied by candidates with no positive need/specialty evidence and no exact identity.
            # Evidence-backed and named candidates keep their existing positions and admission policy.
            neutral = [i for i in order if i not in leading and i not in names and evidence[i] == EVIDENCE_NONE]
            neutral_ids = frozenset(neutral)
            neutral.sort(key=lambda i: (
                0 if i in meaning else 1,
                -meaning[i] if i in meaning else position[i],
                need_fit[i] in (CONDITION_NOT_RECORDED, CONDITION_OTHER),
                by_id[i].safety_metadata_recorded is False,
                position[i],
            ))
            neutral_order = iter(neutral)
            order = [next(neutral_order) if i in neutral_ids else i for i in order]
            offered = order[: self._top_k]
            # A ROW NAMED BY ITS IDENTITY STAYS IN ITS OWN OFFER (04-retrieval #0): the audit reported an exact
            # match while the fit tier had sorted the row past the cut. It keeps its label and takes the last
            # slots, so a fallback stays a disclosed fallback and fitting rows keep the rest.
            cut = [i for i in order[self._top_k:] if i in names]
            if cut:
                offered = (offered[: max(0, self._top_k - len(cut))] + cut)[: self._top_k]
            # THE CLOSEST EXISTING ROWS ARE OFFERED BESIDE THE TIERED OFFER (2026-11-10). The tiers above decide
            # the first top_k and stay as they are. With one list cut at top_k they also decided who the model
            # never sees: on four recorded generations 13 of 38 needs the registry could serve were offered no
            # appropriate exercise - for 8 the exercise stood inside the cosine top five and the tiers sorted
            # it out, for 3 it stood at cosine rank 6 to 15 (audit E-0112, E-0117) - and the author declared a
            # registry gap. Replacing the tiers by the meaning alone would lose 4 needs the tiers serve (same
            # measurement), so nothing is replaced: the rows closest by meaning that the cut left out follow,
            # each with its own condition_fit label, up to the configured reserve.
            # The reserve serves needs an exercise answers. An education or monitoring need gains nothing from
            # more exercise rows (measured: the same 35 of 38 needs are reached with or without them, at 92,000
            # against 154,000 added AUTHOR characters per plan; audit tools/guard/reserve-cost.py).
            takes_reserve = reserve_needs is None or need_index in reserve_needs
            reserve = [i for i in by_meaning if i not in leading][: self._meaning_reserve] if takes_reserve else []
            order = offered + [i for i in reserve if i not in offered]
            tiered = frozenset(offered)
            vec_pos = {i: n for n, i in enumerate(vec_ranked, start=1)}
            subset_pos = {i: n for n, (i, _) in enumerate(vector_applicable[need_index], start=1)}
            lex_pos = {i: n for n, i in enumerate(lex_ranked, start=1)}
            cosine = dict(vector[need_index])
            subset_cosine = dict(vector_applicable[need_index])
            share = dict(lexical[need_index])
            results.append(NeedCandidates(
                need_index=need_index,
                query=display_queries[need_index],
                candidates=tuple(
                    RetrievalCandidate(
                        exercise_id=i,
                        canonical_name=by_id[i].canonical_name,
                        rank=rank,
                        rrf_score=fused.get(i, 0.0),
                        vector_rank=vec_pos.get(i, subset_pos.get(i)),
                        vector_cosine=cosine.get(i, subset_cosine.get(i)),
                        vector_rank_scope=(
                            "eligible_registry" if i in vec_pos else
                            ("condition_subset" if fit.get(i) == CONDITION_APPLICABLE else "specialty_subset")
                            if i in subset_pos else None
                        ),
                        lexical_rank=lex_pos.get(i),
                        lexical_share=share.get(i),
                        has_verified_video=by_id[i].has_verified_video,
                        identity_match=(
                            "exact_id" if i in exact_ids[need_index] else
                            "exact_maintained_identity" if i in exact_names[need_index] else None
                        ),
                        condition_fit=need_fit[i],
                        fit_evidence=eligibility.evidence(by_id[i], need_fit[i], need_scopes[need_index][1]),
                        offer_route=OFFER_TIERED if i in tiered else OFFER_MEANING_RESERVE,
                    )
                    for rank, i in enumerate(order, start=1)
                ),
            ))
        timings["total_ms"] = round((time.monotonic() - started) * 1000, 1)
        audit = {
            "scope": "registry_semantic_retrieval",
            **({"case_context": {
                "normalized_chars": len(context),
                "sha256": hashlib.sha256(context.encode("utf-8")).hexdigest(),
                "display_query_sha256": hashlib.sha256(display_queries[0].encode("utf-8")).hexdigest(),
                "full_context_supplied": True,
                "embedding_input_contract": context_contract,
                "embedding_query_submitted": bool(context_contract),
                "semantic_context_ranked": bool(vector[0]),
            }} if context is not None else {}),
            "scores_are_confidence": False,
            "clinical_fit_assessed": False,
            "needs": len(queries),
            "needs_dropped_over_limit": max(0, len(needs) - MAX_NEEDS),
            "registry_rows": len(all_rows) if full_registry_read else None,
            "registry_read_scope": "all_offerable" if full_registry_read else "exact_ids_only",
            "retrieval_contract_version": RETRIEVAL_CONTRACT_VERSION,
            "semantic_queries": len(unresolved),
            "embedding_queries": embedding_queries,
            # The serving side's stated input contract and the windows each query was sent in (counts only).
            "embedding_input": embedding_input,
            "eligible_rows": len(eligible),
            "vector_index_inspected": vector_index_inspected,
            "rows_with_vectors": rows_with_vectors if vector_index_inspected else None,
            "rows_with_stale_vector": rows_with_stale_vector if vector_index_inspected else None,
            "rows_without_vector": rows_without_vector if vector_index_inspected else None,
            "plan_language": eligibility.plan_language,
            "embedding_model": model,
            "preprocessing_version": PREPROCESSING_VERSION,
            "vector_state": vector_state,
            # Needs kept off the embedding request by the egress guard: index + reason code only.
            "embedding_egress_refused": [
                {"need_index": i, "reason": r} for i, r in sorted(embedding_refusals.items())
            ],
            # Where the exact cosine ran: in PostgreSQL over the eligible ids (no vector transfer) or
            # in this process over every current vector read from the store. The ranking is the same.
            "vector_ranking": vector_ranking,
            "top_k": self._top_k,
            "meaning_reserve": self._meaning_reserve,
            # REG-1: how the offer relates to this patient's Call 1 condition keys.
            "condition_fit": {
                "assessed": bool(eligibility.condition_keywords),
                "case_condition_keys": len(eligibility.condition_keywords),
                "case_specialties": len(eligibility.specialties),
                # condition-fit/3: each need's offer is judged against its own condition keys.
                "scope": "per_need",
                "eligible_rows_by_fit": {
                    key: sum(1 for f in fit.values() if f == key)
                    for key in (CONDITION_APPLICABLE, CONDITION_NOT_RECORDED, CONDITION_OTHER, CONDITION_NOT_ASSESSED)
                },
                # Rows recorded only for other conditions, offered for a need: disclosed. Why each was offered is
                # its candidate's recorded offer_route (RC-34), never assumed from this list.
                "other_condition_fallback": [
                    {"need_index": n.need_index, "exercise_id": c.exercise_id}
                    for n in results for c in n.candidates if c.condition_fit == CONDITION_OTHER
                ],
            },
            "ranking": {"method": "exact_identity_then_vector_cosine_then_lexical_by_condition_fit", "depth": FUSION_DEPTH,
                        "rrf_score": "audit only, k=%d; it does not order" % RRF_K},
            # Identifiers, ranks and scores only: a query is case-derived text,
            # so the audit keeps its hash, never the words.
            "per_need": [
                {
                    "need_index": n.need_index,
                    "query_sha256_16": _sha(n.query),
                    "exact_identity_matches": len(exact[n.need_index]),
                    "condition_scope": need_scopes[n.need_index][1],
                    "need_condition_keys": len(need_scopes[n.need_index][0]),
                    "lookup_route": ("empty_query" if not n.query else "exact_id" if exact_ids[n.need_index] else
                        "exact_maintained_identity" if exact_names[n.need_index] else
                        "semantic" if vector[n.need_index] else "lexical_fallback"),
                    "candidates": [c.as_dict() for c in n.candidates],
                }
                for n in results
            ],
            "timings_ms": timings,
        }
        logger.info(
            "registry_retrieval_read %s",
            json.dumps({k: v for k, v in audit.items() if k != "per_need"}, sort_keys=True, separators=(",", ":")),
        )
        return RetrievalResult(needs=tuple(results), audit=audit)


async def retrieve_registry_by_need(
    service: RegistryRetrievalService,
    needs: list[dict[str, Any]],
    *,
    plan_language: str | None,
    load_rows: Callable[[list[str]], Any],
    provider_state: str | None = None,
    identity: Any = None,
    condition_keywords: Any = (),
    case_context: str | None = None,
    specialties: Any = (),
) -> dict[str, Any]:
    """The wired retrieval (SPEC-ORCHESTRATOR): Call 1's needs -> candidates per need.

    `needs` are Call 1's `retrieval_needs` rows ({need_id, query, origin_ids}).
    The service ranks every eligible row for each query; only the candidates'
    full registry rows are then loaded (`load_rows(ids) -> {id: RegistryExercise}`),
    never the registry. A candidate whose full row is not offerable any more is
    dropped and named in the audit. `provider_state` discloses why the vector
    arm could not run (no embedding provider), beside the service's own
    `vector_state`. `condition_keywords` are Call 1's registry condition keys
    for this patient (REG-1): each candidate carries its `condition_fit`, judged
    against the need's own `condition_keywords` (Call 1, per need) within them.
    `specialties` are Call 1's registry specialties for this patient; with the
    need's own conditions they order each offer by recorded evidence (condition-fit/4).

    Returns {"needs": [{need_id, query, origin_ids, candidates: [{exercise_id,
    rank, condition_fit}]}], "exercises": [RegistryExercise, ...], "audit": {...}}.
    Scores never leave the audit: Call 2 receives ranks only.
    """
    # THE FIRST SEARCH READS THE NEED AS AN EXERCISE (U09): stated by ASSESS, the phrase is searched the way a gap
    # re-search reads an author's description, identity on the phrase and meaning on the phrase with the need's own
    # words, so the row reaches AUTHOR in its one call. A gap re-search brings its own identity query.
    phrases = [str(need.get("exercise_phrase") or "") if not need.get("identity_query") else "" for need in needs]
    identity_queries = [phrase or need.get("identity_query") for need, phrase in zip(needs, phrases)]
    result = await service.retrieve(
        [f'{phrase}{QUERY_JOIN}{need.get("query") or ""}' if phrase else str(need.get("query") or "")
         for need, phrase in zip(needs, phrases)],
        eligibility=RetrievalEligibility(
            plan_language=plan_language,
            condition_keywords=frozenset(str(k) for k in condition_keywords or () if str(k).strip()),
            need_condition_keywords=tuple(_need_condition_keys(need) for need in needs),
            specialties=frozenset(str(k) for k in specialties or () if str(k).strip()),
        ),
        **({"case_context": case_context} if case_context is not None else {}),
        **({"identity_queries": identity_queries} if any(identity_queries) else {}),
        # A need that states it is served by something other than an exercise takes no reserve; a need that
        # states nothing (a recorded legacy answer) keeps it.
        reserve_needs=frozenset(i for i, need in enumerate(needs) if str(need.get("served_by") or "exercise") == "exercise"),
    )
    ids = result.candidate_ids()
    rows = dict(await load_rows(ids)) if ids else {}
    out_needs: list[dict[str, Any]] = []
    for need, found, phrase in zip(needs, result.needs, phrases):
        out_needs.append({
            **{key: need[key] for key in ("parent_need_id", "component_id", "restrictions", "condition_keywords",
                                          "served_by")
               if key in need},
            "need_id": str(need.get("need_id") or ""),
            "query": " ".join(str(need.get("query") or "").split()) if phrase else found.query,
            "origin_ids": [str(v) for v in need.get("origin_ids") or []],
            "candidates": [
                {"exercise_id": c.exercise_id, "rank": c.rank, "condition_fit": c.condition_fit}
                for c in found.candidates
                if c.exercise_id in rows
            ],
        })
    audit = dict(result.audit)
    audit["per_need"] = [
        {**row, "need_id": out_needs[index]["need_id"],
         "restriction_handling": "author_verifier_context_not_clinical_filter",
         "restriction_count": len(out_needs[index].get("restrictions") or [])}
        if index < len(out_needs) else row
        for index, row in enumerate(audit.get("per_need") or [])
    ]
    audit["candidates_not_offerable"] = sorted(i for i in ids if i not in rows)
    if callable(identity):
        identity = identity()
    if identity is not None:
        # The identity a need names is its identity key when it has one (a gap re-search's meaning
        # query is "description; need words", which never equals a withheld group's name).
        audit["registry_identity"] = registry_identity_audit(
            identity, [str(need.get("identity_query") or need.get("query") or "") for need in needs],
            [c["exercise_id"] for need in out_needs for c in need["candidates"]],
        )
    if provider_state:
        audit["embedding_provider_state"] = provider_state
    coverage = semantic_coverage(audit)
    if not coverage["complete"]:
        # SILENT-1: a generation searched without (complete) meaning ranking is
        # the operator's to repair; the doctor's finding is raised by the
        # pipeline (registry_orchestration.retrieval_condition_findings).
        from app.features.plan_generation.application.operator_alert import operator_alert

        operator_alert(
            "REGISTRY_SEMANTIC_SEARCH_DEGRADED",
            scope="generation",
            vector_state=_alert_code(str(audit.get("vector_state") or "unknown")),
            provider_state=_alert_code(provider_state or "-"),
            eligible_rows=int(audit.get("eligible_rows") or 0),
            rows_with_vectors=int(audit.get("rows_with_vectors") or 0),
            rows_with_stale_vector=int(audit.get("rows_with_stale_vector") or 0),
            needs_by_name_only=coverage["needs_by_name_only"],
        )
    return {
        "needs": out_needs,
        "exercises": [rows[i] for i in ids if i in rows],
        "audit": audit,
    }


def _need_condition_keys(need: Any) -> frozenset[str] | None:
    """The condition keys a need states it arises from (Call 1, per need); None when it states none."""
    keys = need.get("condition_keywords") if isinstance(need, dict) else None
    if not isinstance(keys, (list, tuple)):
        return None
    return frozenset(str(k) for k in keys if isinstance(k, str) and k.strip())


def registry_identity_audit(identity: Any, queries: list[str], offered: list[str]) -> dict[str, Any]:
    """RC-031 disclosure: what the identity rule withheld and which offered rows
    share their name with another population's row at a different safety level.

    Registry identifiers, specialties and levels only; a need query is
    case-derived text and appears only as its index.
    """
    from app.core.registry_identity import name_key

    withheld = list(identity.withheld)
    named = []
    for index, query in enumerate(queries):
        key = name_key(query)
        hit = sorted(i for g in withheld if g.name_key == key for i, _ in g.members) if key else []
        if hit:
            named.append({"need_index": index, "exercise_ids": hit})
    variants = []
    for exercise_id in dict.fromkeys(offered):
        others = identity.variants_of(exercise_id)
        if others:
            own = next(r for r in identity.by_name[identity.name_of[exercise_id]] if r[0] == exercise_id)
            variants.append({
                "exercise_id": exercise_id, "specialty": own[1], "safety_level": own[2], "variants": others,
            })
    named_ids = {i for row in named for i in row["exercise_ids"]} | {
        i for v in variants for i in (v["exercise_id"], *(o["exercise_id"] for o in v["variants"]))
    }
    return {
        "rule": "same_specialty_name_with_different_safety_level_withheld",
        "canonical_names": {i: identity.canonical_name.get(i, "") for i in sorted(named_ids)},
        "withheld_conflict_groups": [g.as_dict() for g in withheld],
        "needs_naming_withheld_group": named,
        "offered_with_other_population_variants": variants,
    }


def _alert_code(value: str) -> str:
    return "".join(ch if (ch.isalnum() or ch in "_:-.") else "_" for ch in value)[:80]


def _partition(counts: Any, expected: dict[str, str]) -> dict[str, int]:
    """The current/stale/missing vector partition of one read, refused unless it is a partition: every
    count a non-negative integer and together exactly the rows the retrieval asked about (A2)."""
    if not isinstance(counts, dict) or set(counts) != {"current", "stale", "missing"}:
        raise ValueError(f"vector store returned no current/stale/missing partition: {counts!r}")
    out = {k: counts[k] for k in ("current", "stale", "missing")}
    if any(type(v) is not int or v < 0 for v in out.values()) or sum(out.values()) != len(expected):
        raise ValueError(f"vector partition {out} is not a partition of {len(expected)} rows")
    return out

def _exact_cosine(
    ids: list[str],
    stored: dict[str, list[float]],
    queries: list[str],
    query_vectors: list[list[float]],
) -> list[list[tuple[str, float]]]:
    # A current global index can coexist with an applicable subset whose
    # vectors are all stale/missing. Its empty ranking must not erase the
    # successful global ranking in retrieve's vector-failure fallback.
    if not ids:
        return [[] for _ in queries]
    import numpy as np

    ids = sorted(ids)  # ties resolve by exercise_id (stable sort below)
    matrix = np.asarray([stored[i] for i in ids], dtype=np.float64)
    norms = np.linalg.norm(matrix, axis=1)
    norms[norms == 0] = 1.0
    matrix = matrix / norms[:, None]
    out: list[list[tuple[str, float]]] = []
    supplied = iter(query_vectors)
    for query in queries:
        if not query:
            out.append([])
            continue
        q = np.asarray(next(supplied), dtype=np.float64)
        if q.shape[0] != matrix.shape[1]:
            raise ValueError(f"query vector has {q.shape[0]} dims; stored vectors have {matrix.shape[1]}")
        norm = np.linalg.norm(q)
        scores = matrix @ (q / norm if norm else q)
        top = np.argsort(-scores, kind="stable")[:FUSION_DEPTH]
        out.append([(ids[p], float(scores[p])) for p in top])
    return out
