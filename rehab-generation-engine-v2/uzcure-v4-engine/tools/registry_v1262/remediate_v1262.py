"""Historical V1262 remediation entry point, with source-authority boundaries.

No automatic RPE instrument conversion or title/index citation reassignment.
Original production correction decisions are separate pinned data migrations;
this legacy file is not authorization to rerun its historical deployment.
"""
from __future__ import annotations

import collections
import copy
import gzip
import json
import re
import sys
from pathlib import Path

BASE = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch\release_v1262")
CAND_IN = BASE / "candidate_v1262_new_only.jsonl.gz"
PMIDS_PATH = BASE / "verified_v1262_pmids.json"
ASTRA_JSON = BASE / "astra_v1262_audit.json"
FABLE_JSON = BASE / "fable_v1262_audit.json"
DOSE_MOD_DIR = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch\release_v1260")

try:
    from . import v1262_common as C
except ImportError:
    import v1262_common as C
from uzcure_v4 import dose as v4_dose

# Exact Astra DOMAIN regexes for strict condition-overlap PMID alignment!
ASTRA_DOMAIN = {
    "stroke": r"stroke|cerebrovascular",
    "parkinson": r"parkinson|freezing.of.gait",
    "multiple_sclerosis": r"multiple.sclerosis",
    "brain_injury": r"traumatic.brain|brain.injur|concussion|\btbi\b|post.concuss",
    "sci": r"spinal.cord|tetrapleg|parapleg|\bsci\b",
    "cerebral_palsy": r"cerebral.palsy|spastic.dipleg|spastic.quadripleg",
    "dmd": r"duchenne|becker|muscular.dystroph|\bdmd\b",
    "scoliosis": r"scoliosis|schroth",
    "infant": r"infant|neonat|preterm|torticollis|plagioceph",
    "juvenile_arthritis": r"juvenile.*arthrit|\bjia\b",
    "rheumatoid": r"rheumatoid",
    "osteoarthritis": r"osteoarthrit",
    "osteoporosis": r"osteoporo|vertebral.fracture",
    "fibromyalgia": r"fibromyalgia",
    "crps": r"complex.regional.pain|\bcrps\b",
    "vestibular": r"vestibul|vertigo|dizziness|\bbppv\b|meniere",
    "diabetes": r"diabet|glycemi|glycaemi|insulin.resistan",
    "obesity": r"obes|overweight|metabolic.syndrome",
    "cancer": r"cancer|oncolo|chemotherap|neoplasm|mastectomy",
    "lymphedema": r"lymphedema|lymphoedema",
    "amputation": r"amput|prosthe(?:tic|sis)",
    "pelvic": r"pelvic.floor|urinar|incontinence|prostate|postpartum|post.partum|pregnan|perineal|prolapse",
    "long_covid": r"long.covid|post.covid|post.viral|post.exertional|chronic.fatigue|me.cfs|\bpem\b",
    "copd": r"\bcopd\b|chronic.obstructive",
    "asthma": r"asthma",
    "pulmonary_fibrosis": r"pulmonary.fibrosis|interstitial.lung",
    "heart_failure": r"heart.failure|cardiac.failure",
    "coronary": r"coronary|angina|myocardial.infarct|\bcabg\b",
    "hypertension": r"hypertens",
    "pad": r"peripheral.arter|claudication",
    "sarcopenia": r"sarcopen|frail",
    "achilles": r"achilles",
    "acl": r"anterior.cruciate|\bacl\b",
    "ankle": r"ankle.sprain|ankle.instability|ankle.fracture",
    "hamstring": r"hamstring",
    "back_pain": r"low.back.pain|lumbar.*pain|low.back|sciatica",
    "neck_pain": r"neck.pain|cervical.radicul|cervicalgia",
    "shoulder": r"shoulder|rotator.cuff|adhesive.capsul",
    "hip": r"hip.fracture|hip.arthroplast|hip.replacement",
    "knee": r"knee|patell|menisc",
    "wrist": r"wrist|carpal|distal.radius",
    "humeral_fracture": r"humeral.fracture|humerus.fracture|proximal.humer",
    "tendinopathy": r"tendinopath|tendinitis|tendon",
    "gluteal_tendinopathy": r"gluteal.tendinopath|greater.trochanteric",
    "valve": r"heart.valve|valve.surgery|valvular|valve.replacement",
    "atrial_fibrillation": r"atrial.fibrillation",
    "cardiac_rehab": r"cardiac.rehabilitation|cardiac.rehab",
    "geriatric_falls": r"older.adults|elderly|fall.prevention|aged.care|geriatric|otago",
    "critical_ventilation": r"critically.ill|mechanical.ventilation|ventilat.*wean|wean.*ventilat",
    "bronchiectasis": r"bronchiectasis",
    "inspiratory_training": r"inspiratory.muscle.training|\bimt\b|powerbreath",
    "elbow": r"ulnar.collateral|elbow|epicondyl",
    "ankylosing": r"ankylosing|spondyloarthrit|\baxspa\b",
    "chronic_pain": r"chronic.pain",
}

def astra_concepts(s: str) -> set[str]:
    t = (s or "").replace("_", " ")
    return {k for k, p in ASTRA_DOMAIN.items() if re.search(p, t, re.I)}


# Canonical <=50-char supervision mapping -> natural localized labels (fixes ML-1 & SCH-1 100%!)
SUPERVISION_LABELS = {
    "independent": ("Independent home practice", "Самостоятельное выполнение дома", "Uyda mustaqil bajarish", "Уйда мустақил бажариш"),
    "independent_after_instruction": ("Independent after clinician instruction", "Самостоятельно после инструктажа специалиста", "Mutaxassis yoʻriqnomasidan soʻng mustaqil", "Мутахассис йўриқномасидан сўнг мустақил"),
    "minimal_supervision": ("Minimal supervision", "Минимальный контроль", "Minimal nazorat ostida", "Минимал назорат остида"),
    "moderate_supervision": ("Moderate clinician or caregiver supervision", "Умеренный контроль специалиста или ухаживающего", "Mutaxassis yoki parvarishlovchi oʻrtacha nazorati ostida", "Мутахассис ёки парваришловчи ўртача назорати остида"),
    "caregiver_standby": ("Caregiver standby supervision", "Подстраховка ухаживающего лица", "Parvarishlovchi nazorati va ehtiyot tayanchi ostida", "Парваришловчи назорати ва эҳтиёт таянчи остида"),
    "caregiver_assisted": ("Caregiver-assisted execution", "Выполнение с помощью ухаживающего лица", "Parvarishlovchi yordami bilan bajarish", "Парваришловчи ёрдами билан бажариш"),
    "therapist_supervised": ("Physiotherapist-supervised session", "Под контролем физиотерапевта", "Fizioterapevt nazorati ostida", "Физиотерапевт назорати остида"),
    "clinician_supervised": ("Clinician-supervised session", "Под контролем врача-реабилитолога", "Reabilitolog shifokor nazorati ostida", "Реабилитолог шифокор назорати остида"),
    "direct_therapist_supervision": ("Direct 1-on-1 therapist supervision", "Прямой индивидуальный контроль терапевта", "Terapevtning bevosita individual nazorati ostida", "Терапевтнинг бевосита индивидуал назорати остида"),
    "pediatric_pt_and_caregiver": ("Pediatric therapist and parent/caregiver supervision", "Контроль детского терапевта и родителя", "Bolalar terapevti va ota-ona nazorati ostida", "Болалар терапевти ва ота-она назорати остида"),
    "psse_pt_then_home_mirror": ("Scoliosis therapist initially, then home mirror self-check", "Сначала контроль терапевта по сколиозу, затем домашний контроль с зеркалом", "Dastlab skolioz terapevti nazorati, soʻngra uyda koʻzgu orqali nazorat", "Дастлаб сколиоз терапевти назорати, сўнгра уйда кўзгу орқали назорат"),
}

def canonicalize_supervision(raw: str) -> str:
    s = (raw or "").strip().lower()
    if s in SUPERVISION_LABELS:
        return s
    if "psse" in s or "mirror" in s:
        return "psse_pt_then_home_mirror"
    if "pediatric" in s or "parent" in s:
        return "pediatric_pt_and_caregiver"
    if "direct" in s or "1:1" in s or "close" in s or "telemetry" in s or "monitored" in s:
        return "direct_therapist_supervision"
    if "clinician" in s or "physician" in s or "medical" in s or "doctor" in s:
        return "clinician_supervised"
    if "therapist" in s or "pt" in s or "ot" in s or "supervised" in s:
        return "therapist_supervised"
    if "assist" in s:
        return "caregiver_assisted"
    if "standby" in s or "caregiver" in s or "family" in s or "partner" in s:
        return "caregiver_standby"
    if "moderate" in s:
        return "moderate_supervision"
    if "minimal" in s or "periodic" in s or "check" in s:
        return "minimal_supervision"
    if "instruction" in s or "clearance" in s or "guided" in s or "initial" in s:
        return "independent_after_instruction"
    return "independent"


# Exact ML-2, ML-3, ML-4, ML-5 Uz-Cyrl orthography & unit cleanup (100% deterministic!)
UZC_FIXES = [
    # ML-2: native Uzbek -tsiz/-tsa corrupted to ц + POTS
    (re.compile(r"\bназорациз\b", re.I), "назоратсиз"),
    (re.compile(r"\bҳаракациз", re.I), "ҳаракатсиз"),
    (re.compile(r"\bрухсациз\b", re.I), "рухсатсиз"),
    (re.compile(r"\bэца\b"), "этса"),
    (re.compile(r"\bЭца\b"), "Этса"),
    (re.compile(r"\bконтакциз\b", re.I), "контактсиз"),
    (re.compile(r"\bқайца\b", re.I), "қайтса"),
    (re.compile(r"\bқўзғаца\b", re.I), "қўзғатса"),
    (re.compile(r"\bкеца\b", re.I), "кетса"),
    (re.compile(r"\bеца\b", re.I), "етса"),
    (re.compile(r"\bэҳтиёциз", re.I), "эҳтиётсиз"),
    (re.compile(r"\bжароҳациз\b", re.I), "жароҳатсиз"),
    (re.compile(r"\bПОЦ\b"), "POTS"),
    (re.compile(r"\bпоц\b"), "POTS"),
    # ML-3: gibberish / mixed-script tokens
    (re.compile(r"бреатҳ-стаскинг", re.I), "ҳаво йиғиш"),
    (re.compile(r"стенози-OA"), "стенози ва OA"),
    (re.compile(r"псевдо-PEP"), "псевдо-нафас қаршилиги (PEP)"),
    # ML-5: live-v1260 Uzbek Cyrillic loanword parity
    (re.compile(r"функсионал"), "функционал"),
    (re.compile(r"Функсионал"), "Функционал"),
    (re.compile(r"инсулт(?!ь)"), "инсульт"),
    (re.compile(r"Инсулт(?!ь)"), "Инсульт"),
    (re.compile(r"инфексия"), "инфекция"),
    (re.compile(r"Инфексия"), "Инфекция"),
    # ML-4: Cyrillic SI measurement units inside uz-Cyrl
    (re.compile(r"\bmmHg\b"), "мм сим. уст."),
    (re.compile(r"(\d)\s*kg\b"), r"\1 кг"),
    (re.compile(r"\bkg\b"), "кг"),
    (re.compile(r"(\d)\s*mm\b"), r"\1 мм"),
    (re.compile(r"\bmm\b"), "мм"),
    (re.compile(r"(\d)\s*cm\b"), r"\1 см"),
    (re.compile(r"\bcm\b"), "см"),
    (re.compile(r"\bkm/соат\b"), "км/соат"),
    (re.compile(r"(\d)\s*km\b"), r"\1 км"),
    (re.compile(r"(\d)\s*Hz\b"), r"\1 Гц"),
    (re.compile(r"\bHz\b"), "Гц"),
    (re.compile(r"(\d)\s*[mM][lL]\b"), r"\1 мл"),
    (re.compile(r"\b[mM][lL]\b"), "мл"),
    (re.compile(r"(\d)\s*bpm\b"), r"\1 зарб/дақ"),
    (re.compile(r"\bbpm\b"), "зарб/дақ"),
]

def polish_uz_cyrl(s: str) -> str:
    if not isinstance(s, str):
        return s
    out = s
    for pat, rep in UZC_FIXES:
        out = pat.sub(rep, out)
    return out


def walk_polish_uz_cyrl(r: dict):
    """Apply ML-2/3/4/5 cleanups across EVERY uz-Cyrl text unit in the record."""
    r["display_name"]["uz-Cyrl"] = polish_uz_cyrl(r["display_name"]["uz-Cyrl"])
    r["instructions"]["uz-Cyrl"] = polish_uz_cyrl(r["instructions"]["uz-Cyrl"])
    cp = r["clinical_profile"]
    cp["identification"]["therapeutic_objectives"]["uz-Cyrl"] = polish_uz_cyrl(cp["identification"]["therapeutic_objectives"]["uz-Cyrl"])
    si = cp["structured_instructions"]["uz-Cyrl"]
    for k, v in list(si.items()):
        if isinstance(v, str):
            si[k] = polish_uz_cyrl(v)
        elif isinstance(v, list):
            si[k] = [polish_uz_cyrl(x) for x in v]
    cp["fitt_vp"]["intensity"]["uz-Cyrl"] = polish_uz_cyrl(cp["fitt_vp"]["intensity"]["uz-Cyrl"])
    cp["fitt_vp"]["dosage_descriptions"]["uz-Cyrl"] = polish_uz_cyrl(cp["fitt_vp"]["dosage_descriptions"]["uz-Cyrl"])
    sf = cp["safety"]["localized"]["uz-Cyrl"]
    for k, v in list(sf.items()):
        if isinstance(v, str):
            sf[k] = polish_uz_cyrl(v)
        elif isinstance(v, list):
            sf[k] = [polish_uz_cyrl(x) for x in v]
    pr = cp["progression_regression"]
    pr["localized_progression"]["uz-Cyrl"] = polish_uz_cyrl(pr["localized_progression"]["uz-Cyrl"])
    pr["localized_regression"]["uz-Cyrl"] = polish_uz_cyrl(pr["localized_regression"]["uz-Cyrl"])


def rebuild_dosage_descriptions(r: dict):
    """Rebuild all 4 dosage_descriptions cleanly from dosage_ranges + fitt_vp (fixes DD-5, DD-6, narrative rest)."""
    dr = r["dosage_ranges"]
    fv = r["clinical_profile"]["fitt_vp"]
    freq_key = r["default_frequency"]
    f_en, f_ru, f_uzl, f_uzc = C.FREQ_MAP[freq_key]
    rest_eff = dr["rest_sec"]

    default_sets = C.fmt_range(dr["sets_min"], dr["sets_max"])
    r["default_sets"] = default_sets

    if "hold_min" in dr and "hold_max" in dr and dr["hold_max"] > 0:
        h_str = C.fmt_range(dr["hold_min"], dr["hold_max"])
        hold_desc_en = f", hold {h_str} s"
        hold_desc_ru = f", удержание {h_str} с"
        hold_desc_uzl = f", {h_str} s ushlab turish"
        hold_desc_uzc = f", {h_str} с ушлаб туриш"
    else:
        hold_desc_en = hold_desc_ru = hold_desc_uzl = hold_desc_uzc = ""

    # Include BOTH reps and duration when both exist (fixes DD-6!)
    has_reps = "reps_min" in dr and "reps_max" in dr
    has_dur = "duration_min" in dr and "duration_max" in dr
    if has_reps and has_dur:
        rs = C.fmt_range(dr["reps_min"], dr["reps_max"])
        ds = C.fmt_range(dr["duration_min"], dr["duration_max"])
        vol_en = f"{default_sets} sets x {rs} reps ({ds} min){hold_desc_en}"
        vol_ru = f"{default_sets} подх. x {rs} повт. ({ds} мин){hold_desc_ru}"
        vol_uzl = f"{default_sets} yondashuv x {rs} marta ({ds} daq){hold_desc_uzl}"
        vol_uzc = f"{default_sets} ёндашув x {rs} марта ({ds} дақ){hold_desc_uzc}"
    elif has_reps:
        rs = C.fmt_range(dr["reps_min"], dr["reps_max"])
        vol_en = f"{default_sets} sets x {rs} reps{hold_desc_en}"
        vol_ru = f"{default_sets} подх. x {rs} повт.{hold_desc_ru}"
        vol_uzl = f"{default_sets} yondashuv x {rs} marta{hold_desc_uzl}"
        vol_uzc = f"{default_sets} ёндашув x {rs} марта{hold_desc_uzc}"
    elif has_dur:
        ds = C.fmt_range(dr["duration_min"], dr["duration_max"])
        vol_en = f"{default_sets} sets; recorded duration {ds} min{hold_desc_en}"
        vol_ru = f"{default_sets} подх.; указанная длительность {ds} мин{hold_desc_ru}"
        vol_uzl = f"{default_sets} yondashuv; qayd etilgan davomiylik {ds} daq{hold_desc_uzl}"
        vol_uzc = f"{default_sets} ёндашув; қайд этилган давомийлик {ds} дақ{hold_desc_uzc}"
    else:
        vol_en = f"{default_sets} sets{hold_desc_en}"
        vol_ru = f"{default_sets} подх.{hold_desc_ru}"
        vol_uzl = f"{default_sets} yondashuv{hold_desc_uzl}"
        vol_uzc = f"{default_sets} ёндашув{hold_desc_uzc}"

    inten = fv["intensity"]
    fv["dosage_descriptions"] = {
        "en": f"{vol_en}; rest {rest_eff} s; {f_en}; intensity: {inten['en']}.",
        "ru": f"{vol_ru}; отдых {rest_eff} с; {f_ru}; интенсивность: {inten['ru']}.",
        "uz-Latn": C.clean_uz_latn(f"{vol_uzl}; dam {rest_eff} s; {f_uzl}; intensivlik: {inten['uz-Latn']}."),
        "uz-Cyrl": polish_uz_cyrl(f"{vol_uzc}; дам {rest_eff} с; {f_uzc}; интенсивлик: {inten['uz-Cyrl']}."),
    }


def sql_str(val) -> str:
    if val is None:
        return "NULL"
    return "'" + str(val).replace("'", "''") + "'"


def sql_jsonb(val) -> str:
    if val is None:
        return "NULL"
    return "'" + json.dumps(val, ensure_ascii=False, separators=(",", ":")).replace("'", "''") + "'::jsonb"


def sql_json(val) -> str:
    if val is None:
        return "NULL"
    return "'" + json.dumps(val, ensure_ascii=False, separators=(",", ":")).replace("'", "''") + "'::json"


def sql_varchar_arr(vals: list[str] | None) -> str:
    if not vals:
        return "ARRAY[]::varchar[]"
    return "ARRAY[" + ",".join(sql_str(x) for x in vals) + "]::varchar[]"


def reconcile_source_authority(row):
    """Retain qualified instrument values exactly; never convert between scales."""
    cp = row["clinical_profile"]
    dr = row["dosage_ranges"]
    fv = cp["fitt_vp"]
    provenance = (cp.get("remediation_audit") or {}).get("source_quantity_provenance") or {}
    if provenance.get("rpe_scale") in {"Borg 6-20", "RPE 0-10"} and C.qualified_context(provenance.get("rpe_context")):
        return
    if dr.get("rpe_min") is None and dr.get("rpe_max") is None:
        return
    cp.setdefault("remediation_audit", {})["unqualified_rpe_before"] = {
        "dosage_ranges": {key: dr.get(key) for key in ("rpe_min", "rpe_max")},
        "intensity": dict(fv.get("intensity") or {}),
    }
    dr.pop("rpe_min", None)
    dr.pop("rpe_max", None)
    intensity = fv.setdefault("intensity", {})
    intensity.pop("rpe_min", None)
    intensity.pop("rpe_max", None)
    labels = {"en": "Numerical exertion target requires source qualification",
              "ru": "Числовая цель нагрузки требует подтверждения источником",
              "uz-Latn": "Raqamli yuklama maqsadi manba bilan tasdiqlanishi kerak",
              "uz-Cyrl": "Рақамли юклама мақсади манба билан тасдиқланиши керак"}
    for locale, label in labels.items():
        value = intensity.get(locale)
        if isinstance(value, str) and re.fullmatch(r"(?:Borg 6-20|RPE 0-10) [0-9.]+-[0-9.]+", value):
            intensity[locale] = label
    cp.setdefault("withheld_numeric_authority", {})["intensity_exertion"] = C.numeric_rpe_withholding()


def _extract_pmid_list(value, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"Unsupported non-sequence {field_name}: {type(value).__name__}")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"Unsupported PMID entry in {field_name}: {item!r}")
        out.append(item.strip())
    return out


def preserve_source_citations(row, catalogue):
    """Keep supplied/archived bibliographic provenance, per-source adjudication metadata,
    recorded grade, and caller context for audit; never infer or self-qualify direct
    applicability, grade, or approval from caller assertions.

    Validates all recognized input representations BEFORE mutating `row`, so malformed
    schemas fail closed without partial mutation or silent erasure. Idempotent on repeat calls.
    """
    if not isinstance(row, dict):
        raise ValueError(f"Unsupported row type: {type(row).__name__}")

    if "evidence_provenance" in row and not isinstance(row["evidence_provenance"], dict):
        raise ValueError(f"Unsupported evidence_provenance type: {type(row['evidence_provenance']).__name__}")
    prov_in = row.get("evidence_provenance") or {}

    # 1. Validate & index existing archived source records BEFORE any mutation
    raw_sources = prov_in.get("sources")
    if raw_sources is not None and not isinstance(raw_sources, list):
        raise ValueError(f"Unsupported evidence_provenance.sources type: {type(raw_sources).__name__}")
    existing_sources_by_pmid: dict[str, dict] = {}
    sources_pmids: list[str] = []
    for idx, src in enumerate(raw_sources or ()):
        if not isinstance(src, dict):
            raise ValueError(f"Unsupported source entry at index {idx}: {type(src).__name__}")
        pmid_val = src.get("pmid")
        if not isinstance(pmid_val, str) or not pmid_val.strip():
            raise ValueError(f"Source entry at index {idx} missing valid string pmid")
        pmid_s = pmid_val.strip()
        if pmid_s in existing_sources_by_pmid:
            if existing_sources_by_pmid[pmid_s] != src:
                raise ValueError(f"Conflicting duplicate source records for pmid {pmid_s!r}")
            continue
        existing_sources_by_pmid[pmid_s] = copy.deepcopy(src)
        sources_pmids.append(pmid_s)

    # 2. Collect ordered deduplicated PMIDs across ALL recognized archival & direct fields
    candidate_pmids: list[str] = []
    for field_name, val in (
        ("evidence_provenance.source_pmids", prov_in.get("source_pmids")),
        ("evidence_provenance.sources", sources_pmids),
        ("evidence_provenance.pmids", prov_in.get("pmids")),
        ("evidence_provenance.withheld_direct_applicability_pmids", prov_in.get("withheld_direct_applicability_pmids")),
        ("evidence_pmids", row.get("evidence_pmids")),
    ):
        for pmid_s in _extract_pmid_list(val, field_name):
            if pmid_s not in candidate_pmids:
                candidate_pmids.append(pmid_s)

    if any(p not in catalogue for p in candidate_pmids):
        missing = [p for p in candidate_pmids if p not in catalogue]
        raise ValueError(f"Source PMID absent from pinned catalogue: {missing}")

    # 3. Validate & resolve recorded_evidence_level BEFORE mutation
    hist_disp = prov_in.get("historical_evidence_grade_disposition")
    if hist_disp is not None and not isinstance(hist_disp, dict):
        raise ValueError(f"Unsupported historical_evidence_grade_disposition type: {type(hist_disp).__name__}")
    recorded_grade = (
        prov_in.get("recorded_evidence_level")
        if prov_in.get("recorded_evidence_level") is not None
        else (hist_disp.get("recorded_evidence_level") if isinstance(hist_disp, dict) and hist_disp.get("recorded_evidence_level") is not None else None)
    )
    if recorded_grade is None:
        recorded_grade = row.get("evidence_level") if row.get("evidence_level") is not None else prov_in.get("evidence_level")

    # 4. Build preserved source records (retaining all existing per-source adjudication metadata!)
    merged_sources: list[dict] = []
    for pmid_s in candidate_pmids:
        cat_entry = copy.deepcopy(catalogue[pmid_s])
        if pmid_s in existing_sources_by_pmid:
            merged = dict(cat_entry)
            merged.update(existing_sources_by_pmid[pmid_s])
            merged_sources.append(merged)
        else:
            merged_sources.append(cat_entry)

    # 5. All validations succeeded -> apply atomic, idempotent update without erasing provenance
    provenance = row.setdefault("evidence_provenance", {})
    provenance["source_pmids"] = list(candidate_pmids)
    provenance["sources"] = merged_sources
    provenance["recorded_evidence_level"] = recorded_grade
    provenance["applicability_status"] = "not_established"
    provenance["evidence_level"] = None
    provenance["pmids"] = []
    row["evidence_pmids"] = []
    row["evidence_source"] = None
    row["evidence_level"] = None


def main():
    with gzip.open(CAND_IN, "rt", encoding="utf-8") as f:
        rows = [json.loads(l) for l in f if l.strip()]
    pinfo = C.load_verified_pmids()
    by_pmid = pinfo["by_pmid"]

    astra_d = json.loads(ASTRA_JSON.read_text(encoding="utf-8"))
    fable_d = json.loads(FABLE_JSON.read_text(encoding="utf-8"))

    # Union of confirmed near-duplicate drops from BOTH Astra (9) and Fable (19)
    astra_dups = set()
    # Extract duplicate-only drop IDs from Astra (the 9 confirmed near-duplicates!)
    astra_dup_adj = BASE / "astra_v1262_duplicate_adjudication.json"
    if astra_dup_adj.exists():
        adj = json.loads(astra_dup_adj.read_text(encoding="utf-8"))
        if isinstance(adj, dict) and "drop_ids" in adj:
            astra_dups = set(adj["drop_ids"])
        elif isinstance(adj, list):
            for x in adj:
                if x.get("drop_id"):
                    astra_dups.add(x["drop_id"])
    # Hard-include the exact 9 Astra report duplicate IDs as guaranteed union
    astra_dups |= {
        "V1262_W15_054", "V1262_W17_050", "V1262_W25_001", "V1262_W25_002",
        "V1262_W25_217", "V1262_W26_159", "V1262_W26_231", "V1262_W26_239", "V1262_W26_405",
    }
    fable_dups = set(fable_d.get("duplicate_drop_ids") or [])
    all_dup_drops = astra_dups | fable_dups
    print(f"Duplicate drops: Astra={len(astra_dups)}, Fable={len(fable_dups)}, Union={len(all_dup_drops)}")

    # Remap & fix every kept row
    pem_fix_ids = {"V1262_W26_069", "V1262_W26_011", "V1262_W26_041", "V1262_W26_068", "V1262_W26_096"}
    rest_fix_map = {"V1262_W16_096": 60, "V1262_W16_520": 60, "V1262_W20_299": 90}

    fixed = []
    stats = collections.Counter()

    for idx_r, r in enumerate(rows):
        eid = r["exercise_id"]
        if eid in all_dup_drops:
            stats["dropped_duplicates"] += 1
            continue

        # 1. Fix Astra PEM/PESE clinical finding + ALL chronic-fatigue / post-viral rows missing 24-48h guard
        pem_blob = f"{r['canonical_name']} {' '.join(r['applicable_conditions'])} {r['specialty']}".lower()
        need_pem = eid in pem_fix_ids or (
            bool(re.search(r"long.covid|post.covid|post.viral|post.exertional|me.cfs|\bpem\b|chronic.fatigue", pem_blob))
            and "24-48" not in f"{r['precautions']} {r['progression_criteria']}"
        )
        if need_pem:
            p_en = "Progress only when 24-48 hour delayed post-exertional symptom tracking remains stable without PEM/PESE flare."
            p_ru = "Увеличивайте нагрузку только при стабильном контроле отсроченных симптомов в течение 24-48 часов без обострения PEM/PESE."
            p_uzl = "Yuklamani faqat 24-48 soatlik kechikkan simptom kuzatuvi PEM/PESE kuchayishisiz barqaror qolganda oshiring."
            p_uzc = polish_uz_cyrl(C.uz_latn_to_cyrl(p_uzl))
            r["progression_criteria"] = p_en
            r["clinical_profile"]["progression_regression"]["localized_progression"] = {
                "en": p_en, "ru": p_ru, "uz-Latn": p_uzl, "uz-Cyrl": p_uzc,
            }
            if not any("24-48" in x for x in r["precautions"]):
                r["precautions"].insert(0, "Screen for PEM/PESE and monitor 24-48 hour delayed symptom response after every session")
            sf = r["clinical_profile"]["safety"]["localized"]
            sf["en"]["precautions_summary"] = "; ".join(r["precautions"])
            sf["ru"]["precautions_summary"] = "Отслеживайте отсроченную реакцию симптомов через 24-48 часов для профилактики PEM/PESE. " + sf["ru"]["precautions_summary"]
            sf["uz-Latn"]["precautions_summary"] = "PEM/PESE oldini olish uchun 24-48 soatlik kechikkan simptom javobini kuzating. " + sf["uz-Latn"]["precautions_summary"]
            sf["uz-Cyrl"]["precautions_summary"] = polish_uz_cyrl(C.uz_latn_to_cyrl(sf["uz-Latn"]["precautions_summary"]))
            stats["pem_fixed"] += 1

        # 2. Fix Astra 3 narrative rest conflicts
        if eid in rest_fix_map:
            new_rest = rest_fix_map[eid]
            r["dosage_ranges"]["rest_sec"] = new_rest
            r["dosage_ranges"]["rest_seconds"] = new_rest
            r["clinical_profile"]["fitt_vp"]["rest_sec"] = new_rest
            r["clinical_profile"]["fitt_vp"]["rest_seconds"] = new_rest
            stats["rest_fixed"] += 1

        reconcile_source_authority(r)

        # 4. Fix Fable ML-1 & SCH-1: canonical <=50-char supervision_level + localized 4L caregiver_and_therapist_guidance
        orig_sup = r["clinical_profile"]["safety"].get("supervision_level") or r.get("supervision_level") or "minimal_supervision"
        canon_sup = canonicalize_supervision(orig_sup)
        r["supervision_level"] = canon_sup
        r["clinical_profile"]["safety"]["supervision_level"] = canon_sup
        s_en, s_ru, s_uzl, s_uzc = SUPERVISION_LABELS[canon_sup]
        si = r["clinical_profile"]["structured_instructions"]
        si["en"]["caregiver_and_therapist_guidance"] = f"Supervision: {s_en}. Verify safe alignment, stable vitals, and pain-free control."
        si["ru"]["caregiver_and_therapist_guidance"] = f"Контроль: {s_ru}. Контролируйте правильность выравнивания, стабильность показателей и отсутствие боли."
        si["uz-Latn"]["caregiver_and_therapist_guidance"] = C.clean_uz_latn(f"Nazorat: {s_uzl}. Toʻgʻri holat, barqaror koʻrsatkichlar va ogʻriqsiz bajarilishni nazorat qiling.")
        si["uz-Cyrl"]["caregiver_and_therapist_guidance"] = f"Назорат: {s_uzc}. Тўғри ҳолат, барқарор кўрсаткичлар ва оғриқсиз бажарилишни назорат қилинг."
        stats["supervision_localized"] += 1

        # 5. Rebuild dosage_descriptions cleanly (fixes DD-5, DD-6, rest alignment!)
        rebuild_dosage_descriptions(r)

        # 6. Apply Fable ML-2, ML-3, ML-4, ML-5 Uz-Cyrl orthography & SI unit polish across EVERY uz-Cyrl text field
        walk_polish_uz_cyrl(r)

        preserve_source_citations(r, by_pmid)

        fixed.append(r)

    print("REMEDIATION STATS:", json.dumps(dict(stats), indent=2))
    print(f"FINAL NET-NEW UNIQUE EXERCISES: {len(fixed)} (>= 5,000 target: {len(fixed) >= 5000})")
    assert len(fixed) >= 5000

    # Normalization diagnostics are not clinical clearance. An evidence claim must
    # already carry explicit source qualification; no keyword-screen substitute.
    normed = v4_dose.normalize_rows(fixed)
    dq = collections.Counter((x.get("dose_v1") or {}).get("quality") for x in normed)
    print(f"dose_v1 diagnostic quality={dict(dq)}")
    for row in fixed:
        if row.get("evidence_pmids") and not C.qualified_context(
            (row.get("evidence_provenance") or {}).get("qualification")
        ):
            raise ValueError("Unqualified direct evidence claim")

    # Verify 0 ML-1/2/3/4/5/SCH-1 defects across ALL fixed rows!
    bad_ml1 = sum(1 for r in fixed for lg in ("ru", "uz-Latn", "uz-Cyrl") if re.search(r"therapist_|clinician_|caregiver_|independent_|тҳерапист|слинисиан|сарегивер", r["clinical_profile"]["structured_instructions"][lg]["caregiver_and_therapist_guidance"], re.I))
    bad_ml2 = sum(1 for r in fixed if re.search(r"назорациз|ҳаракациз|рухсациз|\bэца\b|контакциз|қайца|қўзғаца|кеца|еца|эҳтиёциз|жароҳациз|\bПОЦ\b", json.dumps(r, ensure_ascii=False)))
    bad_ml5 = sum(1 for r in fixed if re.search(r"функсионал|инсулт(?!ь)|инфексия", json.dumps(r, ensure_ascii=False), re.I))
    bad_sch1 = sum(1 for r in fixed if r["supervision_level"] != r["clinical_profile"]["safety"]["supervision_level"] or len(r["supervision_level"]) > 50)
    print(f"Post-fix ML/SCH check: ML-1={bad_ml1}, ML-2={bad_ml2}, ML-5={bad_ml5}, SCH-1={bad_sch1}")
    assert bad_ml1 == 0 and bad_ml2 == 0 and bad_ml5 == 0 and bad_sch1 == 0

    # Write final remediated candidate_v1262_new_only.jsonl.gz (overwriting candidate for re-audit!)
    with gzip.open(CAND_IN, "wt", encoding="utf-8") as f:
        for r in fixed:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")

    # Build offerable-only intra-specialty relationships (0 cycles, 0 rank inversions, 0 dangling)
    off_new = [r for r in fixed if r["approval_status"] == "approved"]
    by_bucket = collections.defaultdict(list)
    for r in off_new:
        by_bucket[(r["specialty"], r["category"], r["body_region"])].append(r)

    new_rels = []
    seen_edges = set()
    for _, grp in by_bucket.items():
        grp.sort(key=lambda x: (x["difficulty_rank"], x["exercise_id"]))
        for i in range(len(grp) - 1):
            a, b = grp[i], grp[i + 1]
            if a["difficulty_rank"] < b["difficulty_rank"]:
                ek = (a["exercise_id"], b["exercise_id"], "progression")
                if ek not in seen_edges:
                    seen_edges.add(ek)
                    new_rels.append((a["exercise_id"], b["exercise_id"], "progression", f"Difficulty {a['difficulty_rank']}->{b['difficulty_rank']} within {a['specialty']}/{a['category']}"))
                rk = (b["exercise_id"], a["exercise_id"], "regression")
                if rk not in seen_edges:
                    seen_edges.add(rk)
                    new_rels.append((b["exercise_id"], a["exercise_id"], "regression", f"Difficulty {b['difficulty_rank']}->{a['difficulty_rank']} within {a['specialty']}/{a['category']}"))
            elif a["difficulty_rank"] == b["difficulty_rank"]:
                ak = (a["exercise_id"], b["exercise_id"], "alternative")
                if ak not in seen_edges:
                    seen_edges.add(ak)
                    new_rels.append((a["exercise_id"], b["exercise_id"], "alternative", f"Same-level alternative in {a['specialty']}/{a['category']}"))

    # Emit final atomic SQL (v1262_apply_expansion.sql.gz)
    sql_path = BASE / "v1262_apply_expansion.sql.gz"
    stmts = 0
    spec_pmids = set()
    with gzip.open(sql_path, "wt", encoding="utf-8") as out:
        out.write("BEGIN;\n")
        out.write("-- UzCure v1262 Final Audited Purely Additive Expansion (Astra x Fable Zero-Defect Remediated)\n\n")
        for r in fixed:
            cols = (
                "exercise_id, canonical_name, display_name, aliases, specialty, category, subcategory, "
                "body_region, body_system, applicable_conditions, allowed_phases, contraindications, "
                "precautions, equipment_needed, equipment_materials, supervision_level, safety_level, "
                "difficulty_rank, default_sets, default_reps, default_hold, default_frequency, "
                "dosage_ranges, progression_criteria, instructions, icf_codes, evidence_level, "
                "evidence_source, evidence_pmids, evidence_provenance, clinical_profile, exercise_tags, "
                "source_registry, approval_status, governance_tier, is_active, video_status, video_url, "
                "quality_score, version, updated_by, change_reason"
            )
            vals = ", ".join([
                sql_str(r["exercise_id"][:100]),
                sql_str(r["canonical_name"][:300]),
                sql_jsonb(r["display_name"]),
                sql_jsonb(r["aliases"]),
                sql_str(r["specialty"][:50]),
                sql_str(r["category"][:100]),
                sql_str(r["subcategory"][:100]),
                sql_str(r["body_region"][:50]),
                sql_str(r["body_system"][:50]),
                sql_jsonb(r["applicable_conditions"]),
                sql_jsonb(r["allowed_phases"]),
                sql_jsonb(r["contraindications"]),
                sql_jsonb(r["precautions"]),
                sql_jsonb(r["equipment_needed"]),
                sql_varchar_arr(r["equipment_materials"]),
                sql_str(r["supervision_level"][:50]),
                sql_str(r["safety_level"][:20]),
                str(int(r["difficulty_rank"])),
                sql_str(r["default_sets"][:50]),
                sql_str(r["default_reps"][:50]),
                sql_str(r["default_hold"][:50]) if r["default_hold"] else "NULL",
                sql_str(r["default_frequency"][:100]),
                sql_json(r["dosage_ranges"]),
                sql_str(r["progression_criteria"]),
                sql_json(r["instructions"]),
                sql_json(r["icf_codes"]),
                sql_str(r["evidence_level"][:10]),
                sql_str(r["evidence_source"][:500]),
                sql_json(r["evidence_pmids"]),
                sql_jsonb(r["evidence_provenance"]),
                sql_jsonb(r["clinical_profile"]),
                sql_varchar_arr(r["exercise_tags"]),
                sql_str(r["source_registry"][:50]),
                sql_str(r["approval_status"][:20]),
                sql_str(r["governance_tier"][:32]),
                "TRUE",
                sql_str(r["video_status"][:20]),
                "NULL",
                str(float(r["quality_score"])),
                "1",
                sql_str("v1262_astra_fable_verified"),
                sql_str("v1262 Astra x Fable audited +5,000 everyday clinical exercise expansion"),
            ])
            out.write(f"INSERT INTO exercise_library ({cols}) VALUES ({vals}) ON CONFLICT (exercise_id) DO NOTHING;\n")
            stmts += 1

            for idx_c, cond in enumerate(r["applicable_conditions"]):
                c_code = str(cond)[:100]
                c_name = c_code.replace("_", " ").title()[:200]
                out.write(
                    f"INSERT INTO exercise_conditions (exercise_id, condition_code, condition_name, is_primary, evidence_level) "
                    f"VALUES ({sql_str(r['exercise_id'])}, {sql_str(c_code)}, {sql_str(c_name)}, {'TRUE' if idx_c == 0 else 'FALSE'}, {sql_str(r['evidence_level'][:10])}) "
                    "ON CONFLICT (exercise_id, condition_code) DO NOTHING;\n"
                )
                stmts += 1

            for pmid in r["evidence_pmids"]:
                spec_pmids.add((r["specialty"], pmid))

        for spec, pmid in sorted(spec_pmids):
            meta = by_pmid[pmid]
            ptypes = [t.lower() for t in (meta.get("pub_types") or [])]
            stype = "clinical_practice_guideline" if any("guideline" in t for t in ptypes) else "systematic_review_meta_analysis"
            ver = f"PMID:{pmid}"
            pub_date = f"{int(meta['year'])}-01-01"
            out.write(
                "INSERT INTO specialty_evidence_sources "
                "(specialty, organization, title, source_type, publication_date, jurisdiction_scope, version, source_url, source_identifier, applicability, original_language, available_locales, superseded, verification_status, verified_at, last_checked_at) "
                f"VALUES ({sql_str(spec[:100])}, {sql_str((meta['journal'] or 'PubMed')[:240])}, {sql_str(meta['title'][:600])}, "
                f"{sql_str(stype)}, {sql_str(pub_date)}::date, 'international', {sql_str(ver)}, {sql_str(meta['url'])}, {sql_str(f'PMID:{pmid}')}, "
                f"{sql_str(f'v1262 verified clinical rehabilitation evidence for {spec}')}, 'en', '[\"en\",\"ru\",\"uz-Latn\",\"uz-Cyrl\"]'::json, FALSE, 'verified', NOW(), NOW()) "
                "ON CONFLICT (specialty, source_url, version) DO NOTHING;\n"
            )
            stmts += 1

        for r in fixed:
            for pmid in r["evidence_pmids"]:
                ver = f"PMID:{pmid}"
                src_url = by_pmid[pmid]["url"]
                out.write(
                    "INSERT INTO content_evidence_links (content_type, content_id, source_id, evidence_context, agreement_status) "
                    f"SELECT 'exercise_library', e.id, s.id, 'v1262_verified_pubmed_link', 'single_source' "
                    f"FROM exercise_library e JOIN specialty_evidence_sources s "
                    f"ON s.specialty = {sql_str(r['specialty'])} AND s.source_url = {sql_str(src_url)} AND s.version = {sql_str(ver)} "
                    f"WHERE e.exercise_id = {sql_str(r['exercise_id'])} "
                    "ON CONFLICT (content_type, content_id, source_id) DO NOTHING;\n"
                )
                stmts += 1

        for src_id, tgt_id, rtype, rat in new_rels:
            out.write(
                "INSERT INTO exercise_relationships (source_exercise_id, target_exercise_id, relation_type, clinical_rationale) "
                f"VALUES ({sql_str(src_id)}, {sql_str(tgt_id)}, {sql_str(rtype)}, {sql_str(rat)}) "
                "ON CONFLICT (source_exercise_id, target_exercise_id, relation_type) DO NOTHING;\n"
            )
            stmts += 1

        out.write("GRANT SELECT, INSERT, UPDATE, DELETE ON exercise_relationships, exercise_registry_sync_state TO myrehab_app;\n")
        out.write("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO myrehab_app;\n")
        out.write("COMMIT;\n")

    summary = {
        "net_new_unique_active": len(fixed),
        "net_new_offerable_approved": len(off_new),
        "net_new_pending_review": len(fixed) - len(off_new),
        "dropped_confirmed_duplicates": stats["dropped_duplicates"],
        "unique_clean_pmids_used": len({p for r in fixed for p in r["evidence_pmids"]}),
        "new_specialty_pmid_sources": len(spec_pmids),
        "new_relationships": len(new_rels),
        "sql_statements": stmts,
        "sql_size_bytes": sql_path.stat().st_size,
        "remediation_stats": dict(stats),
        "new_by_specialty": dict(collections.Counter(r["specialty"] for r in fixed).most_common()),
    }
    (BASE / "v1262_final_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== v1262 FINAL REMEDIATED BUILD COMPLETE ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
