"""Shared utilities, verified evidence manifest, and Uzbek clinical orthography engine for Wave 3."""
from __future__ import annotations

import json
import re
from pathlib import Path

BASE = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch")
REL = BASE / "release_v1259"

# 18 extra live-NCBI-verified guidelines (verified via esummary.fcgi in current session; off-topic 34183469 excluded)
EXTRA_VERIFIED_GUIDELINES: list[dict] = [
    {
        "pmid": "33527697",
        "doi": "10.1002/pmrj.12562",
        "title": "\"Keep Your Move in the Tube\" safely increases discharge home following cardiac surgery",
        "journal": "PM & R : the journal of injury, function, and rehabilitation",
        "year": 2021,
        "society": "PM&R (Keep Your Move in the Tube Study Group)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/33527697/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Post-sternotomy cardiac surgery patients",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "cardiac",
    },
    {
        "pmid": "33611341",
        "doi": "10.1093/eurjcn/zvaa020",
        "title": "\"In the tube\" following sternotomy: A quasi-experimental study",
        "journal": "European journal of cardiovascular nursing",
        "year": 2021,
        "society": "European Journal of Cardiovascular Nursing",
        "url": "https://pubmed.ncbi.nlm.nih.gov/33611341/",
        "evidence_quality": "Moderate-High",
        "recommendation_strength": "Strong",
        "population_studied": "Post-sternotomy cardiac surgery patients",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "cardiac",
    },
    {
        "pmid": "38743805",
        "doi": "10.1161/CIR.0000000000001251",
        "title": "2024 ACC/AHA/AACVPR/APMA/ABC/SCAI/SVM/SVN/SVS/SIR/VESS Guideline for the Management of Lower Extremity Peripheral Artery Disease",
        "journal": "Circulation",
        "year": 2024,
        "society": "ACC / AHA / AACVPR (2024 PAD Guideline)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/38743805/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong (Class I)",
        "population_studied": "Adults with lower extremity peripheral artery disease and intermittent claudication",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "cardiac",
    },
    {
        "pmid": "37491419",
        "doi": "10.1136/bjsports-2022-106503",
        "title": "Exercise training and resting blood pressure: a large-scale pairwise and network meta-analysis of randomised controlled trials",
        "journal": "British journal of sports medicine",
        "year": 2023,
        "society": "British Journal of Sports Medicine (Network Meta-Analysis)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/37491419/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with arterial hypertension / resting blood pressure reduction",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "cardiac",
    },
    {
        "pmid": "38587932",
        "doi": "10.1177/02676591241245655",
        "title": "Effectiveness of exercise-based cardiac rehabilitation for patients with left ventricular assist device: a systematic review and meta-analysis",
        "journal": "Perfusion",
        "year": 2025,
        "society": "LVAD Exercise Rehabilitation Meta-Analysis",
        "url": "https://pubmed.ncbi.nlm.nih.gov/38587932/",
        "evidence_quality": "Moderate-High",
        "recommendation_strength": "Conditional-Strong",
        "population_studied": "Adults with left ventricular assist device (LVAD)",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "cardiac",
    },
    {
        "pmid": "20579544",
        "doi": "10.1016/j.jacc.2010.02.043",
        "title": "Cardiac origins of the postural orthostatic tachycardia syndrome",
        "journal": "Journal of the American College of Cardiology",
        "year": 2010,
        "society": "Journal of the American College of Cardiology (Levine Protocol)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/20579544/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with POTS and orthostatic intolerance",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "long_covid",
    },
    {
        "pmid": "26690066",
        "doi": "10.1016/j.hrthm.2015.12.012",
        "title": "The international POTS registry: Evaluating the efficacy of an exercise training intervention in a community setting",
        "journal": "Heart rhythm",
        "year": 2016,
        "society": "Heart Rhythm (International POTS Registry)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/26690066/",
        "evidence_quality": "Moderate-High",
        "recommendation_strength": "Strong",
        "population_studied": "Community adults with POTS / autonomic dysfunction",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "long_covid",
    },
    {
        "pmid": "37586104",
        "doi": "10.1249/MSS.0000000000003284",
        "title": "Effect of Physical Exercise-Based Rehabilitation on Long COVID: A Systematic Review and Meta-analysis",
        "journal": "Medicine and science in sports and exercise",
        "year": 2024,
        "society": "ACSM / Post-COVID-19 Rehabilitation Meta-Analysis",
        "url": "https://pubmed.ncbi.nlm.nih.gov/37586104/",
        "evidence_quality": "Moderate-High",
        "recommendation_strength": "Conditional",
        "population_studied": "Adults with Long COVID / post-COVID-19 condition",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "long_covid",
    },
    {
        "pmid": "37142337",
        "doi": "10.1183/13993003.02053-2022",
        "title": "European Respiratory Society statement on airway clearance techniques in adults with bronchiectasis",
        "journal": "The European respiratory journal",
        "year": 2023,
        "society": "European Respiratory Society (ERS)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/37142337/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with bronchiectasis requiring airway clearance",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "pulmonary",
    },
    {
        "pmid": "28889110",
        "doi": "10.1183/13993003.00629-2017",
        "title": "European Respiratory Society guidelines for the management of adult bronchiectasis",
        "journal": "The European respiratory journal",
        "year": 2017,
        "society": "European Respiratory Society (ERS)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/28889110/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with adult bronchiectasis",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "pulmonary",
    },
    {
        "pmid": "34559419",
        "doi": "10.1002/14651858.CD006322.pub4",
        "title": "Pulmonary rehabilitation for interstitial lung disease",
        "journal": "The Cochrane database of systematic reviews",
        "year": 2021,
        "society": "Cochrane Airways Group",
        "url": "https://pubmed.ncbi.nlm.nih.gov/34559419/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with interstitial lung disease and pulmonary fibrosis",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "pulmonary",
    },
    {
        "pmid": "32212422",
        "doi": "10.1002/14651858.CD001277.pub4",
        "title": "Breathing exercises for adults with asthma",
        "journal": "The Cochrane database of systematic reviews",
        "year": 2020,
        "society": "Cochrane Airways Group",
        "url": "https://pubmed.ncbi.nlm.nih.gov/32212422/",
        "evidence_quality": "Moderate-High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with asthma",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "pulmonary",
    },
    {
        "pmid": "33930327",
        "doi": "10.1016/j.apmr.2021.03.030",
        "title": "Effects of Preoperative Breathing Exercise on Postoperative Outcomes for Patients With Lung Cancer Undergoing Surgery: A Systematic Review and Meta-analysis",
        "journal": "Archives of physical medicine and rehabilitation",
        "year": 2021,
        "society": "Archives of Physical Medicine and Rehabilitation",
        "url": "https://pubmed.ncbi.nlm.nih.gov/33930327/",
        "evidence_quality": "Moderate-High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults undergoing lung resection / thoracic surgery",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "pulmonary",
    },
    {
        "pmid": "33907813",
        "doi": "10.1093/icvts/ivab100",
        "title": "Does preoperative pulmonary rehabilitation/physiotherapy improve patient outcomes following lung resection?",
        "journal": "Interactive cardiovascular and thoracic surgery",
        "year": 2021,
        "society": "Interactive Cardiovascular and Thoracic Surgery",
        "url": "https://pubmed.ncbi.nlm.nih.gov/33907813/",
        "evidence_quality": "Moderate-High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults undergoing lung resection / lobectomy",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "pulmonary",
    },
    {
        "pmid": "37232695",
        "doi": "10.1097/CCM.0000000000005929",
        "title": "Effect of Neuromuscular Electrical Stimulation in Patients With Critical Illness: An Updated Systematic Review and Meta-Analysis of Randomized Controlled Trials",
        "journal": "Critical care medicine",
        "year": 2023,
        "society": "Critical Care Medicine",
        "url": "https://pubmed.ncbi.nlm.nih.gov/37232695/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Critically ill ICU adults at risk of ICU-acquired weakness",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "icu_pics",
    },
    {
        "pmid": "30043066",
        "doi": "10.1001/jama.2018.8981",
        "title": "Effect of In-Bed Leg Cycling and Electrical Stimulation of the Quadriceps on Global Muscle Strength in Critically Ill Adults: A Randomized Clinical Trial",
        "journal": "JAMA",
        "year": 2018,
        "society": "JAMA (ICU In-Bed Cycle Ergometry RCT)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/30043066/",
        "evidence_quality": "High",
        "recommendation_strength": "Moderate-Strong",
        "population_studied": "Mechanically ventilated critically ill ICU adults",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "icu_pics",
    },
    {
        "pmid": "28766850",
        "doi": "10.1002/hed.24710",
        "title": "Efficacy of a novel swallowing exercise program for chronic dysphagia in long-term head and neck cancer survivors",
        "journal": "Head & neck",
        "year": 2017,
        "society": "Head & Neck (JOAR / CTAR Program)",
        "url": "https://pubmed.ncbi.nlm.nih.gov/28766850/",
        "evidence_quality": "Moderate-High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with chronic oropharyngeal dysphagia",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "dysphagia_orofacial",
    },
    {
        "pmid": "39105791",
        "doi": "10.1007/s00405-024-08882-9",
        "title": "Evidence based therapeutic and assessment techniques to rehabilitate post stroke dysphagia patients: a systematic review",
        "journal": "European archives of oto-rhino-laryngology",
        "year": 2025,
        "society": "EUFOS / European Archives of Oto-Rhino-Laryngology",
        "url": "https://pubmed.ncbi.nlm.nih.gov/39105791/",
        "evidence_quality": "High",
        "recommendation_strength": "Strong",
        "population_studied": "Adults with post-stroke oropharyngeal dysphagia",
        "evidence_type": "direct_exercise_guideline",
        "domain_key": "dysphagia_orofacial",
    },
]

# Standard medical acronyms/units preserved verbatim in uz-Cyrl
_PRESERVE_TOKENS = {
    "ROM", "PROM", "AAROM", "AROM", "RPE", "SpO2", "BP", "HR", "HRR", "HRmax",
    "ECG", "ICU", "COPD", "IMT", "EMT", "EMST", "EMST-150", "EMST-75", "PEP",
    "OPEP", "ACBT", "FET", "ELTGOL", "ILD", "IPF", "CF", "CABG", "PCI", "MI",
    "ACS", "HFrEF", "HFpEF", "PAD", "TAVR", "SAVR", "AFib", "ICD", "CRT", "LVAD",
    "MAP", "PESE", "POTS", "PEM", "PICS", "IMS", "NMES", "VAP", "NIV", "RASS",
    "SBT", "CTAR", "JOAR", "IOPI", "sEMG", "SOVT", "LVR", "MI-E", "MET", "METs",
    "MVC", "1RM", "PImax", "PEmax", "MIP", "MEP", "6MWT", "HIIT", "PNF", "VATS",
    "EIB", "LSVT", "ADL", "ADLs", "DVT", "IV", "O2", "CO2", "GPS", "AT",
    "Borg", "NuStep", "Airdyne", "POWERbreathe", "Acapella", "Flutter", "Aerobika",
    "CoughAssist", "Sara-Plus", "TheraBite", "Shaker", "Masako", "Mendelsohn",
    "Levine", "Papworth", "Buteyko", "Bhramari", "Valsalva", "Fowler", "KYMITT",
    "mmHg", "cmH2O", "bpm", "kg", "cm", "mm", "ml", "min", "sec", "s", "m",
    "Zone-1", "Zone-2", "I", "II", "III", "IV", "V", "VI", "0", "1", "2", "3",
}

_PRESERVE_RE = re.compile(
    r"\b(" + "|".join(sorted((re.escape(t) for t in _PRESERVE_TOKENS), key=len, reverse=True)) + r")\b"
)

# Common Uzbek Latin words that require exact Cyrillic loanword spelling (e.g., ь, ц, я, ю)
_WORD_CYRL_OVERRIDES = {
    "puls": "пульс", "pulsi": "пульси", "pulsni": "пульсни", "pulsingiz": "пульсингиз",
    "pulsingizni": "пульсингизни", "pulsoximetr": "пульсоксиметр", "pulsoksimetr": "пульсоксиметр",
    "pulsoksimetriya": "пульсоксиметрия", "kompensatsiya": "компенсация",
    "reabilitatsiya": "реабилитация", "ventilyatsiya": "вентиляция", "ventilyator": "вентилятор",
    "saturatsiya": "сатурация", "saturatsiyasi": "сатурацияси", "saturatsiyasini": "сатурациясини",
    "aspiratsiya": "аспирация", "stabilizatsiya": "стабилизация", "mobilizatsiya": "мобилизация",
    "adaptatsiya": "адаптация", "vibratsiya": "вибрация", "pozitsiya": "позиция",
    "pozitsiyada": "позицияда", "pozitsiyasi": "позицияси", "pozitsiyasida": "позициясида",
    "pozitsiyaga": "позицияга", "izolyatsiya": "изоляция", "rotatsiya": "ротация",
    "abduktsiya": "абдукция", "adduktsiya": "аддукция", "fleksiya": "флексия",
    "ekstenziya": "экстензия", "pronatsiya": "пронация", "supinatsiya": "супинация",
    "dorsifleksiya": "дорсифлексия", "plantarfleksiya": "плантарфлексия",
    "elevatsiya": "элевация", "retraksiya": "ретракция", "protraksiya": "протракция",
    "protruziya": "протрузия", "fonatsiya": "фонация", "palpatsiya": "пальпация",
    "insufflyatsiya": "инсуффляция", "ekssufflyatsiya": "экссуффляция",
    "stimulyatsiya": "стимуляция", "dekanulyatsiya": "деканюляция",
    "ekstubatsiya": "экстубация", "intubatsiya": "интубация", "vertikalizatsiya": "вертикализация",
    "relaksatsiya": "релаксация", "koordinatsiya": "координация",
    "modifikatsiya": "модификация", "kalibratsiya": "калибрация", "titratsiya": "титрация",
    "konsentrator": "концентратор", "silindr": "цилиндр", "tsikl": "цикл", "tsikli": "цикли",
    "sikl": "цикл", "sikli": "цикли", "sikllar": "цикллар",
    "valsava": "Вальсальва", "valsalva": "Вальсальва",
    "velotrenajyor": "велотренажёр", "trenajyor": "тренажёр", "trenajyori": "тренажёри",
    "trenajyorda": "тренажёрда", "ergometr": "эргометр", "ergometriya": "эргометрия",
    "ekspirator": "экспиратор", "inspirator": "инспиратор", "elastik": "эластик",
    "elektrod": "электрод", "elektrodlar": "электродлар", "elektrodlarni": "электродларни",
    "energiya": "энергия", "ekstremitet": "экстремитет", "eksentrik": "эксцентрик",
    "ekssentrik": "эксцентрик", "elliptik": "эллиптик", "epizod": "эпизод",
    "traxeostoma": "трахеостома", "traxeostomali": "трахеостомали",
    "stent": "стент", "sternotomiya": "стернотомия", "torakotomiya": "торакотомия",
    "lobektomiya": "лобэктомия", "bronxoektaziya": "бронхоэктазия", "bronxospazm": "бронхоспазм",
    "kardioreabilitatsiya": "кардиореабилитация", "pulmonologik": "пульмонологик",
    "kardiologik": "кардиологик", "nevrologik": "неврологик", "ortostatik": "ортостатик",
    "autonom": "автоном", "avtonom": "автоном", "diafragma": "диафрагма",
    "diafragmal": "диафрагмал", "disfagiya": "дисфагия", "gipertenziya": "гипертензия",
    "gipotenziya": "гипотензия", "gipoksiya": "гипоксия", "taxikardiya": "тахикардия",
    "aritmiya": "аритмия", "angina": "ангина", "stenokardiya": "стенокардия",
    "klaudikatsiya": "клаудикация", "klapan": "клапан", "klapanli": "клапанли",
    "gantel": "гантель", "gantellar": "гантеллар", "gantellarni": "гантелларни",
    "gantellarini": "гантелларини", "gantelli": "гантелли",
    "kontrol": "контрол", "monitoring": "мониторинг", "telemetriya": "телеметрия",
    "klyuch": "калит", "rejim": "режим", "rejimda": "режимда",
    "meʼyor": "меъёр", "meʼyorda": "меъёрда", "meʼyorida": "меъёрида",
    "eʼtibor": "эътибор", "taʼsir": "таъсир", "qatʼiy": "қатъий", "sunʼiy": "сунъий",
    "aʼzo": "аъзо", "masʼul": "масъул", "maʼlum": "маълум",
}

_VOWELS_LAT = set("aeiouoʻAEIOUOʻ")


def fix_uz_latn(text: str) -> str:
    """Enforce strict Uzbek Latin orthography: U+02BB (ʻ) for oʻ/gʻ and U+02BC (ʼ) for tutuq belgisi."""
    if not text:
        return text
    # Normalize o'/g'/O'/G' with any apostrophe-like mark to U+02BB
    text = re.sub(r"([oOgG])['`’ʼʻ]", lambda m: m.group(1) + "\u02bb", text)
    # Normalize remaining ASCII/curly apostrophes inside Uzbek words to U+02BC
    text = re.sub(r"(?<=[A-Za-zʻ])['`’](?=[A-Za-z])", "\u02bc", text)
    return text


def _translit_word_uz(word: str) -> str:
    low = word.lower()
    if low in _WORD_CYRL_OVERRIDES:
        res = _WORD_CYRL_OVERRIDES[low]
        if word.isupper():
            return res.upper()
        if word[0].isupper():
            return res[0].upper() + res[1:]
        return res

    # Preserve tokens with slashes like /ah/, /ee/, /t/-/d/
    if word.startswith("/") and word.endswith("/"):
        return word

    out = []
    i = 0
    n = len(word)
    while i < n:
        ch = word[i]
        ch2 = word[i : i + 2]
        ch2_low = ch2.lower()

        # Check 2-char sequences first
        if ch2_low == "o\u02bb":
            out.append("Ў" if ch.isupper() else "ў")
            i += 2
            continue
        if ch2_low == "g\u02bb":
            out.append("Ғ" if ch.isupper() else "ғ")
            i += 2
            continue
        if ch2_low == "sh":
            out.append("Ш" if ch.isupper() else "ш")
            i += 2
            continue
        if ch2_low == "ch":
            out.append("Ч" if ch.isupper() else "ч")
            i += 2
            continue
        if ch2_low == "yo":
            out.append("Ё" if ch.isupper() else "ё")
            i += 2
            continue
        if ch2_low == "yu":
            out.append("Ю" if ch.isupper() else "ю")
            i += 2
            continue
        if ch2_low == "ya":
            out.append("Я" if ch.isupper() else "я")
            i += 2
            continue
        if ch2_low == "ye":
            out.append("Е" if ch.isupper() else "е")
            i += 2
            continue
        if ch2_low == "ts":
            # In Uzbek loanwords like 'atsiya', 'ts' -> 'ц'
            out.append("Ц" if ch.isupper() else "ц")
            i += 2
            continue

        # Single-char mappings
        if ch in ("e", "E"):
            # Initial 'e' or after vowel/tutuq -> Э/э; after consonant -> е
            if i == 0 or word[i - 1] in ("a", "e", "i", "o", "u", "A", "E", "I", "O", "U", "\u02bb", "\u02bc"):
                out.append("Э" if ch.isupper() else "э")
            else:
                out.append("Е" if ch.isupper() else "е")
            i += 1
            continue

        m = {
            "a": "а", "b": "б", "d": "д", "f": "ф", "g": "г", "h": "ҳ",
            "i": "и", "j": "ж", "k": "к", "l": "л", "m": "м", "n": "н",
            "o": "о", "p": "п", "q": "қ", "r": "р", "s": "с", "t": "т",
            "u": "у", "v": "в", "x": "х", "y": "й", "z": "з", "c": "с",
            "w": "в", "\u02bc": "ъ",
            "A": "А", "B": "Б", "D": "Д", "F": "Ф", "G": "Г", "H": "Ҳ",
            "I": "И", "J": "Ж", "K": "К", "L": "Л", "M": "М", "N": "Н",
            "O": "О", "P": "П", "Q": "Қ", "R": "Р", "S": "С", "T": "Т",
            "U": "У", "V": "В", "X": "Х", "Y": "Й", "Z": "З", "C": "С",
            "W": "В",
        }.get(ch, ch)
        out.append(m)
        i += 1
    return "".join(out)


def uz_latn_to_cyrl(text: str) -> str:
    """Convert strict Uzbek Latin text to natural Uzbek Cyrillic while preserving medical acronyms."""
    text = fix_uz_latn(text)
    # Mask preserved medical acronyms & units
    placeholders: list[str] = []

    def _mask(m: re.Match) -> str:
        idx = len(placeholders)
        placeholders.append(m.group(0))
        return f"\x00{idx}\x00"

    masked = _PRESERVE_RE.sub(_mask, text)

    # Transliterate word by word (Uzbek letters + U+02BB/U+02BC)
    def _rep_word(m: re.Match) -> str:
        return _translit_word_uz(m.group(0))

    converted = re.sub(r"[A-Za-z\u02bb\u02bc]+", _rep_word, masked)

    for idx, tok in enumerate(placeholders):
        converted = converted.replace(f"\x00{idx}\x00", tok)
    return converted


def make_ex(
    *,
    exercise_id: str,
    specialty: str,
    canonical_name: str,
    name_ru: str,
    name_uzl: str,
    instr_en: str,
    instr_ru: str,
    instr_uzl: str,
    body_system: str,
    body_region: str,
    category: str,
    subcategory: str,
    allowed_phases: list[str],
    applicable_conditions: list[str],
    contraindications: list[str],
    precautions: list[str],
    equipment_needed: list[str],
    supervision_level: str,
    safety_level: str,
    evidence_level: str,
    evidence_pmids: list[str],
    icf_codes: list[str],
    default_sets: str,
    default_reps: str,
    default_hold: str | None,
    default_frequency: str,
    dosage_ranges: dict,
    progression_criteria: str,
    difficulty_rank: int,
    aliases: list[str] | None = None,
) -> dict:
    """Build a complete v1259-compliant 4-language clinical exercise record."""
    name_uzl_clean = fix_uz_latn(name_uzl.strip())
    instr_uzl_clean = fix_uz_latn(instr_uzl.strip())
    name_uzc = uz_latn_to_cyrl(name_uzl_clean)
    instr_uzc = uz_latn_to_cyrl(instr_uzl_clean)

    safety_norm = safety_level.strip().lower()
    if safety_norm == "high":
        governance_tier = "REVIEW_REQUIRED"
        approval_status = "pending_review"
    else:
        governance_tier = "AUTO_APPROVED"
        approval_status = "approved"

    dr = dict(dosage_ranges)
    dr["clinical_dosing_profile"] = f"{specialty}:{subcategory}:{exercise_id.lower()}"

    return {
        "exercise_id": exercise_id.strip().upper(),
        "canonical_name": canonical_name.strip(),
        "display_name": {
            "en": canonical_name.strip(),
            "ru": name_ru.strip(),
            "uz": name_uzl_clean,
            "uz-Latn": name_uzl_clean,
            "uz-Cyrl": name_uzc,
        },
        "instructions": {
            "en": instr_en.strip(),
            "ru": instr_ru.strip(),
            "uz-Latn": instr_uzl_clean,
            "uz-Cyrl": instr_uzc,
        },
        "aliases": list(aliases or []),
        "specialty": specialty.strip().lower(),
        "body_system": body_system,
        "body_region": body_region,
        "category": category,
        "subcategory": subcategory,
        "allowed_phases": list(allowed_phases),
        "applicable_conditions": list(applicable_conditions),
        "contraindications": list(contraindications),
        "precautions": list(precautions),
        "evidence_level": evidence_level,
        "safety_level": safety_norm,
        "governance_tier": governance_tier,
        "approval_status": approval_status,
        "default_sets": default_sets,
        "default_reps": default_reps,
        "default_hold": default_hold,
        "default_frequency": default_frequency,
        "dosage_ranges": dr,
        "progression_criteria": progression_criteria.strip(),
        "equipment_needed": list(equipment_needed),
        "supervision_level": supervision_level,
        "evidence_pmids": [str(p).strip() for p in evidence_pmids],
        "icf_codes": list(icf_codes),
        "difficulty_rank": int(difficulty_rank),
    }


if __name__ == "__main__":
    sample = "Oʻng qoʻl bilan koʻkrak qafasini ushlab, SpO2 >= 90% va Borg RPE <= 13 meʼyorida nafas oling; ogʻriq boʻlsa darhol toʻxtating."
    print("LATN:", fix_uz_latn(sample))
    print("CYRL:", uz_latn_to_cyrl(sample))
