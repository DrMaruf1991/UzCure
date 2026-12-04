import logging
from sqlalchemy.orm import Session
from sqlalchemy import or_
import re

from app.core.db_thread import db_in_thread, db_in_thread_released
from app.models.doctor_journal_feed import DoctorJournalFeed
from app.models.retraction_watch import RetractionWatch

# from app.models.medication import PlanMedication # Ensure these exist
# from app.models.patient import Patient, PatientDiagnosis, DoctorPatient

logger = logging.getLogger(__name__)

PUBMED_SEARCH_TEMPLATES = {
    "base_specialty": (
        '("{specialty_mesh}"[MeSH] OR "rehabilitation"[MeSH]) '
        'AND ("last {days} days"[CRDT]) '
        "AND (guideline[pt] OR randomized controlled trial[pt] "
        "OR systematic review[pt] OR meta-analysis[pt])"
    ),
    "disease_specific": (
        '("{icd10_mesh_term}"[MeSH]) '
        'AND ("rehabilitation"[MeSH] OR "exercise therapy"[MeSH] '
        'OR "physical therapy modalities"[MeSH]) '
        'AND ("last {days} days"[CRDT])'
    ),
    "drug_safety": (
        '("{drug_generic}"[Title/Abstract]) '
        'AND ("adverse effects"[Subheading] OR "drug interactions"[MeSH] '
        'OR "contraindications"[Subheading]) '
        'AND ("last {days} days"[CRDT])'
    ),
    "society_guideline": (
        '("{society_name}"[Corporate Author] OR "{society_abbr}"[Title]) '
        'AND ("guideline"[pt] OR "practice guideline"[pt]) '
        'AND ("last {days} days"[CRDT])'
    ),
}


class RetractionPreFilter:
    async def filter_article(self, article: dict, db: Session) -> dict:
        pmid = article.get("pmid")
        doi = article.get("doi")

        retraction = (
            db.query(RetractionWatch)
            .filter(
                or_(
                    RetractionWatch.pmid == pmid,
                    RetractionWatch.doi == doi,
                )
            )
            .first()
        )

        if retraction:
            if retraction.status == "retracted":
                article["retraction_status"] = "RETRACTED"
                article["pipeline_action"] = "BLOCK"
                article["retraction_reason"] = retraction.reason
                article["retraction_date"] = retraction.retraction_date.isoformat()
                return article
            elif retraction.status == "expression_of_concern":
                article["retraction_status"] = "EXPRESSION_OF_CONCERN"
                article["pipeline_action"] = "FLAG"
                article["eoc_note"] = retraction.reason
            elif retraction.status == "correction":
                article["retraction_status"] = "CORRECTED"
                article["pipeline_action"] = "PASS_WITH_NOTE"
                article["correction_doi"] = retraction.correction_doi
                article["correction_note"] = "This article has been corrected. See correction."
        else:
            article["retraction_status"] = "CLEAR"
            article["pipeline_action"] = "PASS"

        return article


class AppraisalEnrichment:
    def classify_study_design(self, pub_types, mesh_terms):
        if "guideline" in [p.lower() for p in pub_types]:
            return "practice_guideline"
        if "randomized controlled trial" in [p.lower() for p in pub_types]:
            return "RCT"
        if "systematic review" in [p.lower() for p in pub_types]:
            return "SR_MA"
        return "unknown"

    def extract_sample_size(self, abstract):
        match = re.search(r"n\s*=\s*(\d+)", abstract, re.IGNORECASE)
        if match:
            return int(match.group(1))
        return None

    def compute_rob_proxy(self, signals):
        risk_score = 0
        total_domains = 0
        total_domains += 1
        if signals.get("blinding") == "double_blind":
            risk_score += 0
        elif signals.get("blinding") == "single_blind":
            risk_score += 1
        elif signals.get("blinding") == "open_label":
            risk_score += 2
        else:
            risk_score += 1

        # simplified mapping here
        avg = risk_score / total_domains
        if avg < 0.5:
            return "low_risk"
        if avg < 1.5:
            return "some_concerns"
        return "high_risk"

    async def enrich_article(self, article: dict, db: Session) -> dict:
        signals = {}
        pub_types = article.get("publication_type", [])
        mesh = article.get("mesh_terms", [])
        abstract = article.get("abstract_text", "") or ""

        signals["study_design"] = self.classify_study_design(pub_types, mesh)
        signals["sample_size"] = self.extract_sample_size(abstract)

        signals["blinding"] = (
            "double_blind"
            if "Double-Blind Method" in mesh
            else "single_blind"
            if "Single-Blind Method" in mesh
            else "open_label"
            if any(t in mesh for t in ["Open Label", "Non-Randomized"])
            else "not_reported"
        )

        signals["multicenter"] = (
            "Multicenter Study" in pub_types
            or "multicenter" in abstract.lower()
            or "multicentre" in abstract.lower()
        )

        if signals["study_design"] == "RCT":
            signals["rob_proxy"] = self.compute_rob_proxy(signals)
        else:
            signals["rob_proxy"] = None

        article["appraisal_signals"] = signals
        return article


async def fetch_fda_alerts(med_name: str) -> list[dict]:
    # Placeholder for HTTP FDA API fetch
    return []


# Hard caps for stored journal-feed text (the LLM ignores soft char limits, so
# this is the real guarantee that a post stays compact). Truncates at a word
# boundary with an ellipsis.
_CAP_TITLE = 200
_CAP_SUMMARY = 240
_CAP_LINE = 160


def _clip(value: str | None, limit: int) -> str | None:
    if not value:
        return value
    v = value.strip()
    if len(v) <= limit:
        return v
    cut = v[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:—-")
    return (cut or v[:limit]) + "…"


"""
Version of the briefing prompt that wrote a row.

  1 (implicit, stored as NULL) — addressed every doctor as a "board-certified
      rehabilitation physician", so a cardiology guideline was rewritten into a
      rehabilitation frame.
  2 — addresses the doctor's OWN specialty and forbids reframing.

Bump this whenever a prompt change alters the MEANING of the output. Rows below
the current version are what the backfill rewrites; rows at it are left alone,
which is what makes the job idempotent and its cost bounded.
"""
BRIEFING_PROMPT_VERSION = 2


def _doctor_role(specialty: str | None) -> str:
    """
    How the briefing addresses the doctor it is written for.

    THE DEFECT THIS EXISTS TO REMOVE
    --------------------------------
    Captured live on www.uzcure.com. A cardiologist's News card, on the 2025
    AHA/ACC hypertension guideline, said:

        RU: "Скринируйте всех пациентов РЕАБИЛИТАЦИИ при АД >=130/80"
        UZ: "Barcha REABILITATSIYA bemorlarini >=130/80 da skrining qiling"

    The PubMed query had already been universalised — `fetch_pubmed_for_doctor`
    passes `restrict_to_rehab=False` and no longer intersects the search with
    rehabilitation three times. But that fix stopped at the search. The WRITING
    prompt still opened "You are writing ... for a board-certified
    rehabilitation physician", so a correctly-retrieved cardiology guideline was
    then rewritten INTO a rehabilitation frame by the model.

    A retrieval fix and a framing fix are two different fixes. This is the
    second one, and it is why the class of defect is only now closed.

    The specialty is free text from the doctor's own profile, so this normalises
    rather than matching against a list: an unknown value still produces a
    correct role, and an empty one falls back to a neutral phrase instead of
    naming the wrong discipline.
    """
    label = (specialty or "").strip().replace("_", " ")
    if not label or label.lower() in {"general", "unspecified", "none"}:
        return "physician in the specialty this article belongs to"
    return f"{label} specialist"


def _doctor_role_plural(specialty: str | None) -> str:
    """Plural form of `_doctor_role`, for addressing a readership."""
    label = (specialty or "").strip().replace("_", " ")
    if not label or label.lower() in {"general", "unspecified", "none"}:
        return "medical specialists"
    return f"{label} specialists"


async def _generate_multilingual_bottom_lines(
    title: str,
    abstract: str,
    study_design: str,
    journal_name: str = "",
    specialty: str = "",
) -> dict:
    """
    Call Claude to generate doctor-friendly multilingual content from an article abstract.

    Returns a dict with these keys (any may be missing on partial LLM output):
      - title_en/ru/uz        — the article title in each language (native rewrite)
      - bottom_line_en/ru/uz  — 1-sentence "what changed" takeaway
      - summary_en/ru/uz      — 3-5 sentence news-style synopsis (more than a translation)
      - relevance_to_doctor_en/ru/uz — "how this changes my practice" line
      - limitations_note_en/ru/uz    — "key caveat before applying" line
      - quality_narrative_en/ru/uz — short trustworthiness narrative (sample, design, COI)

    The prompt is explicitly tuned for a *clinical news briefing* tone (not academic
    compression): each language is written natively (not transliterated), with
    actionable framing for a working doctor.
    """
    try:
        from app.services.llm_router import get_llm_router

        abstract_preview = (abstract or "")[:2000]
        ctx_lines = []
        if journal_name:
            ctx_lines.append(f"Journal: {journal_name}")
        if specialty:
            # The raw column value ("general_surgery") is a database identifier.
            # Handing it to the model as-is teaches it to write the identifier
            # back out; normalise once, here, where the value enters the prompt.
            ctx_lines.append(f"Specialty: {(specialty or '').strip().replace('_', ' ')}")
        ctx_block = ("\n".join(ctx_lines) + "\n") if ctx_lines else ""

        prompt = (
            f"Article title: {title}\n"
            f"Study design: {study_design or 'unknown'}\n"
            f"{ctx_block}"
            f"Abstract:\n{abstract_preview}\n\n"
            "You are writing a VERY SHORT CLINICAL NEWS BRIEFING for a board-certified\n"
            f"{_doctor_role(specialty)}. Tone: practical, opinionated, news-feel —\n"
            "answer the doctor's question 'what changed and should I change what I do?'.\n"
            "Avoid academic jargon. Avoid passive voice. Lead with the takeaway.\n"
            "BE EXTREMELY TERSE: respect every char limit strictly; one short sentence\n"
            "per field unless stated. Do NOT pad or repeat. Brevity is the priority.\n\n"
            "Frame every field for THIS doctor's OWN field of practice. Do NOT\n"
            "reframe the article as rehabilitation, physiotherapy or exercise therapy\n"
            "unless the article itself is about them: a cardiologist reading a\n"
            "hypertension guideline must be told what it changes in CARDIOLOGY\n"
            "practice, not what to do on a rehabilitation ward.\n\n"
            "For Russian: use formal medical register suitable for Russian\n"
            f"{_doctor_role_plural(specialty)}; cite local clinical context where\n"
            "natural. For Uzbek: use\n"
            "plain professional Uzbek (Latin script), accessible to provincial doctors,\n"
            "no loan-word jargon. RU and UZ must be NATIVELY rewritten, not transliterations\n"
            "of the English text.\n\n"
            "Return ONLY valid JSON with EXACTLY these fields (EVERY field in ALL THREE "
            "languages — never leave a field in English when ru/uz is requested):\n"
            "{\n"
            '  "title_en": "The article title in clear English (you may lightly clean it).",\n'
            '  "title_ru": "Заголовок статьи на русском (естественный перевод, не транслитерация).",\n'
            '  "title_uz": "Maqola sarlavhasi o\'zbekcha (tabiiy tarjima, transliteratsiya emas).",\n'
            '  "bottom_line_en": "One sentence: what changed + why it matters (max 150 chars)",\n'
            '  "bottom_line_ru": "Одно предложение: что нового и почему важно (макс 150 симв)",\n'
            '  "bottom_line_uz": "Bir jumla: nima yangilik va nima uchun muhim (maks 150 belgi)",\n'
            '  "summary_en": "1-2 SHORT sentences: takeaway + one key number/design. Max 200 chars HARD.",\n'
            '  "summary_ru": "1-2 КОРОТКИХ предложения: вывод + одна ключевая цифра/дизайн. Макс 200 симв.",\n'
            '  "summary_uz": "1-2 QISQA jumla: xulosa + bitta asosiy raqam/dizayn. Maks 200 belgi.",\n'
            '  "relevance_to_doctor_en": "One line: how this changes my practice. Max 130 chars.",\n'
            '  "relevance_to_doctor_ru": "Одна строка: как это меняет практику. Макс 130 симв.",\n'
            '  "relevance_to_doctor_uz": "Bir qator: amaliyotni qanday o\'zgartiradi. Maks 130 belgi.",\n'
            '  "limitations_note_en": "One line: main caveat. Max 100 chars.",\n'
            '  "limitations_note_ru": "Одна строка: главное ограничение. Макс 100 симв.",\n'
            '  "limitations_note_uz": "Bir qator: asosiy cheklov. Maks 100 belgi.",\n'
            '  "quality_narrative_en": "One sentence: trust level — sample/design/key bias. Max 140 chars.",\n'
            '  "quality_narrative_ru": "Одно предложение: доверие — выборка/дизайн/смещение. Макс 140 симв.",\n'
            '  "quality_narrative_uz": "Bir jumla: ishonch — tanlanma/dizayn/xolislik. Maks 140 belgi."\n'
            "}\n"
            "Respect every char limit. No markdown fences. No commentary."
        )

        _router = get_llm_router()
        response = await _router.generate_subtask(
            prompt,
            max_tokens=1200,
            system_instruction=(
                "You are a multilingual clinical news writer for "
                f"{_doctor_role_plural(specialty)}. Output strictly valid JSON. Each "
                "language is written natively in its own clinical register — never a "
                "transliteration."
            ),
        )
        raw = (response.text or "").strip()
        # Strip markdown fences if present
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        import json

        data = json.loads(raw.strip())
        return data
    except Exception as exc:
        logger.warning(f"[EducationNewsWorker] Multilingual bottom-line generation failed: {exc}")
        return {}


async def fetch_pubmed_for_doctor(
    db: Session,
    doctor_id: int,
    specialty: str,
    max_results: int = 10,
    subspecialties: "list[str] | None" = None,
) -> dict:
    """
    Fetches articles from PubMed using PubMedService based on doctor's specialty
    and saves them to DoctorJournalFeed with multilingual summaries.

    Returns a REPORT, not a bare count. The count alone cannot tell you whether
    the feed was built from the right query — a rehab-locked search returning 10
    rows looks identical to a correct one. The report carries the specialty that
    was resolved, the domain terms it expanded to, the societies included, and
    the exact PubMed term sent, so the caller (and the cron trigger endpoint)
    can assert on what actually ran instead of trusting a number.
    """
    from app.services.rehab.pubmed_service import PubMedService
    from app.services.eb_ingestion_service import SPECIALTY_ALIASES

    from app.services.specialty_domains import domain_terms, parent_specialty

    clean_specialty = (specialty or "").strip().lower().replace(" ", "_")
    normalized_specialty = SPECIALTY_ALIASES.get(clean_specialty, clean_specialty)

    _report: dict = {
        "doctor_id": doctor_id,
        "specialty": specialty,
        "resolved_specialty": normalized_specialty,
        "parent_specialty": parent_specialty(normalized_specialty),
        "domain_terms": list(domain_terms(normalized_specialty)),
        "societies": [],
        "query": "",
        "rehab_restricted": False,
        "pmids_returned": 0,
        "ingested": 0,
        "error": None,
    }

    pubmed = PubMedService(db=db)

    # A doctor's feed covers their SPECIALTY, not the rehabilitation slice of
    # it. This used to be `f"{normalized_specialty} rehabilitation"` with
    # intervention="rehabilitation", which — together with the rehab clause
    # inside PubMedService — intersected the query with rehabilitation three
    # times. A cardiologist therefore received cardiac-rehab papers only;
    # general cardiology and cardiac surgery could not appear at all.
    #
    # `domain_terms` expands the specialty to its medical AND surgical arms and
    # resolves any subspecialty to its parent, so this holds for every
    # specialty rather than a listed few.
    from app.services.specialty_domains import (
        combined_domain_query,
        combined_domain_terms,
        combined_society_terms,
    )

    # A doctor's DECLARED subspecialties widen the search. DoctorEBPreferences
    # has carried this array all along and the ingestion never read it, so a
    # cardiologist who also declared electrophysiology got neither term.
    if subspecialties is None:
        try:
            from app.models.eb_notification import DoctorEBPreferences

            _prefs = await db_in_thread_released(
                db,
                lambda: (
                    db.query(DoctorEBPreferences)
                    .filter(DoctorEBPreferences.doctor_id == doctor_id)
                    .first()
                ),
            )
            if _prefs:
                subspecialties = list(_prefs.subspecialties or [])
                # A preference-level specialty overrides the profile default:
                # it is the one the doctor chose deliberately.
                if _prefs.specialty:
                    normalized_specialty = SPECIALTY_ALIASES.get(
                        _prefs.specialty.strip().lower().replace(" ", "_"),
                        _prefs.specialty.strip().lower().replace(" ", "_"),
                    )
                    _report["resolved_specialty"] = normalized_specialty
        except Exception as exc:  # noqa: BLE001 - preferences must never block ingestion
            logger.warning(
                "[EducationNewsWorker] preference lookup failed for doctor=%s: %s",
                doctor_id,
                type(exc).__name__,
            )
            # The failed read's transaction would otherwise stay open across the
            # PubMed requests below. Nothing read from this session is used after.
            await db_in_thread(db.rollback)
    subspecialties = [s for s in (subspecialties or []) if isinstance(s, str) and s.strip()]
    _report["subspecialties"] = list(subspecialties)

    # The preference block above may have replaced the specialty, so the derived
    # fields are recomputed here rather than left describing the profile default.
    # The empty check also lives HERE, not before the lookup: a doctor whose
    # specialty is set only in their preferences would otherwise be rejected as
    # having none.
    _report["resolved_specialty"] = normalized_specialty
    _report["parent_specialty"] = parent_specialty(normalized_specialty)
    _report["domain_terms"] = list(combined_domain_terms(normalized_specialty, subspecialties))
    if not normalized_specialty and not subspecialties:
        _report["error"] = "no_specialty"
        return _report

    condition = combined_domain_query(normalized_specialty, subspecialties)
    if not condition:
        logger.warning(
            "[EducationNewsWorker] no search domain for specialty=%r; skipping doctor=%s",
            specialty,
            doctor_id,
        )
        _report["error"] = "no_domain"
        return _report

    societies = combined_society_terms(normalized_specialty, subspecialties)
    if societies:
        # Acknowledged bodies are ORed into the condition, never ANDed: their
        # guidelines should be reachable, not required.
        condition = f"{condition} OR " + " OR ".join(f'"{s}"[Title/Abstract]' for s in societies)
    _report["societies"] = list(societies)

    try:
        articles, audit = await pubmed.search(
            condition=condition,
            intervention="",
            max_results=max_results,
            date_window_years=5,
            apply_decay=True,
            apply_retraction_filter=True,
            apply_suppression=True,
            restrict_to_rehab=False,
        )

        # The system stating its own condition: the exact term PubMed received.
        # A rehab-locked query and a correct one both return rows; only this
        # tells them apart.
        _report["query"] = getattr(audit, "full_query_string", "") or ""
        low = _report["query"].lower()
        _report["rehab_restricted"] = "rehabilitation" in low or "physical therapy" in low

        # The session's work runs in the threadpool, off the event loop the
        # scheduler awaits this on, and every read ends its transaction in its
        # own hop, so none stays open across the PubMed requests or the
        # per-article LLM calls: reads, then one write (P2-T18).
        def _already_in_feed() -> set:
            pmids = [str(getattr(a, "pmid", "") or "").strip() for a in articles]
            rows = (
                db.query(DoctorJournalFeed.source_pmid)
                .filter(
                    DoctorJournalFeed.doctor_id == doctor_id,
                    DoctorJournalFeed.source_pmid.in_([p for p in pmids if p]),
                )
                .all()
            )
            return {row.source_pmid for row in rows}

        existing = await db_in_thread_released(db, _already_in_feed)
        feeds = []
        for article in articles:
            pmid = str(getattr(article, "pmid", "") or "").strip()
            if not pmid:
                continue

            if pmid in existing:
                continue

            authors = getattr(article, "authors", [])
            authors_str = ", ".join(authors[:3]) if authors else None
            abstract_en = getattr(article, "abstract", None) or getattr(article, "summary", None)
            title = getattr(article, "title", "Untitled")
            study_design = (
                getattr(article, "appraisal_signals", {}).get("study_design", "")
                if hasattr(article, "appraisal_signals")
                else None
            )

            # Generate multilingual summaries using Claude (best-effort)
            journal_name = getattr(article, "journal", "") or ""
            ml = await _generate_multilingual_bottom_lines(
                title,
                abstract_en or "",
                study_design or "",
                journal_name=journal_name,
                specialty=specialty,
            )

            # Native rewrite preferred over raw abstract — fall back to abstract if LLM failed.
            summary_html_en = _clip(ml.get("summary_en") or abstract_en, _CAP_SUMMARY)

            # Don't persist a contentless ("chala") row: a guideline with no
            # abstract AND a failed LLM call would otherwise show only a title +
            # source. Skip it — the next ingestion run retries (no row saved).
            if not (summary_html_en and summary_html_en.strip()):
                continue

            feed = DoctorJournalFeed(
                doctor_id=doctor_id,
                specialty=specialty,
                source_pmid=pmid,
                source_doi=getattr(article, "doi", None),
                title=_clip(ml.get("title_en") or title, _CAP_TITLE),
                title_uz=_clip(ml.get("title_uz"), _CAP_TITLE),
                title_ru=_clip(ml.get("title_ru"), _CAP_TITLE),
                authors_short=authors_str,
                journal_name=journal_name,
                pub_date=getattr(article, "year", ""),
                summary_html_en=summary_html_en,
                summary_html_ru=_clip(ml.get("summary_ru"), _CAP_SUMMARY),
                summary_html_uz=_clip(ml.get("summary_uz"), _CAP_SUMMARY),
                clinical_bottom_line_en=_clip(ml.get("bottom_line_en"), _CAP_LINE),
                clinical_bottom_line_ru=_clip(ml.get("bottom_line_ru"), _CAP_LINE),
                clinical_bottom_line_uz=_clip(ml.get("bottom_line_uz"), _CAP_LINE),
                quality_narrative_en=_clip(ml.get("quality_narrative_en"), _CAP_LINE),
                quality_narrative_ru=_clip(ml.get("quality_narrative_ru"), _CAP_LINE),
                quality_narrative_uz=_clip(ml.get("quality_narrative_uz"), _CAP_LINE),
                relevance_to_doctor=_clip(ml.get("relevance_to_doctor_en"), _CAP_LINE),
                relevance_to_doctor_uz=_clip(ml.get("relevance_to_doctor_uz"), _CAP_LINE),
                relevance_to_doctor_ru=_clip(ml.get("relevance_to_doctor_ru"), _CAP_LINE),
                limitations_note=_clip(ml.get("limitations_note_en"), _CAP_LINE),
                limitations_note_uz=_clip(ml.get("limitations_note_uz"), _CAP_LINE),
                limitations_note_ru=_clip(ml.get("limitations_note_ru"), _CAP_LINE),
                retraction_status="CLEAR",
                is_read=False,
                study_design=study_design,
                briefing_version=BRIEFING_PROMPT_VERSION,
            )
            feeds.append(feed)

        if feeds:
            await db_in_thread(lambda: (db.add_all(feeds), db.commit()))

        _report["ingested"] = len(feeds)
        _report["pmids_returned"] = len(getattr(audit, "pmids_returned", []) or [])
        return _report
    except Exception as e:
        logger.error(f"[EducationNewsWorker] Failed to fetch PubMed for doctor {doctor_id}: {e}")
        await db_in_thread(db.rollback)
        _report["error"] = type(e).__name__
        return _report


async def backfill_journal_briefings(
    db,
    limit: int = 10,
    feed_id: int | None = None,
    dry_run: bool = False,
) -> dict:
    """
    Rewrite briefings that were produced by an older prompt.

    WHY A BACKFILL IS NEEDED AT ALL
    -------------------------------
    Fixing the prompt fixed nothing that already exists. The prompt runs only on
    NEWLY INGESTED rows, and ingestion dedupes by PMID, so re-running the feed
    job reported exactly this against production:

        pmids_returned: 10   ingested: 0   errors: 0

    Ten articles found, nothing written, and every existing card still saying
    «Скринируйте всех пациентов реабилитации» on a cardiology guideline. A green
    response that means "nothing happened" — the same shape as the `created=0,
    errors=0` results that hid four different defects earlier in this codebase.

    WHAT IT REPORTS, AND WHY IN THIS MUCH DETAIL
    --------------------------------------------
    Per row: whether it was rewritten, skipped, or failed, and WHY. A caller
    must be able to tell "there was nothing stale left" from "every call to the
    model failed" — both of which otherwise land as `rewritten: 0`.

    SAFETY
    ------
    - A row is written only if the model returned usable text. A partial or
      empty response leaves the row untouched rather than blanking a card.
    - `briefing_version` is stamped ONLY on success, so a failed row is retried
      by the next pass instead of being marked done.
    - Each row commits on its own. A failure at row 7 keeps rows 1-6.
    - `limit` is capped by the caller; this spends LLM tokens per row.
    """
    from app.models.doctor_journal_feed import DoctorJournalFeed

    report = {
        "scanned": 0,
        "rewritten": 0,
        "skipped": 0,
        "failed": 0,
        "remaining": 0,
        "dry_run": bool(dry_run),
        "target_version": BRIEFING_PROMPT_VERSION,
        "rows": [],
    }

    stale = or_(
        DoctorJournalFeed.briefing_version.is_(None),
        DoctorJournalFeed.briefing_version < BRIEFING_PROMPT_VERSION,
    )

    def _rows():
        q = db.query(DoctorJournalFeed)
        if feed_id is not None:
            q = q.filter(DoctorJournalFeed.id == feed_id)
        else:
            q = q.filter(stale)
        # Oldest first: the rows a doctor has had longest are the ones that have
        # been wrong longest.
        rows = q.order_by(DoctorJournalFeed.id.asc()).limit(limit).all()
        # Detached, a row keeps what it loaded: a failed write's rollback cannot
        # expire the rows still to come into a load on the loop, in a
        # transaction held across that row's LLM call.
        for row in rows:
            db.expunge(row)
        return rows

    def _write_row(row, ml: dict) -> str | None:
        """One row's rewrite in one short hop; the LLM calls run between hops."""
        try:
            db.add(row)
            _apply_briefing(row, ml)
            row.briefing_version = BRIEFING_PROMPT_VERSION
            db.commit()
            return None
        except Exception as exc:  # noqa: BLE001
            db.rollback()
            return f"commit failed: {type(exc).__name__}"

    # The read ends its transaction in its hop: nothing is held across the LLM.
    rows = await db_in_thread_released(db, _rows)

    for row in rows:
        report["scanned"] += 1
        entry = {"id": row.id, "specialty": row.specialty, "outcome": "", "reason": None}

        if not (row.title and str(row.title).strip()):
            entry["outcome"] = "skipped"
            entry["reason"] = "no title to re-brief from"
            report["skipped"] += 1
            report["rows"].append(entry)
            continue

        if dry_run:
            entry["outcome"] = "would_rewrite"
            report["rows"].append(entry)
            continue

        try:
            # The abstract is not stored, so the existing English summary is the
            # best source text available. That is a real limitation and it is
            # stated here rather than hidden: the rewrite re-FRAMES the briefing
            # for the right specialty, it does not re-read the paper.
            source = (row.summary_html_en or "") + "\n" + (row.clinical_bottom_line_en or "")
            ml = await _generate_multilingual_bottom_lines(
                title=str(row.title),
                abstract=source.strip(),
                study_design=row.study_design or "unknown",
                journal_name=row.journal_name or "",
                specialty=row.specialty or "",
            )
        except Exception as exc:  # noqa: BLE001 - reported, not swallowed
            entry["outcome"] = "failed"
            entry["reason"] = type(exc).__name__
            report["failed"] += 1
            report["rows"].append(entry)
            continue

        if not ml or not (ml.get("summary_en") or "").strip():
            # Never blank a card because the model had a bad day.
            entry["outcome"] = "failed"
            entry["reason"] = "model returned no usable summary"
            report["failed"] += 1
            report["rows"].append(entry)
            continue

        commit_failure = await db_in_thread(lambda: _write_row(row, ml))
        if commit_failure:
            entry["outcome"] = "failed"
            entry["reason"] = commit_failure
            report["failed"] += 1
            report["rows"].append(entry)
            continue

        entry["outcome"] = "rewritten"
        report["rewritten"] += 1
        report["rows"].append(entry)

    # Released too: the cron route closes the session on the loop.
    report["remaining"] = await db_in_thread_released(
        db, lambda: db.query(DoctorJournalFeed).filter(stale).count()
    )
    return report


def _apply_briefing(row, ml: dict) -> None:
    """
    Copy a generated briefing onto a row, field by field.

    Only fields the model actually returned are written. A missing key leaves
    the existing text in place — a half-filled response must not turn a complete
    card into a mostly-empty one.
    """

    def put(attr: str, key: str, cap: int) -> None:
        value = ml.get(key)
        if isinstance(value, str) and value.strip():
            setattr(row, attr, _clip(value, cap))

    put("title", "title_en", _CAP_TITLE)
    put("title_ru", "title_ru", _CAP_TITLE)
    put("title_uz", "title_uz", _CAP_TITLE)
    put("summary_html_en", "summary_en", _CAP_SUMMARY)
    put("summary_html_ru", "summary_ru", _CAP_SUMMARY)
    put("summary_html_uz", "summary_uz", _CAP_SUMMARY)
    put("clinical_bottom_line_en", "bottom_line_en", _CAP_LINE)
    put("clinical_bottom_line_ru", "bottom_line_ru", _CAP_LINE)
    put("clinical_bottom_line_uz", "bottom_line_uz", _CAP_LINE)
    put("relevance_to_doctor", "relevance_to_doctor_en", _CAP_LINE)
    put("relevance_to_doctor_ru", "relevance_to_doctor_ru", _CAP_LINE)
    put("relevance_to_doctor_uz", "relevance_to_doctor_uz", _CAP_LINE)
    put("limitations_note", "limitations_note_en", _CAP_LINE)
    put("limitations_note_ru", "limitations_note_ru", _CAP_LINE)
    put("limitations_note_uz", "limitations_note_uz", _CAP_LINE)
    put("quality_narrative_en", "quality_narrative_en", _CAP_LINE)
    put("quality_narrative_ru", "quality_narrative_ru", _CAP_LINE)
    put("quality_narrative_uz", "quality_narrative_uz", _CAP_LINE)
