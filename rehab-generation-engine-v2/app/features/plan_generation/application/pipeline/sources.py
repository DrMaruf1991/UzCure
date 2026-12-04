"""CandidatePipeline's sources and records: evidence retrieval, the registry pool
and vocabulary, the rows the model sees, stage records and typed stops.

Moved from candidate_pipeline.py unchanged; CandidatePipeline inherits these methods.
"""

from __future__ import annotations

import asyncio
import json
import time

from dataclasses import replace as dataclasses_replace
from typing import Any, Iterable

from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    EvidenceQuery,
    RegistryExercise,
    RegistryPool,
)
from app.features.plan_generation.policy import failure_policy as fp
from app.features.plan_generation.application.pipeline.outcome import (
    CandidateOutcome,
    LayerCallFailed,
    StageCall,
)
from app.features.plan_generation.application.pipeline.assessment import retrieval_group_key
from app.features.plan_generation.application.pipeline.verify_support import _stated_values
from app.features.plan_generation.application.pipeline.registry_binding import (
    _REGISTRY_POOL_EMPTY_MESSAGES,
)
from app.features.plan_generation.application.pipeline.registry_orchestration import (
    assessment_names_no_retrieval_need,
    registry_condition_keys,
    retrieval_needs,
)


def planned_evidence_query(query: dict[str, Any]) -> EvidenceQuery:
    """The one EvidenceQuery a planned question is asked (and checkpointed) as."""
    return EvidenceQuery(
        condition=str(query.get("condition") or ""),
        domain=str(query.get("domain") or "exercise"),
        drugs=tuple(str(drug) for drug in (query.get("drugs") or [])),
        query_id=str(query.get("query_id") or ""),
        intervention=str(query.get("intervention") or ""),
        population=str(query.get("population") or ""),
        rehabilitation_phase=str(query.get("rehabilitation_phase") or ""),
        status=str(query.get("status") or ""),
        reason=str(query.get("reason") or ""),
        origin_ids=tuple(str(value) for value in (query.get("origin_ids") or [])),
        search_condition=str(query.get("search_condition") or ""),
        search_intervention=str(query.get("search_intervention") or ""),
        publication_scope=str(query.get("publication_scope") or "systematic_recent"),
        safety_domain=str(query.get("safety_domain") or ""),
    )


class SourcesMixin:
    """Retrieval, the registry pool and vocabulary, model-facing rows, stage records, stops."""

    # ── retrieval and registry ────────────────────────────────────────────

    # How many external searches may be in flight at once. Independent queries
    # planned in one go by layer 1: awaiting them in turn made the wait the sum
    # of the queries (13.9 s mean, 25.8 s worst, over twelve jobs on
    # 2026-09-06) instead of the slowest of them. Three keeps the external
    # service treated politely.
    _RETRIEVAL_CONCURRENCY = 3

    async def _retrieval_replays(self, planned: Iterable[dict[str, Any]]) -> bool:
        """Whether every distinct planned question is answered from the job's
        checkpoint: a replay that contacts no source and needs no window."""
        probe = getattr(self._evidence, "answers_from_checkpoint", None)
        queries = [query for query in (planned or []) if isinstance(query, dict)]
        if probe is None or not queries:
            return False
        firsts: dict[tuple, dict[str, Any]] = {}
        for query in queries:
            firsts.setdefault(retrieval_group_key(query), query)
        try:
            for query in firsts.values():
                if not await probe(planned_evidence_query(query)):
                    return False
        except Exception:  # noqa: BLE001 - unreadable: treated as a search, gated as one
            return False
        return True

    async def _retrieve(
        self, planned: Iterable[dict[str, Any]], *, deadline_s: float | None = None
    ) -> list[EvidenceArticle]:
        """Every planned question's answer, inside one window.

        With `deadline_s`, searches still running when the window closes are
        cancelled and their question ids recorded in `_retrieval_timed_out`;
        every question that answered in time is kept (ledger audit-7 §35). A
        source's own failure still propagates at once.
        """
        self._retrieval_timed_out = []
        self._evidence_pack_audit = []
        queries = [query for query in (planned or []) if isinstance(query, dict)]
        if not queries:
            return []

        # ONE SEARCH PER DISTINCT QUESTION, DECIDED HERE.
        #
        # Layer 1 writes the same clinical question several times under
        # different labels, and this dispatched the list verbatim. The retriever
        # memoises, and three measurements say the memo never helps:
        #
        #   build cb234ea, job 9294000b   retrieve() 12, memo hits 0, 20 searches /  8 distinct
        #   build 6ccfdc7, job 678e7d78   retrieve() 12, memo hits 0, 28 searches / 10 distinct
        #
        # The memo is per retriever INSTANCE, so no key can survive a fresh one.
        # Grouping the PLAN is one place the pipeline owns and no lifetime can
        # defeat. Every planned query still gets its own answer and its own
        # domain stamp; the network is asked once per distinct question.
        groups: dict[tuple, list[dict[str, Any]]] = {}
        for query in queries:
            groups.setdefault(retrieval_group_key(query), []).append(query)

        semaphore = asyncio.Semaphore(self._RETRIEVAL_CONCURRENCY)
        stopping = False

        async def retrieve_group(members: list[dict[str, Any]]) -> list[EvidenceArticle]:
            query = members[0]
            async with semaphore:
                if stopping:
                    raise asyncio.CancelledError()
                asked = planned_evidence_query(query)
                try:
                    found = await self._evidence.retrieve(asked)
                except Exception as exc:  # noqa: BLE001 - classified below; anything else is raised
                    found = await self._record_source_gap(asked, exc)
            articles = list(found or [])
            # Coverage receipts belong to this dispatch, not to historical
            # labels cached on an article. Stamp every group, including a
            # single question; otherwise stale labels can credit an unanswered
            # required question. This does not certify clinical applicability.
            # EVERY DOMAIN THAT ASKED STILL APPEARS ON THE ANSWER. `domain` is
            # the label Calls 2 and 3 read beside the passage; no cap is kept
            # per domain. The merge below joins the labels of every question
            # that returned the same article (ledger C2-4: it kept the first
            # one only, mislabelling every shared article). A dataclass copy,
            # not another dispatch.
            fanned: list[EvidenceArticle] = []
            for member in members:
                domain = str(member.get("domain") or "exercise")
                query_id = str(member.get("query_id") or "")
                for article in articles:
                    fanned.append(
                        dataclasses_replace(
                            article,
                            domain=domain,
                            query_ids=(query_id,) if query_id else (),
                        )
                    )
            return fanned

        # THE PACK KEEPS THE ORDER THE QUERIES WERE PLANNED IN. It is sent to
        # the author and the verifier; a pack that reordered itself with the
        # weather would change two prompts for no clinical reason.
        async def one(members: list[dict[str, Any]]) -> list[EvidenceArticle]:
            nonlocal stopping
            try:
                return await retrieve_group(members)
            except BaseException:
                # Mark the group before a released semaphore wakes queued work.
                stopping = True
                raise

        members_of = list(groups.values())
        tasks = [asyncio.create_task(one(members)) for members in members_of]
        try:
            done, pending = await asyncio.wait(
                tasks, timeout=deadline_s, return_when=asyncio.FIRST_EXCEPTION
            )
            for task in tasks:
                if task in done and not task.cancelled() and task.exception() is not None:
                    raise task.exception()
            if pending:
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                self._retrieval_timed_out = [
                    str(member.get("query_id") or "")
                    for task, members in zip(tasks, members_of)
                    if task in pending
                    for member in members
                    if str(member.get("query_id") or "")
                ]
            results = [
                task.result() if task in done and not task.cancelled() else []
                for task in tasks
            ]
        except BaseException:
            # A failed search must not leave siblings running after the caller
            # snapshots the terminal audit or releases its checkpoint lease.
            # Completed siblings retain their independently written snapshots;
            # unfinished searches settle cancellation before we expose failure.
            for task in tasks:
                if not task.done() and not task.cancelling():
                    task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            raise

        pack: list[EvidenceArticle] = []
        seen: set[str] = set()
        for found in results:
            for article in found:
                if article.pmid in seen:
                    index = next(i for i, old in enumerate(pack) if old.pmid == article.pmid)
                    domains = [d for d in str(pack[index].domain or "").split("; ") if d]
                    if article.domain and article.domain not in domains:
                        domains.append(article.domain)
                    pack[index] = dataclasses_replace(
                        pack[index],
                        domain="; ".join(domains),
                        query_ids=tuple(
                            dict.fromkeys((*pack[index].query_ids, *article.query_ids))
                        ),
                    )
                    continue
                seen.add(article.pmid)
                pack.append(article)
        # Capped (12), keeping at least one article for every planned question.
        # The cap existed but was never called: staging 2026-09-29 sent 2-49
        # full abstracts per job (up to 124k chars, 56% of the author input) of
        # which 9.3% were cited.
        #
        # THE CAP CHOOSES BY THE SOURCE'S OWN RELEVANCE RANK, per question
        # (EV-7): `results` still holds every question's answer in the order
        # PubMed ranked it, which the merged pack no longer does. 12 stays: on
        # the recorded staging runs (2026-10-04) a cited article sat at
        # position 12 of this order in the recorded pack of two jobs (ee0ddc9a,
        # 561aa188), so a lower cap would remove evidence those plans cite.
        from app.features.plan_generation.infrastructure.evidence_retriever import (
            select_by_relevance_rank,
        )

        # The pack keeps the planned question order (two prompts must not
        # change for no clinical reason).
        #
        # TWO CHANNELS. A regulatory label section is the patient's own
        # medicine, read because the case lists it and the question requires
        # it; it is not a search answer and does not compete for literature
        # slots. Ranked first in its question's answer, it took rank-1/2 slots
        # and the rest fell off the cap: on staging (2026-10-10) the four live
        # plans needed 13-15 label sections each and kept 2-5, and every
        # dropped one became a doctor-review finding against the engine's own
        # capacity (DRUG_LABEL_NOT_IN_EVIDENCE_PACK). The cap is for literature.
        # A label is recognised by its evidence id (`fdalabel:`), the one
        # identity provenance, permissions and the verifier also read.
        from app.features.plan_generation.infrastructure.drug_label_source import is_label_evidence_id

        labels = {article.pmid for found in results for article in found if is_label_evidence_id(article.pmid)}
        kept = labels | set(select_by_relevance_rank(
            [[article for article in found if not is_label_evidence_id(article.pmid)] for found in results]
        ))
        for members, found in zip(members_of, results):
            for query in members:
                identifier = str(query.get("query_id") or "")
                retrieved = list(dict.fromkeys(
                    article.pmid for article in found if identifier in article.query_ids
                ))
                excluded = [identifier for identifier in retrieved if identifier not in kept]
                self._evidence_pack_audit.append({
                    "kind": "prompt_evidence_selection", "query_id": identifier,
                    "domain": str(query.get("domain") or "exercise"),
                    "population": str(query.get("population") or ""),
                    "rehabilitation_phase": str(query.get("rehabilitation_phase") or ""),
                    "retrieved_evidence_ids": retrieved,
                    "included_evidence_ids": [identifier for identifier in retrieved if identifier in kept],
                    "excluded_evidence_ids": excluded,
                    "exclusion_reason": "prompt_capacity" if excluded else None,
                    # Retrieval relevance/order is not clinical entailment or
                    # population suitability. Independent Verify owns that.
                    "applicability_status": "not_adjudicated",
                })
        return [article for article in pack if article.pmid in kept]

    async def _record_source_gap(self, query: EvidenceQuery, exc: BaseException) -> list[EvidenceArticle]:
        """An external source this question could not be read from is its GAP.

        THE ONE CONVERSION, for every retriever (owner order 2026-10-09). A
        refusal by the source's own grant decision (SourceUseRefused) or an
        outage after the source's own retries (EvidenceSourceUnreachable)
        answers this question with no articles and an explicit gap row; the
        other questions, the registry and the case are untouched and the plan
        is generated. The checkpointing retriever persists the row with the
        question (`record_gap`), so a resumed attempt replays the identical gap
        and the identical Call 2 request. Anything else - a database outage, a
        lost claim, a missing context, the job's budget boundary - is raised:
        those hold the whole job.
        """
        from app.features.plan_generation.application.evidence_gaps import (
            classify_source_failure,
            source_gap_row,
        )

        failure = classify_source_failure(exc)
        if failure is None:
            raise exc
        row = source_gap_row(query, failure, stage="question")
        row["query"] = {"query_id": query.query_id, "drugs": list(query.drugs),
                        "safety_domain": query.safety_domain, "domain": query.domain}
        record = getattr(self._evidence, "record_gap", None)
        if callable(record):
            await record(query, row)
        else:
            self._evidence_pack_audit.append(row)
        return []

    async def _registry_candidates(
        self, assessment: dict[str, Any], target_language: str | None = None
    ) -> list[RegistryExercise]:
        """The registry rows offered to Call 2.

        SPEC-ORCHESTRATOR: when Call 1 named `retrieval_needs`, the WHOLE
        registry is searched once per need (RegistryRetrievalService through
        the repository) and only the candidates' full rows are loaded; the
        pool carries `by_need` (need -> ranked candidates) and the retrieval
        audit. A legacy checkpoint without the field, or a repository that
        cannot retrieve per need, keeps today's lexical `pool_for`.
        """
        needs = retrieval_needs(assessment)
        if needs and callable(getattr(self._exercises, "registry_by_need", None)):
            try:
                found = await self._exercises.registry_by_need(
                    needs=needs,
                    plan_language=target_language,
                    top_k=int(getattr(self, "_retrieval_top_k", 5)),
                    # REG-1: the patient's conditions, as Call 1 selected them
                    # from the registry's own vocabulary, order the offer.
                    condition_keywords=registry_condition_keys(assessment),
                )
            except Exception as exc:  # noqa: BLE001
                raise LayerCallFailed(
                    fp.decide(
                        fp.FailureKind.JOB_BUDGET_BOUNDARY
                        if getattr(exc, "code", None) == "CANDIDATE_JOB_BUDGET_BOUNDARY"
                        else fp.FailureKind.REGISTRY_SOURCE_UNREACHABLE,
                        "The exercise catalogue could not be searched; restore access before authoring.",
                    )
                ) from exc
            pool = RegistryPool(
                list(found.get("exercises") or []),
                functional_targeting={"state": "unobserved", "scope": "per_need_retrieval", "targets": []},
            )
            pool.by_need = [dict(row) for row in found.get("needs") or []]
            pool.retrieval_audit = dict(found.get("audit") or {})
            return pool
        if assessment_names_no_retrieval_need(assessment) and callable(
            getattr(self._exercises, "registry_by_need", None)
        ):
            # IA-09: a current assessment that named no need is answered with no
            # library candidates and a named finding (candidate_pipeline), never
            # with the legacy lexical pool: two retrieval contracts must not both
            # be reachable for new work. Only a legacy checkpoint (field absent)
            # or a repository without per-need retrieval replays `pool_for`.
            pool = RegistryPool([], functional_targeting={
                "state": "unobserved", "scope": "no_retrieval_need_assessed", "targets": []})
            pool.by_need = []
            pool.retrieval_audit = {"vector_state": "not_searched_no_need_assessed", "needs": 0}
            return pool
        targeting = assessment.get("registry_targeting") or {}
        functional = [str(v) for v in (targeting.get("functional_targets") or [])]
        keywords = [str(v) for v in (targeting.get("condition_keywords") or [])]
        if self._execution.explicit_need_states:
            # Call 1 already names the intervention whose support is needed.
            # Search the internal registry for it before querying literature;
            # dropping it here makes a diagnostic fallback pool hide existing
            # tasks (recorded stroke gait need, 82494bd6). An intervention is a
            # TASK, so it is resolved as a task phrase (the registry's own
            # names, aliases and labels, ranked for the case), not as a
            # condition term; no other model and no synonym map.
            functional.extend(
                query["intervention"].strip()
                for query in assessment.get("evidence_queries") or []
                if query.get("status") == "REQUIRED"
                and query.get("need_state") in {"SUPPORTED", "CLINICAL_EVIDENCE_GAP"}
                and isinstance(query.get("intervention"), str)
                and query["intervention"].strip()
            )
        # Legacy checkpoints without this optional targeting field retain their
        # original query. Fresh assessments can reserve explicit task coverage.
        functional = list(dict.fromkeys(functional))
        functional_kwargs = {"functional_targets": functional} if functional else {}
        try:
            rows = await self._exercises.pool_for(
                    specialties=[str(v) for v in (targeting.get("specialties") or [])],
                    condition_keywords=list(dict.fromkeys(keywords)),
                    body_regions=[str(v) for v in (targeting.get("body_regions") or [])],
                    limit=self._pool_limit,
                    **functional_kwargs,
                )
            return rows if isinstance(rows, RegistryPool) else list(rows)
        except Exception as exc:  # noqa: BLE001
            raise LayerCallFailed(
                fp.decide(
                    fp.FailureKind.JOB_BUDGET_BOUNDARY
                    if getattr(exc, "code", None) == "CANDIDATE_JOB_BUDGET_BOUNDARY"
                    else fp.FailureKind.REGISTRY_SOURCE_UNREACHABLE,
                    "The exercise catalogue could not be read; restore access before authoring.",
                )
            ) from exc

    async def _vocabulary(self) -> dict[str, Any]:
        try:
            vocabulary = await self._exercises.vocabulary()
        except Exception as exc:  # noqa: BLE001
            raise LayerCallFailed(
                fp.decide(
                    fp.FailureKind.JOB_BUDGET_BOUNDARY
                    if getattr(exc, "code", None) == "CANDIDATE_JOB_BUDGET_BOUNDARY"
                    else fp.FailureKind.REGISTRY_SOURCE_UNREACHABLE,
                    "The exercise catalogue vocabulary could not be read; restore access before assessment.",
                )
            ) from exc
        result = {
            "specialties": list(vocabulary.specialties),
            "body_regions": list(vocabulary.body_regions),
            "body_systems": list(vocabulary.body_systems),
            "conditions": list(vocabulary.conditions),
        }
        return result

    # ── small helpers ─────────────────────────────────────────────────────

    def _policy_block(self) -> str:
        return "VERSIONED_POLICY_BUNDLE:\n" + json.dumps(
            self._policy.canonical_payload(), ensure_ascii=False, sort_keys=True
        )

    @staticmethod
    def _evidence_row(item: EvidenceArticle) -> dict[str, Any]:
        """One retrieved source as the author and the verifier read it.

        EVERY PASSAGE THE AUTHOR MAY CITE IS SENT WHOLE (ledger EV-7). 91% of
        the evidence bytes go uncited, but the author must read a passage to
        choose it, and a smaller per-question rank cap would have removed 8 of
        23 cited sources (rank 4-8) on the recorded staging runs; a pre-reading
        call would be a fourth logical call. What the model never uses is not
        sent: `url` (the PMID names it), `source` and `retraction_status` (the
        server checks retraction and discloses unchecked sources itself).
        """
        return {
            "evidence_id": item.pmid,
            "pmid": item.pmid,
            "title": item.title,
            "year": item.year,
            "passage": item.passage,
            "query_ids": list(item.query_ids),
            "domain": item.domain,
            "is_systematic_review": item.is_systematic_review,
            "is_rct": item.is_rct,
            "is_meta_analysis": item.is_meta_analysis,
            "is_guideline": item.is_guideline,
            "publication_types": list(item.publication_types),
        }

    @staticmethod
    def _candidate_row(
        item: RegistryExercise, target_language: str = "en", *, reviewed_locales: bool = False
    ) -> dict[str, Any]:
        """One offered registry row, carrying every value the registry states.

        THE INSTRUCTIONS STAY. The server binds the reviewed instruction text
        onto the delivered exercise (bind_media), so the author never writes
        it - but the author still reads it to choose. On the 21 recorded
        staging successes (2026-10-04), 125 of 840 offered rows state no
        contraindication, precaution, condition or phase; for those rows the
        instruction text is the only statement of the starting position and
        of when to stop.

        A VALUE THE REGISTRY DOES NOT STATE IS NOT SENT. Null and empty fields
        were 5,625 characters per job (median, 12% of registry_candidates):
        progression_criteria, supervision_level and evidence_pmids were empty
        on all 840 rows. An absent key and a null one say the same thing - the
        registry states nothing - and every stated value, zero included, is
        kept unchanged.

        EXCEPT WHERE ABSENCE WOULD READ AS SAFETY (audit 2026-10-06, P6). For the
        safety fields (contraindications, precautions) an absent key could mean
        "the registry lists none" or "nobody ever recorded it", and the second
        is unknown. `recording_state` names every safety field the row does not
        list values for: `recorded_none` (the reviewed row stores an empty
        list) or `not_recorded` (REGISTRY_RECORDING_STATE_CONTRACT in both
        prompts). A field listed with values is recorded and needs no state.
        """
        from app.features.plan_generation.domain.registry_recording import RECORDED, safety_metadata

        safety = safety_metadata(item)
        # Send one available source language, never an invented translation.
        from app.core.exercise_locale import exercise_locale

        locale = exercise_locale(target_language) or target_language
        instruction_language = locale if item.instructions.get(locale) else "en"
        source_text = item.instructions.get(instruction_language)
        instructions = {instruction_language: source_text} if source_text else {}
        if reviewed_locales:
            # THE FOUR-LANGUAGE AUTHOR READS THE REGISTRY'S OWN REVIEWED WORDING.
            # Its prose names these exercises and their terms ("weight-bearing",
            # "armrests") in ru/uz-Latn/uz-Cyrl; given only English it rendered
            # them anew beside the reviewed text on the same screen, and VERIFY
            # closed the language (preview A/B 2026-10-07: 23 flagged sentences
            # without the reviewed reference, 7 with it; fork C, D3). Only texts
            # the registry STORES are sent - nothing is translated or invented.
            instructions = {
                language: text
                for language in ("en", "ru", "uz-Latn", "uz-Cyrl")
                if (text := item.instructions.get(language))
            }
        return _stated_values({
            **({"instructions": instructions} if instructions else {}),
            "registry_id": item.exercise_id,
            "name": item.canonical_name,
            "body_region": item.body_region,
            "contraindications": safety["contraindications"][1],
            "recording_state": {
                field: state for field, (state, _) in safety.items() if state != RECORDED
            },
            "default_sets": item.default_sets,
            "default_reps": item.default_reps,
            "evidence_source": item.evidence_source,
            "evidence_level": item.evidence_level,
            "specialty": item.specialty,
            # Contextual variants may share a name at different recorded risk
            # levels. Both clinical stages must read this exact row's value;
            # the shared stated-value projection leaves unknowns unstated.
            "safety_level": item.safety_level,
            "applicable_conditions": list(item.applicable_conditions),
            "allowed_phases": list(item.allowed_phases),
            "dosage_ranges": item.dosage_ranges,
            "precautions": safety["precautions"][1],
            "default_hold": item.default_hold,
            "default_frequency": item.default_frequency,
            "progression_criteria": item.progression_criteria,
            "supervision_level": item.supervision_level,
            "equipment_needed": list(item.equipment_needed),
            # Registry evidence_pmids are NOT sent (ledger EV-1): nothing checks
            # them against current PubMed, they are not citable (citation
            # membership is the retrieved pack) and they were empty on all 840
            # staging rows. An unchecked PMID is not offered to the author.
        })

    @classmethod
    def _candidates_by_need_rows(
        cls,
        by_need: Iterable[dict[str, Any]],
        candidates: Iterable[RegistryExercise],
        target_language: str = "en",
        *,
        reviewed_locales: bool = False,
    ) -> list[dict[str, Any]]:
        """Call 2's `registry_candidates_by_need`: each need with its ranked rows.

        Every row is the same model-facing row the flat pool sends (the stored
        instruction in the plan language, the registry's stated values), plus
        its retrieval `rank` within the need. Media availability is excluded from
        clinical selection, including historical retrieval receipts. No score is sent:
        a rank orders, a score would read as a confidence it is not.
        """
        rows = {str(item.exercise_id): item for item in candidates}
        out: list[dict[str, Any]] = []
        for need in by_need:
            out.append({
                **{key: need[key] for key in ("parent_need_id", "component_id", "restrictions", "origin_ids") if key in need},
                "need_id": str(need.get("need_id") or ""),
                "query": str(need.get("query") or ""),
                "candidates": [
                    {
                        **cls._candidate_row(
                            rows[str(c["exercise_id"])], target_language, reviewed_locales=reviewed_locales
                        ),
                        "rank": int(c.get("rank") or 0),
                        # REG-1: the row's recorded applicability to this
                        # patient's conditions; absent when the case named no
                        # registry condition key (nothing was assessed) and on
                        # legacy checkpoints.
                        **(
                            {"condition_fit": str(c["condition_fit"])}
                            if c.get("condition_fit") not in (None, "", "not_assessed") else {}
                        ),
                    }
                    for c in need.get("candidates") or []
                    if str(c.get("exercise_id")) in rows
                ],
            })
        return out

    @classmethod
    def _author_registry_context(
        cls,
        by_need: Iterable[dict[str, Any]],
        candidates: Iterable[RegistryExercise],
        target_language: str = "en",
        *,
        reviewed_locales: bool = False,
    ) -> dict[str, Any]:
        """One complete clinical row per identity, with lossless need references.

        Need membership, rank, source IDs and restrictions remain per need.
        Only byte-identical repeated registry content is shared. A shared row
        never makes an exercise eligible for another need.
        """
        catalogue: dict[str, dict[str, Any]] = {}
        needs = []
        for need in cls._candidates_by_need_rows(
            by_need, candidates, target_language, reviewed_locales=reviewed_locales
        ):
            references = []
            for candidate in need["candidates"]:
                row = {key: value for key, value in candidate.items() if key not in {"rank", "condition_fit"}}
                identity = row["registry_id"]
                if identity in catalogue and catalogue[identity] != row:
                    raise ValueError("conflicting registry identity in author context")
                catalogue[identity] = row
                references.append({
                    "registry_id": identity, "rank": candidate["rank"],
                    **({"condition_fit": candidate["condition_fit"]} if "condition_fit" in candidate else {}),
                })
            needs.append({**need, "candidates": references})
        return {"registry_candidates": list(catalogue.values()), "registry_candidates_by_need": needs}

    @staticmethod
    def _cited_ids(statements: list[dict[str, Any]]) -> list[str]:
        """Every id the author cited, so membership can be checked in one place."""
        cited: list[str] = []
        for statement in statements or []:
            provenance = (statement or {}).get("provenance") or {}
            for key in ("pmid", "evidence_id", "registry_id"):
                value = str(provenance.get(key) or "")
                if value:
                    cited.append(value)
        return cited

    @staticmethod
    def _record(
        stage: str, index: int, response: Any, *, operation: str | None = None
    ) -> StageCall:
        observation = getattr(response, "provider_observation", None)
        if not isinstance(observation, dict):
            observation = None
        return StageCall(
            logical_stage=stage,
            operation=operation or stage,
            physical_index=index,
            input_tokens=int(getattr(response, "input_tokens", 0) or 0),
            output_tokens=int(getattr(response, "output_tokens", 0) or 0),
            cached_tokens=int(getattr(response, "cache_read_tokens", 0) or 0),
            latency_ms=int(getattr(response, "latency_ms", 0) or 0),
            replayed=bool(getattr(response, "replayed", False)),
            model=str(getattr(response, "model", "") or ""),
            provider=str(getattr(response, "provider", "") or ""),
            estimated_cost_usd=getattr(response, "estimated_cost_usd", None),
            technical_recovery_attempts=int(getattr(response, "technical_recovery_attempts", 0)),
            service_tier_requested=(observation or {}).get("requested_service_tier"),
            service_tier_returned=(observation or {}).get("returned_service_tier"),
        )

    @staticmethod
    def _stop(
        outcome: CandidateOutcome, failure: fp.FailureDecision, started: float
    ) -> CandidateOutcome:
        """A model failure never becomes permission: it HOLDS or it is technical."""
        outcome.disposition = "HOLD" if failure.outcome == "HOLD" else "TECHNICAL_FAILURE"
        outcome.failure = failure.kind.value
        outcome.findings.append(failure.as_dict())
        outcome.wall_seconds = round(time.monotonic() - started, 3)
        return outcome

    @staticmethod
    def _evidence_not_found(outcome: CandidateOutcome) -> dict[str, Any]:
        """The author declined to write a plan over an EMPTY evidence pack.

        This is now the only way a missing source ends a run: a required
        question without a source is otherwise a disclosed gap (EV-4). The
        message says what happened and nothing more. "No published evidence
        matched" was false when sources were retrieved and the relevance screen
        removed them (df81cf0a), so it names what was usable, not what exists.
        The searches are checkpointed, so a retry of THIS job replays them; a
        new generation asks its questions afresh, which the message also says,
        because identical inputs did succeed on a new Generate (EV-6). Any
        question the cap left unasked is counted, and how many were required.
        """
        capped = next(
            (f for f in outcome.findings if f.get("kind") == "evidence_queries_capped"), {}
        )
        asked = "this case's evidence questions"
        if capped.get("paths"):
            required = int(capped.get("required_dropped") or 0)
            asked = (
                f"the {outcome.evidence_retrievals} question(s) searched; "
                f"{len(capped['paths'])} more question(s)"
                + (f", {required} of them required," if required else "")
                + " were beyond the search cap and not asked"
            )
        return {
            "code": "CANDIDATE_TECHNICAL_FAILURE:EVIDENCE_NOT_FOUND",
            "message": (
                f"No source passed retrieval and relevance screening for {asked}, and the "
                "author declined to write a plan without evidence. A retry of this job replays "
                "the same searches and cannot change that; a new generation asks its questions afresh."
            ),
            "causes": [],
        }

    @staticmethod
    def _registry_pool_empty(target_language: str) -> dict[str, Any]:
        """A-CLIN-2's other empty case (fix round 1, ruling 4): not a phase
        pruned bare, a catalogue with nothing to offer at all. No fresh
        authoring can bind an exercise the registry never had, so this is NOT
        retryable (generation_episode.py classifies the code VALIDATION and
        deliberately leaves it out of `_RETRYABLE_VALIDATION`)."""
        key = str(target_language or "").strip().lower()
        message = _REGISTRY_POOL_EMPTY_MESSAGES.get(
            key, _REGISTRY_POOL_EMPTY_MESSAGES.get(key.split("-")[0], _REGISTRY_POOL_EMPTY_MESSAGES["en"])
        )
        return {
            "code": "CANDIDATE_TECHNICAL_FAILURE:REGISTRY_POOL_EMPTY",
            "message": message,
            "causes": [],
        }
