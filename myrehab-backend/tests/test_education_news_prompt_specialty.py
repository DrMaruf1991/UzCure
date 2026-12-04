"""
The News briefing was rewritten INTO a rehabilitation frame for every doctor.

REPRODUCED LIVE FIRST. www.uzcure.com, doctor logged in, MyHub -> News, card
innerText captured. The article is the 2025 AHA/ACC hypertension guideline —
correctly retrieved cardiology evidence — and the "relevant to you" line read:

    RU: "Скринируйте всех пациентов реабилитации при АД >=130/80 ..."
    UZ: "Barcha reabilitatsiya bemorlarini >=130/80 da skrining qiling ..."

WHY THE EARLIER FIX DID NOT CATCH THIS
--------------------------------------
`fetch_pubmed_for_doctor` was already fixed to stop intersecting the query with
rehabilitation three times (`restrict_to_rehab=False`), and it self-reports
`rehab_restricted` to prove the search is clean. That fix was real — and it was
only half the path. The SEARCH stopped being rehab-locked; the WRITING PROMPT
did not, because it hardcoded "board-certified rehabilitation physician".

So a cardiology guideline was retrieved correctly and then reframed by the
model. A retrieval assertion cannot see that. These tests assert on the prompt
actually handed to the LLM.
"""

import pytest

from app.workers import education_news_worker as worker


class _CapturingRouter:
    """Stands in for the LLM router and records what it was asked."""

    def __init__(self):
        self.prompt = ""
        self.system_instruction = ""

    async def generate_subtask(self, prompt, max_tokens=0, system_instruction=""):
        self.prompt = prompt
        self.system_instruction = system_instruction

        class _R:
            text = "{}"

        return _R()


@pytest.fixture
def captured(monkeypatch):
    """Run the real briefing path and hand back what the LLM was sent."""
    router = _CapturingRouter()
    monkeypatch.setattr(
        "app.services.llm_router.get_llm_router",
        lambda: router,
        raising=False,
    )
    return router


async def _run(captured, specialty):
    await worker._generate_multilingual_bottom_lines(
        title="2025 AHA/ACC Guideline for the Prevention, Detection, Evaluation "
        "and Management of High Blood Pressure in Adults",
        abstract="The >=130/80 mm Hg threshold is retained; lifestyle therapy first.",
        study_design="guideline",
        journal_name="Hypertension",
        specialty=specialty,
    )
    return captured.prompt + "\n" + captured.system_instruction


# --------------------------------------------------------------------------
# The exact defect
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cardiology_briefing_is_not_addressed_to_a_rehab_physician(captured):
    text = await _run(captured, "cardiology")
    assert "rehabilitation physician" not in text
    assert "cardiology specialist" in text


@pytest.mark.asyncio
async def test_the_readership_is_not_rehab_physicians(captured):
    # This is the string in `system_instruction`, a second, separate hardcoding.
    text = await _run(captured, "cardiology")
    assert "for rehabilitation physicians" not in text
    assert "cardiology specialists" in captured.system_instruction


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "specialty",
    [
        "cardiology",
        "radiology",
        "neurosurgery",
        "nephrology",
        "interventional cardiology",
        "paediatric nephrology",
        "gynaecologic oncology",
    ],
)
async def test_no_specialty_is_addressed_as_a_rehab_physician(captured, specialty):
    """The fix must hold for the whole class, not the one case reproduced."""
    text = await _run(captured, specialty)
    assert "rehabilitation physician" not in text
    assert specialty in text


@pytest.mark.asyncio
async def test_the_prompt_forbids_reframing_into_rehabilitation(captured):
    """
    Naming the right specialty is not enough on its own: the model still has an
    abstract in front of it and will happily produce a rehab angle. The prompt
    must say not to.
    """
    text = await _run(captured, "cardiology")
    lowered = text.lower()
    assert "do not" in lowered
    assert "reframe" in lowered


# --------------------------------------------------------------------------
# It must not break the doctors it was already correct for
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_rehabilitation_doctor_is_still_addressed_correctly(captured):
    text = await _run(captured, "rehabilitation")
    assert "rehabilitation specialist" in text


@pytest.mark.asyncio
@pytest.mark.parametrize("specialty", ["", "  ", "general", "unspecified", None])
async def test_an_undeclared_specialty_does_not_name_the_wrong_discipline(captured, specialty):
    """
    A doctor who has not declared yet must not be told they are a rehabilitation
    physician — nor a "None specialist". A neutral phrase is the honest output.
    """
    text = await _run(captured, specialty)
    assert "rehabilitation physician" not in text
    assert "None" not in text
    assert "medical specialists" in text


@pytest.mark.asyncio
async def test_underscores_from_the_database_do_not_reach_the_prompt(captured):
    text = await _run(captured, "general_surgery")
    assert "general_surgery" not in text
    assert "general surgery specialist" in text


# --------------------------------------------------------------------------
# The role helpers themselves
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value,expected",
    [
        ("cardiology", "cardiology specialist"),
        ("Cardiology", "Cardiology specialist"),
        ("general_surgery", "general surgery specialist"),
        ("", "physician in the specialty this article belongs to"),
        (None, "physician in the specialty this article belongs to"),
        ("general", "physician in the specialty this article belongs to"),
        ("unspecified", "physician in the specialty this article belongs to"),
    ],
)
def test_doctor_role(value, expected):
    assert worker._doctor_role(value) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        ("cardiology", "cardiology specialists"),
        ("", "medical specialists"),
        (None, "medical specialists"),
        ("unspecified", "medical specialists"),
    ],
)
def test_doctor_role_plural(value, expected):
    assert worker._doctor_role_plural(value) == expected
