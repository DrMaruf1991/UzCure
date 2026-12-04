"""Bench doubles shared by every offline bench and test: a registry pool, a registry repo, an evidence pack."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

from app.features.plan_generation.application.ports import (
    EvidenceArticle,
    EvidenceQuery,
    RegistryExercise,
    RegistryVocabulary,
)


# ── deterministic stand-ins for the registry and PubMed ───────────────────


def _stable_number(*parts: Any) -> int:
    """The same number for the same parts in every process (unlike `hash()`)."""
    import hashlib

    return int(hashlib.sha256(repr(parts).encode("utf-8")).hexdigest(), 16)


def bench_pool(size: int) -> list[RegistryExercise]:
    """A registry pool of `size` rows, structurally like the real catalog.

    The catalog is a FAST PATH and a subset, never the source of truth, so the
    bench varies its size to measure what pool size costs — not to assert that a
    plan must come from it. Half the rows carry a contraindication and half a
    verified video, so a run cannot accidentally measure a uniform pool.
    """
    pool: list[RegistryExercise] = []
    # MEDIA STATE MUST NOT BE A FUNCTION OF POSITION.
    #
    # It was: even rows had a verified video and odd rows were not_required, so
    # pool position and video status carried the same information perfectly.
    # Every "media did not influence selection" test then ran on a fixture where
    # the correlation was total, which is the one fixture that cannot show it.
    # The cycle below is length four and coprime with the parities the tests
    # index by, and it includes the two states the old pool never held —
    # `placeholder` and `unavailable` — so a registry row that WANTS a
    # demonstration and has none is reachable, which is the case
    # DOCTOR_MAY_ADD exists for.
    media_cycle = (
        ("verified", True, "https://example.invalid/v"),
        ("not_required", False, None),
        ("placeholder", False, None),
        ("unavailable", False, None),
    )
    for index in range(size):
        name = f"Bench exercise {index}"
        status, verified, url = media_cycle[(index * 3) % len(media_cycle)]
        pool.append(
            RegistryExercise(
                exercise_id=f"BENCH-EX-{index:04d}",
                canonical_name=name,
                display_name_uz=f"Sinov mashqi {index}",
                display_name_uz_latn=f"Sinov mashqi {index}",
                display_name_uz_cyrl=f"Синов машқи {index}",
                display_name_ru=f"Стендовое упражнение {index}",
                display_name_en=name,
                specialty="generic",
                body_region="knee" if index % 2 == 0 else "hip",
                category="strength" if index % 3 else "mobility",
                default_sets="3",
                default_reps="10",
                contraindications=["acute effusion"] if index % 2 else [],
                has_verified_video=verified,
                video_url=url,
                video_status=status,
                video_content_review={
                    "status": "approved", "reviewed_by": "bench-clinician",
                    "reviewed_at": "2026-09-01T00:00:00Z", "video_url": url,
                    "content_sha256": "a" * 64, "exercise_fingerprint": "b" * 64,
                } if verified else None,
                evidence_source="bench standard",
                evidence_level="B",
                # The real catalogue stores reviewed four-language "how to
                # perform" text on every row, and bind_media writes it onto the
                # exercise before verification. Rows without it hid a
                # regression that failed every job with a draft exercise.
                instructions={
                    "en": f"Perform bench exercise {index} slowly and with control.",
                    "ru": f"Выполняйте стендовое упражнение {index} медленно и контролируемо.",
                    "uz-Latn": f"Sinov mashqi {index}ni sekin va nazorat bilan bajaring.",
                    "uz-Cyrl": f"Синов машқи {index}ни секин ва назорат билан бажаринг.",
                },
                # The real registry row carries the digest of its reviewed
                # content (exercise_repo._row_to_registry); with it, its stored
                # four-language name and instruction are presented as reviewed.
                registry_content_sha256=hashlib.sha256(f"BENCH-EX-{index:04d}".encode()).hexdigest(),
            )
        )
    return pool


@dataclass
class BenchExerciseRepo:
    """The registry as the pipeline sees it: a pool, a vocabulary, a lookup.

    `logged` captures exercises the author invented that the registry does not
    hold. Those are not errors — the catalog is a subset and a miss falls
    through to the model — so the count is reported, never asserted against.
    """

    pool: list[RegistryExercise] = field(default_factory=lambda: bench_pool(24))
    logged: list[Any] = field(default_factory=list)

    async def pool_for(
        self,
        *,
        specialties: list[str],
        condition_keywords: list[str],
        body_regions: list[str] | None = None,
        functional_targets: list[str] | None = None,
        limit: int = 50,
    ) -> list[RegistryExercise]:
        # The port's full signature: assessed interventions arrive as task
        # phrases (functional_targets) since RG-1.
        return self.pool[:limit]

    async def vocabulary(self) -> RegistryVocabulary:
        return RegistryVocabulary(
            specialties=("generic",),
            body_systems=("musculoskeletal",),
            body_regions=("knee", "hip"),
        )

    async def get(self, *, exercise_id: str) -> RegistryExercise | None:
        for row in self.pool:
            if row.exercise_id == exercise_id:
                return row
        return None

    async def registry_by_need(
        self, *, needs: list[dict[str, Any]], plan_language: str | None, top_k: int,
        condition_keywords: list[str] | tuple[str, ...] = (),
    ) -> dict[str, Any]:
        """Call 1's retrieval needs answered from the bench pool, the real repository's
        shape (`exercise_repo.SqlExerciseRepo.registry_by_need`): every need offered the
        first `top_k` rows, ranked. Candidate 33 (2026-10-17): the dispatched assessment
        requires `retrieval_needs`, so every bench run reaches per-need retrieval; the
        checkpoint wrapper always exposes this method, so a bench registry without it was
        a REGISTRY_SOURCE_UNREACHABLE technical stop in 36 pipeline tests."""
        # The bench catalogue is the fixture's whole registry: every row is offered for
        # every need (the legacy pool offered up to `limit` rows), so a test that authors
        # any pool row sees it offered; ranking is the real service's concern.
        offered = list(self.pool)
        out_needs = [
            {
                **{key: need[key] for key in ("parent_need_id", "component_id", "restrictions") if key in need},
                "need_id": str(need.get("need_id") or ""),
                "query": str(need.get("query") or ""),
                "origin_ids": list(need.get("origin_ids") or []),
                "candidates": [
                    {"exercise_id": row.exercise_id, "rank": rank, "condition_fit": 0.0}
                    for rank, row in enumerate(offered, start=1)
                ],
            }
            for need in needs
        ]
        return {
            "needs": out_needs,
            "exercises": list(offered),
            "audit": {"vector_state": "bench_pool", "needs": len(out_needs), "per_need": [], "candidates_not_offerable": []},
        }


@dataclass
class BenchEvidence:
    """A fixed, real-shaped evidence pack. Counts its own retrievals."""

    per_query: int = 6
    #: Call 1's own questions, as the routing tests read them.
    retrievals: list[EvidenceQuery] = field(default_factory=list)
    #: The server-derived conditional question of each exercise need (`gap:<need>`;
    #: registry_orchestration.conditional_exercise_questions, owner retrieval contract
    #: 2026-10-13: one targeted question per need searched before Author). Candidate 33:
    #: the bench assessment states a need, so every run dispatches one; kept apart so a
    #: test of Call 1's routing reads Call 1's questions and the need questions are
    #: asserted by name (test_candidate_31_roots G), never hidden.
    need_retrievals: list[EvidenceQuery] = field(default_factory=list)

    async def retrieve(self, query: EvidenceQuery) -> list[EvidenceArticle]:
        (self.need_retrievals if str(query.query_id).startswith("gap:") else self.retrievals).append(query)
        return [
            EvidenceArticle(
                # A stable digest, not `hash()`: the per-process hash seed made
                # the bench's PMIDs (and every request citing them) differ
                # between interpreters (test_one_case_one_request_in_every_process).
                pmid=f"9{_stable_number(query.condition, query.domain, index) % 9999999:07d}",
                title=f"{query.condition}: controlled rehabilitation study {index}",
                journal="Bench Journal of Rehabilitation",
                year="2024",
                url="https://pubmed.ncbi.nlm.nih.gov/",
                is_systematic_review=index % 3 == 0,
                is_rct=index % 3 == 1,
                source="bench",
                passage=(
                    "Supervised progressive exercise improved function relative to "
                    "usual care in this population."
                ),
                domain=query.domain,
            )
            for index in range(self.per_query)
        ]
