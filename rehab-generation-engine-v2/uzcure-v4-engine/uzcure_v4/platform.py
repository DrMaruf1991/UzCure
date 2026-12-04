"""v4 result -> the UzCure platform's wire contracts (strategy compact_v4).

The platform pipeline accepts an injected answer exactly as a dispatched one (its single_llm path) and then runs its
own deterministic gates, verification bookkeeping, signature and doctor approval unchanged. This module only
TRANSLATES what v4 established; it never invents a clinical value:
  * a fact whose quotation cannot be tied to the platform's numbered sentences is NOT passed on (reported in `dropped`);
  * a field the platform requires but v4 did not assess is the platform's own honest "unknown", never a guess;
  * a safety domain v4 did not answer is reported RELEVANT (to be reviewed), never "not relevant".
Contract: rehab-llm-functions/2.3.0 assessment (`PATIENT_CONTEXT_ASSESSMENT_SCHEMA`, sentence-citation form).
"""
from __future__ import annotations

import json
import re
import unicodedata

from .medication import frequency_restates_schedule, wording_states
from .registry import shown_name
from .prescription_authority import authored_dimension_violations, prescription_hold
from . import core as P
from .engine import CLASS_NAME, PLATFORM_DOMAINS, WIRE, active_languages, collect_registry_texts, equivalent_in

CONTRACT_VERSION = "rehab-llm-functions/2.3.0"
_SENT = re.compile(r"\[s(\d+)\]\s*")

# v4 fact kind -> platform record category, used only when the model's own category is absent (older answers)
KIND_CATEGORY = {"diagnosis": "index_condition", "surgery": "procedure", "history": "past_problem",
                 "function": "functional_status", "symptom": "patient_story", "measurement": "diagnostic_result",
                 "medication": "medication", "environment": "social_history", "goal": "plan_of_care",
                 "negative_finding": "index_condition", "other": "patient_story"}
PRESENCE = {"present": "present", "absent": "negated", "uncertain": "unknown"}
ACUTE = {"stable": ("NONE", "PROCEED"), "needs_clinician_check": ("UNCERTAIN", "PROCEED"),
         "emergency": ("CURRENT_UNRESOLVED", "BLOCK")}


_SEARCH_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9'()/+,.-]*")


def search_terms(text: str) -> str:
    """The platform's PubMed term grammar: ASCII words joined by single spaces (its schema pattern)."""
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
    return " ".join(_SEARCH_WORD.findall(ascii_text))[:200]


def parse_sentences(rendered: str) -> dict[str, str]:
    """The platform's numbered case ("[s1] … [s2] …") -> {"s1": text, …}. Text outside a marker has no id."""
    parts = _SENT.split(rendered or "")
    out: dict[str, str] = {}
    for i in range(1, len(parts) - 1, 2):
        out[f"s{parts[i]}"] = parts[i + 1].strip()
    return out


def _n(text: str) -> str:
    return P.norm(unicodedata.normalize("NFC", text or ""))


def sentence_ids(quote: str, sentences: dict[str, str]) -> list[str] | None:
    """The ids of the consecutive sentence(s) that contain the quotation, or None when it is not in the case."""
    # a quotation may carry sentence markers copied from the numbered case ("… mm sim. [s37] ust.")
    q = _n(_SENT.sub("", quote or ""))
    if not q:
        return None
    ids = list(sentences)
    norm = [_n(sentences[i]) for i in ids]
    for i, t in enumerate(norm):
        if q in t:
            return [ids[i]]
    for width in (2, 3, 4):  # a quotation that runs across a sentence boundary
        for i in range(len(ids) - width + 1):
            if q in " ".join(norm[i:i + width]):
                return ids[i:i + width]
    # v4 admits a quotation when >= 85% of its words are in the case (P.quote_ok). The platform rebuilds the quotation
    # verbatim FROM the cited sentences, so the narrowest window holding those words is cited (never a guess: below
    # the same 85% the fact is not passed on).
    qt = P.toks(q)
    if not qt:
        return None
    for width in (1, 2, 3):
        best, best_i = 0.0, -1
        for i in range(len(ids) - width + 1):
            words = set(P.toks(" ".join(norm[i:i + width])))
            share = sum(t in words for t in qt) / len(qt)
            if share > best:
                best, best_i = share, i
        if best >= 0.85:
            return ids[best_i:best_i + width]
    return None


REFUSED = {"UNSUPPORTED", "UNSAFE"}


def refused_refs(job: dict) -> set:
    """Refs the final v4 verification did not support (after repair and recheck)."""
    return {i["ref"] for i in (job.get("verify") or {}).get("items") or [] if i.get("verdict") in REFUSED}


def presented_absences(a: dict, refuted: set | None = None) -> list[tuple[int, str]]:
    """The absence claims presented to the platform, in order (index i -> v4 verify ref mi<i>)."""
    return [(i, m) for i, m in enumerate(a.get("missing_information") or []) if f"mi{i}" not in (refuted or set())]


def medication_aliases(a: dict) -> dict[str, list[str]]:
    """A present fact of kind medication -> the v4 medicine(s) (M*) it names.

    v4 extracts a medicine twice: as a fact ("Takes warfarin", F10) and in its medication list (M1), from which the
    schedule is built. Passed on as two current medicines, the platform found F10..F14 "neither scheduled nor declared
    omitted" (replay of run 3, 2026-11-18). A fact is one medicine of the list when the medicine's generic or written
    name is in the fact's own English text; a fact naming none stays a fact of its own (the doctor is told)."""
    out: dict[str, list[str]] = {}
    for f in a.get("facts") or []:
        if f.get("kind") != "medication" or f.get("status") != "present":
            continue
        text = f" {_n(f.get('text_en', ''))} "
        named = [m["id"] for m in a.get("medications") or []
                 if any(f" {_n(x)} " in text for x in (m.get("name_generic_en"), m.get("name_as_written")) if x)]
        if named:
            out[f["id"]] = named
    return out


def resolve(ids, aliases: dict) -> list[str]:
    """Source ids with each medication fact replaced by the medicine(s) it names."""
    return list(dict.fromkeys(x for i in ids for x in aliases.get(i, [i])))


def domain_queries(a: dict, source_id: str = "") -> list[tuple[str, dict]]:
    """(query_id, safety-domain answer) of every evidence question passed to the platform, in its order."""
    out = []
    answered = {d["domain"]: d for d in a.get("safety_domains") or []}
    primary = next(iter(list(a.get("unmapped_conditions") or []) + list(a.get("condition_codes") or [])), "") \
        or a.get("summary_en", "")
    for dom in PLATFORM_DOMAINS:
        d = answered.get(dom)
        if d and d["relevant"] and d["question_en"] and search_terms((d.get("condition_en") or "").strip() or primary):
            out.append((f"Q{len(out) + 1}", d))
    return out


# THE PLATFORM'S OWN ORTHOGRAPHY RULE for "the same medicine name in another script" (its medicine_identity
# `same_name_in_another_script`, engine 010720d, copied letter for letter): a translated medicine name is kept only when
# it folds to the English generic name, so a translation can never present another medicine.
_CYR_LAT = {"а": "a", "б": "b", "в": "v", "г": "g", "ғ": "g", "д": "d", "е": "e", "ё": "e", "ж": "j", "з": "z",
            "и": "i", "й": "i", "і": "i", "к": "k", "қ": "k", "л": "l", "м": "m", "н": "n", "о": "o", "ў": "o",
            "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "k", "ҳ": "h", "ц": "ts", "ч": "ch",
            "ш": "sh", "щ": "sh", "ъ": "", "ы": "i", "ь": "", "э": "e", "ю": "iu", "я": "ia"}
_MARKS = str.maketrans("", "", "'ʻʼ‘’`")
_DIGRAPHS = (("ph", "f"), ("th", "t"), ("rh", "r"), ("ch", "k"), ("ae", "e"), ("oe", "e"), ("ck", "k"),
             ("x", "ks"), ("qu", "kv"), ("q", "k"), ("w", "v"))
_NAME_PART = re.compile(r"[^\W_]+")


def _spelling_fold(token: str) -> str:
    text = unicodedata.normalize("NFKC", str(token)).casefold().translate(_MARKS)
    text = "".join(_CYR_LAT.get(ch, ch) for ch in text)
    if text.isdigit():
        return text
    for written, folded in _DIGRAPHS:
        text = text.replace(written, folded)
    text = re.sub(r"c(?=[eiy])", "s", text).replace("c", "k")
    text = text.replace("ts", "s").replace("z", "s").replace("h", "g").replace("y", "i")
    text = re.sub(r"(.)\1+", r"\1", text)
    text = re.sub(r"um$", "", text)
    return re.sub(r"[aeiou]+$", "", text) or text


# words that join or describe the parts of a combination name, never a medicine of their own ("calcium + D3" =
# "kalsiy va D3 vitamini"; dev 2026-11-21: such a correct name was held as a substituted synonym)
_NAME_JOINERS = frozenset({"and", "with", "plus", "va", "bilan", "ва", "билан", "и", "с", "vitamin", "vitamini",
                           "витамин", "витамини", "витамина"})


def _folds(token: str) -> set[str]:
    """A token's spellings: Uzbek Latin x is the Cyrillic kh (xolekalsiferol = холекальциферол), English x is ks."""
    out = {_spelling_fold(token)}
    if "x" in token:
        out.add(_spelling_fold(token.replace("x", "х")))
    return out


def same_medicine_name(written: str, read: str) -> bool:
    def parts(text: str) -> list[str]:
        return [x for x in _NAME_PART.findall(unicodedata.normalize("NFKC", text or "").casefold()) if x not in _NAME_JOINERS]
    left, right = parts(written), parts(read)
    if not left or len(left) != len(right):
        return False
    pool = [_folds(x) for x in right]
    for x in left:  # every written part matches a distinct read part under some spelling
        hit = next((i for i, f in enumerate(pool) if f & _folds(x)), None)
        if hit is None:
            return False
        pool.pop(hit)
    return True


def assessment(a: dict, *, source_id: str, sentences: dict[str, str], policy_version: str,
               searches: list | None = None, refuted: set | None = None) -> tuple[dict, list]:
    """v4 ASSESS (platform contract) -> the platform's assessment answer. Returns (answer, dropped).
    `searches` = v4's evidence_searches: each question's need_state is what v4 actually found (SUPPORTED when an
    applicable source was found, else CLINICAL_EVIDENCE_GAP) - measured, never assumed."""
    found = {x.get("domain"): int(x.get("applicable") or 0) for x in searches or [] if x.get("source") == "PubMed"}
    dropped: list[dict] = []
    facts: list[dict] = []
    fields_used: set[str] = set()

    def cite(item_id: str, quote: str) -> list[str] | None:
        ids = sentence_ids(quote, sentences)
        if ids is None:
            dropped.append({"ref": item_id, "reason": "quotation not found in the platform's numbered case"})
        return ids

    aliases = medication_aliases(a)
    for f in a["facts"]:
        if f["id"] in aliases:  # the same medicine as an M* row: passed on once, as that medicine
            continue
        ids = cite(f["id"], f["source_quote"])
        if ids is None:
            continue
        field = (f.get("field") or "").strip() or "unclassified"
        fields_used.add(field)
        facts.append({
            "fact_id": f["id"], "field": field,
            "category": f.get("category") or KIND_CATEGORY.get(f["kind"], "patient_story"),
            "value": f["text_en"], "source_id": source_id, "source_sentence_ids": ids,
            "presence": PRESENCE[f["status"]], "temporality": f.get("temporality") or "unknown",
            "certainty": "unknown", "reporter": "unknown", "laterality": f.get("laterality") or "unknown",
        })
    for m in a["medications"]:  # every medicine is a fact the platform's medicine identity reads
        ids = cite(m["id"], m["source_quote"])
        if ids is None:
            continue
        fields_used.add("medication")
        facts.append({
            "fact_id": m["id"], "field": "medication", "category": "medication",
            "value": " ".join(x for x in (m["name_generic_en"], m["dose_text_en"] or "", m["frequency_text_en"] or "") if x),
            "source_id": source_id, "source_sentence_ids": ids, "dose": m["dose_text_en"] or "",
            # medicine_names: the English generic (INN) name of each component; the original-script name is the mention
            "medicine_names": [x.strip()[:80] for x in re.split(r"[/+]", m["name_generic_en"] or "") if x.strip()],
            "medicine_mentions": [{"source_name_as_written": m["name_as_written"]}],
            "presence": "negated" if m["status_in_case"] == "stopped" else "present",
            "temporality": "historical" if m["status_in_case"] == "stopped" else "current",
            "certainty": "unknown", "reporter": "unknown", "laterality": "unknown",
        })
    case_restrictions = []
    for r in a["restrictions"]:  # a restriction is stated by the case: it is also a fact the platform can cite
        ids = cite(r["id"], r["source_quote"])
        if ids is None:
            continue
        fields_used.add("restriction")
        facts.append({"fact_id": r["id"], "field": "restriction", "category": "plan_of_care", "value": r["text_en"],
                      "source_id": source_id, "source_sentence_ids": ids, "presence": "present",
                      "temporality": "current", "certainty": "unknown", "reporter": "unknown",
                      "laterality": "unknown"})
        case_restrictions.append({"kind": r.get("kind") or "other", "fact_ids": [r["id"]], "origin_ids": [source_id]})

    # medicines and restrictions are added to the facts HERE (from v4's own medication / restriction extraction, which
    # never holds identifiers): they are clinical by construction. Measured 2026-11-18: left unclassified, the
    # platform's privacy gate withheld every medicine and every doctor restriction.
    classified = {"medication": "CLINICAL_REQUIRED", "restriction": "CLINICAL_REQUIRED",
                  **{c["field"]: c["classification"] for c in a.get("field_classifications") or []
                     if c["field"] not in ("medication", "restriction")}}
    # a field the model did not classify stays UNKNOWN: the platform's privacy gate withholds it (fail closed)
    field_classifications = [{"field": f, "classification": classified.get(f, "UNKNOWN_CLASSIFICATION")}
                             for f in sorted(fields_used)]

    kept_ids = {f["fact_id"] for f in facts}
    kept_absences = presented_absences(a, refuted)
    current, disposition = ACUTE[a["acute_status"]]
    # THE CONCERN KEEPS ITS WORDS: each red flag reaches the doctor with v4's own sentence and the case quote it rests
    # on, in the platform's hold_details shape (clinical_hold.project_clinical_hold_details checks the quote against
    # the case; an unmatched quote keeps the words marked unverified). With hold_details None every finding reached
    # the acute review as "no description" (preview 2026-11-20, job a589bb93: 7 findings, integrity code
    # CONCERN_WITHOUT_WORDS).
    # The platform's schema (llm_functions._HOLD_DETAILS) requires all five keys and a non-empty quote for the
    # concern; v4 states no urgency, action or reassessment criteria, so those are null / empty, never invented.
    # Without a quote the concern cannot be sent in that shape: the finding keeps hold_details None as before.
    def hold_details(rf: dict) -> dict | None:
        text, quote = (rf.get("text_en") or "").strip(), (rf.get("source_quote") or "").strip()
        if not text or not quote:
            return None
        evidence = {"source_id": source_id, "source_quote": quote}
        return {"patient_specific_concern": {"text": text, **evidence}, "supporting_evidence": [evidence],
                "urgency": None, "required_action": None, "reassessment_criteria": []}

    acute = [{"rule_id": f"v4_red_flag_{i + 1}", "state": "PRESENT",
              "currency": "CURRENT_UNRESOLVED" if a["acute_status"] == "emergency" else "UNCLEAR",
              "source_ids": [source_id], "missing_information": [], "hold_details": hold_details(rf)}
             for i, rf in enumerate(a.get("red_flag_details") or [])]

    # the patient's condition as the case names it (codes are the registry vocabulary's own labels)
    primary_condition = next(iter(list(a["unmapped_conditions"]) + list(a["condition_codes"])), "") or a["summary_en"]
    answered = {d["domain"]: d for d in a["safety_domains"]}
    relevance, queries = [], []
    for dom in PLATFORM_DOMAINS:
        d = answered.get(dom)
        if d is None:
            relevance.append({"safety_domain": dom, "relevant": True, "origin_ids": [source_id],
                              "reason": "not answered by the assessment - to be reviewed"})
            continue
        relevance.append({"safety_domain": dom, "relevant": bool(d["relevant"]), "origin_ids": [source_id],
                          "reason": d["question_en"] or "not relevant for this patient"})
        if d["relevant"] and d["question_en"]:
            condition = (d.get("condition_en") or "").strip() or primary_condition
            intervention = question_topic(d)
            if not search_terms(condition):  # nothing searchable: the question is not passed on as a query
                dropped.append({"ref": dom, "reason": "evidence question has no searchable condition"})
                continue
            queries.append({
                "query_id": f"Q{len(queries) + 1}", "condition": condition, "intervention": intervention,
                "population": d.get("population_en") or "", "rehabilitation_phase": d.get("phase_en") or "",
                "drugs": list(d["drugs"]), "domain": dom, "status": "REQUIRED", "reason": d["question_en"],
                "origin_ids": [source_id],
                "search_condition": search_terms(d.get("search_condition_en") or "") or search_terms(condition),
                "search_intervention": search_terms(d.get("search_intervention_en") or "") or search_terms(intervention) or search_terms(dom.replace("_", " ")),
                "safety_domain": dom, "safety_question": True,
                "need_state": "SUPPORTED" if found.get(dom) else "CLINICAL_EVIDENCE_GAP",
            })

    answer = {
        "contract_version": CONTRACT_VERSION, "policy_version": policy_version, "facts": facts,
        "data_quality": {
            # an absence claim the verifier refuted against the case is not presented
            "missing_required_facts": [m for _, m in kept_absences],
            "blocking_missing_facts": [b for i, b in enumerate(a.get("blocking_missing") or [])
                                       if f"bl{i}" not in (refuted or set())],
            "contradictions": [{"kind": "case_contradiction", "first_source_id": source_id,
                                "second_source_id": source_id, "detail": c["detail_en"]}
                               for i, c in enumerate(a.get("contradictions") or []) if f"ct{i}" not in (refuted or set())],
        },
        "field_classifications": field_classifications,
        "acute_findings": acute, "current_acute_status": current, "proposed_disposition": disposition,
        "disposition_reason": a.get("platform_disposition_reason") or "No acute finding that needs urgent care is stated in the case.",
        "evidence_queries": queries,
        "registry_targeting": {"specialties": [], "body_regions": [],
                               "condition_keywords": list(a["condition_codes"]) + list(a["unmapped_conditions"])},
        # exercise_phrase (2-5 word registry name) is optional and the platform's own registry search does not run
        # under compact_v4 (v4 searched); it is omitted rather than squeezed out of a longer goal
        # fact_ids: the accepted facts each need answers (the platform closes every documented problem against them)
        "retrieval_needs": [{"need_id": n["id"], "query": (n["goal_en"] or n["search_query_en"])[:300],
                             "origin_ids": [source_id], "served_by": "exercise",
                             "fact_ids": [x for x in resolve(n.get("fact_ids") or [], aliases) if x in kept_ids]}
                            for n in a["retrieval_needs"]],
        "case_restrictions": case_restrictions,
        "safety_domain_relevance": relevance,
        "progression_need": {"phased": bool(a["phased_progression"]["needed"]), "phases": [],
                             "reason": a["phased_progression"]["reason_en"], "source_ids": [source_id]},
    }
    return answer, dropped


# ================================================================ AUTHOR (plan + statements, four languages)
WIRE_LANG = {"en": "en", "ru": "ru", "uz-Latn": "uz", "uz-Cyrl": "uz_cyrl"}
SIDE = {"left": "left", "right": "right", "both": "bilateral", "not_applicable": ""}
# fixed four-language texts written and reviewed here (never machine output)
DOCTOR_REVIEW_ALERT = {
    "alert": {"en": "Doctor review required", "ru": "Требуется проверка врачом", "uz": "Shifokor tekshiruvi zarur",
              "uz_cyrl": "Шифокор текшируви зарур"},
    "detail": {"en": "This draft plan must be reviewed and approved by the doctor before the patient uses it.",
               "ru": "Этот черновик плана должен быть проверен и одобрен врачом до того, как пациент начнёт его выполнять.",
               "uz": "Bemor ushbu reja loyihasidan foydalanishidan oldin uni shifokor tekshirib, tasdiqlashi kerak.",
               "uz_cyrl": "Бемор ушбу режа лойиҳасидан фойдаланишидан олдин уни шифокор текшириб, тасдиқлаши керак."}}
# v4 never authors a reassessment schedule: the empty section is disclosed (the platform names a silent blank)
REASSESSMENT_OMITTED = {
    "section": {"en": "Reassessment", "ru": "Повторная оценка", "uz": "Qayta baholash", "uz_cyrl": "Қайта баҳолаш"},
    "reason": {"en": "Reassessment timing and measures are set by the treating doctor at review.",
               "ru": "Сроки и показатели повторной оценки определяет лечащий врач при проверке плана.",
               "uz": "Qayta baholash muddati va koʻrsatkichlarini davolovchi shifokor rejani tekshirishda belgilaydi.",
               "uz_cyrl": "Қайта баҳолаш муддати ва кўрсаткичларини даволовчи шифокор режани текширишда белгилайди."},
    "section_keys": ["reassessment"], "fact_ids": []}

# THE PLATFORM'S EVIDENCE-GAP TEXTS. Each gap row presents its domain key and its question's topic (evidence_gaps:
# `domain`, `affected_items`). They are created after the author answer, so no answer can translate them (measured,
# replay of run 4: 15 gap texts unpresented in ru / uz / uz-cyrl -> draft_incomplete). The domain keys are a closed
# list: written and reviewed here once, in four languages (Uzbek Latin with U+02BB / U+02BC, as the platform spells it).
DOMAIN_LABELS = {
    "interactions": ("Лекарственные взаимодействия", "Dorilarning oʻzaro taʼsiri", "Дориларнинг ўзаро таъсири"),
    "medication_precautions": ("Меры предосторожности при приёме лекарств", "Dori qabul qilishda ehtiyot choralari",
                               "Дори қабул қилишда эҳтиёт чоралари"),
    "diet": ("Питание", "Ovqatlanish", "Овқатланиш"),
    "supplements": ("Пищевые добавки", "Oziq-ovqat qoʻshimchalari", "Озиқ-овқат қўшимчалари"),
    "contraindications": ("Противопоказания", "Qarshi koʻrsatmalar", "Қарши кўрсатмалар"),
    "adverse_events": ("Нежелательные явления", "Nojoʻya hodisalar", "Ножўя ҳодисалар"),
    "red_flags_escalation": ("Тревожные признаки и срочная помощь", "Xavfli belgilar va shoshilinch yordam",
                             "Хавфли белгилар ва шошилинч ёрдам"),
    "stop_criteria": ("Критерии прекращения упражнений", "Mashqni toʻxtatish mezonlari", "Машқни тўхтатиш мезонлари"),
    "monitoring": ("Наблюдение", "Kuzatuv", "Кузатув"),
    "progression_limits": ("Ограничения наращивания нагрузки", "Yuklamani oshirish chegaralari",
                           "Юкламани ошириш чегаралари"),
    "return_to_activity": ("Возвращение к повседневной активности", "Kundalik faollikka qaytish",
                           "Кундалик фаолликка қайтиш"),
    "programme_dose": ("Объём и интенсивность программы", "Dastur hajmi va jadalligi", "Дастур ҳажми ва жадаллиги"),
    "exercise": ("Упражнения", "Mashqlar", "Машқлар"),
    "evidence": ("Научные данные", "Ilmiy dalillar", "Илмий далиллар"),
}


def question_subject(a: dict, d: dict) -> str:
    """The gap SUBJECT the platform composes for a question its sources could not answer (evidence_gaps:
    " — ".join(intervention, condition), whitespace-normalized) - from the same fields assessment() sends.
    Staging 2026-11-20 (jobs e65d4be6, 3155ee04): only the topic was translated, so the composed subject stayed
    English (gap_text_unpresented) and the plan could not complete."""
    primary = next(iter(list(a["unmapped_conditions"]) + list(a["condition_codes"])), "") or a["summary_en"]
    condition = (d.get("condition_en") or "").strip() or primary
    if not search_terms(condition):
        return ""
    return " — ".join(" ".join(x.split()) for x in (question_topic(d), condition) if " ".join(x.split()))


def question_topic(d: dict) -> str:
    """The topic the platform shows for a safety question (its `intervention`; engine.platform texts `qi.<domain>`)."""
    return (d.get("intervention_en") or "").strip() or d["domain"].replace("_", " ")


def gap_presentations(job: dict) -> tuple[dict, dict]:
    """(pairs, fidelity) for the platform's evidence-gap texts, keyed by English as the platform keys them:
    the domain labels (hand-written above: equivalent by review) and each question topic (v4's translation, with the
    independent check's verdict; an unjudged topic gets no verdict and stays held)."""
    pairs, fidelity = {}, {}
    for key, (ru, uz, cy) in DOMAIN_LABELS.items():
        pairs[key] = {"ru": ru, "uz": uz, "uz-cyrl": cy}
        fidelity[key] = {"ru": True, "uz": True, "uz-cyrl": True}
    texts = job.get("platform_texts") or {}
    judged = job.get("platform_fidelity") or {}
    # LAZY LANGUAGES: a topic is offered in the languages the job presents; a deferred language is never offered
    platform_code = {"ru": "ru", "uz-Latn": "uz", "uz-Cyrl": "uz-cyrl"}
    langs = active_languages(job.get("languages"))
    for key, en in (texts.get("en") or {}).items():
        if not key.startswith(("qi.", "qs.")):  # topics and composed gap subjects
            continue
        row = {platform_code[lang]: (texts.get(lang) or {}).get(key) for lang in langs}
        if row and all(row.values()):
            pairs[en] = row
            if key in judged:
                fidelity[en] = {platform_code[lang]: judged[key].get(WIRE[lang]) is True for lang in langs}
    return pairs, fidelity


class Texts:
    """Four-language texts of the v4 plan, key by key (job.platform_texts). A key without a checked translation keeps
    its English in that language and is listed in `untranslated`; the verifier then reports that language unverified
    (it is never presented as a translation)."""

    def __init__(self, platform_texts: dict) -> None:
        self.by_lang = platform_texts
        self.untranslated: list[tuple[str, str]] = []
        self.composites: dict[str, list[str]] = {}

    def t4(self, key: str, fallback_en: str = "") -> dict | str:
        en = (self.by_lang.get("en") or {}).get(key) or fallback_en
        if not en:
            return ""
        out = {"en": en}
        for lang, wire in WIRE_LANG.items():
            if lang == "en":
                continue
            text = (self.by_lang.get(lang) or {}).get(key)
            if not text:
                self.untranslated.append((key, lang))
                text = en
            out[wire] = text
        return out

    def joined(self, *keys: str) -> dict | str:
        """Several keys presented as one text; its translation is equivalent only when every part is (composites)."""
        present = [k for k in keys if (self.by_lang.get("en") or {}).get(k)]
        parts = [self.t4(k) for k in present]
        if not parts:
            return ""
        if len(parts) == 1:
            return parts[0]
        out = {w: " ".join(p[w] for p in parts) for w in parts[0]}
        self.composites[out["en"]] = present
        return out


def registry_t4(field: dict | None) -> dict | str:
    field = field or {}
    if not field.get("en"):
        return ""
    return {wire: field.get(lang) or field.get("uz" if lang == "uz-Latn" else lang) or field["en"]
            for lang, wire in WIRE_LANG.items()}


LABEL_ROW_DOMAINS = frozenset({"drug_label", "drug_interactions"})  # FDA label rows (a section of one medicine's label)


def cited_evidence_ids(plan: dict | None) -> set[str]:
    """Every E* id the final plan cites anywhere (statements, exercises, diet, schedule)."""
    out: set[str] = set()

    def walk(o) -> None:
        if isinstance(o, dict):
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
        elif isinstance(o, str) and re.fullmatch(r"E\d+", o):
            out.add(o)
    walk(plan or {})
    return out


def presented_evidence(job: dict) -> list[dict]:
    """The evidence the doctor is shown (DrMaruf's audit 2026-11-22: a growth-hormone trial for a cardiac-surgery patient,
    a newborn-encephalopathy cohort for a child with cerebral palsy, a rituximab review for ocrelizumab). Those passages
    passed the retrieval word filter but the AUTHOR cited none of them; the platform still showed every retrieved paper as
    applicable evidence. A literature passage is presented only when the plan cites it; an FDA label section of the
    patient's own medicine is presented as before. Uncited passages stay in the job's trace, never on the doctor's screen."""
    cited = cited_evidence_ids(job.get("plan"))
    return [e for e in job.get("evidence") or [] if e.get("domain") in LABEL_ROW_DOMAINS or e.get("id") in cited]


def presented_searches(job: dict) -> list[dict]:
    """evidence_searches with each literature question's `applicable` count measured on the PRESENTED evidence: a domain
    whose only passage went uncited is an evidence gap, never 'supported'."""
    shown: dict[str, int] = {}
    for e in presented_evidence(job):
        if e.get("domain") not in LABEL_ROW_DOMAINS:
            shown[e.get("domain", "")] = shown.get(e.get("domain", ""), 0) + 1
    return [{**x, "applicable": min(int(x.get("applicable") or 0), shown.get(x.get("domain"), 0))}
            if x.get("source") == "PubMed" else x for x in job.get("evidence_searches") or []]


def evidence_ref(e: dict) -> dict:
    """A v4 evidence row as the platform cites it."""
    if e.get("domain") in LABEL_ROW_DOMAINS:
        eid = f"fdalabel:{e['set_id']}:v{e['version']}:{e['section']}" if e.get("set_id") and e.get("version") else ""
        return {"evidence_id": eid}
    return {"evidence_id": e.get("pmid", ""), "pmid": e.get("pmid", "")}


def evidence_pack(evidence: list) -> list[dict]:
    """v4 evidence -> rows of the platform's EvidenceArticle (application/ports.py)."""
    out = []
    for e in evidence:
        ref = evidence_ref(e)
        if not ref["evidence_id"]:
            continue
        label = e.get("domain") in LABEL_ROW_DOMAINS
        types = [t.lower() for t in e.get("types") or []]
        out.append({
            "pmid": ref["evidence_id"], "title": e.get("title") or e.get("source", ""),
            "journal": "FDA structured product label (openFDA)" if label else e.get("journal", ""),
            "year": e.get("year", ""), "url": e.get("url", ""), "passage": e.get("text", ""),
            "source": "openfda_drug_label" if label else "pubmed", "domain": e.get("domain", ""),
            "is_systematic_review": "systematic review" in types, "is_rct": "randomized controlled trial" in types,
            "is_meta_analysis": "meta-analysis" in types, "is_guideline": "guideline" in types or "practice guideline" in types,
            "publication_types": ["Drug Label"] if label else list(e.get("types") or []),
            # a label's currency is its cited version; a paper's types were read from NCBI in this job and no
            # retracted paper is kept (core.pubmed_passages) - an older result without that record stays "unknown"
            "retraction_status": "label_version" if label else (e.get("retraction_status") or "unknown"),
        })
    return out


def _provenance(source_id: str, evidence_by_id: dict) -> dict | None:
    if source_id[:1] in ("F", "R", "M", "C"):
        return {"channel": "PATIENT_FACT", "patient_fact_id": source_id}
    if source_id[:1] == "E" and source_id in evidence_by_id:
        ref = evidence_ref(evidence_by_id[source_id])
        return {"channel": "GENERAL_EVIDENCE", **ref} if ref["evidence_id"] else None
    return None


def author(job: dict, reg, *, source_id: str, policy_version: str, target_language: str = "en") -> tuple[dict, dict]:
    """v4 plan (platform contract) -> the platform's AUTHOR answer. Returns (answer, report).
    `target_language` = the request's own (the English master contract asks "en"; the patient's language is the
    presentation, not the master - replay 2026-11-18: declaring "uz" raised declared_language_mismatch)."""
    plan, T = job["plan"], Texts(job.get("platform_texts") or {})
    evidence_by_id = {e["id"]: e for e in job.get("evidence") or []}
    withheld = {w.get("ref") for w in job.get("withheld_items") or []}
    statements: list[dict] = []
    report = {"dropped": [], "untranslated": T.untranslated, "refs": {}, "composites": T.composites}
    refs = report["refs"]  # platform path -> the v4 item that carries it (the VERIFY answer is read through this)
    aliases = medication_aliases(job["assess"])

    def claim(path: str, sources: list, *, registry_id: str | None = None, rule: str | None = None) -> None:
        provs = [p for p in (_provenance(s, evidence_by_id) for s in resolve(sources, aliases)) if p]
        if registry_id:
            provs.append({"channel": "REGISTRY", "registry_id": registry_id})
        if not provs:  # nothing in the case or the evidence carries it: stated as unsupported, for the doctor
            statements.append({"claim_path": path, "text": None, "support_state": "UNSUPPORTED",
                               "provenance": {"channel": "DERIVED_STRUCTURE", "derivation_rule_id": rule or "v4_unsourced"}})
            return
        for p in provs:
            statements.append({"claim_path": path, "text": None, "provenance": p, "support_state": "SUPPORTED"})

    phases = []
    for pi, p in enumerate(plan["phases"]):
        exercises = []
        for ei, e in enumerate(p["exercises"]):
            vref = e.get("verify_ref") or f"ex{pi}_{ei}"  # the ref v4 verified this row under (positions shift)
            if vref in withheld or e["exercise_id"] not in reg.by_id:
                report["dropped"].append({"ref": vref, "reason": "withheld by v4 or not in the registry"})
                continue
            row = reg.by_id[e["exercise_id"]]
            reason = prescription_hold(row) or ', '.join(authored_dimension_violations(row, e))
            if reason:
                report["dropped"].append({"ref": vref, "exercise_id": e["exercise_id"],
                                          "code": "REGISTRY_SOURCE_HOLD", "reason": reason})
                continue
            k = f"e{pi}_{ei}"
            j = len(exercises)
            exercises.append({
                "name": registry_t4(shown_name(reg, row, job["assess"].get("condition_codes"))), "sets": e["sets"], "reps": e["reps"],
                "duration_minutes": e["duration_minutes"], "duration_seconds": e.get("duration_seconds"),
                "days_per_week": e["days_per_week"],
                "cadence_form": e.get("cadence_form") if "cadence_form" in e else
                    ("weekly" if e.get("days_per_week") is not None else None),
                "interval_minutes": e.get("interval_minutes"), "sessions_per_day_min": e["sessions_per_day"],
                "sessions_per_day_max": e["sessions_per_day"], "notes": T.t4(f"{k}.note") or "",
                "instructions": registry_t4(row.get("instructions")) or None, "instructions_basis": "registry_as_written",
                "intensity": T.t4(f"{k}.int") or "", "laterality": SIDE.get(e["side"], ""),
                "hold_seconds": e["hold_seconds"],
                "precautions": T.joined(f"{k}.adapt", f"{k}.prereq") or None,
                "exercise_id": e["exercise_id"], "need_id": e["need_id"], "evidence_pmids": [],
            })
            if T.t4(f"{k}.change"):  # the same exercise continued from an earlier phase: what changes, or why not
                exercises[-1]["change_from_previous_phase"] = T.t4(f"{k}.change")
            claim(f"phases.{len(phases)}.exercises.{j}", [], registry_id=e["exercise_id"])
            refs[f"phases.{len(phases)}.exercises.{j}"] = vref
        phases.append({
            "phase_number": len(phases) + 1, "phase_name": T.t4(f"p{pi}.name"), "goal": T.t4(f"p{pi}.goal"),
            "duration_days": p["to_day"] - p["from_day"] + 1
                if p.get("from_day") is not None and p.get("to_day") is not None else None,
            "progression_criteria": T.t4(f"p{pi}.prog") or "",
            "exercise_prescription": p.get("exercise_prescription", "prescribed"), "exercises": exercises,
        })
        claim(f"phases.{len(phases) - 1}.progression_criteria", p["progression"]["source_ids"], rule="v4_progression")
        refs[f"phases.{len(phases) - 1}.progression_criteria"] = f"pr{pi}"
        refs[f"phases.{len(phases) - 1}.exercise_prescription"] = f"ph{pi}"
        refs[f"phases.{len(phases) - 1}.phase_name"] = refs[f"phases.{len(phases) - 1}.goal"] = f"ph{pi}"
        refs[f"phases.{len(phases) - 1}"] = f"ph{pi}"

    meds = []
    for mi, m in enumerate(plan.get("medication_schedule") or []):
        name = T.t4(f"m{mi}.name")
        written = str(m.get("medication") or "").strip()
        generic = str(m.get("generic_name") or "").strip()
        if written and generic and not same_medicine_name(written, generic):
            # A translated release form, salt or brand is not an established
            # identity. Keep the source-written prescription name intact rather
            # than replacing it with the model's proposed generic. The platform
            # still validates the literal against the admitted source quotation.
            name = {w: written for w in WIRE_LANG.values()}
            report.setdefault("source_medicine_names_preserved", []).append(f"m{mi}.name")
        elif isinstance(name, dict):  # each language's name must BE the English generic in its script (owner 5b91e43)
            # ... or the case's own word in the patient's Cyrillic language, verified (engine.case_name_fallback)
            own = (job.get("case_name_fallback") or {}).get(f"m{mi}.name")
            for wire in ("ru", "uz", "uz_cyrl"):
                if own and name[wire] == own:
                    continue
                if name[wire] != name["en"] and not same_medicine_name(name[wire], name["en"]) \
                        and not CLASS_NAME.search(name["en"]):  # a class has no molecule name (engine.CLASS_NAME)
                    report["name_rejected"] = report.get("name_rejected", []) + [f"m{mi}.name:{wire}"]
                    T.untranslated.append((f"m{mi}.name", wire))
                    name[wire] = name["en"]
        else:  # no generic name: the name as the case writes it, in every language
            name = {w: m["medication"] for w in WIRE_LANG.values()}
        en = T.by_lang.get("en") or {}
        meds.append({
            # route: no platform field; it travels with a dose, or - without a dose - in the instructions, so the dose
            # field never holds only a route (final PMC set 2, f07: 'intravenous' read as the dose)
            "medication": name, "dose": (T.joined(f"m{mi}.dose", f"m{mi}.route") if T.t4(f"m{mi}.dose") else "") or "",
            # the case's relation to meals travels in the instruction text: the platform's meal_relationship is a
            # doctor-only field the model may not write (DELIVERED_PLAN_SCHEMA forbids it; staging 2026-11-21 job
            # 2da288c9: sending it made the whole answer invalid_json). Preview job 059466fe lost "ovqat bilan".
            # THE CASE'S FREQUENCY WORDING TRAVELS HERE ONLY WHEN IT SAYS MORE THAN THE STRUCTURED VALUES BELOW. The
            # platform renders its schedule line from those values, so a wording that only restates them was read
            # twice on every row (production 2026-11-23, job 29749dfa, 9 of 9 rows: "twice daily" over "2 times a
            # day"). Decided on the English text this row would carry (medication.frequency_restates_schedule): an
            # unknown phrase is information and is kept ("one cycle every 21 days", "as needed every 12 hours").
            # A meal relation the kept frequency wording already states is not said a second time ("before main meals
            # before meals", production job 83984edf): medication.wording_states, exact in-order containment only.
            "instructions": T.joined(f"m{mi}.status", *(() if T.t4(f"m{mi}.dose") else (f"m{mi}.route",)),
                                     *(() if frequency_restates_schedule(en.get(f"m{mi}.freq"), m) else (f"m{mi}.freq",)),
                                     *(() if not frequency_restates_schedule(en.get(f"m{mi}.freq"), m)
                                       and wording_states(en.get(f"m{mi}.freq"), en.get(f"m{mi}.meal")) else (f"m{mi}.meal",)),
                                     ) or "", "notes": "", "dose_times": list(m["dose_times"]),
            "dose_periods": list(m["dose_periods"]), "doses_per_day": m["doses_per_day"], "interval_days": m.get("interval_days"),
            "weekdays": [], "as_needed": bool(m["as_needed"]), "max_doses_per_day": m["max_doses_per_day"],
            "course_days": m["course_days"], "open_course": bool(m["open_course"]), "evidence_pmids": [],
        })
        claim(f"medication_schedule.{mi}", [m["source"]["fact_id"]])
        refs[f"medication_schedule.{mi}"] = "code:" + m["source"]["fact_id"]  # built by code from the quoted case

    alerts, interactions = [], []
    meds_by_id = {m["id"]: m for m in job["assess"]["medications"]}
    # the patient's own precautions first, general evidence last (preview tests 2026-11-22: evidence summaries filled
    # 4-5 of 6-9 safety alerts and hid the patient-specific ones); order only - nothing is dropped, refs keep si
    rank = {"PATIENT_FACT": 0, "REGISTRY": 1, "DERIVED_STRUCTURE": 1, "GENERAL_EVIDENCE": 2}
    ordered = sorted(enumerate(plan["statements"]), key=lambda x: rank.get(x[1].get("channel"), 1))
    for si, st in ordered:
        title, text = T.t4(f"s{si}.title"), T.t4(f"s{si}")
        if not title or not text:
            report["dropped"].append({"ref": f"st{si}", "reason": "statement without title or text"})
            continue
        mids = [s for s in resolve(st["source_ids"], aliases) if s in meds_by_id]
        # A platform drug interaction is BINARY: medicine_ids / medicine_refs hold at most two endpoints
        # (GROUNDED_REHAB_PLAN_SCHEMA maxItems 2). A consideration naming three or more medicines (staging 2026-11-21,
        # stroke case, job ad154215: the whole answer refused, stopped_technical) is presented as a safety alert.
        if st["kind"] == "medication_consideration" and len(dict.fromkeys(mids)) <= 2:
            # NO MEDICINE REFS (staging 2026-11-23, patient 214): the platform binds a ref by the written name against
            # its own medicine catalogue and withheld BOTH label interactions of an Uzbek case (apiksaban +
            # klopidogrel: "could not be bound to the recorded medicines"); the interaction never reached the doctor.
            # An interaction without refs is delivered (patient 212); its text names both medicines and its
            # patient_fact_ids and evidence keep the provenance.
            interactions.append({
                "title": title, "description": text, "severity": "Caution", "medicine_ids": [],
                "medicine_refs": [],
                "patient_fact_ids": [s for s in resolve(st["source_ids"], aliases) if s[:1] in "FRM"],
                "evidence_ids": [evidence_ref(evidence_by_id[s])["evidence_id"] for s in st["source_ids"]
                                 if s in evidence_by_id and evidence_ref(evidence_by_id[s])["evidence_id"]],
            })
            claim(f"drug_interactions.{len(interactions) - 1}", st["source_ids"])
            refs[f"drug_interactions.{len(interactions) - 1}"] = f"st{si}"
        else:
            rid = next((s for s in st["source_ids"] if s[:1] == "R"), None)
            alerts.append({"alert": title, "detail": text, "binds_every_exercise": bool(rid),
                           "case_restriction_id": rid, "acute_rule_id": None})
            claim(f"safety_alerts.{len(alerts) - 1}", st["source_ids"])
            refs[f"safety_alerts.{len(alerts) - 1}"] = f"st{si}"
    if not alerts:  # the platform requires one alert; this one is always true (doctor review is mandatory)
        alerts.append({**DOCTOR_REVIEW_ALERT, "binds_every_exercise": False, "case_restriction_id": None,
                       "acute_rule_id": None})
        claim(f"safety_alerts.{len(alerts) - 1}", [], rule="doctor_review_required")
        refs[f"safety_alerts.{len(alerts) - 1}"] = "fixed:doctor_review_required"

    diet_src = plan.get("diet_plan") or {}
    diet = {"tailored_for": [], "recommended_foods": [], "foods_to_avoid": [], "supplements": [],
            "additional_recommendations": []}
    for key, prefix, fields in (("tailored_for", "dt", None), ("recommended_foods", "df", ("category", "examples", "purpose")),
                                ("foods_to_avoid", "da", ("category", "reason")),
                                ("supplements", "ds", ("name", "reason", "frequency", "duration")),
                                ("additional_recommendations", "dr", None)):
        for i, item in enumerate(diet_src.get(key) or []):
            if fields is None:
                value = T.t4(f"{prefix}{i}.text")
                if not value:
                    continue
                diet[key].append(value)
            else:
                value = {f: T.t4(f"{prefix}{i}.{f}") or "" for f in fields}
                if key == "supplements":
                    value["evidence_pmids"] = []
                diet[key].append(value)
            claim(f"diet_plan.{key}.{len(diet[key]) - 1}", list(item.get("source_ids") or []), rule="v4_diet_unsourced")
            refs[f"diet_plan.{key}.{len(diet[key]) - 1}"] = f"{prefix}{i}"

    refused = refused_refs(job)  # a question / disposition / uncovered note the verifier refused is not presented
    # a note about a SERVER-MADE need the platform is never told about (platform_assess drops an unused one) is no
    # uncertainty of the case: staging 2026-11-22, 'No additional registry exercise for this server-made need' notes
    # reached the doctor about a need they never see
    passed = {n["id"] for n in platform_assess(job)["retrieval_needs"]}
    dropped = {n["id"] for n in job["assess"].get("retrieval_needs") or [] if n.get("server_made") and n["id"] not in passed}
    unc_refs = [f"{p}{i}" for p, rows in (("q", plan["doctor_questions"]), ("d", plan["needs_disposition"]),
                                          ("u", plan["uncovered_needs"]))
                for i, row in enumerate(rows) if f"{p}{i}" not in refused and T.t4(f"{p}{i}")
                and not (isinstance(row, dict) and row.get("need_id") in dropped)]
    uncertainty = [T.t4(r) for r in unc_refs]
    refs.update({f"uncertainty.{n}": r for n, r in enumerate(unc_refs)})
    report["refused_not_presented"] = sorted(r for r in refused if r[:1] in "qdu" and r[1:].isdigit())
    # A plan goal is a REQUIRED text on the platform (PlanGoal.text min_length 1): a translation its check refuses is
    # presented blank and the whole result fails validation (live compact_v4 run 2026-11-18: goals.2.text, uz). A goal
    # is therefore presented only when the independent check judged all three translations equivalent; any other is
    # named in the report (its need keeps its exercises; the doctor reads the goal in the review).
    fid = job.get("platform_fidelity") or {}

    def equivalent(key: str) -> bool:  # in every language the job presents (lazy languages)
        return equivalent_in(fid.get(key) or {}, active_languages(job.get("languages")))
    kept_needs = platform_assess(job)["retrieval_needs"]
    goal_refs = [i for i, _ in enumerate(kept_needs) if T.t4(f"n{i}") and f"g{i}" not in refused
                 and equivalent(f"n{i}")]
    report["goals_not_presented"] = [f"n{i}" for i, _ in enumerate(kept_needs)
                                     if T.t4(f"n{i}") and f"g{i}" not in refused and not equivalent(f"n{i}")]
    goals = [{"text": T.t4(f"n{i}"), "kind": "functional"} for i in goal_refs]
    refs.update({f"goals.{n}": f"g{i}" for n, i in enumerate(goal_refs)})
    # The platform's PlanGoal.measure holds at most 300 characters in EVERY language (entities.PlanGoal). A
    # translation longer than that failed the whole job at presentation and the worker retried it as an AI-service
    # wait until its deadline (staging 2026-11-24, jobs 9e583516 and fa9353bd: an Uzbek measure over 300). Such a
    # measure is not presented (the goal stays, nothing is cut or invented) and the report names it.
    def fits_measure(ref: str, limit: int = 300) -> bool:
        texts = T.t4(ref)
        long = [lang for lang, t in (texts.items() if isinstance(texts, dict) else ()) if len(t or "") > limit]
        if long:
            report.setdefault("goal_measures_too_long", []).append(f"{ref}:{','.join(long)}")
        return not long

    # Measurable goals are authored, cited, independently verified and localized.
    # Never derive a clinical target from a registry default or an empty field.
    measures = plan.get("goal_measures") or []
    verified_measures = {v.get("ref") for v in (job.get("verify") or {}).get("items", [])
                         if v.get("verdict") == "SUPPORTED" and v.get("code") == "OK"}
    source_ids = {x["id"] for key in ("facts", "restrictions", "medications") for x in job["assess"].get(key, [])}
    source_ids.update(evidence_by_id)
    for n, i in enumerate(goal_refs):
        matching = [(gi, m) for gi, m in enumerate(measures) if m.get("need_id") == kept_needs[i]["id"]]
        if len(matching) != 1:
            continue  # ambiguous or absent measurements are never guessed
        gi, measure = matching[0]
        ref = f"gm{gi}"
        sources = measure.get("source_ids") or []
        if (ref in refused or ref not in verified_measures or not sources or not set(sources) <= source_ids
                or not equivalent(ref) or not T.t4(ref) or not fits_measure(ref)):
            report.setdefault("goal_measures_not_presented", []).append(ref)
            continue
        goals[n]["measure"] = T.t4(ref)
        claim(f"goals.{n}.measure", sources)
        refs[f"goals.{n}.measure"] = ref
    refs["plan_metadata.diagnosis_short"] = "dx"
    refs["omitted_sections.0"] = "fixed:reassessment_omitted"  # hand-written disclosure (REASSESSMENT_OMITTED)
    days = sum(ph["duration_days"] for ph in phases) if phases and all(ph["duration_days"] is not None for ph in phases) else None
    review = bool(job.get("review_items")) or job["assess"]["acute_status"] != "stable"
    verdict = "caution" if review else "proceed"
    answer = {
        "contract_version": CONTRACT_VERSION, "policy_version": policy_version, "target_language": target_language,
        "plan": {
            # the index condition as the case states it (v4 ASSESS, verified against the case as "dx"); refuted -> ""
            "plan_metadata": {"patient_name": "", "patient_id": "",
                              "diagnosis_short": T.t4("dx") if "dx" not in refused else "",
                              "total_duration_days": days or None,
                              "total_duration_weeks": max(1, -(-days // 7)) if days else None, "reward_day": "",
                              "post_discharge_cap_weeks": 0, "post_discharge_note": ""},
            "verdict": verdict, "decision": verdict, "phases": phases, "abstention_reason": "",
            "medication_schedule": meds, "drug_interactions": interactions, "diet_plan": diet, "safety_alerts": alerts,
            "reassessment": [], "untranslated_terms": [], "uncertainty": [u for u in uncertainty if u],
            "omitted_sections": [REASSESSMENT_OMITTED], "goals": goals,
        },
        "statements": statements,
    }
    for k in ("total_duration_days", "total_duration_weeks"):
        if answer["plan"]["plan_metadata"][k] is None:
            del answer["plan"]["plan_metadata"][k]
    return answer, report


# ================================================================ VERIFY (answered from v4's paid verification)
def _claim_ids(claim: dict) -> list[str]:
    # a required disclosure's own source is the disclosure (the platform registers it as `disclosure_source`)
    out = [str(claim["disclosure_source"]["disclosure_id"])] if (claim.get("disclosure_source") or {}).get(
        "disclosure_id") else []
    for sup in claim.get("support") or []:
        prov = sup.get("provenance") or {}
        for k in ("patient_fact_id", "registry_id", "evidence_id", "clinician_fact_id"):
            if prov.get(k):
                out.append(str(prov[k]))
    return list(dict.fromkeys(out))


def _norm_text(t: str) -> str:
    return " ".join((t or "").split()).rstrip(".").lower()


def _ref_for(path: str, refs: dict, disclosures: dict) -> str | None:
    if path.startswith("assessment_grounding."):  # a required disclosure, bound by its text to the v4 claim
        return disclosures.get(path.split(".", 1)[1])
    if path.startswith("statements.disclosure_"):  # the same disclosure as the author's statement (replay run 3: 8)
        return disclosures.get(path[len("statements.disclosure_"):])
    parts = path.split(".")
    for n in range(len(parts), 0, -1):  # the deepest mapped element that carries this leaf
        ref = refs.get(".".join(parts[:n]))
        if ref:
            return ref
    if parts[0] == "plan_metadata":  # computed by code from the phases (durations), names left to the platform
        return "code:plan_metadata"
    return None


# the medicine-safety questions a regulatory label section can answer
LABEL_DOMAINS = frozenset({"interactions", "medication_precautions", "adverse_events", "contraindications"})


# The v4 ref of the assessment's acute-status statement ("no acute finding that needs urgent care" / the disposition
# reason): a verifier CONCERN on it disputes the patient's acute status and is a patient-safety decision.
ACUTE_STATUS_REF = "acute"


def verifier_concerns(vmap: dict, concern_paths: dict, source_id: str) -> list[dict]:
    """EVERY VERIFIER CONCERN REACHES THE DOCTOR WITH ITS WORDS (audit 2026-11-23, S0).

    A CONCERN keeps its content in the plan, so its verdict row says SUPPORTED (the platform's verdict vocabulary has
    no "kept, with an objection"). Until this list existed that row was the only trace: the platform reads no
    V4_CONCERN reason code, so the objection reached no doctor (production job 84f5ab80: the verifier's "cough-worsened
    headache after decompressive surgery warrants prompt clinical assessment" on the acute status was stored as
    SUPPORTED and the plan graded routine; 10,427 concerns in 630 stored plans). One row per judged v4 item, also one
    no platform claim addresses (a needs disposition, a phase): nothing open stays invisible. The reason is the
    verifier's own sentence; nothing is added, removed or regraded here."""
    out = []
    for ref, v in vmap.items():
        if (v or {}).get("verdict") != "CONCERN":
            continue
        out.append({"ref": str(ref), "claim_paths": list(dict.fromkeys(concern_paths.get(ref) or [])),
                    "code": str(v.get("code") or "OTHER"), "reason": str(v.get("reason") or "").strip(),
                    "source_ids": [source_id], "about_acute_status": ref == ACUTE_STATUS_REF})
    return out



def missing_domain_row(m, source_id: str) -> dict:
    """One possibly missing domain as the platform shows it. The platform writes "<domain>: <reason>", so the two are
    never the same text (preview 2026-11-25: every such finding read "X: X"). VERIFY writes "<short name>: <what is
    absent>"; a line without that shape is one sentence that already says what is absent."""
    text = " ".join(str(m).split())
    head, sep, tail = text.partition(": ")
    if sep and head.strip() and tail.strip() and len(head) <= 120:
        return {"domain": head.strip(), "source_ids": [source_id], "reason": tail.strip()}
    # A one-sentence finding already says what is absent; its reason says only what the doctor does with it.
    return {"domain": text.rstrip(" .") or text, "source_ids": [source_id], "reason": "for the doctor to review"}

def verify_answer(job: dict, request: dict, *, refs: dict, source_id: str, policy_version: str,
                  reviewed_texts: set[str] = frozenset(), composites: dict | None = None,
                  registry_sources: dict | None = None,
                  tool_schema: dict | None = None) -> tuple[dict, dict]:
    """The platform's VERIFY answer from v4's own (already paid) verification - no model call.
    A claim v4 did not judge gets NO verdict (the platform withholds it as NO_VERDICT); a translation the independent
    check did not judge gets no fidelity row (the platform shows it unverified). Returns (answer, report)."""
    vmap = {i["ref"]: i for i in (job.get("verify") or {}).get("items") or []}
    report = {"no_verdict": [], "refused": [], "fidelity_unjudged": 0}
    en_texts = (job.get("platform_texts") or {}).get("en") or {}
    by_text = {_norm_text(v): k for k, v in en_texts.items() if k.startswith(("mi", "bl", "ct", "acute", "rf"))}
    # the platform states a blocking-missing / missing-information disclosure in its own words: the bare text, not the
    # "Not stated in the case: ..." sentence (dev 2026-11-21: 5 acute/uncertain cases had the disclosure unbound, so it
    # stayed assessment_source_unverified and blocked approval although v4 had judged it SUPPORTED)
    for i, c in enumerate(job["assess"].get("contradictions") or []):  # the platform's full conflict sentence
        if (c.get("detail_en") or "").strip():
            by_text.setdefault(_norm_text(conflict_sentence(c["detail_en"])), f"ct{i}")
    by_text = {t: ("ct" + k[3:] if k.startswith("ctf") else k) for t, k in by_text.items()}
    for pre, key in (("bl", "blocking_missing"), ("mi", "missing_information")):
        for i, t in enumerate(job["assess"].get(key) or []):
            by_text.setdefault(_norm_text(t), f"{pre}{i}")
    disclosures = {}
    for d in (request.get("shared_context") or {}).get("required_disclosures") or []:
        key = by_text.get(_norm_text(d.get("source_text", "")))
        if key:
            disclosures[d["disclosure_id"]] = key
    ctx = (request.get("shared_context") or {}).get("evidence_applicability_context") or {}
    allowed = ctx.get("allowed_source_ids_by_query") or {}
    # WHICH EVIDENCE QUESTION A CLAIM ANSWERS: the question its cited passage was retrieved for (v4 searched each
    # safety question on its own and judged the passage applicable), and only where the platform offered that passage
    # for that question. A drug label answers the medication-precautions question about that same drug.
    queries = domain_queries(job["assess"])
    q_of_domain = {d["domain"]: qid for qid, d in queries}
    label_queries = {qid: {x.lower() for x in d.get("drugs") or []} for qid, d in queries
                     if d["domain"] == "medication_precautions"}
    need_of_ev: dict[str, list[str]] = {}
    for e in job.get("evidence") or []:
        eid = evidence_ref(e)["evidence_id"]
        if not eid:
            continue
        if e.get("domain") in LABEL_ROW_DOMAINS:
            qids = [q for q, drugs in label_queries.items() if (e.get("drug") or "").lower() in drugs]
        else:
            qids = [q_of_domain[e["domain"]]] if e.get("domain") in q_of_domain else []
        need_of_ev[eid] = [q for q in qids if eid in (allowed.get(q) or [])]

    def evidence_needs(ids: list[str]) -> list[str]:
        return list(dict.fromkeys(q for i in ids for q in need_of_ev.get(i, [])))

    verdicts = []
    concern_paths: dict[str, list[str]] = {}  # v4 ref -> the platform claim paths it carries (verifier_concerns below)
    for c in request.get("claims") or []:
        path = c["claim_path"]
        ref = _ref_for(path, refs, disclosures)
        ids = _claim_ids(c) or [source_id]
        if ref is not None and (vmap.get(ref) or {}).get("verdict") == "CONCERN":
            concern_paths.setdefault(ref, []).append(path)
        if ref is None:
            report["no_verdict"].append(path)
            continue
        if ref.startswith(("code:", "fixed:")):  # built by code from quoted case facts / hand-written constant
            verdicts.append({"claim_path": path, "verdict": "SUPPORTED", "reason_codes": ["V4_CODE_VERIFIED"],
                             "source_ids": ids, "repairable": False, "requirement_state": "SUPPORTED",
                             "associated_need_ids": []})
            continue
        v = vmap.get(ref)
        if v is None:
            report["no_verdict"].append(path)
            continue
        # associated_need_ids are the platform's evidence question ids only (its COVERAGE_PROMPT: "never a registry
        # or retrieval need_id"); an exercise serves its need through the plan's own need_id
        need: list[str] = []
        if v["verdict"] in ("SUPPORTED", "CONCERN"):  # CONCERN stays in the plan, flagged for the doctor by v4
            verdicts.append({"claim_path": path, "verdict": "SUPPORTED",
                             "reason_codes": [f"V4_{v['verdict']}:{v.get('code') or 'OK'}"], "source_ids": ids,
                             "repairable": False, "requirement_state": "SUPPORTED",
                             "associated_need_ids": need + evidence_needs(ids)})
        else:
            report["refused"].append(path)
            verdicts.append({"claim_path": path, "verdict": "UNSUPPORTED",
                             "reason_codes": [f"V4_{v['verdict']}:{v.get('code') or 'OTHER'}"], "source_ids": ids,
                             "repairable": False, "requirement_state": "CLINICAL_EVIDENCE_GAP",
                             "associated_need_ids": need, "support_in_context": False})

    ev_by_domain: dict[str, list[str]] = {}
    for e in presented_evidence(job):
        if e.get("domain") in LABEL_ROW_DOMAINS:  # a label answers only the question about its own medicine (below)
            continue
        eid = evidence_ref(e)["evidence_id"]
        if eid:
            ev_by_domain.setdefault(e.get("domain", ""), []).append(eid)
    # A label section is applicable only to a medicine-safety question about THAT medicine (measured run 4: every label
    # was reported applicable to every question naming any drug - the diet and red-flag questions included).
    label_of = {evidence_ref(e)["evidence_id"]: (e.get("drug") or "").lower()
                for e in job.get("evidence") or [] if e.get("domain") in LABEL_ROW_DOMAINS}
    applicability = []
    for q in ctx.get("questions") or []:
        dom = q.get("safety_domain") or q.get("domain")
        drugs = {str(x).lower() for x in q.get("drugs") or []}
        labels = [x for x, drug in label_of.items() if drug in drugs] if dom in LABEL_DOMAINS else []
        found = [x for x in ev_by_domain.get(dom, []) + labels if x in (allowed.get(q["query_id"]) or [])]
        applicability.append({"query_id": q["query_id"], "status": "applicable" if found else "insufficient_information",
                              "source_ids": list(dict.fromkeys(found)),
                              "reason_codes": ["V4_APPLICABILITY_FILTER"] if found else ["V4_NO_APPLICABLE_SOURCE"]})

    en_key = {v: k for k, v in ((job.get("platform_texts") or {}).get("en") or {}).items()}
    fid = job.get("platform_fidelity") or {}
    fidelity, issues = [], []
    presented_wires = [WIRE[lang] for lang in active_languages(job.get("languages"))]
    for t in (request.get("shared_context") or {}).get("presentation_texts") or []:
        reg_match = _match_registry_fidelity(t, job, presented_wires, registry_sources, refs)
        if reg_match is not None:
            fidelity.append({"id": t["id"], "ru": reg_match["ru"], "uz": reg_match["uz"], "uz_cyrl": reg_match["uz_cyrl"]})
            if reg_match["unjudged"]:
                report["fidelity_unjudged"] += 1
            for lang in presented_wires:
                if not reg_match[lang]:
                    issues.append({"id": t["id"], "language": lang, "issue": reg_match["issues"][lang][:300]})
            continue
        if _matches_handwritten_constant(t):
            # Hand-written engine constant whose exact 4-language targets match the static constant in code.
            row_fid = {w: (w in presented_wires) for w in ("ru", "uz", "uz_cyrl")}
            fidelity.append({"id": t["id"], **row_fid})
            continue
        keys = (composites or {}).get(t["en"]) or [en_key.get(t["en"], "")]
        parts = [fid.get(k) for k in keys]
        if not parts or any(p is None for p in parts):
            # the platform takes a fidelity pack only when it names EVERY presented text (a partial pack is
            # discarded whole): a text nobody judged is reported NOT confirmed - held, never passed as verified
            report["fidelity_unjudged"] += 1
            fidelity.append({"id": t["id"], "ru": False, "uz": False, "uz_cyrl": False})
            for lang in presented_wires:
                issues.append({"id": t["id"], "language": lang, "issue": "not independently judged"})
            continue
        # a row without a language is NOT confirmed for it (never a crash: a missing key once made the whole answer a
        # GENERATION_DRAFT_SERVICE_FAULT, staging v5s15 2026-11-22)
        localized = job.get("platform_texts") or {}
        f = {}
        for lang, wire in WIRE_LANG.items():
            if lang == "en":
                continue
            targets = [(localized.get(lang) or {}).get(key) for key in keys]
            f[wire] = (wire in presented_wires and all(part.get(wire) is True for part in parts)
                       and all(isinstance(text, str) and text for text in targets)
                       and " ".join(targets) == t.get(wire))
        f["issue"] = "; ".join(p["issue"] for p in parts if p.get("issue")) or None
        fidelity.append({"id": t["id"], "ru": bool(f["ru"]), "uz": bool(f["uz"]), "uz_cyrl": bool(f["uz_cyrl"])})
        if f.get("issue") and not all(f[lang] for lang in presented_wires):
            for lang in presented_wires:  # a deferred language is not presented: no issue is reported for it
                if not f[lang]:
                    issues.append({"id": t["id"], "language": lang, "issue": f["issue"][:300]})
    missing = [missing_domain_row(m, source_id) for m in (job.get("verify") or {}).get("missing_domains") or []]
    answer = {"contract_version": CONTRACT_VERSION, "policy_version": policy_version, "verdicts": verdicts,
              "evidence_applicability": applicability, "presentation_fidelity": fidelity,
              "presentation_issues": issues, "possibly_missing_domains": missing}
    # sent when the platform's schema offers it (as review_presentations is): a platform that does not declare the
    # key refuses the whole answer for it, and then reads the concern from the verdict's V4_CONCERN reason code
    concerns = verifier_concerns(vmap, concern_paths, source_id)
    report["concerns"] = len(concerns)
    if isinstance(tool_schema, dict) and "verifier_concerns" in (tool_schema.get("properties") or {}):
        answer["verifier_concerns"] = concerns
    return answer, report


_HANDWRITTEN_CONSTANTS = (
    DOCTOR_REVIEW_ALERT["alert"],
    DOCTOR_REVIEW_ALERT["detail"],
    REASSESSMENT_OMITTED["reason"],
    REASSESSMENT_OMITTED["section"],
)


def _matches_handwritten_constant(t: dict) -> bool:
    """True only when `t` matches one of the 4 static hand-written constants in BOTH English and every target locale."""
    en = t.get("en")
    if not en:
        return False
    for c in _HANDWRITTEN_CONSTANTS:
        if en == c["en"] and all(t.get(w) == c[w] for w in ("ru", "uz", "uz_cyrl")):
            return True
    return False


def _match_registry_fidelity(t: dict, job: dict, presented_wires: list[str], sources: dict | None,
                             refs: dict) -> dict | None:
    """Require matching proof for every selected source represented by this presentation leaf.

    Production sends p0/p1/... IDs after grouping by English. When multiple selected source
    fields share that English, each must support the exact target before the group can pass.
    Positional leaves refer to the final platform layout, whose mapping is saved by AUTHOR.
    """
    proofs = job.get("registry_fidelity") or {}
    sources = proofs if sources is None else sources
    phases = (job.get("plan") or {}).get("phases") or []
    selected = {e.get("exercise_id") for phase in phases for e in phase.get("exercises", [])}
    eid, field = t.get("exercise_id"), t.get("field")
    tid = str(t.get("id") or "")
    path = re.fullmatch(r"(?:plan\.)?(phases\.\d+\.exercises\.\d+)\.(name|instructions)", tid)
    invalid = False
    canonical = re.fullmatch(r"reg:([^:]+):v([1-9][0-9]*):(instructions|name)", tid)
    version = t.get("version")
    if canonical:
        invalid = (eid not in (None, canonical[1]) or field not in (None, canonical[3])
                   or ("version" in t and (type(version) is not int or str(version) != canonical[2])))
        eid, field, version = canonical[1], canonical[3], int(canonical[2])
    elif tid.startswith("reg:"):
        invalid = True
    elif path:
        bound = re.fullmatch(r"ex(\d+)_(\d+)", str(refs.get(path[1]) or ""))
        if bound:
            try:
                path_eid = phases[int(bound[1])]["exercises"][int(bound[2])]["exercise_id"]
            except (IndexError, KeyError, TypeError):
                path_eid = None
        else:
            path_eid = None
        invalid = not path_eid or eid not in (None, path_eid) or field not in (None, path[2])
        eid, field = path_eid, path[2]
    else:
        named = re.fullmatch(r"(.+)\.(instructions|name)", tid)
        if named:
            invalid = eid not in (None, named[1]) or field not in (None, named[2])
            eid, field = named[1], named[2]
    candidates = [rec for rec in sources.values() if isinstance(rec, dict)
                  and rec.get("exercise_id") in selected and rec.get("en") == t.get("en")]
    if not candidates and not (eid or field or path or invalid or "version" in t):
        return None
    if eid is not None:
        candidates = [rec for rec in candidates if rec.get("exercise_id") == eid]
    if field is not None:
        candidates = [rec for rec in candidates if rec.get("field") == field]
    if canonical or "version" in t:
        invalid |= type(version) is not int or any(rec.get("version") != version for rec in candidates)
    result = {"ru": False, "uz": False, "uz_cyrl": False, "unjudged": False, "issues": {}}
    for wire in presented_wires:
        if wire == "en":
            continue
        passed = bool(candidates) and not invalid
        issues = []
        for rec in candidates:
            key = f"reg:{rec['exercise_id']}:v{rec.get('version')}:{rec.get('field')}"
            proof = proofs.get(key) or {}
            target = t.get(wire)
            identical = (bool(target) and target == (rec.get("targets") or {}).get(wire)
                         and target == (proof.get("targets") or {}).get(wire)
                         and all(proof.get(k) == rec.get(k) for k in ("exercise_id", "version", "field", "en")))
            if not identical or type(rec.get("version")) is not int or rec["version"] < 1:
                passed = False
                result["unjudged"] = True
            elif proof.get(wire) is not True:
                passed = False
                if proof.get("issue"):
                    issues.append(proof["issue"])
        result[wire] = passed
        if not passed:
            result["issues"][wire] = "; ".join(issues) or "not independently judged for this source revision and language"
        if invalid or not candidates:
            result["unjudged"] = True
    return result


def reviewed_texts(reg, job: dict) -> set[str]:
    """Static hand-written engine constants only. Raw registry names/instructions are NEVER auto-whitelisted."""
    return {c["en"] for c in _HANDWRITTEN_CONSTANTS}


# the platform's own sentence for a case contradiction (policy/engine.py, FACT_INTERNALLY_INCONSISTENT_SOURCE): v4 cites
# every fact to the one case source, so both sides are the same source and the platform states it this way. Its review
# row and its verdict are bound only by this exact English (holdout 2026-11-21 n32: GROUNDING_VERDICT_UNBOUND).
SOURCE_LABEL = {"case_history": "case history"}


def conflict_sentence(detail: str, source_id: str = "case_history") -> str:
    said = (detail or "").strip()[:240]
    lead = f"{said} — the " if said else "The "
    return lead + f"{SOURCE_LABEL.get(source_id, 'supplied source')} disagrees with itself; disclosed for reconciliation, not held"


def served_need_ids(job: dict) -> set:
    return {e.get("need_id") for p in (job.get("plan") or {}).get("phases") or [] for e in p.get("exercises") or []}


def platform_assess(job: dict) -> dict:
    """The assessment as the platform reads it: a SERVER-MADE need (registry exercises for the index condition) that no
    delivered exercise serves is not the case's need and is not passed on (it would read as an unserved need). It is
    the last need, so every other need keeps its index (goal texts are keyed by index)."""
    a = job["assess"]
    served = served_need_ids(job)
    needs = [n for n in a.get("retrieval_needs") or [] if not (n.get("server_made") and n["id"] not in served)]
    return a if len(needs) == len(a.get("retrieval_needs") or []) else {**a, "retrieval_needs": needs}


def review_presentations(job: dict) -> list[dict]:
    """Four-language texts of the assessment's doctor-facing prose (same-request review presentations), at the
    platform's own JSON pointers; only what is presented (refuted claims are not), from v4's checked translations."""
    a, T, refused = job["assess"], Texts(job.get("platform_texts") or {}), refused_refs(job)
    rows = []
    for n, (i, _) in enumerate(presented_absences(a, refused)):
        rows.append({"source_kind": "assessment_missing_fact", "source_path": f"/data_quality/missing_required_facts/{n}",
                     "text": T.t4(f"mi{i}")})
    rows.append({"source_kind": "assessment_safety_review", "source_path": "/disposition_reason", "text": T.t4("acute")})
    kept_bl = [i for i, _ in enumerate(a.get("blocking_missing") or []) if f"bl{i}" not in refused]
    for n, i in enumerate(kept_bl):
        rows.append({"source_kind": "assessment_safety_review", "source_path": f"/data_quality/blocking_missing_facts/{n}",
                     "text": T.t4(f"bl{i}")})
    kept_ct = [i for i, c in enumerate(a.get("contradictions") or []) if f"ct{i}" not in refused and c["detail_en"]]
    for n, i in enumerate(kept_ct):
        rows.append({"source_kind": "assessment_safety_review", "source_path": f"/data_quality/contradictions/{n}/detail",
                     "text": T.t4(f"ct{i}")})
        rows.append({"source_kind": "assessment_conflict", "source_path": f"/data_quality/contradictions/{n}",
                     "text": T.t4(f"ctf{i}")})
    # the acute concerns' own words (assessment(): acute_findings[i] is red_flag_details[i]; hold_details only when
    # the flag has text and quote - the same condition that put rf{i} among the presented texts). EVERY concern the
    # platform shows gets its words, also one VERIFY did not support: the finding is always sent (an acute concern is
    # never dropped on one verdict - the doctor decides; its verdict travels separately), and a shown concern without
    # its translation held the plan (dev n30 2026-11-22: PRESENTATION_NOT_READY on a refuted side-mismatch concern)
    for i, rf in enumerate(a.get("red_flag_details") or []):
        if (rf.get("text_en") or "").strip() and (rf.get("source_quote") or "").strip():
            rows.append({"source_kind": "assessment_safety_review",
                         "source_path": f"/acute_findings/{i}/hold_details/patient_specific_concern/text",
                         "text": T.t4(f"rf{i}")})
    return [r for r in rows if isinstance(r["text"], dict)]


# ================================================================ the platform's two requests, answered from one v4 job
SINGLE_REQUEST_STAGE = "author_complete_plan_single_request"
VERIFY_STAGE = "verify_complete_artifact"


class PlatformRequestError(ValueError):
    """A request this adapter cannot answer (unknown stage, VERIFY before the single request, unreadable payload)."""


def request_payload(user_message) -> dict:
    """The platform's user message: optional instruction text, then one JSON object."""
    if isinstance(user_message, dict):
        return user_message
    msg = str(user_message or "")
    try:
        return json.loads(msg[msg.index("{"):])
    except (ValueError, json.JSONDecodeError):
        raise PlatformRequestError("the request carries no JSON payload") from None


def answer(job: dict, reg, *, stage: str, user_message, policy_version: str, tool_schema: dict | None = None) -> dict:
    """The platform's answer to one of its two requests, from the v4 job (no model call).

    SINGLE_REQUEST_STAGE -> {assessment, author[, review_presentations]}; the adapter's bookkeeping the VERIFY
    answer needs (refs, composites, source id) is stored in job["platform_session"].
    VERIFY_STAGE -> the VERIFY answer, read through that bookkeeping.
    Returns {"tool_input": ..., "report": ...}."""
    payload = request_payload(user_message)
    if stage == SINGLE_REQUEST_STAGE:
        if not isinstance(job.get("plan"), dict):  # a job that produced no plan cannot answer the plan request
            state = (job.get("release") or {}).get("state")
            raise PlatformRequestError(f"the v4 job has no plan to offer (release {state})")
        source_ids = payload.get("source_ids") or []
        if not source_ids or not payload.get("case"):
            raise PlatformRequestError("single request without source_ids or case")
        sid = str(source_ids[0])
        sents = parse_sentences(payload["case"])
        asm, dropped = assessment(platform_assess(job), source_id=sid, sentences=sents, policy_version=policy_version,
                                  searches=presented_searches(job), refuted=refused_refs(job))
        au, rep = author(job, reg, source_id=sid, policy_version=policy_version,
                         target_language=payload.get("target_language") or "en")
        out = {"assessment": asm, "author": au}
        if tool_schema is None or "review_presentations" in (tool_schema.get("properties") or {}):
            out["review_presentations"] = review_presentations(job)
        job["platform_session"] = {"source_id": sid, "refs": rep["refs"], "composites": rep["composites"],
                                   "policy_version": policy_version}
        report = {"dropped_facts": dropped, **{k: v for k, v in rep.items() if k not in ("refs", "composites")},
                  "sentences": len(sents)}
        return {"tool_input": out, "report": report}
    if stage == VERIFY_STAGE:
        session = job.get("platform_session")
        if not session:
            raise PlatformRequestError("VERIFY before the single request of this job")
        _, _, registry_sources = collect_registry_texts(job.get("plan") or {}, reg,
                                                       (job.get("assess") or {}).get("condition_codes"))
        ans, rep = verify_answer(job, payload, registry_sources=registry_sources, refs=session["refs"], source_id=session["source_id"],
                                 policy_version=policy_version, reviewed_texts=reviewed_texts(reg, job),
                                 composites=session["composites"], tool_schema=tool_schema)
        return {"tool_input": ans, "report": {**rep, "verdicts": len(ans["verdicts"]),
                                              "claims": len(payload.get("claims") or [])}}
    raise PlatformRequestError(f"stage {stage!r} is not answered by v4")


def offer(job: dict) -> dict:
    """What the platform needs from the v4 job BEFORE its single request: the exercise pool v4 authored from (by need),
    v4's evidence as the platform's evidence rows, the evidence-gap texts in four languages, and the job's cost."""
    pairs, fidelity = gap_presentations(job)
    # the needs the platform is told about are the ones platform_assess passes on: an unused SERVER-MADE need is no
    # need of the case (dev n12 2026-11-22: it reached the platform here, became an evidence-gap row whose text had no
    # translation and left the languages incomplete)
    needs = (platform_assess(job) if job.get("assess") else {}).get("retrieval_needs") or []
    kept = {n["id"] for n in needs}
    return {"offered_by_need": {k: v for k, v in (job.get("offered_by_need") or {}).items() if k in kept},
            "needs": [{"need_id": n["id"], "query": (n.get("goal_en") or n.get("search_query_en") or "")[:300]}
                      for n in needs],
            "evidence": evidence_pack(presented_evidence(job)),
            "gap_presentations": {"pairs": pairs, "fidelity": fidelity},
            # the translated languages this job presents (lazy languages: named + patient's + the case's own)
            "presented_languages": list(job.get("languages") or [])}
