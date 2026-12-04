"""SQL implementation of ExerciseRepo.

Reads from `exercise_library`. Writes AI-suggested exercise candidates to
`ai_suggested_exercises` for admin review.
"""

from __future__ import annotations

import logging
import hashlib
import json
from dataclasses import asdict, replace
import re
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from app.core.db_thread import db_in_thread
from app.features.plan_generation.application.ports import (
    RegistryVocabulary,
    AiSuggestedExerciseLog,
    ExerciseRepo,
    RegistryExercise,
    RegistryPool,
)
from app.features.plan_generation.application.registry_targeting import (
    registry_name_key,
    functional_target_observations,
)
from app.models.exercise_library import ExerciseLibrary, _playable_video_url
from app.models.plan_generation_job import AiSuggestedExercise

logger = logging.getLogger(__name__)



# Rows a condition found only outside the named specialties may add to the pool.
_COMORBIDITY_FALLBACK_ROWS = 4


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
    def __init__(self, db: Session):
        self._db = db

    def _condition_terms(self) -> tuple[str, ...]:
        """Exact active registry identifiers, read inside the caller's transaction."""
        return tuple(sorted({
            term.strip()
            for (values,) in self._db.query(ExerciseLibrary.applicable_conditions)
            .filter(ExerciseLibrary.is_active.is_(True)).all()
            for term in (values if isinstance(values, list) else [values])
            if isinstance(term, str) and term.strip()
        }))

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
        limit: int = 50,
    ) -> list[RegistryExercise]:
        """Build a bounded candidate pool with shared target coverage.

        Priority tiers, each filling the remaining budget:
          1. Whole-token matches within one registry term, with ordered target
             coverage before spare capacity is distributed across matches.
          2. `body_region`-targeted — anatomical fallback.

        Both key on the supplied targeting. An empty list means these selectors
        found no candidate, not that the catalogue contains no suitable task.
        Nothing unrelated fills the remainder. See the removed tier 3 below.

        Without tier 1 the LLM received an off-region pool and invented every
        exercise (each then logged as ai_suggested), which is the failure this
        replaces.
        """

        functional_audit: dict[str, Any] = {}

        def _query() -> list[ExerciseLibrary]:
            if limit <= 0:
                return []
            base = self._db.query(ExerciseLibrary).filter(ExerciseLibrary.is_active.is_(True))
            unfiltered = base
            if specialties:
                base = base.filter(ExerciseLibrary.specialty.in_(specialties))

            # CLINICAL ORDERING ONLY. `video_status.desc()` used to be the
            # FIRST key here, which made media availability decide which
            # exercises the LLM was even allowed to see.
            #
            # Proven against the live registry (2026-09-01), specialty
            # 'cardiac', 328 active rows, pool limit 50:
            #
            #     top-50 under the old ordering : verified 50  (100%)
            #     top-50 under clinical ordering: verified 39, unavailable 6,
            #                                     placeholder 5
            #     clinically-ranked exercises displaced by video status: 11/50
            #
            # 145 of 328 clinically active cardiac exercises were unreachable
            # for selection because no one had filmed them. Worse, the sort was
            # lexical over a String(20), so the order was
            # verified > unavailable > placeholder > not_required — putting the
            # class that DELIBERATELY needs no demonstration (education,
            # breathing, pacing, ADL) dead last, below dead URLs.
            #
            # Evidence answers "why is this appropriate?"; the registry answers
            # "what controlled exercise exists?"; video only answers "how do I
            # perform it?". Video must never answer the first two.
            order_by = (
                ExerciseLibrary.quality_score.desc().nullslast(),
                ExerciseLibrary.difficulty_rank.asc().nullslast(),
                # Equivalent clinical ranks must not change with a query plan
                # or physical row order (four-case replay, 2026-09-09).
                ExerciseLibrary.exercise_id.asc(),
            )

            targeted: list[ExerciseLibrary] = []
            seen: set[str] = set()

            def searchable(column):
                # Condition keys use underscores; authored questions often use
                # spaces. Compare the same separators in one query, preserving
                # the complete registry term instead of creating extra searches.
                return sa.func.replace(
                    sa.func.replace(sa.cast(column, sa.Text), "_", " "), "-", " "
                )

            def _absorb(rows: list[ExerciseLibrary]) -> None:
                for row in rows:
                    if row.exercise_id in seen:
                        continue
                    targeted.append(row)
                    seen.add(row.exercise_id)
                    if len(targeted) >= limit:
                        break

            # Candidate availability, not clinical suitability: all query tokens
            # must occur within ONE registry condition/name/identifier field.
            # SQL is a conservative prefilter; Python rejects cross-entry and
            # substring matches without introducing disease synonyms.
            # One maintained index read supplies exact-name authority and
            # functional identity lookup without a clinical synonym table.
            index_rows = (
                self._db.query(
                    ExerciseLibrary.exercise_id,
                    ExerciseLibrary.canonical_name,
                    ExerciseLibrary.applicable_conditions,
                    ExerciseLibrary.quality_score,
                    ExerciseLibrary.difficulty_rank,
                    ExerciseLibrary.specialty,
                )
                .filter(ExerciseLibrary.is_active.is_(True))
                .order_by(*order_by)
                .all()
            )
            owned_names = tuple(row.canonical_name for row in index_rows)
            owned_conditions = tuple(
                sorted(
                    {
                        value.strip()
                        for row in index_rows
                        for value in (
                            row.applicable_conditions
                            if isinstance(row.applicable_conditions, list)
                            else [row.applicable_conditions]
                        )
                        if isinstance(value, str) and value.strip()
                    }
                )
            )
            keywords = _expand_condition_keywords(
                condition_keywords,
                registry_conditions=owned_conditions,
                registry_names=owned_names,
            )
            # Explicit functional names are retrieval intents, not prescriptions.
            # Return their clinical details to the author to judge fit. Never
            # attach these identities to a plan automatically.
            by_name: dict[str, list[tuple[str, str]]] = {}
            # The named specialty disambiguates maintained variants, without
            # asserting that either variant is suitable for this patient.
            for row in sorted(index_rows, key=lambda row: bool(specialties) and row.specialty not in specialties):
                key = _registry_name_key(row.canonical_name)
                if key:
                    by_name.setdefault(key, []).append((row.exercise_id, row.canonical_name))
            # Exact canonical IDs precede names. Reuse the same active-index
            # snapshot: no additional query, model call or inferred identity.
            # IDs are compared exactly; name normalization is only a fallback.
            by_identity = {
                row.exercise_id: [(row.exercise_id, row.canonical_name)]
                for row in index_rows
            }
            functional_matches = [
                by_identity.get(str(name).strip()) or by_name.get(_registry_name_key(name), [])
                for name in (functional_targets or ())
            ]
            # A maintained translated label/alias is an identity owned by the
            # same registry row, not a clinical synonym inferred by a model.
            # Canonical matches remain authoritative and take no extra read.
            # Only unresolved intents inspect these smaller identity fields;
            # instructions, media and the complete clinical rows stay bounded.
            unresolved = {
                _registry_name_key(name)
                for name, matches in zip(functional_targets or (), functional_matches)
                if not matches and _registry_name_key(name)
            }
            localized_matches: dict[str, list[tuple[str, str]]] = {}
            if unresolved:
                owned_terms = {
                    row.exercise_id: (row.aliases, row.display_name)
                    for row in self._db.query(
                        ExerciseLibrary.exercise_id,
                        ExerciseLibrary.aliases,
                        ExerciseLibrary.display_name,
                    ).filter(ExerciseLibrary.is_active.is_(True)).all()
                }
                for row in sorted(index_rows, key=lambda row: bool(specialties) and row.specialty not in specialties):
                    aliases, localized = owned_terms.get(row.exercise_id, (None, None))
                    terms = [*(aliases if isinstance(aliases, list) else []),
                             *(localized.values() if isinstance(localized, dict) else [])]
                    keys = {_registry_name_key(term) for term in terms if isinstance(term, str)}
                    for key in keys & unresolved:
                        localized_matches.setdefault(key, []).append((row.exercise_id, row.canonical_name))
                functional_matches = [
                    matches or localized_matches.get(_registry_name_key(name), [])
                    for name, matches in zip(functional_targets or (), functional_matches)
                ]
            functional_buckets = [[identifier for identifier, _ in bucket] for bucket in functional_matches]
            buckets: list[list[str]] = [[] for _ in keywords]
            region_of: dict[str, str] = {}
            specificity: dict[tuple[int, str], int] = {}
            columns = (
                ExerciseLibrary.exercise_id,
                ExerciseLibrary.canonical_name,
                ExerciseLibrary.applicable_conditions,
                ExerciseLibrary.specialty,
                ExerciseLibrary.body_system,
            )

            def scan(query_base, indexes: list[int]) -> None:
                for offset in range(0, len(indexes), 16):
                    batch = indexes[offset : offset + 16]
                    token_sets = [set(keywords[k].split()) for k in batch]
                    matches = [
                        sa.or_(
                            *[
                                sa.and_(
                                    *[
                                        searchable(column).ilike(f"%{token}%")
                                        for token in sorted(tokens)
                                    ]
                                )
                                for column in columns
                            ]
                        )
                        for tokens in token_sets
                    ]
                    # Fetch matching index fields only; selected full clinical rows
                    # are loaded once, bounded by the caller's pool limit.
                    rows = (
                        query_base.with_entities(*columns, ExerciseLibrary.body_region)
                        .filter(sa.or_(*matches))
                        .order_by(*order_by)
                        .all()
                    )
                    for row in rows:
                        conditions = row.applicable_conditions
                        identity = [row.exercise_id, row.canonical_name, row.specialty, row.body_system]
                        if isinstance(conditions, list):
                            listed = [value for value in conditions if isinstance(value, str)]
                        elif isinstance(conditions, str):
                            listed = [conditions]
                        else:
                            listed = []
                        # Specificity = where the condition sits in the row's listed
                        # indications (registries list the primary one first); a
                        # match on the row's own identity alone ranks with the first.
                        identity_tokens = [
                            set(re.findall(r"[^\W_]+", term.lower())) for term in identity if term
                        ]
                        listed_tokens = [set(re.findall(r"[^\W_]+", term.lower())) for term in listed]
                        for position, tokens in enumerate(token_sets):
                            in_list = [n for n, available in enumerate(listed_tokens) if tokens <= available]
                            if in_list or any(tokens <= available for available in identity_tokens):
                                k = batch[position]
                                buckets[k].append(row.exercise_id)
                                specificity[(k, row.exercise_id)] = min(in_list) if in_list else 0
                                region_of[row.exercise_id] = str(row.body_region or "")

            # Candidate availability, not clinical suitability: all query tokens
            # must occur within ONE registry condition/name/identifier field.
            # SQL is a conservative prefilter; Python rejects cross-entry and
            # substring matches without introducing disease synonyms.
            scan(base, list(range(len(keywords))))
            # A named condition with no row inside the chosen specialties is
            # searched across the whole registry, for that condition only.
            # Staging 2026-09-29 (job 3b9c1d8c): a stroke patient's knee
            # osteoarthritis matched 0 rows because Call 1 listed neuro/renal
            # specialties but not msk, so every knee exercise was unreachable.
            # Most specific first: the row whose PRIMARY listed indication is the
            # condition before one that lists it further down (stable, so the
            # clinical/id order settles ties and a row covering several targets
            # still takes one slot). Staging 2026-09-29: for knee
            # osteoarthritis, ACL_BIKE_001 (listed 3rd of 4) outranked
            # OA_AEROBIC_WALKING_001 (listed 1st) on the id tiebreak alone.
            def by_specificity() -> None:
                for k, bucket in enumerate(buckets):
                    bucket.sort(key=lambda identifier, k=k: specificity.get((k, identifier), 99))

            by_specificity()
            missing = [k for k, bucket in enumerate(buckets) if not bucket]
            if specialties and missing:
                scan(unfiltered, missing)
                by_specificity()
                # Coverage for the comorbidity, not an equal share of the pool:
                # the named specialties' conditions keep the bulk of it.
                for k in missing:
                    buckets[k] = buckets[k][:_COMORBIDITY_FALLBACK_ROWS]
            # Spread a large match across body regions, in the order Call 1
            # named them. With every row at quality 100 and no difficulty rank,
            # the id tiebreak alone gave the same stroke patient the first 33 of
            # 327 matches alphabetically (ACTION_OBS, ADL_*, AQUA_*, CP_HIPPO,
            # FACIAL_PALSY, MS_FES_WALK, NEURO_A*/B*) and nothing past "NEURO_B".
            buckets = [_spread_by_region(bucket, region_of, body_regions or ()) for bucket in buckets]

            # Interleave target families during coverage, before spare fill.
            # Neither arbitrarily many functional picks nor broad diagnostic
            # buckets can consume every slot before the other family is seen.
            # Caller order is preserved within each family; overlap costs no
            # extra slot. Unserved exact targets remain explicit in diagnostics.
            diagnostic_buckets = buckets
            buckets = []
            for index in range(max(len(functional_buckets), len(diagnostic_buckets))):
                if index < len(functional_buckets):
                    buckets.append(functional_buckets[index])
                if index < len(diagnostic_buckets):
                    buckets.append(diagnostic_buckets[index])
            selected: list[str] = []
            # Cover each still-uncovered target in caller order. A shared row
            # covers multiple targets without consuming redundant slots.
            for bucket in buckets:
                if len(selected) >= limit:
                    break
                if not seen.intersection(bucket) and bucket:
                    selected.append(bucket[0])
                    seen.add(bucket[0])
            positions = [0] * len(buckets)
            while len(selected) < limit:
                added = False
                for index, bucket in enumerate(buckets):
                    while positions[index] < len(bucket) and bucket[positions[index]] in seen:
                        positions[index] += 1
                    if positions[index] < len(bucket):
                        identifier = bucket[positions[index]]
                        selected.append(identifier)
                        seen.add(identifier)
                        added = True
                        if len(selected) >= limit:
                            break
                if not added:
                    break
            if selected:
                by_id = {
                    row.exercise_id: row
                    for row in unfiltered.filter(ExerciseLibrary.exercise_id.in_(selected)).all()
                }
                targeted.extend(by_id[identifier] for identifier in selected if identifier in by_id)

            # Tier 2 — body-region fallback, from what LAYER 1 SAID this case is
            # about. It used to fall back to a hardcoded token→body-system table
            # when layer 1 named no region, which is a diagnosis → anatomy
            # mapping written in application code (audit, 2026-09-06). With no
            # region named, there is no region filter and tier 3 does the work
            # against the registry's own vocabulary.
            regions = list(body_regions or ())
            if regions and len(targeted) < limit:
                _absorb(
                    base.filter(ExerciseLibrary.body_region.in_(regions))
                    .filter(ExerciseLibrary.exercise_id.notin_(seen))
                    .order_by(*order_by)
                    .limit(limit - len(targeted))
                    .all()
                )

            # There is deliberately no third tier.
            #
            # There used to be a "generic specialty fill — last resort" that
            # topped the pool up with the highest-scoring rows in the table. With
            # `specialties=[]` — which is what universality required — that meant
            # the WHOLE registry ordered by video_status and quality_score, so a
            # case matching nothing still received a full pool. Executed against
            # Postgres, a total-laryngectomy case came back with:
            #   Seated knee extension, Straight leg raise, Mini squat,
            #   Pendulum swing, Scapular retraction, Pelvic tilt
            # None of which has anything to do with the patient.
            #
            # The harm is not the wasted prompt tokens. The caller decides
            # whether external evidence is REQUIRED with `exercise_required =
            # not pool`, and treats an empty pool as "every exercise is
            # unvetted, the doctor must review". A pool that is never empty made
            # both of those unreachable: the registry silently claimed coverage
            # it did not have, and the fail-closed path never ran.
            #
            # The registry is a source of candidates, not a claim of coverage.
            result = targeted[:limit]
            functional_audit.update(functional_target_observations(
                functional_matches, {row.exercise_id for row in result}
            ))
            names_by_id = {row.exercise_id: row.canonical_name for row in index_rows}
            functional_audit["diagnostic_scope"] = "expanded_condition_keywords_in_request_order"
            functional_audit["diagnostic_targets"] = functional_target_observations(
                [[(identifier, names_by_id[identifier]) for identifier in bucket]
                 for bucket in diagnostic_buckets],
                {row.exercise_id for row in result},
                include_names=False,
            )["targets"]
            return result

        return await self._read(lambda: RegistryPool(
            [_row_to_registry(row) for row in _query()], functional_targeting=functional_audit
        ))

    async def vocabulary(self) -> RegistryVocabulary:
        """The distinct index terms the active registry actually uses.

        Read from the table so it cannot drift from the content, and so a
        registry that grows a new specialty becomes targetable without a code
        change. Canonical names enumerate the active catalogue and therefore
        grow with it; their prompt cost must be measured separately.
        """

        def _query() -> RegistryVocabulary:
            def _distinct(column) -> tuple[str, ...]:
                rows = (
                    self._db.query(column)
                    .filter(ExerciseLibrary.is_active.is_(True), column.isnot(None))
                    .distinct()
                    .all()
                )
                return tuple(sorted({str(r[0]).strip() for r in rows if str(r[0]).strip()}))

            return RegistryVocabulary(
                specialties=_distinct(ExerciseLibrary.specialty),
                body_systems=_distinct(ExerciseLibrary.body_system),
                body_regions=_distinct(ExerciseLibrary.body_region),
                # Preserve the registry's complete condition identifiers. Free
                # clinical prose cannot name abbreviations or alternate terms
                # it was never shown; broad token matching is not a safe substitute.
                conditions=self._condition_terms(),
                functional_targets=_distinct(ExerciseLibrary.canonical_name),
            )

        return await self._read(_query)

    async def get(self, *, exercise_id: str) -> RegistryExercise | None:
        def _query() -> RegistryExercise | None:
            row = (
                self._db.query(ExerciseLibrary)
                .filter(
                    ExerciseLibrary.exercise_id == exercise_id,
                    ExerciseLibrary.is_active.is_(True),
                )
                .first()
            )
            return _row_to_registry(row) if row else None

        return await self._read(_query)

    async def log_ai_suggested(
        self,
        *,
        name: str,
        condition: str,
        doctor_id: int,
        clinic_id: int,
        plan_job_id: str,
    ) -> None:
        # Compatibility wrapper — a single-row log is just a batch of one, so the
        # persistence contract stays coherent (one code path, one commit shape).
        await self.log_ai_suggested_many(
            logs=[
                AiSuggestedExerciseLog(
                    name=name,
                    condition=condition,
                    doctor_id=doctor_id,
                    clinic_id=clinic_id,
                    plan_job_id=plan_job_id,
                )
            ]
        )

    async def log_ai_suggested_many(
        self,
        *,
        logs: list[AiSuggestedExerciseLog],
    ) -> None:
        if not logs:
            return

        def _insert() -> None:
            rows = [
                AiSuggestedExercise(
                    name=log.name[:300],
                    condition=log.condition[:2048] if log.condition else None,
                    doctor_id=log.doctor_id,
                    clinic_id=log.clinic_id,
                    plan_job_id=log.plan_job_id,
                    status="pending_review",
                )
                for log in logs
            ]
            # One add_all + one commit for the whole plan's invented exercises,
            # instead of N separate db_in_thread hops and N commits.
            self._db.add_all(rows)
            self._db.commit()

        try:
            await db_in_thread(_insert)
        except Exception:
            logger.exception("ai_suggested_exercise_log_failed count=%d", len(logs))
            # Non-fatal: a logging failure must not abort plan generation.


# Non-condition case-history vocabulary: demographics, narrative connectives, and
# generic exercise/therapy words that would flood an ILIKE against canonical_name.
# These are dropped from the universal pass-through so only genuine clinical terms
# reach the registry's applicable_conditions. Real condition words (fatigue,
# dyspnea, neuropathy, anemia, …) are deliberately NOT here.
_CONDITION_STOPWORDS: frozenset[str] = frozenset(
    {
        # Function words can occur inside newly admitted multiword phrases.
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "in",
        "on",
        "to",
        "for",
        "by",
        "at",
        "with",
        "from",
        # demographics / narrative
        "patient",
        "female",
        "male",
        "woman",
        "women",
        "years",
        "month",
        "months",
        "weeks",
        "daily",
        "today",
        "history",
        "presents",
        "reports",
        "complains",
        "currently",
        "recently",
        "status",
        "started",
        "ongoing",
        "goals",
        "goal",
        "plan",
        "planning",
        "target",
        "review",
        "assessment",
        "baseline",
        "initial",
        "follow",
        "management",
        "supportive",
        "maintain",
        "maintenance",
        "return",
        "activity",
        "safely",
        "overall",
        "prior",
        "given",
        "noted",
        "showed",
        # generic descriptors
        "stable",
        "chronic",
        "acute",
        "recent",
        "bilateral",
        "right",
        "left",
        "moderate",
        "severe",
        "minimal",
        "significant",
        "progressive",
        "persistent",
        "intermittent",
        "general",
        "functional",
        "function",
        "total",
        "limited",
        "reduced",
        "increased",
        "decreased",
        "improve",
        "improved",
        "tolerance",
        # generic exercise / therapy vocabulary (flood risk vs canonical_name)
        "exercise",
        "exercises",
        "training",
        "program",
        "programme",
        "session",
        "sessions",
        "therapy",
        "therapies",
        "rehabilitation",
        "rehab",
        "conditioning",
        "reconditioning",
        "strengthening",
        "movement",
        "movements",
        "treatment",
        "treatments",
        "protocol",
        "routine",
        "level",
        "levels",
        "phase",
        "phases",
        "tolerated",
        "safe",
        "during",
        "without",
        "before",
        "after",
        "between",
        "including",
        "include",
        "around",
        "while",
        "which",
        "their",
        "there",
    }
)


def _registry_name_key(value: str) -> str:
    """Normalize identity formatting only, never drop any word or qualifier."""
    return registry_name_key(value)


def _expand_condition_keywords(
    case_keywords: list[str],
    *,
    registry_conditions: tuple[str, ...] = (),
    registry_names: tuple[str, ...] = (),
) -> list[str]:
    """Clinical terms, passed to the registry's own vocabulary.

    THE REGISTRY'S CONDITION VOCABULARY IS THE ONLY CLINICAL ASSET HERE. A token
    that looks clinical passes through and ILIKE-matches the registry's own
    `applicable_conditions`, names and body systems, so any field the registry
    covers is reachable — oncology, pulmonary, vestibular, pelvic, whatever was
    loaded — without a per-field keyword table.

    Two curated tables used to sit in front of this: a synonym map and a region
    list that translated case words into body-system codes. They were a
    diagnosis → rehabilitation-target mapping in application code, deciding what
    the model was shown before it judged anything (audit, 2026-09-06). What
    replaces them is layer 1: it emits `registry_targeting.condition_keywords`
    for this patient, and the pipeline passes them here.

    Four characters, not five: a clinician writes knee, hand, gait, neck, and
    with no synonym table standing in for them those words have to reach the
    registry themselves. Below four the filter admits more noise than signal.
    """
    out: list[str] = []
    seen: set[str] = set()
    owned = {" ".join(re.split(r"[\s_-]+", term.lower().strip())) for term in registry_conditions}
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
        raw_term = raw.lower().strip().strip(".,;:()[]/'\"")
        if not re.fullmatch(r"[^\W_]+(?:[\s_-]+[^\W_]+)*", raw_term):
            continue
        token = " ".join(re.split(r"[\s_-]+", raw_term))
        # isalpha() silently rejected every compound registry key, including
        # stroke_ischemic (327 production rows) and congenital_heart_disease
        # (213 rows). Digits are valid inside named conditions; a bare number
        # and SQL wildcard characters still have no query meaning here.
        #
        # But `any(ch.isalpha())` only asks for ONE letter anywhere, which also
        # readmitted the measurement tokens the universal branch exists to
        # exclude -- 'hba1c' became a registry search term. What separates
        # 'type 2 diabetes' and 'covid 19' from 'hba1c' is not whether digits
        # appear but WHERE: a condition name carries them as their own word,
        # while a lab/measurement code mixes letters and digits inside one word.
        # So every word must be wholly alphabetic or wholly numeric, and at least
        # one must be a real word (which still rejects a bare '12345').
        words = token.split()
        # Free-text noise heuristics must not reject the registry's own short
        # abbreviations or mixed alphanumeric identifiers. Exact membership is
        # the authority; the grammar and whole-term matching remain mandatory.
        if token in owned or (
            len(token) >= 4
            and any(word.isalpha() for word in words)
            and all(word.isalpha() or word.isdigit() for word in words)
            and any(word not in _CONDITION_STOPWORDS for word in words)
        ):
            if token not in seen:
                out.append(token)
                seen.add(token)
            # A three-plus-word condition also reaches the registry by its
            # initials. Staging job f877d26c: layer 1 asked for "traumatic brain
            # injury" while all 46 NEURO_BRAIN_* rows list the condition as
            # `tbi`, so whole-token matching offered the patient none of them.
            # Derived from the words themselves - no clinical table - and still
            # matched as a whole registry token (never a substring).
            content = [word for word in words if word.isalpha() and word not in _CONDITION_STOPWORDS]
            if len(content) >= 3 and len(content) == len([w for w in words if w.isalpha()]):
                acronym = "".join(word[0] for word in content)
                if acronym not in seen:
                    out.append(acronym)
                    seen.add(acronym)
    return out


def _row_to_registry(row: ExerciseLibrary) -> RegistryExercise:
    display = row.display_name if isinstance(row.display_name, dict) else {}

    def _string_list(value: object) -> list[str]:
        if isinstance(value, (list, tuple, set)):
            return [str(item) for item in value if str(item).strip()]
        return []

    contraindications: list[str] = []
    if isinstance(row.contraindications, list):
        contraindications = [str(c) for c in row.contraindications]
    precautions: list[str] = []
    if isinstance(row.precautions, list):
        precautions = [str(p) for p in row.precautions]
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
