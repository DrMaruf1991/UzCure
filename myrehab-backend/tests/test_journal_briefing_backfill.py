"""
Fixing the prompt fixed nothing that already existed.

REPRODUCED AGAINST PRODUCTION FIRST. With the corrected prompt deployed (live
commit 73d042a), re-running the feed job returned:

    {"doctors": 3, "ingested": 0, "errors": 0, "any_rehab_restricted": false,
     "reports": [{"doctor_id": 1, "specialty": "cardiology",
                  "rehab_restricted": false, "pmids_returned": 10,
                  "ingested": 0, ...}]}

Ten articles found. Nothing written. The search fix is confirmed working — the
query is `("cardiology") AND (...)` with no rehab clause — but ingestion dedupes
by PMID, so every row already in the table keeps the briefing the OLD prompt
wrote, forever.

`ingested: 0, errors: 0` is a green response that means "nothing happened". It
is the same shape as the `created=0, errors=0` results that concealed four
separate defects earlier in this codebase, and it is exactly why the backfill
reports per-row outcomes instead of a bare count.
"""

import pytest

from app.workers import education_news_worker as worker


class _Row:
    """Enough of a DoctorJournalFeed to drive the backfill."""

    def __init__(self, id_, specialty, version=None, title="A guideline"):
        self.id = id_
        self.specialty = specialty
        self.briefing_version = version
        self.title = title
        self.title_ru = "старый заголовок"
        self.title_uz = "eski sarlavha"
        self.summary_html_en = "Old English summary."
        self.summary_html_ru = "Скринируйте всех пациентов реабилитации."
        self.summary_html_uz = "Barcha reabilitatsiya bemorlarini skrining qiling."
        self.clinical_bottom_line_en = "Old bottom line."
        self.clinical_bottom_line_ru = "Старый вывод."
        self.clinical_bottom_line_uz = "Eski xulosa."
        self.relevance_to_doctor = "Old relevance."
        self.relevance_to_doctor_ru = "Старая значимость."
        self.relevance_to_doctor_uz = "Eski ahamiyat."
        self.limitations_note = "Old limits."
        self.limitations_note_ru = "Старые ограничения."
        self.limitations_note_uz = "Eski cheklovlar."
        self.quality_narrative_en = "Old quality."
        self.quality_narrative_ru = "Старое качество."
        self.quality_narrative_uz = "Eski sifat."
        self.journal_name = "Hypertension"
        self.study_design = "practice_guideline"


class _Query:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *_a, **_k):
        # The stale predicate is asserted separately; here every row supplied to
        # the fake session is treated as the selected set.
        return self

    def order_by(self, *_a, **_k):
        return self

    def limit(self, n):
        self._rows = self._rows[:n]
        return self

    def all(self):
        return self._rows

    def count(self):
        return len(self._rows)


class _Session:
    """`commits` counts the commits that wrote a row. The backfill also commits
    to end its read, which writes nothing (P2-T18 re-review O3)."""

    def __init__(self, rows):
        self.rows = rows
        self.commits = 0
        self.rollbacks = 0
        self.commit_raises = False
        self._added = []

    def query(self, *_a, **_k):
        return _Query(list(self.rows))

    def expunge(self, _row):
        pass

    def add(self, row):
        self._added.append(row)

    def commit(self):
        if not self._added:
            return  # ends a read
        self._added = []
        if self.commit_raises:
            raise RuntimeError("db down")
        self.commits += 1

    def rollback(self):
        self._added = []
        self.rollbacks += 1


GOOD = {
    "title_en": "2025 AHA/ACC Hypertension Guideline",
    "title_ru": "Руководство AHA/ACC 2025",
    "title_uz": "AHA/ACC 2025 qoʻllanmasi",
    "summary_en": "Threshold retained at 130/80.",
    "summary_ru": "Порог сохранён на уровне 130/80.",
    "summary_uz": "Chegara 130/80 darajasida saqlandi.",
    "bottom_line_en": "Screen cardiology patients at 130/80.",
    "bottom_line_ru": "Скринируйте кардиологических пациентов при 130/80.",
    "bottom_line_uz": "Kardiologik bemorlarni 130/80 da skrining qiling.",
    "relevance_to_doctor_en": "Changes your clinic thresholds.",
    "relevance_to_doctor_ru": "Меняет пороги в вашей клинике.",
    "relevance_to_doctor_uz": "Klinikangizdagi chegaralarni oʻzgartiradi.",
    "limitations_note_en": "Consensus document.",
    "limitations_note_ru": "Консенсусный документ.",
    "limitations_note_uz": "Konsensus hujjat.",
    "quality_narrative_en": "High authority.",
    "quality_narrative_ru": "Высокий авторитет.",
    "quality_narrative_uz": "Yuqori obroʻ.",
}


@pytest.fixture
def stub_llm(monkeypatch):
    """Replace the briefing generator; record what specialty it was asked for."""
    calls = []

    async def fake(**kwargs):
        calls.append(kwargs)
        return dict(fake.payload)

    fake.payload = GOOD
    monkeypatch.setattr(worker, "_generate_multilingual_bottom_lines", fake)
    return fake, calls


# --------------------------------------------------------------------------
# It actually rewrites
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rewrites_a_stale_row(stub_llm):
    _, calls = stub_llm
    row = _Row(1, "cardiology", version=None)
    db = _Session([row])

    report = await worker.backfill_journal_briefings(db, limit=10)

    assert report["rewritten"] == 1
    assert report["failed"] == 0
    assert row.summary_html_ru == GOOD["summary_ru"]
    assert "реабилитации" not in row.summary_html_ru
    assert row.briefing_version == worker.BRIEFING_PROMPT_VERSION
    assert db.commits == 1
    # The whole point: it must re-brief for the doctor's OWN specialty.
    assert calls[0]["specialty"] == "cardiology"


@pytest.mark.asyncio
async def test_rewrites_all_three_languages(stub_llm):
    row = _Row(1, "cardiology")
    await worker.backfill_journal_briefings(_Session([row]), limit=10)
    assert row.summary_html_en == GOOD["summary_en"]
    assert row.summary_html_ru == GOOD["summary_ru"]
    assert row.summary_html_uz == GOOD["summary_uz"]
    assert row.clinical_bottom_line_uz == GOOD["bottom_line_uz"]
    assert row.relevance_to_doctor_ru == GOOD["relevance_to_doctor_ru"]
    assert row.limitations_note_uz == GOOD["limitations_note_uz"]
    assert row.quality_narrative_ru == GOOD["quality_narrative_ru"]


@pytest.mark.asyncio
async def test_reports_remaining_so_a_caller_knows_when_it_is_done(stub_llm):
    report = await worker.backfill_journal_briefings(
        _Session([_Row(i, "cardiology") for i in range(1, 4)]), limit=10
    )
    assert report["scanned"] == 3
    assert "remaining" in report


# --------------------------------------------------------------------------
# It is idempotent and bounded
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_stamps_the_version_so_a_second_pass_skips_the_row(stub_llm):
    row = _Row(1, "cardiology")
    await worker.backfill_journal_briefings(_Session([row]), limit=10)
    # Unbounded LLM spend is what this prevents.
    assert row.briefing_version == worker.BRIEFING_PROMPT_VERSION


@pytest.mark.asyncio
async def test_limit_is_respected(stub_llm):
    rows = [_Row(i, "cardiology") for i in range(1, 21)]
    report = await worker.backfill_journal_briefings(_Session(rows), limit=5)
    assert report["scanned"] == 5


@pytest.mark.asyncio
async def test_dry_run_writes_nothing_and_calls_no_model(stub_llm):
    _, calls = stub_llm
    row = _Row(1, "cardiology")
    db = _Session([row])
    report = await worker.backfill_journal_briefings(db, limit=10, dry_run=True)
    assert report["dry_run"] is True
    assert report["rewritten"] == 0
    assert calls == []
    assert db.commits == 0
    assert row.briefing_version is None
    assert row.summary_html_ru.startswith("Скринируйте всех пациентов реабилитации")


# --------------------------------------------------------------------------
# It never makes a card worse
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_empty_model_response_leaves_the_row_untouched(stub_llm):
    fake, _ = stub_llm
    fake.payload = {}
    row = _Row(1, "cardiology")
    db = _Session([row])

    report = await worker.backfill_journal_briefings(db, limit=10)

    assert report["failed"] == 1
    assert report["rewritten"] == 0
    # Blanking a doctor's card because the model had a bad day is worse than
    # leaving text that is merely badly framed.
    assert row.summary_html_en == "Old English summary."
    # NOT stamped: the next pass must retry it.
    assert row.briefing_version is None
    assert db.commits == 0


@pytest.mark.asyncio
async def test_a_partial_response_keeps_the_fields_it_did_not_return(stub_llm):
    fake, _ = stub_llm
    fake.payload = {"summary_en": "New EN only."}
    row = _Row(1, "cardiology")
    await worker.backfill_journal_briefings(_Session([row]), limit=10)
    assert row.summary_html_en == "New EN only."
    # A half-filled response must not turn a complete card into an empty one.
    assert row.summary_html_uz == "Barcha reabilitatsiya bemorlarini skrining qiling."


@pytest.mark.asyncio
async def test_a_model_exception_is_reported_not_swallowed(monkeypatch):
    async def boom(**_kwargs):
        raise TimeoutError("llm timeout")

    monkeypatch.setattr(worker, "_generate_multilingual_bottom_lines", boom)
    row = _Row(1, "cardiology")
    report = await worker.backfill_journal_briefings(_Session([row]), limit=10)
    assert report["failed"] == 1
    assert report["rows"][0]["reason"] == "TimeoutError"
    assert row.briefing_version is None


@pytest.mark.asyncio
async def test_a_commit_failure_does_not_mark_the_row_done(stub_llm):
    row = _Row(1, "cardiology")
    db = _Session([row])
    db.commit_raises = True
    report = await worker.backfill_journal_briefings(db, limit=10)
    assert report["failed"] == 1
    assert db.rollbacks == 1


@pytest.mark.asyncio
async def test_a_row_with_no_title_is_skipped_with_a_reason(stub_llm):
    row = _Row(1, "cardiology")
    row.title = "   "
    report = await worker.backfill_journal_briefings(_Session([row]), limit=10)
    assert report["skipped"] == 1
    assert report["rewritten"] == 0
    assert "title" in report["rows"][0]["reason"]


# --------------------------------------------------------------------------
# The report must distinguish the two ways of getting zero
# --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_nothing_stale_is_distinguishable_from_everything_failed(stub_llm):
    fake, _ = stub_llm

    empty = await worker.backfill_journal_briefings(_Session([]), limit=10)
    assert empty["rewritten"] == 0 and empty["scanned"] == 0 and empty["failed"] == 0

    fake.payload = {}
    broken = await worker.backfill_journal_briefings(_Session([_Row(1, "cardiology")]), limit=10)
    assert broken["rewritten"] == 0 and broken["scanned"] == 1 and broken["failed"] == 1

    # Both would read as "rewritten: 0" without the extra counters. That is the
    # `ingested: 0, errors: 0` trap this whole job exists because of.
    assert empty["failed"] != broken["failed"]


@pytest.mark.asyncio
async def test_every_row_carries_an_outcome(stub_llm):
    report = await worker.backfill_journal_briefings(
        _Session([_Row(i, "cardiology") for i in range(1, 4)]), limit=10
    )
    assert len(report["rows"]) == 3
    for entry in report["rows"]:
        assert entry["outcome"]


def test_the_prompt_version_is_above_the_implicit_first_one():
    # NULL means "written before the column existed", i.e. by the rehab-framed
    # prompt. The current version has to sort above it for the stale predicate
    # to select anything.
    assert worker.BRIEFING_PROMPT_VERSION >= 2


@pytest.mark.asyncio
async def test_no_connection_is_held_across_any_llm_call(stub_llm, monkeypatch, tmp_path):
    """P2-T18 re-review O3: the read's transaction stayed open across every
    per-row LLM call. And a failed write's rollback expired the rows still to
    come, so reading the next one loaded it on the loop, in a transaction that
    spanned that row's call. Three stale rows on a database of their own; the
    first row's write fails once."""
    from sqlalchemy import create_engine, event
    from sqlalchemy.orm import sessionmaker

    from app.db.database import Base
    from app.models.doctor import Doctor
    from app.models.doctor_journal_feed import DoctorJournalFeed
    from tests.conftest_sqlite_helper import create_all_sqlite_safe
    from tests.support import ensure_referenced_rows
    from tests.unit.test_awaited_database_work_stays_off_the_event_loop import (
        _sql_on_the_event_loop,
    )

    fake, _ = stub_llm
    private = create_engine(f"sqlite:///{tmp_path}/backfill.db")
    create_all_sqlite_safe(private, Base)
    factory = sessionmaker(bind=private, autoflush=False, expire_on_commit=False)
    with factory() as db:
        ensure_referenced_rows(db, user_id=1, role="doctor")
        doctor = Doctor(user_id=1, specialty="cardiology")
        db.add(doctor)
        db.flush()
        for pmid in ("1000001", "1000002", "1000003"):
            db.add(
                DoctorJournalFeed(
                    doctor_id=doctor.id,
                    specialty="cardiology",
                    title="A guideline",
                    summary_html_en="Old English summary.",
                    source_pmid=pmid,
                )
            )
        db.commit()

    held = []

    async def briefing(**kwargs):
        held.append(private.pool.checkedout())
        return dict(GOOD)

    failures = [RuntimeError("injected write failure")]

    def fail_once(session, flush_context, instances):
        if failures:
            raise failures.pop()

    monkeypatch.setattr(worker, "_generate_multilingual_bottom_lines", briefing)
    event.listen(factory, "before_flush", fail_once)
    try:
        with factory() as db, _sql_on_the_event_loop() as on_loop:
            report = await worker.backfill_journal_briefings(db, limit=10)
            # The final count ends its transaction too: the cron route closes
            # the session on the loop (review Minor 6).
            left_open = db.in_transaction()
        with factory() as db:
            versions = [
                version
                for (version,) in db.query(DoctorJournalFeed.briefing_version).order_by(
                    DoctorJournalFeed.id
                )
            ]
    finally:
        private.dispose()

    assert held == [0, 0, 0], "connections held at each LLM call"
    assert left_open is False, "the final count left its transaction open"
    assert on_loop == [], f"SQL on the event loop: {[s[:40] for s in on_loop]}"
    assert (report["rewritten"], report["failed"]) == (2, 1), report
    version = worker.BRIEFING_PROMPT_VERSION
    assert versions == [None, version, version], "the failed row is retried next pass"
