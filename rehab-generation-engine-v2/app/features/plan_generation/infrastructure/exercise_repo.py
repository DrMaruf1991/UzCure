"""SQL implementation of ExerciseRepo.

Reads from `exercise_library`. Writes AI-suggested exercise candidates to
`ai_suggested_exercises` for admin review.
"""

from __future__ import annotations

import logging
import hashlib
import json
import time
from dataclasses import asdict, dataclass, replace
from itertools import groupby
import re
from typing import Any

from sqlalchemy.orm import Session

from app.core.db_thread import db_in_thread
from app.features.plan_generation.application.ports import (
    RegistryVocabulary,
    ExerciseRepo,
    RegistryExercise,
    RegistryPool,
)
from app.features.plan_generation.application.registry_targeting import (
    TASK_PHRASE_COVERAGE,
    TaskPhraseIndex,
    identity_words,
    registry_name_key,
    registry_text_form,
    functional_target_observations,
)
from app.models.exercise_library import ExerciseLibrary, _playable_video_url

logger = logging.getLogger(__name__)



# Rows a condition found only outside the named specialties may add to the pool.
_COMORBIDITY_FALLBACK_ROWS = 4

# Rows one functional task phrase may contribute (its exact maintained identity,
# then its best-ranked variants for this case). A pool budget, not a clinical rule.
_TASK_PHRASE_ROWS = 2

# Stable tiebreak among equally relevant rows. Equivalent ranks must not change
# with a query plan or physical row order (four-case replay, 2026-09-09).
# CLINICAL ORDERING ONLY: `video_status` was once the first key here and made
# media availability decide which exercises the author could see (2026-09-01:
# 145 of 328 cardiac rows unreachable). Video never answers "why this exercise".
_ORDER_BY = (
    ExerciseLibrary.quality_score.desc().nullslast(),
    ExerciseLibrary.difficulty_rank.asc().nullslast(),
    ExerciseLibrary.exercise_id.asc(),
)

# The index fields a selection reads; instructions, media and the complete
# clinical rows are loaded only for the selected (<= limit) rows.
_INDEX_COLUMNS = (
    ExerciseLibrary.exercise_id,
    ExerciseLibrary.canonical_name,
    ExerciseLibrary.applicable_conditions,
    ExerciseLibrary.specialty,
    ExerciseLibrary.body_system,
    ExerciseLibrary.body_region,
    ExerciseLibrary.aliases,
    ExerciseLibrary.display_name,
    # RC-031: the identity report is computed from this same read.
    ExerciseLibrary.safety_level,
)


def _words(value: Any) -> frozenset[str]:
    return frozenset(re.findall(r"[^\W_]+", registry_text_form(value))) if isinstance(value, str) else frozenset()


@dataclass(frozen=True)
class _IndexRow:
    """One active registry row's index fields, as plain values."""

    exercise_id: str
    canonical_name: str
    specialty: str
    body_system: str
    body_region: str
    conditions: tuple[str, ...]
    # Maintained aliases and the four-language labels: identities the
    # registry owns for this row, never synonyms inferred in code.
    labels: tuple[str, ...]

    @classmethod
    def of(cls, row: Any) -> "_IndexRow":
        conditions = row.applicable_conditions
        listed = conditions if isinstance(conditions, list) else [conditions]
        aliases = row.aliases if isinstance(row.aliases, list) else []
        display = row.display_name if isinstance(row.display_name, dict) else {}
        return cls(
            exercise_id=row.exercise_id,
            canonical_name=row.canonical_name or "",
            specialty=row.specialty or "",
            body_system=row.body_system or "",
            body_region=str(row.body_region or ""),
            conditions=tuple(v.strip() for v in listed if isinstance(v, str) and v.strip()),
            labels=tuple(
                v for v in [*aliases, *display.values()] if isinstance(v, str) and v.strip()
            ),
        )

    def __post_init__(self) -> None:
        # Word sets are computed once per snapshot row, not per comparison.
        identity = [self.exercise_id, self.canonical_name, self.specialty, self.body_system]
        object.__setattr__(self, "_conditions", [_words(term) for term in self.conditions])
        object.__setattr__(self, "_identity", [_words(term) for term in identity if term])
        object.__setattr__(self, "_names", frozenset(
            word for term in (self.canonical_name, *self.labels) for word in identity_words(term)
        ))

    def condition_sets(self) -> list[frozenset[str]]:
        return self._conditions

    def match_sets(self) -> list[frozenset[str]]:
        return [*self._conditions, *self._identity]

    def specificity(self, tokens: frozenset[str]) -> int | None:
        """Where `tokens` sit in this row's listed indications (the primary one
        is listed first); a match on the row's own identity ranks with the
        first; None when no single field carries every token."""
        for position, words in enumerate(self._conditions):
            if tokens <= words:
                return position
        if any(tokens <= words for words in self._identity):
            return 0
        return None

    def identity_words(self) -> frozenset[str]:
        return self._names


def _region_rank(region: str, targets: list[str]) -> int:
    """Position of the first target this registry body_region names (prefix-tolerant: BAL ~ BALANCE)."""
    code = region.upper()
    for index, target in enumerate(targets):
        if code and (code == target or target.startswith(code) or code.startswith(target)):
            return index
    return len(targets)


def _spread_by_region(bucket: list[str], region_of: dict[str, str], body_regions) -> list[str]:
    """Round-robin a bucket across body regions: named regions first, in the case's order.

    The bucket's own (clinical, then id) order is kept inside each region, and
    the first entry stays first, so ordered target coverage is unchanged.
    """
    if len(bucket) < 3:
        return list(bucket)
    targets = [str(r).upper() for r in body_regions if str(r).strip()]
    groups: dict[str, list[str]] = {}
    for identifier in bucket:
        groups.setdefault(region_of.get(identifier, ""), []).append(identifier)
    first = {region: bucket.index(ids[0]) for region, ids in groups.items()}
    lead = region_of.get(bucket[0], "")
    order = sorted(groups, key=lambda r: (r != lead, _region_rank(r, targets), first[r]))
    spread: list[str] = []
    depth = 0
    while len(spread) < len(bucket):
        for region in order:
            if depth < len(groups[region]):
                spread.append(groups[region][depth])
        depth += 1
    return spread

class SqlExerciseRepo(ExerciseRepo):
    def __init__(self, db: Session, *, permission_use=None):
        self._db = db
        self._permission_use = permission_use
        # ONE INDEX READ PER JOB (DB-6). The worker builds one repository per
        # generation; vocabulary and pool used to read the whole active
        # catalogue two to three times per job (staging pg_stat_statements,
        # 2026-10-04). The snapshot is plain tuples, taken once, and every
        # later selection in this job reads the same registry state.
        self._snapshot: tuple[_IndexRow, ...] | None = None
        self._identity = None

    def identity_report(self):
        """RC-031: this job's registry identity report, from the one index read.

        Rows one specialty lists under one name with different safety levels
        are withheld from EVERY read below (index, pool, vocabulary, rows_for,
        get, per-need retrieval) until clinicians resolve them.
        """
        self._index()
        if self._identity is None:  # a snapshot supplied without its report
            from app.core.registry_identity import registry_identity_report

            self._identity = registry_identity_report(self._db)
        return self._identity

    def _withheld(self) -> frozenset[str]:
        return self.identity_report().withheld_ids

    def _index(self) -> tuple[_IndexRow, ...]:
        """The offerable (active and approved) registry's index fields, in the
        stable registry tiebreak order, without RC-031 withheld rows."""
        if self._snapshot is None:
            from app.core.registry_identity import IdentityRow, identity_report

            rows = (
                self._db.query(*_INDEX_COLUMNS)
                .filter(*ExerciseLibrary.offerable())
                .order_by(*_ORDER_BY)
                .all()
            )
            self._identity = identity_report(
                IdentityRow(
                    str(row.exercise_id), getattr(row, "canonical_name", None) or "",
                    getattr(row, "specialty", None), getattr(row, "safety_level", None),
                )
                for row in rows
            )
            withheld = self._identity.withheld_ids
            self._snapshot = tuple(_IndexRow.of(row) for row in rows if row.exercise_id not in withheld)
        return self._snapshot

    def _condition_terms(self) -> tuple[str, ...]:
        """Exact active registry identifiers, from this job's index snapshot."""
        return tuple(sorted({term for row in self._index() for term in row.conditions}))

    async def _read(self, query: Any) -> Any:
        """One registry read that hands its connection back to the pool.

        The worker holds this session for a whole generation, and a read left
        its transaction open across the next multi-minute provider call
        (review F2). ORM rows are converted inside `query`, before the rollback
        expires them.
        """

        def run() -> Any:
            try:
                return query()
            finally:
                self._db.rollback()

        return await db_in_thread(run)

    async def pool_for(
        self,
        *,
        specialties: list[str],
        condition_keywords: list[str],
        body_regions: list[str] | None = None,
        functional_targets: list[str] | None = None,
        limit: int,
    ) -> list[RegistryExercise]:
        """Build a bounded candidate pool with shared target coverage.

        `limit` has no default (UA-8): the pool size is the caller's
        (ports.REGISTRY_POOL_LIMIT through the pipeline), never a second value.

        Priority tiers, each filling the remaining budget:
          1. Whole-token matches within one registry term (diagnostic buckets)
             and registry rows a task phrase names (functional buckets), with
             ordered target coverage before spare capacity is distributed.
          2. `body_region`-targeted — anatomical fallback.

        Inside every bucket rows are RANKED FOR THE CASE (RG-1, RG-2), from
        registry data only: how many of the case's condition terms the row's
        own listed indications carry, whether its specialty and body region
        are ones the case named, and how many of the case's task phrases its
        own identity names. Every row carries quality_score 100 and no
        difficulty_rank, so the order used to be the exercise_id alphabet: a
        stroke case lost NEURO_OVERGROUND_GAIT_001 (neuro, verified video) at
        position 185 of 327 (staging cb795dc4), and task names copied from a
        bare name list resolved to other populations' variants (7 of 14 in
        84b2265e).

        Nothing unrelated fills the remainder. See the removed tier 3 below.
        """

        functional_audit: dict[str, Any] = {}
        timings: dict[str, Any] = {}

        def _query() -> list[ExerciseLibrary]:
            if limit <= 0:
                return []
            index_started = time.monotonic()
            timings["index_snapshot_reused"] = self._snapshot is not None
            index_rows = self._index()
            timings["index_read_ms"] = round((time.monotonic() - index_started) * 1000, 1)
            timings["index_rows"] = len(index_rows)
            requested = set(specialties or ())
            in_scope = [
                position for position, row in enumerate(index_rows)
                if not requested or row.specialty in requested
            ]
            keywords = _expand_condition_keywords(
                condition_keywords,
                registry_conditions=self._condition_terms(),
                registry_names=tuple(row.canonical_name for row in index_rows),
                registry_tokens=frozenset(
                    token for row in index_rows for words in row.match_sets() for token in words
                ),
            )
            token_sets = [frozenset(keyword.split()) for keyword in keywords]
            specificity: dict[tuple[int, int], int] = {}

            # Candidate availability, not clinical suitability: all query
            # tokens must occur within ONE registry condition/name/identifier
            # field (whole tokens, never substrings, no synonyms).
            def scan(positions: list[int], wanted: list[int]) -> dict[int, list[int]]:
                found: dict[int, list[int]] = {k: [] for k in wanted}
                for position in positions:
                    row = index_rows[position]
                    for k in wanted:
                        hit = row.specificity(token_sets[k])
                        if hit is not None:
                            found[k].append(position)
                            specificity[(k, position)] = hit
                return found

            buckets = scan(in_scope, list(range(len(keywords))))
            # A named condition with no row inside the chosen specialties is
            # searched across the whole registry, for that condition only
            # (staging 3b9c1d8c: knee osteoarthritis beside neuro specialties).
            missing = [k for k, bucket in buckets.items() if not bucket]
            if requested and missing:
                buckets.update(scan(list(range(len(index_rows))), missing))

            # POPULATION FIT, from the row's own listed indications: how many
            # of the case's condition terms it lists, plus whether its
            # specialty is one the case named.
            condition_hits = [0] * len(index_rows)
            for position, row in enumerate(index_rows):
                listed = row.condition_sets()
                condition_hits[position] = sum(
                    1 for tokens in token_sets if any(tokens <= words for words in listed)
                ) + (1 if requested and row.specialty in requested else 0)

            # FUNCTIONAL TARGETS ARE TASK PHRASES, resolved here against the
            # registry's own identities: an exact canonical ID or name (a
            # maintained label or alias next), plus every row whose name,
            # aliases or labels carry most of the phrase's registry-weighted
            # words. Population fit orders them, so a task the case needs
            # resolves to the variant listed for this patient's conditions
            # before another population's (RG-1).
            phrases = TaskPhraseIndex([row.identity_words() for row in index_rows])
            by_identity = {row.exercise_id: position for position, row in enumerate(index_rows)}
            by_name: dict[str, list[int]] = {}
            by_label: dict[str, list[int]] = {}
            for position, row in enumerate(index_rows):
                key = _registry_name_key(row.canonical_name)
                if key:
                    by_name.setdefault(key, []).append(position)
                for term in row.labels:
                    key = _registry_name_key(term)
                    if key:
                        by_label.setdefault(key, []).append(position)
            # TASK RELEVANCE: the share of the case's task phrases that a row's
            # own identity words carry, summed over the phrases. A stroke row
            # named for walking outranks one named for writing when the case
            # asked for gait practice, whatever its exercise_id.
            task_share = [0.0] * len(index_rows)
            functional_positions: list[list[int]] = []
            exact_positions: set[int] = set()
            for target in functional_targets or ():
                text = str(target).strip()
                key = _registry_name_key(text)
                exact = (
                    [by_identity[text]] if text in by_identity
                    else by_name.get(key) or by_label.get(key) or []
                )
                shares = phrases.shares(text) if key else {}
                for position, share in shares.items():
                    task_share[position] += share
                # A phrase's other matches are offered only as variants for
                # THIS case: rows listing one of its condition terms or
                # belonging to a specialty it named. Rows fitting neither
                # are not this patient's variant of the task.
                covered = {
                    p: share for p, share in shares.items()
                    if share >= TASK_PHRASE_COVERAGE and condition_hits[p] > 0
                }
                for position in exact:
                    covered[position] = 1.0
                exact_set = set(exact)
                exact_positions.update(exact_set)
                # An explicit maintained identity keeps its coverage slot; the
                # population-ranked variants follow it in the same bucket.
                ranked = sorted(
                    covered,
                    key=lambda p: (p not in exact_set, -condition_hits[p], -covered[p], p),
                )
                # A phrase names one task: a few of its best-ranked rows, not
                # every variant, so one task cannot crowd out the case's other
                # needs (same budget rule as _COMORBIDITY_FALLBACK_ROWS).
                functional_positions.append(ranked[: max(len(exact_set), _TASK_PHRASE_ROWS)])

            region_targets = [str(r).upper() for r in (body_regions or ()) if str(r).strip()]

            def relevance(position: int) -> float:
                region = index_rows[position].body_region.upper()
                named = bool(region) and _region_rank(region, region_targets) < len(region_targets)
                return condition_hits[position] + task_share[position] + (1 if named else 0)

            # RANK EACH DIAGNOSTIC BUCKET FOR THE CASE. The row whose PRIMARY
            # listed indication is the term comes first (3b9c1d8c), then the
            # row that serves more of this case's terms, regions and task
            # phrases, then the stable registry order.
            region_of = {row.exercise_id: row.body_region for row in index_rows}
            diagnostic_buckets: list[list[str]] = []
            for k in range(len(keywords)):
                ordered: list[str] = []
                # Equally ranked rows are spread across body regions, in the
                # order Call 1 named them; the spread never lifts a row above
                # a better-ranked one (it moved NEURO_OVERGROUND_GAIT_001 from
                # 102 to 185 of 327 when every rank was equal).
                for _, tier in groupby(
                    sorted(buckets[k], key=lambda p, k=k: (specificity.get((k, p), 99), -relevance(p), p)),
                    key=lambda p, k=k: (specificity.get((k, p), 99), relevance(p)),
                ):
                    ordered.extend(_spread_by_region(
                        [index_rows[p].exercise_id for p in tier], region_of, body_regions or ()
                    ))
                if requested and k in missing:
                    # Coverage for the comorbidity, not an equal share of the
                    # pool: the named specialties' conditions keep the bulk.
                    ordered = ordered[:_COMORBIDITY_FALLBACK_ROWS]
                diagnostic_buckets.append(ordered)
            functional_buckets = [
                [index_rows[p].exercise_id for p in bucket] for bucket in functional_positions
            ]

            # Interleave target families during coverage, before spare fill.
            # Neither arbitrarily many functional picks nor broad diagnostic
            # buckets can consume every slot before the other family is seen.
            # Caller order is preserved within each family; overlap costs no
            # extra slot. Unserved targets remain explicit in diagnostics.
            buckets_in_order: list[list[str]] = []
            for index in range(max(len(functional_buckets), len(diagnostic_buckets))):
                if index < len(functional_buckets):
                    buckets_in_order.append(functional_buckets[index])
                if index < len(diagnostic_buckets):
                    buckets_in_order.append(diagnostic_buckets[index])
            selected: list[str] = []
            seen: set[str] = set()

            # ONE SLOT PER EXERCISE NAME (RG-10). The registry lists the same
            # exercise under several specialties (48 name groups, 101 rows in
            # the reviewed source: "Diaphragmatic Breathing" for cardiac,
            # pulmonary and neuro populations). Each variant used to take its
            # own slot, so a pool could hold the same-named exercise two or
            # three times and the author could not tell them apart. A name
            # now holds one slot: the variant that serves this case best (an
            # exact identity the case named first, then the case ranking).
            def name_key(identifier: str) -> str:
                return _registry_name_key(index_rows[by_identity[identifier]].canonical_name) or identifier

            def fit(identifier: str) -> tuple[bool, float]:
                position = by_identity[identifier]
                return (position in exact_positions, relevance(position))

            offered_by_name: dict[str, str] = {}
            # Same-name rows that lost their slot to the variant offered (RC-031:
            # another population's variant is disclosed, never silently dropped).
            collapsed: dict[str, set[str]] = {}

            def admit(identifier: str) -> None:
                seen.add(identifier)
                key = name_key(identifier)
                current = offered_by_name.get(key)
                if current is None:
                    selected.append(identifier)
                    offered_by_name[key] = identifier
                elif fit(identifier) > fit(current):
                    selected[selected.index(current)] = identifier
                    offered_by_name[key] = identifier
                    collapsed.setdefault(key, set()).add(current)
                elif identifier != current:
                    collapsed.setdefault(key, set()).add(identifier)

            # Cover each still-uncovered target in caller order. A shared row
            # covers multiple targets without consuming redundant slots.
            for bucket in buckets_in_order:
                if len(selected) >= limit:
                    break
                if not seen.intersection(bucket) and bucket:
                    admit(bucket[0])
            positions = [0] * len(buckets_in_order)
            while len(selected) < limit:
                added = False
                for index, bucket in enumerate(buckets_in_order):
                    while positions[index] < len(bucket) and bucket[positions[index]] in seen:
                        positions[index] += 1
                    if positions[index] < len(bucket):
                        admit(bucket[positions[index]])
                        added = True
                        if len(selected) >= limit:
                            break
                if not added:
                    break

            # Tier 2 — body-region fallback, from what LAYER 1 SAID this case
            # is about, ranked for the case like every bucket. With no region
            # named there is no region filter (no diagnosis → anatomy table).
            regions = list(body_regions or ())
            if regions and len(selected) < limit:
                fallback = sorted(
                    (
                        p for p in in_scope
                        if index_rows[p].body_region in regions
                        and index_rows[p].exercise_id not in seen
                    ),
                    key=lambda p: (-relevance(p), p),
                )
                for p in fallback:
                    if len(selected) >= limit:
                        break
                    admit(index_rows[p].exercise_id)

            # There is deliberately no third tier.
            #
            # A "generic specialty fill — last resort" used to top the pool up
            # with the highest-scoring rows in the table: a total-laryngectomy
            # case came back with seated knee extension, straight leg raise,
            # mini squat, pendulum swing, scapular retraction and pelvic tilt.
            # The caller decides whether external evidence is REQUIRED with
            # `exercise_required = not pool`; a pool that is never empty made
            # that and the fail-closed path unreachable. The registry is a
            # source of candidates, not a claim of coverage.
            result: list[ExerciseLibrary] = []
            rows_started = time.monotonic()
            if selected:
                by_id = {
                    row.exercise_id: row
                    for row in self._db.query(ExerciseLibrary)
                    .filter(
                        *ExerciseLibrary.offerable(),
                        ExerciseLibrary.exercise_id.in_(selected),
                    )
                    .all()
                }
                result = [by_id[i] for i in selected[:limit] if i in by_id]
            # The selected rows' instructions and media arrive in this one read.
            timings["rows_read_ms"] = round((time.monotonic() - rows_started) * 1000, 1)
            offered = {row.exercise_id for row in result}
            names_by_id = {row.exercise_id: row.canonical_name for row in index_rows}
            functional_audit.update(functional_target_observations(
                [[(i, names_by_id[i]) for i in bucket] for bucket in functional_buckets], offered
            ))
            functional_audit["scope"] = "active_registry_task_phrase_snapshot"
            functional_audit["same_name_variants_not_offered"] = [
                {"offered": offered_by_name[key], "not_offered": sorted(others - {offered_by_name[key]})}
                for key, others in sorted(collapsed.items())
                if offered_by_name.get(key) in offered
            ]
            identity = self.identity_report()
            functional_audit["registry_identity_withheld"] = [g.as_dict() for g in identity.withheld]
            functional_audit["diagnostic_scope"] = "expanded_condition_keywords_in_request_order"
            functional_audit["diagnostic_targets"] = functional_target_observations(
                [[(i, names_by_id[i]) for i in bucket] for bucket in diagnostic_buckets],
                offered,
                include_names=False,
            )["targets"]
            return result

        def _pool() -> RegistryPool:
            rows = [_row_to_registry(row) for row in _query()]
            if timings:
                functional_audit["registry_read"] = _registry_read_metrics(rows, timings)
                logger.info(
                    "registry_pool_read %s",
                    json.dumps(functional_audit["registry_read"], sort_keys=True, separators=(",", ":")),
                )
            return RegistryPool(rows, functional_targeting=functional_audit)

        return await self._read(_pool)

    async def lookup_assets(self, requests):
        from .asset_discovery import lookup_assets_with_internal_first, shared_video_candidates
        from .public_asset_discovery import PublicAssetDiscovery
        async def internal_read(items):
            return await self._read(lambda: shared_video_candidates(self._db, items))
        return await lookup_assets_with_internal_first(
            requests, internal_read=internal_read,
            external=PublicAssetDiscovery(permission_use=self._permission_use),
        )

    async def authorize_asset_receipts(self, receipts):
        from .public_asset_discovery import PublicAssetDiscovery
        # Shared registry candidates have their separate clinical review and
        # binding path. This boundary validates externally fetched responses.
        external = [row for row in receipts if row.source != "shared_internal_media"]
        await PublicAssetDiscovery(permission_use=self._permission_use).authorize_asset_receipts(external)

    async def vocabulary(self) -> RegistryVocabulary:
        """The distinct index terms the active registry actually uses.

        Read from the table so it cannot drift from the content, and so a
        registry that grows a new specialty becomes targetable without a code
        change.

        CANONICAL NAMES ARE NOT VOCABULARY (RG-4). The full list of 2,424
        exercise names (85.6 KB, about 20k tokens) went to Call 1, which
        copied exact names with no population attached and picked other
        populations' variants (staging cb795dc4, 84b2265e, 121cdb3c). Call 1
        now names the TASK; `pool_for` resolves the phrase against the
        registry's own identities and ranks the variants for the case.
        """

        def _query() -> RegistryVocabulary:
            index_rows = self._index()

            def _distinct(values) -> tuple[str, ...]:
                return tuple(sorted({str(v).strip() for v in values if v is not None and str(v).strip()}))

            return RegistryVocabulary(
                specialties=_distinct(row.specialty for row in index_rows),
                body_systems=_distinct(row.body_system for row in index_rows),
                body_regions=_distinct(row.body_region for row in index_rows),
                # Preserve the registry's complete condition identifiers. Free
                # clinical prose cannot name abbreviations or alternate terms
                # it was never shown; broad token matching is not a safe substitute.
                conditions=self._condition_terms(),
            )

        return await self._read(_query)

    async def rows_for(self, exercise_ids: list[str]) -> dict[str, RegistryExercise]:
        """The full offerable rows of exactly these ids, one read (SPEC-ORCHESTRATOR).

        Only the retrieved candidates are loaded; the registry never is.
        """
        wanted = list(dict.fromkeys(str(i) for i in exercise_ids if i))
        if not wanted:
            return {}

        def _query() -> dict[str, RegistryExercise]:
            withheld = self._withheld()
            found = (
                self._db.query(ExerciseLibrary)
                .filter(ExerciseLibrary.exercise_id.in_(wanted), *ExerciseLibrary.offerable())
                .all()
            )
            return {row.exercise_id: _row_to_registry(row) for row in found if row.exercise_id not in withheld}

        return await self._read(_query)

    def _registry_retrieval(self, top_k: int) -> tuple[Any, str | None]:
        """The job's one RegistryRetrievalService, built on first use.

        Rows from this job's session (SqlRegistryRowSource), stored vectors
        from RegistryVectorStore, and the configured embedding provider. A
        provider that cannot be built leaves the service lexical-only, and the
        reason travels in the audit (generate broadly, warn precisely).
        """
        cached = getattr(self, "_retrieval_service", None)
        if cached is not None and cached[0] == top_k:
            return cached[1], cached[2]
        from app.features.plan_generation.infrastructure.registry_retrieval import (
            RegistryRetrievalService,
        )
        from app.features.plan_generation.infrastructure.registry_search_document import (
            SqlRegistryRowSource,
        )
        from app.features.plan_generation.infrastructure.registry_vector_store import (
            RegistryVectorStore,
        )

        provider_state: str | None = None
        embedder = None
        vectors = None
        try:
            from app.features.plan_generation.infrastructure.embedding_provider import (
                build_embedding_provider,
            )

            embedder = build_embedding_provider()
            vectors = RegistryVectorStore()
        except Exception as exc:  # noqa: BLE001 - lexical-only, disclosed in the audit
            provider_state = f"unavailable:{type(exc).__name__}"
            logger.warning("registry_retrieval_embedding_provider_unavailable reason=%s", type(exc).__name__)
        service = RegistryRetrievalService(
            rows=SqlRegistryRowSource(self._db, identity=self.identity_report),
            vectors=vectors, embedder=embedder, top_k=top_k,
        )
        self._retrieval_service = (top_k, service, provider_state)
        return service, provider_state

    async def registry_by_need(
        self, *, needs: list[dict[str, Any]], plan_language: str | None, top_k: int,
        condition_keywords: list[str] | tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Call 1's retrieval needs answered from the whole registry, candidates per need,
        ordered by the rows' recorded fit to this patient's condition keys (REG-1)."""
        from app.features.plan_generation.infrastructure.registry_retrieval import (
            retrieve_registry_by_need,
        )

        service, provider_state = self._registry_retrieval(top_k)
        return await retrieve_registry_by_need(
            service,
            needs,
            plan_language=plan_language,
            load_rows=self.rows_for,
            provider_state=provider_state,
            identity=self.identity_report,
            condition_keywords=condition_keywords,
        )

    async def get(self, *, exercise_id: str) -> RegistryExercise | None:
        def _query() -> RegistryExercise | None:
            if exercise_id in self._withheld():
                return None
            row = (
                self._db.query(ExerciseLibrary)
                .filter(
                    ExerciseLibrary.exercise_id == exercise_id,
                    *ExerciseLibrary.offerable(),
                )
                .first()
            )
            return _row_to_registry(row) if row else None

        return await self._read(_query)

            # Non-fatal: a logging failure must not abort plan generation.


def _registry_read_metrics(rows: list[RegistryExercise], timings: dict[str, Any]) -> dict[str, Any]:
    """Counts and timings of one pool read (OB-3, ER-M2, OM-104, OM-105).

    How long the index and the selected rows (with their instructions and
    media) took, how many offered rows carry a stored instruction in each plan
    language (the reviewed text the binder reuses instead of authored prose),
    and how many carry a reviewed video or only a candidate awaiting content
    review. Identifiers and counts only: no case text, no exercise name. It is
    written to the job record (purgeable) AND to the application log line
    `registry_pool_read`, which outlives the job row.
    """
    from app.core.exercise_locale import stored_instruction

    return {
        **timings,
        "offered": len(rows),
        "offered_with_stored_instruction": {
            language: sum(1 for row in rows if stored_instruction(row.instructions, language))
            for language in ("en", "ru", "uz", "uz-cyrl")
        },
        "offered_with_reviewed_video": sum(1 for row in rows if row.has_verified_video),
        "offered_with_candidate_video": sum(1 for row in rows if row.video_review_candidate_url),
    }


# There is no stopword list here. A curated list of "non-condition" words
# (chronic, acute, bilateral, therapy, rehabilitation, strengthening, ...) used
# to decide which case words could reach the registry and which words formed an
# acronym: clinical vocabulary written in code. Admission now asks the registry
# itself (see `_expand_condition_keywords`).


def _registry_name_key(value: str) -> str:
    """Normalize identity formatting only, never drop any word or qualifier."""
    return registry_name_key(value)


def _expand_condition_keywords(
    case_keywords: list[str],
    *,
    registry_conditions: tuple[str, ...] = (),
    registry_names: tuple[str, ...] = (),
    registry_tokens: frozenset[str] | None = None,
) -> list[str]:
    """Clinical terms, passed to the registry's own vocabulary.

    THE REGISTRY'S CONDITION VOCABULARY IS THE ONLY CLINICAL ASSET HERE. A term
    reaches the registry's own `applicable_conditions`, names and body systems
    by whole-token matching, so any field the registry covers is reachable
    without a per-field keyword table. Layer 1 emits
    `registry_targeting.condition_keywords` for this patient.

    ADMISSION IS DECIDED BY THE REGISTRY, NOT BY A WORD LIST. With the active
    registry supplied (`registry_conditions`, `registry_tokens`), a free term
    is admitted only when every word is one the registry's own match fields
    (listed conditions, identifiers, names, specialties, body systems) use:
    otherwise whole-token matching cannot reach any row and the term would
    only add an empty target. Narrative words ("patient", "history") fail this
    because no registry row uses them, not because a list names them. Generic
    words the registry does use form ordinary buckets, ordered by the case
    ranking like every other. A three-plus-
    word term's initials are admitted only when the registry itself uses
    them as a token (staging f877d26c: "traumatic brain injury" -> `tbi`, the
    46 NEURO_BRAIN_* rows' key). Without a registry, only the grammar applies
    and no initials are derived.

    Four characters, not five: a clinician writes knee, hand, gait, neck, and
    with no synonym table standing in for them those words have to reach the
    registry themselves. Below four the filter admits more noise than signal.
    """
    out: list[str] = []
    seen: set[str] = set()
    owned = {" ".join(re.split(r"[\s_-]+", registry_text_form(term).strip())) for term in registry_conditions}
    owned_names = {_registry_name_key(name) for name in registry_names}
    for raw in case_keywords:
        # Only a complete maintained identity can authorize punctuation-rich
        # input. Free-text wildcard/noise admission retains its old grammar.
        name_key = _registry_name_key(raw)
        if name_key in owned_names and not any(mark in raw for mark in ("%", "*", ";")):
            if name_key not in seen:
                out.append(name_key)
                seen.add(name_key)
            continue
        raw_term = registry_text_form(raw).strip().strip(".,;:()[]/\u02bb\"")
        if not re.fullmatch(r"[^\W_]+(?:[\s_-]+[^\W_]+)*", raw_term):
            continue
        token = " ".join(re.split(r"[\s_-]+", raw_term))
        # isalpha() silently rejected every compound registry key, including
        # stroke_ischemic (327 production rows) and congenital_heart_disease
        # (213 rows). Digits are valid inside named conditions; a bare number
        # and SQL wildcard characters still have no query meaning here.
        #
        # What separates 'type 2 diabetes' and 'covid 19' from 'hba1c' is not
        # whether digits appear but WHERE: a condition name carries them as
        # their own word, while a lab/measurement code mixes letters and
        # digits inside one word. So every word must be wholly alphabetic or
        # wholly numeric, and at least one must be a real word.
        words = token.split()
        grammatical = (
            len(token) >= 4
            and any(word.isalpha() for word in words)
            and all(word.isalpha() or word.isdigit() for word in words)
        )
        if registry_tokens is not None and grammatical:
            grammatical = all(word in registry_tokens for word in words)
        if token in owned or grammatical:
            if token not in seen:
                out.append(token)
                seen.add(token)
        alphabetic = [word for word in words if word.isalpha()]
        if registry_tokens is not None and len(alphabetic) >= 3 and len(alphabetic) == len(words):
            acronym = "".join(word[0] for word in alphabetic)
            if acronym in registry_tokens and acronym not in seen:
                out.append(acronym)
                seen.add(acronym)
    return out


def _row_to_registry(row: ExerciseLibrary) -> RegistryExercise:
    display = row.display_name if isinstance(row.display_name, dict) else {}

    def _string_list(value: object) -> list[str]:
        if isinstance(value, (list, tuple, set)):
            return [str(item) for item in value if str(item).strip()]
        return []

    # NOT RECORDED IS NOT "NONE" (audit 2026-10-06, P6). NULL became [] here and
    # a null element became the text "None", so the author and the verifier saw a
    # row nobody filled in exactly like a row listing no contraindication, and
    # 100 staging rows' placeholder ["None"] as a stated fact. None now means not
    # recorded and travels as such (domain/registry_recording.py).
    from app.features.plan_generation.domain.registry_recording import recorded_entries

    contraindications = recorded_entries(row.contraindications)
    precautions = recorded_entries(row.precautions)
    # Use the SHARED helper, not a local copy of the gate. This module used to
    # compute `bool(row.video_url) and row.video_status == "verified"` itself and
    # hand back `row.video_url` straight off the column. That skipped
    # _playable_video_url(), so the SAS query in VIDEO_URL_QUERY was never
    # appended and generated plans shipped BARE blob URLs.
    #
    # Observed live 2026-07-25: the same exercise returned a working URL from
    # /api/exercises/library/{id} (HTTP 200, 6,131,224 bytes) and a 409 inside a
    # generated plan, while the plan still claimed has_video: true. A confident
    # dead link is worse than no link -- it is the PIPE-06 failure re-appearing
    # on a second code path because the gate had two implementations.
    from app.core.registry_media_authority import (
        registry_media_candidate_url,
        registry_media_review,
    )
    media_review = registry_media_review(row)
    playable = _playable_video_url(row.video_url, row.video_status) if media_review else None
    has_video = playable is not None
    from app.features.plan_generation.domain.dose_applicability import normalize_hold_seconds

    # Registry imports historically encode “no hold” as 0/"0". Keep that
    # sentinel out of author/verifier context without mutating the stored row
    # or changing meaningful zero rest/pain instructions.
    dosage_ranges = dict(row.dosage_ranges) if isinstance(row.dosage_ranges, dict) else None
    if dosage_ranges is not None and "hold_seconds" in dosage_ranges:
        dosage_ranges["hold_seconds"] = normalize_hold_seconds(dosage_ranges["hold_seconds"])
    exercise = RegistryExercise(
        video_status=(str(row.video_status).strip() if row.video_status else None),
        # Only a watchable, unrejected registry file is offered for preview;
        # a dead or rejected address is not "awaiting review".
        video_review_candidate_url=registry_media_candidate_url(row),
        video_content_review=media_review,
        exercise_id=row.exercise_id,
        canonical_name=row.canonical_name,
        display_name_uz=display.get("uz") if display else None,
        display_name_ru=display.get("ru") if display else None,
        display_name_en=display.get("en") if display else None,
        # AUTHORED Uzbek Latin and Uzbek Cyrillic, carried separately.
        #
        # This mapping read only the legacy `uz` alias and discarded both
        # `uz-Latn` and `uz-Cyrl`, which the registry authors for every row. The
        # Cyrillic plan then TRANSLITERATED the Latin name instead of using the
        # authored translation — and transliteration is not translation.
        # Measured against production 2026-08-31: 2461/2461 rows have an
        # authored uz-Cyrl, and the transliterated value differed from it for
        # 744 of them, e.g. ANKLE_CALF_RAISE_001 rendered "Товонни котариш"
        # against the authored "Товонни кўтариш", and CR_STERN_HAND_CLASP_001
        # "Қоллар бирлаштирилган котариш" against "Қўлларни бирлаштириб
        # кўтариш". 32 rows also have `uz` disagreeing with `uz-Latn`, so the
        # legacy alias is not a safe substitute for either.
        display_name_uz_latn=display.get("uz-Latn") if display else None,
        display_name_uz_cyrl=display.get("uz-Cyrl") if display else None,
        specialty=row.specialty,
        body_region=row.body_region,
        category=row.category,
        default_sets=row.default_sets,
        default_reps=row.default_reps,
        contraindications=contraindications,
        has_verified_video=has_video,
        video_url=playable,
        dosage_ranges=dosage_ranges,
        precautions=precautions,
        evidence_source=(row.evidence_source or None),
        evidence_level=(row.evidence_level or None),
        aliases=_string_list(row.aliases),
        body_system=row.body_system,
        subcategory=row.subcategory,
        allowed_phases=_string_list(row.allowed_phases),
        applicable_conditions=_string_list(row.applicable_conditions),
        safety_level=row.safety_level,
        default_hold=normalize_hold_seconds(row.default_hold),
        default_frequency=row.default_frequency,
        progression_criteria=row.progression_criteria,
        supervision_level=row.supervision_level,
        equipment_needed=_string_list(row.equipment_needed),
        exercise_tags=_string_list(row.exercise_tags),
        evidence_pmids=_string_list(row.evidence_pmids),
        icf_codes=_string_list(row.icf_codes),
        instructions=dict(row.instructions or {}),
        difficulty_rank=row.difficulty_rank,
        registry_version=getattr(row, "version", None),
    )
    content = asdict(exercise)
    content.pop("registry_content_sha256")
    # Transport signatures expire independently of clinical registry content.
    # Hash the stored canonical address, not the generated access URL.
    content["video_url"] = row.video_url
    content.pop("video_review_candidate_url")
    digest = hashlib.sha256(json.dumps(
        content, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")).hexdigest()
    return replace(exercise, registry_content_sha256=digest)
