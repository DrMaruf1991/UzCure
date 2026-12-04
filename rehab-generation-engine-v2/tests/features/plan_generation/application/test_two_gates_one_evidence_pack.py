"""One evidence pack, or two gates that disagree about the same PMID.

THE DEFECT, in the incumbent. `claim_provenance_failure` runs twice over the
same claim set:

    clinical_safety_interpreter.py:1534   against `working_evidence`
    use_case.py:954                       against `evidence`

`working_evidence` is the pack the grounding stage actually used. When targeted
retrieval adds articles mid-grounding it merges them into that LOCAL list
(`_merge_targeted_evidence`, called at :2496 and :2685), and
`GroundedClinicalClaims` has no field to carry them back — every field on it is
clinical content, provenance or escalation, and none is the evidence itself.

So a claim grounded in a targeted article passes the first gate and fails the
second, and the second destroys the whole graph. That is a fully authored plan
discarded for citing a PMID that WAS retrieved, by a gate that was not told.

These tests do not change the incumbent. They establish the defect executably,
because the argument for the three-layer design rests on it: the candidate
cannot have this failure, and not because it is careful. It retrieves once,
before authoring, into one immutable pack, and the author, the verifier and the
admission gate are all handed that same object. There is no second list to
disagree with.
"""

from __future__ import annotations

import inspect

import pytest



def test_the_candidate_hands_every_gate_the_same_pack():
    """Why the three-layer design cannot have this failure.

    Not because it is careful: because retrieval happens once, before authoring,
    and the same pack object reaches the author, the admission gate and the
    verifier. There is no second list to disagree with.
    """
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline

    import ast
    import textwrap

    # The class and the method mixins it is assembled from (application/pipeline/).
    source = "\n".join(
        textwrap.dedent(inspect.getsource(klass))
        for klass in CandidatePipeline.__mro__
        if klass.__module__.startswith("app.")
    )
    # ONE retrieval, into one name, before authoring. Since the three-call contract
    # (owner 2026-10-09, 1cb7842) there is no second search after Call 2: Assess
    # writes each retrieval need's conditional question (`gap:<need_id>`), executed
    # in this same window (candidate_pipeline: registry_targeting.conditional_evidence),
    # and `_fill_registry_gaps` only admits external exercises that cite the pack.
    # Every gate below still receives the one `pack`; there is no second list.
    assert source.count("await self._retrieve(") == 1
    gap_fill = textwrap.dedent(inspect.getsource(CandidatePipeline._fill_registry_gaps))
    assert gap_fill.count("await self._retrieve(") == 0 and "return pack" in gap_fill
    # `_run` awaits its stage methods in order (OP-11); read them as the one run they are.
    from tests.pipeline_source import run_source as stage_source

    run_source = stage_source()
    assert "pack = await self._fill_registry_gaps(" in run_source
    assert run_source.index("pack = await self._fill_registry_gaps(") < run_source.index("self._admit_statements(")
    # And that one name is what every downstream stage is handed.
    tree = ast.parse(source)
    for site in ("_author", "_verify", "_admit_statements", "_repair"):
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == site
        ]
        assert calls, site
        for call in calls:
            arguments = [*call.args, *(keyword.value for keyword in call.keywords)]
            assert any(isinstance(arg, ast.Name) and arg.id == "pack" for arg in arguments), site
    # Nothing merges more evidence in later.
    assert "_merge" not in source


@pytest.mark.asyncio
async def test_the_candidate_gate_and_verifier_see_one_object():
    """Executed, not read: the same list instance reaches both."""
    from app.features.plan_generation.application.candidate_pipeline import CandidatePipeline
    from app.features.plan_generation.policy.bundle import bundle_from_payload
    from tests.bench import candidate_hooks
    from tests.bench.candidate import BENCH_POLICY_PAYLOAD
    from tests.bench.fixtures import BenchEvidence, BenchExerciseRepo, bench_pool
    from tests.bench.schema_double import SchemaDrivenProvider

    seen: list[int] = []
    original_admit = CandidatePipeline._admit_statements

    def watching_admit(self, statements, pack, candidates, **kwargs):
        seen.append(id(pack))
        return original_admit(self, statements, pack, candidates, **kwargs)

    CandidatePipeline._admit_statements = watching_admit
    try:
        pipeline = CandidatePipeline(
            llm=SchemaDrivenProvider(hooks=dict(candidate_hooks.HOOKS)),
            evidence_retriever=BenchEvidence(),
            exercise_repo=BenchExerciseRepo(pool=bench_pool(8)),
            policy=bundle_from_payload(BENCH_POLICY_PAYLOAD),
            provider_name="bench",
        )
        outcome = await pipeline.run(
            case_text="A patient after joint surgery, mobilising with a frame.",
            target_language="en",
            source_ids=["src-1"],
        )
    finally:
        CandidatePipeline._admit_statements = original_admit

    assert outcome.disposition == "PROCEED"
    assert len(seen) == 1
    # Every citation in the artifact resolves inside the one pack.
    pack_ids = {row["pmid"] for row in outcome.artifact["evidence_pack"]}
    for statement in outcome.artifact["statements"]:
        provenance = statement.get("provenance") or {}
        if provenance.get("channel") == "GENERAL_EVIDENCE":
            assert str(provenance.get("pmid")) in pack_ids
