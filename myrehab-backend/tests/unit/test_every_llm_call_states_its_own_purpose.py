"""Every shared-router LLM call states its own purpose; there is no implicit persona.

`app.services.llm_router` used one module constant, a "medical rehabilitation
plan generator" persona carrying plan-prescription rules (exercise pool, sets /
reps / rest, contraindicated exercises; until 36b11329 also a NYHA intensity
rule), as the system message of EVERY call that did not pass its own. Six call
sites did not: patient education cards, board questions, three clinical-case
generators and the support assistant. Most of them wrapped their real purpose
prompt inside the USER message (`<system>...</system>`), under the plan persona.
With the preview running SCHEDULER_ENABLED=true those jobs are live.

Invariant: no default instruction exists; the router and every provider refuse a
missing or blank one; every `generate_subtask` call site passes its own purpose
instruction; and the constructed provider request carries exactly the caller's
instruction as its system message. No network: only the provider SDK client is
replaced, so the request the router builds is the one asserted.
"""

from __future__ import annotations

import ast
import asyncio
import inspect
import pathlib
from types import SimpleNamespace

import pytest

from app.services import llm_router

APP = pathlib.Path(__file__).resolve().parents[2] / "app"
PLAN_PERSONA = "rehabilitation plan generator"


# ── structural: there is no default to fall back to ──


def test_the_router_module_has_no_default_instruction():
    assert not hasattr(llm_router, "MEDICAL_SYSTEM_INSTRUCTION")
    text = inspect.getsource(llm_router)
    assert PLAN_PERSONA not in text


@pytest.mark.parametrize(
    "owner",
    [llm_router.LLMRouter, llm_router.ClaudeProvider, llm_router.OpenAIProvider, llm_router.GeminiProvider],
)
def test_every_generate_requires_a_purpose_instruction(owner):
    parameter = inspect.signature(owner.generate).parameters["system_instruction"]
    assert parameter.default is inspect.Parameter.empty
    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY


def _subtask_calls():
    for path in sorted(APP.rglob("*.py")):
        if path.name == "llm_router.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "generate_subtask":
                    yield path.relative_to(APP.parent).as_posix(), node


def test_the_call_site_scan_sees_the_known_callers():
    sites = {path for path, _ in _subtask_calls()}
    assert {
        "app/services/patient_education_generator.py",
        "app/services/board_prep_generation_service.py",
        "app/services/clinical_case_generation_service.py",
        "app/services/support_service.py",
        "app/services/clinical_case_translation.py",
        "app/workers/education_news_worker.py",
    } <= sites


def test_every_subtask_call_site_passes_its_own_instruction():
    missing = []
    for path, node in _subtask_calls():
        keywords = {k.arg: k.value for k in node.keywords}
        value = keywords.get("system_instruction")
        if value is None or (isinstance(value, ast.Constant) and not (isinstance(value.value, str) and value.value.strip())):
            missing.append(f"{path}:{node.lineno}")
    assert missing == []


def test_no_caller_hides_its_purpose_inside_the_user_message():
    offenders = []
    for path in sorted(APP.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if 'f"<system>' in source:
            offenders.append(path.relative_to(APP.parent).as_posix())
    assert offenders == []


# ── the constructed request ──


class _CapturingClaudeClient:
    def __init__(self):
        self.requests = []
        self.messages = SimpleNamespace(create=self._create)

    async def _create(self, **request):
        self.requests.append(request)
        usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0, cache_creation_input_tokens=0)
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="{}")], usage=usage, stop_reason="end_turn")


def _router_with_capturing_claude():
    provider = llm_router.ClaudeProvider.__new__(llm_router.ClaudeProvider)
    client = _CapturingClaudeClient()
    provider.client = client
    router = llm_router.LLMRouter.__new__(llm_router.LLMRouter)
    router._providers = [provider]
    router._breakers = {}
    router._total_calls = 0
    router._total_cost = 0.0
    return router, client


def _system_text(request):
    system = request["system"]
    return system if isinstance(system, str) else "".join(block["text"] for block in system)


def test_the_request_carries_exactly_the_callers_instruction(monkeypatch):
    router, client = _router_with_capturing_claude()
    monkeypatch.setattr(llm_router, "estimate_cost", lambda *a, **k: 0.0)

    asyncio.run(router.generate("synthetic prompt", max_tokens=16, system_instruction="Fixture purpose."))

    assert _system_text(client.requests[0]) == "Fixture purpose."


@pytest.mark.parametrize("instruction", [None, "", "   "])
def test_a_missing_or_blank_instruction_is_refused_before_any_request(monkeypatch, instruction):
    router, client = _router_with_capturing_claude()

    with pytest.raises(Exception):
        asyncio.run(router.generate("synthetic prompt", max_tokens=16, system_instruction=instruction))

    assert client.requests == []


def test_an_education_card_request_is_framed_as_patient_education(monkeypatch):
    """The measured probe: the system message the education generator actually sends."""
    from app.services import patient_education_generator as subject

    router, client = _router_with_capturing_claude()
    monkeypatch.setattr(llm_router, "estimate_cost", lambda *a, **k: 0.0)

    # D4: every physical request is ledgered write-ahead (llm_usage_ledger); the old
    # post-hoc db_in_thread write is gone. This unit test has no database, so the
    # leaf's own row writes are stubbed -- the request is still sent through the leaf.
    from app.services import llm_usage_ledger

    ledger_rows = []
    monkeypatch.setattr(llm_usage_ledger, "_insert_pending", lambda *a, **k: ledger_rows.append(a) or len(ledger_rows))
    monkeypatch.setattr(llm_usage_ledger, "_finalise", lambda *a, **k: None)
    monkeypatch.setattr(subject, "get_llm_router", lambda: router)

    async def read(db, fn):
        return SimpleNamespace(id=4), {"guideline_sources": [{"source": "Fixture guideline", "pmid": "0"}]}

    monkeypatch.setattr(subject, "db_in_thread_released", read)

    with pytest.raises(Exception):
        # The fixture model answers "{}"; the generator then refuses an empty
        # card list. Only the request it built is under test here.
        asyncio.run(subject.generate_cards_for_patient(SimpleNamespace(), 4, slot="midday", count=1))

    # One request reached the client. This fixture client has no .stream, so the
    # provider's stream attempt raised before sending and its .create() fallback ran:
    # each attempt was ledgered before it ran (D4 keeps a failed attempt's row), 2 rows.
    assert len(client.requests) == 1
    assert len(ledger_rows) == 2, "each attempt is ledgered before it runs"
    system = _system_text(client.requests[0])
    assert system.startswith("You are the UzCure Patient Education Engine")
    assert PLAN_PERSONA not in system
    user = client.requests[0]["messages"][0]["content"]
    user_text = user if isinstance(user, str) else "".join(part.get("text", "") for part in user)
    assert "Patient Education Engine" not in user_text
