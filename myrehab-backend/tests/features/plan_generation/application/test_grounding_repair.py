"""Grounding repair: re-ask the model to cite, never let it invent.

Measured live 2026-07-19: the model INVERTS the citation contract on some cases.
It attaches PMIDs to registry exercises (llm_functions.plan_tool_schema says omit for pool
exercises) and omits them on invented ones (prompt_builder.py:609 requires them).
Two runs, same prompt and same deployed commit:

    p52  invented 2, grounded 2/2
    p53  invented 5, grounded 0/5   -- while holding 5 exercise-domain articles
                                        retrieved expressly to ground inventions

So grounding cannot rest on model compliance. The repair re-asks for ONLY the
ungrounded inventions, offering ONLY the already-retrieved pack.

Every safety property below is enforced server-side rather than requested in the
prompt, because the prompt is exactly what already failed.
"""

from __future__ import annotations




def test_the_incumbent_repair_stage_has_no_c1_owner():
    """C1: STAGE_OWNER holds only the four three-call labels (P1-T1).

    `grounding_repair` is the incumbent's own repair, not a C1 label, so it has
    no logical-call owner and every job that logs it is reported as a
    hidden_semantic_layer violation (test_an_incumbent_stage_is_a_hidden_semantic_layer).
    """
    from app.features.plan_generation.application.generation_condition import STAGE_OWNER

    assert STAGE_OWNER.get("grounding_repair") is None
