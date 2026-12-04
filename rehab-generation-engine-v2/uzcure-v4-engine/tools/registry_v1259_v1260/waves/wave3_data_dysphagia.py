"""Wave 3 Dysphagia & Orofacial Rehabilitation Exercises (V1259_DYSP_001 .. V1259_DYSP_060).

Covers:
- Suprahyoid & Hyolaryngeal Excursion Strengthening: CTAR, JOAR, Shaker Progressions (12: DYSP_001..012)
- Pharyngeal Clearance & Airway-Protection Swallow Maneuvers (12: DYSP_013..024)
- Lingual Isometric & Dynamic Resistance Training — IOPI-Style (10: DYSP_025..034)
- Orofacial, Lip-Seal, Buccal & Velopharyngeal Strengthening (10: DYSP_035..044)
- Laryngeal Adduction, Vocal-Fold Closure & Pitch-Glide Protocols (8: DYSP_045..052)
- EMST Dysphagia-Specific, Cough-Skill & Chemosensory/Trismus Protocols (8: DYSP_053..060)
Total: 60 genuinely distinct dysphagia / orofacial exercises.
"""
from __future__ import annotations

from wave3_common import make_ex

# Verified Dysphagia / Orofacial PMIDs:
# 34746431 (ESO/ESSD 2021 Post-Stroke Dysphagia Guideline),
# 21098406 (Neurology 2010 Parkinson EMST RCT),
# 11984518 (Gastroenterology 2002 Shaker Exercise Trial),
# 24337867 (Dysphagia 2014 CTAR Validation),
# 36698882 (Front Neurol 2022 CTAR Meta-Analysis),
# 29090601 (IJSLP 2019 EMST Swallowing Systematic Review),
# 28766850 (Head & Neck 2017 JOAR/CTAR Swallowing Exercise Aid),
# 39105791 (Eur Arch Otorhinolaryngol 2025 Post-Stroke Dysphagia Systematic Review)

_DYSP_CONTRA = [
    "unassessed_silent_aspiration_or_active_aspiration_pneumonia_without_slp_clearance",
    "decreased_level_of_consciousness_or_inability_to_follow_swallow_safety_commands",
    "unstable_cervical_spine_for_shaker_head_lift_or_severe_uncontrolled_hypertension_for_breath_hold",
]
_DYSP_PREC = [
    "perform_strictly_upright_90_degrees_with_oral_hygiene_completed_prior_to_swallow_drills",
    "practice_dry_saliva_or_non_bolus_exercises_first_before_introducing_slp_cleared_boluses",
    "stop_immediately_for_coughing_choking_wet_gurgly_voice_throat_clearing_or_spo2_drop",
]


def _pack_dysp(rows: list[tuple], defaults: dict) -> list[dict]:
    out = []
    for r in rows:
        (
            eid, en, ru, uzl,
            ien, iru, iuzl,
            region, cat, subcat, equip,
            d_sets, d_reps, d_hold, d_freq, dr, prog, rank, extra
        ) = r
        cfg = dict(defaults)
        cfg.update(extra or {})
        out.append(make_ex(
            exercise_id=eid,
            specialty="dysphagia",
            canonical_name=en,
            name_ru=ru,
            name_uzl=uzl,
            instr_en=ien,
            instr_ru=iru,
            instr_uzl=iuzl,
            body_system="NEURO_GI",
            body_region=region,
            category=cat,
            subcategory=subcat,
            allowed_phases=cfg["phases"],
            applicable_conditions=cfg["conds"],
            contraindications=cfg["contra"],
            precautions=cfg["prec"],
            equipment_needed=equip,
            supervision_level=cfg["sup"],
            safety_level=cfg["safety"],
            evidence_level=cfg["ev"],
            evidence_pmids=cfg["pmids"],
            icf_codes=cfg["icf"],
            default_sets=d_sets,
            default_reps=d_reps,
            default_hold=d_hold,
            default_frequency=d_freq,
            dosage_ranges=dr,
            progression_criteria=prog,
            difficulty_rank=rank,
        ))
    return out


def build_dysphagia() -> list[dict]:
    exercises: list[dict] = []

    base_def = {
        "phases": ["subacute", "chronic", "maintenance"],
        "conds": ["oropharyngeal_dysphagia", "post_stroke_dysphagia", "parkinson_dysphagia", "head_neck_cancer_dysphagia"],
        "contra": _DYSP_CONTRA,
        "prec": _DYSP_PREC,
        "sup": "therapist_supervised",
        "safety": "moderate",
        "ev": "A",
        "pmids": ["34746431", "39105791", "36698882"],
        "icf": ["b510", "b730", "b740", "d560"],
    }

    # 1. Suprahyoid & Hyolaryngeal Excursion Strengthening (12: DYSP_001 .. DYSP_012)
    sup_def = dict(base_def)
    sup_def["pmids"] = ["24337867", "36698882", "11984518", "28766850", "34746431"]
    sup_rows = [
        (
            "V1259_DYSP_001",
            "Isometric CTAR 60-Second Inflatable-Ball Sustained Chin Squeeze",
            "Изометрическое упражнение CTAR: удержание сжатия мяча подбородком 60 с",
            "Izometrik CTAR: iyak ostidagi koptokni 60 soniya statik siqib ushlab turish",
            "Validated by Yoon et al. (PMID:24337867) & 2022 meta-analysis (PMID:36698882): sit tall at 90 degrees placing a 12-cm inflatable rubber ball snugly between chin and manubrium sternum. Press chin firmly downward compressing the ball and HOLD steadily for 60 seconds (start 20-30s if fatigued) while breathing calmly through the nose without breath-holding; rest 60 seconds and repeat 3 times. Strengthens suprahyoid muscles for UES opening.",
            "Подтверждено мета-анализом 2022 (PMID:36698882): сидя прямо (90°), зажмите 12-см надувной резиновый мяч между подбородком и рукояткой грудины. С усилием прижмите подбородок вниз и УДЕРЖИВАЙТЕ 60 с (начните с 20-30 с) при спокойном носовом дыхании, отдых 60 с (3 раза). Укрепляет надподъязычные мышцы и раскрытие ВПС.",
            "2022 meta-tahlil (PMID:36698882) bilan tasdiqlangan: 90° tik oʻtirib 12 sm li koptokni iyak va toʻsh suyagi orasiga joylang. Iyak bilan koptokni pastga mahkam bosib burundan tinch nafas olib 60 soniya (boshida 20-30 s) USHLAB TURING, 60 s dam olib 3 marta takrorlang.",
            "oropharynx_neck", "suprahyoid_strength", "dysp_ctar", ["ctar_ball", "chair"],
            "3", "60s sustained squeeze", "60 seconds", "3x/day",
            {"sets_min": 3, "sets_max": 3, "hold_min": 20, "hold_max": 60, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Build from 3x20s to full 3x60s isometric suprahyoid hold without neck pain.", 4, {}
        ),
        (
            "V1259_DYSP_002",
            "Isokinetic CTAR 30-Repetition Rhythmic Inflatable-Ball Compression",
            "Изокинетическое упражнение CTAR: 30 ритмичных сжатий мяча подбородком",
            "Izokinetik CTAR: iyak ostidagi koptokni 30 marta ritmik siqish mashqi",
            "Sit upright with relaxed shoulders holding a 12-cm inflatable CTAR ball under the chin against the upper sternum. Perform 30 consecutive brisk, firm chin-down squeezes compressing the ball cleanly and releasing smoothly (1-2 seconds per squeeze) while breathing calmly through the nose. Pair immediately with isometric CTAR to target both fast- and slow-twitch suprahyoid fibers.",
            "Сидя прямо с расслабленными плечами, зажмите 12-см мяч между подбородком и грудиной. Выполните 30 энергичных четких нажатий подбородком вниз с плавным отпусканием (1-2 с на повтор) при ровном носовом дыхании. Сочетайте с изометрическим CTAR.",
            "Yelkalarni boʻshatib tik oʻtirib 12 sm CTAR koptogini iyak va toʻsh orasiga qoʻying. Burundan tinch nafas olib koptokni iyak bilan ketma-ket 30 marta aniq tez siqib boʻshating (1-2 s/takror). Izometrik CTAR bilan uygʻunlashtiring.",
            "oropharynx_neck", "suprahyoid_strength", "dysp_ctar", ["ctar_ball", "chair"],
            "1-3", "30 squeezes", "1 second", "3x/day",
            {"sets_min": 1, "sets_max": 3, "reps_min": 30, "reps_max": 30, "hold_min": 1, "hold_max": 2, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to firmer-resistance CTAR silicone bar once 3x30 is effortless.", 4, {}
        ),
        (
            "V1259_DYSP_003",
            "Seated CTAR Progressive-Resistance Silicone Bar (Swallowing Exercise Aid)",
            "Прогрессивный CTAR с силиконовым стержнем/тренажером SEA сидя",
            "Yutish mashq trenajyori (SEA) silikon sterjeni bilan bosqichli CTAR mashqi",
            "Based on Kraaijenga SEA trial (PMID:28766850): sit tall placing the ergonomic curved silicone CTAR resistance bar (or rolled firm foam bar) between chin and sternum. Perform 3 sets of 10-15 progressive-overload chin compressions with 2-second peak hold exhaling smoothly—allowing quantifiable resistance escalation for chronic post-radiation or post-stroke dysphagia. Stop for TMJ/neck pain.",
            "По протоколу SEA (PMID:28766850): сидя прямо, установите эргономичный силиконовый стержень/тренажер CTAR между подбородком и грудиной. Выполните 3x10-15 сжатий с 2-секундной фиксацией на выдохе для дозируемой силовой прогрессии. Прекратите при боли в ВНЧС/шее.",
            "SEA protokoli (PMID:28766850) boʻyicha: tik oʻtirib ergonomik silikon CTAR sterjenini iyak va toʻsh orasiga qoʻying. Nafas chiqarishda 2 s ushlab turish bilan 3x10-15 bosqichli siqish bajaring. Jagʻ yoki boʻyin ogʻrigʻida toʻxtating.",
            "oropharynx_neck", "suprahyoid_strength", "dysp_ctar", ["sea_ctar_bar", "chair"],
            "3", "10-15", "2 seconds", "5x/week",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 15, "hold_min": 2, "hold_max": 3, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Step up to next resistance bar stiffness once 3x15 stays smooth.", 5, {}
        ),
        (
            "V1259_DYSP_004",
            "Isometric JOAR Hand-Under-Chin 10-Second Maximal Jaw-Opening Hold",
            "Изометрическое открывание челюсти против сопротивления (JOAR, 10 с удержание)",
            "Izometrik JOAR: qoʻl qarshiligiga qarshi jagʻni 10 soniya maksimal ochish",
            "Sit tall with neck neutral (avoid poking chin forward) and cup your fist or palm firmly directly beneath the chin. Attempt to open the lower jaw downward strongly against your unyielding upward hand resistance for 10 seconds while breathing steadily through the nose—strongly recruiting anterior digastric, mylohyoid, and geniohyoid muscles. Rest 10 seconds; repeat 5-10 reps. Stop for TMJ clicking/pain.",
            "Сидя с нейтральной шеей, надежно подоприте подбородок кулаком или ладонью снизу. С силой пытайтесь открыть нижнюю челюсть вниз против неподвижного сопротивления руки в течение 10 с при ровном носовом дыхании — мощно активирует надподъязычную группу. Отдых 10 с, 5-10 повторов. Прекратите при боли в ВНЧС.",
            "Boʻyinni neytral tutib tik oʻtiring va musht yoki kaftni iyak ostiga mahkam tirab qoʻying. Burundan tinch nafas olib qoʻl qarshiligiga qarshi pastki jagʻni 10 soniya kuchli ochishga harakat qiling (10 s dam, 5-10 marta). Jagʻ boʻgʻimi ogʻrigʻida toʻxtating.",
            "oropharynx_neck", "suprahyoid_strength", "dysp_joar", ["chair"],
            "2", "5-10 holds", "10 seconds", "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 5, "reps_max": 10, "hold_min": 10, "hold_max": 10, "rpe_max": 13, "rest_seconds": 15, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to calibrated spring-loaded JOAR chin brace once pain-free.", 4, {}
        ),
        (
            "V1259_DYSP_005",
            "Isokinetic JOAR 30-Repetition Dynamic Jaw-Depression Resistance",
            "Изокинетическое динамическое открывание челюсти против сопротивления (JOAR, 30 раз)",
            "Izokinetik JOAR: qarshilikka qarshi jagʻni 30 marta dinamik pastga ochish",
            "Seated tall wearing a gentle spring-loaded jaw-opening trainer or applying controlled yielding upward palm pressure under the chin: smoothly depress the mandible against steady resistance through 2-3 cm comfortable opening (never hyperextending TMJ) and close gently for 30 repetitions across 2 sets with 60-second rest. Improves hyoid anterior excursion and UES opening.",
            "Сидя прямо с пружинным тренажером или контролируемым сопротивлением ладони под подбородком: плавно открывайте челюсть против ровного сопротивления на комфортные 2-3 см и закрывайте (2x30, отдых 60 с). Улучшает переднюю экскурсию подъязычной кости.",
            "Tik oʻtirib prujinali trenajyor yoki iyak ostidan nazoratli kaft qarshiligiga qarshi jagʻni 2-3 sm qulay ochib-yuming (TMJ ni haddan ortiq ochmang), 60 s dam bilan 2x30 bajaring.",
            "oropharynx_neck", "suprahyoid_strength", "dysp_joar", ["joar_trainer", "chair"],
            "2", "30 reps", None, "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 30, "reps_max": 30, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Increase device tension gradually as suprahyoid endurance grows.", 4, {}
        ),
        (
            "V1259_DYSP_006",
            "Elastic-Band-Assisted Seated JOAR Graded-Tension Protocol",
            "Открывание челюсти против эластичной ленты (дозируемый JOAR сидя)",
            "Oʻtirgan holda elastik tasma qarshiligi bilan bosqichli JOAR mashqi",
            "For patients with hemiparetic hand weakness unable to brace their own chin: drape a soft padded chin sling connected to a light elastic loop anchored above the head/chair headrest, or hold gently with non-paretic hand. Open mandible smoothly downward against graded tension holding 3 seconds (3x10, 60s rest) breathing through the nose. Stop for TMJ soreness.",
            "Для пациентов с гемипарезом руки, неспособных удерживать подбородок: используйте мягкую подбородочную петлю с легкой эластичной тягой или опору здоровой рукой. Плавно открывайте челюсть против дозированного натяжения с удержанием 3 с (3x10, отдых 60 с).",
            "Qoʻl gemiparezi sababli iyagini ushlay olmaydigan bemorlar uchun: yumshoq iyak halqasiga yengil elastik tasma (yoki sogʻlom qoʻl) ulab, burun nafasi bilan jagʻni pastga bosqichli qarshilikka qarshi 3 s ochib turing (3x10, 60 s dam).",
            "oropharynx_neck", "suprahyoid_strength", "dysp_joar", ["resistance_band", "chair"],
            "3", "10", "3 seconds", "5x/week",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 10, "hold_min": 3, "hold_max": 5, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Advance band tension once 3x12 stays comfortable with zero TMJ clicking.", 4, {}
        ),
        (
            "V1259_DYSP_007",
            "Supine Shaker Head-Lift Isometric 60-Second Sustained Protocol (3 Reps)",
            "Изометрическое упражнение Шейкера лежа: 3 подъема головы по 60 с",
            "Chalqancha yotib izometrik Shaker bosh koʻtarish protokoli (3 marta x 60 s)",
            "Landmark Gastroenterology RCT (PMID:11984518): lie flat supine with ZERO pillow and shoulders anchored flat to the mattress. Raise ONLY the head high enough to look directly at your toes (keeping shoulders completely down!) and HOLD up to 60 seconds (start 15-30s initially) breathing smoothly—never hold breath—resting flat 60 seconds between 3 reps. Contraindicated in cervical instability, tracheostomy distress, or severe reflux.",
            "Классический протокол Шейкера (PMID:11984518): лягте ровно на спину БЕЗ подушки, плечи прижаты к матрасу. Поднимите ТОЛЬКО голову, чтобы увидеть пальцы ног (плечи не отрываются!), УДЕРЖИВАЙТЕ до 60 с (начните с 15-30 с) при ровном дыхании, отдых 60 с (3 раза). Противопоказано при нестабильности шеи.",
            "Klassik Shaker protokoli (PMID:11984518): yostiqsiz chalqancha tekis yoting, yelkalarni matrasdan uzmang. FAQAT boshni koʻtarib oyoq barmoqlariga qarang va erkin nafas olib 60 soniyagacha (boshida 15-30 s) USHLAB TURING, 60 s dam olib 3 marta bajaring. Boʻyin beqarorligida taqiqlanadi.",
            "oropharynx_neck", "suprahyoid_strength", "dysp_shaker", ["mat"],
            "3", "60s sustained lift", "60 seconds", "3x/day (6 weeks)",
            {"sets_min": 3, "sets_max": 3, "hold_min": 15, "hold_max": 60, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Build steadily toward full 3x60s holds without anterior neck strain or dizziness.", 6, {}
        ),
        (
            "V1259_DYSP_008",
            "Supine Shaker Head-Lift Isokinetic 30-Repetition Rhythmic Lifts",
            "Изокинетическое упражнение Шейкера лежа: 30 ритмичных подъемов головы",
            "Chalqancha yotib izokinetik Shaker 30 marta ritmik bosh koʻtarish mashqi",
            "Immediately following the 3 isometric Shaker holds (PMID:11984518): remain flat supine without a pillow and perform 30 consecutive smooth head lifts peeking cleanly at your toes without lifting shoulders off the bed, lowering head fully between each repetition while breathing steadily. Stop immediately for cervical radicular pain, vertigo, or headache.",
            "Сразу после 3 изометрических удержаний Шейкера (PMID:11984518): оставаясь лежа без подушки, выполните 30 последовательных плавных подъемов головы с взглядом на пальцы ног (плечи прижаты к матрасу) при спокойном дыхании. Прекратите при боли в шее или головокружении.",
            "3 ta izometrik Shaker dan darhol soʻng (PMID:11984518): yostiqsiz chalqancha yotgan holda yelkalarni koʻtarmasdan oyoq uchiga qarab 30 marta ketma-ket boshni silliq koʻtarib tushiring va tekis nafas oling. Boʻyin ogʻrigʻi yoki bosh aylanishida toʻxtating.",
            "oropharynx_neck", "suprahyoid_strength", "dysp_shaker", ["mat"],
            "1", "30 lifts", "1 second", "3x/day (6 weeks)",
            {"sets_min": 1, "sets_max": 1, "reps_min": 30, "reps_max": 30, "hold_min": 1, "hold_max": 1, "rpe_max": 13, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Switch to seated CTAR if supine Shaker provokes cervical discomfort or poor adherence.", 6, {}
        ),
        (
            "V1259_DYSP_009",
            "Modified-Shaker 45-Degree Recline Head-Lift (Geriatric & GERD Adaptation)",
            "Модифицированное упражнение Шейкера под углом 45° (для пожилых и при ГЭРБ)",
            "Keksa bemorlar va refluks uchun 45° qiyalikda modifikatsiyalangan Shaker mashqi",
            "For frail older adults, mild cervical spondylosis, or GERD patients unable to tolerate flat supine Shaker lifts: recline comfortably against a 45-degree wedge pillow so gravity torque on the neck is halved. Tuck chin slightly and lift head gently forward looking toward knees holding 15-30 seconds (3 reps) plus 15-20 rhythmic lifts breathing calmly. Stop for neck pain.",
            "Для пожилых пациентов, при шейном остеохондрозе или ГЭРБ: откиньтесь на клиновидную подушку под углом 45° (снижает нагрузку на шею вдвое). Мягко поднимите голову вперед к коленям на 15-30 с (3 раза), затем 15-20 ритмичных подъемов.",
            "Keksa bemorlar, boʻyin osteoxondrozi yoki GERD uchun: 45° qiya yostiqqa suyaning (boʻyin yuklamasini yarmiga kamaytiradi). Boshni tizzalar tomon yengil koʻtarib 15-30 s tuting (3 marta) va 15-20 ritmik koʻtarish bajaring.",
            "oropharynx_neck", "suprahyoid_strength", "dysp_shaker", ["bed", "pillow"],
            "3", "15-30s hold + 15 lifts", "15-30 seconds", "2-3x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 15, "reps_max": 20, "hold_min": 15, "hold_max": 30, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Gradually lower backrest angle toward 30 degrees or pair with upright CTAR.", 4, {}
        ),
        (
            "V1259_DYSP_010",
            "Side-Lying Gravity-Minimized Chin-Tuck Suprahyoid Regression",
            "Сгибание подбородка лежа на боку с минимальной гравитацией (острый этап)",
            "Oʻtkir davr uchun yonboshlab yotib tortishish kuchi kamaytirilgan iyak bukish",
            "Early regression for severely deconditioned post-stroke/ICU dysphagia patients unable to lift head against gravity: lie comfortably on your side with head gliding smoothly on a low-friction satin/towel pillowcase, actively nod chin downward toward throat holding 5 seconds (2x10, 45s rest) engaging deep neck flexors and suprahyoids safely.",
            "Ранняя регрессия для резко ослабленных пациентов после инсульта/ОРИТ: лежа на боку с головой на гладкой наволочке, активно наклоняйте подбородок к грудине без преодоления гравитации с удержанием 5 с (2x10, отдых 45 с).",
            "Insult/ICU dan keyingi juda zaif bemorlar uchun erta bosqich: yonboshlab yotib silliq yostiq jildida iyakni tomoq tomon faol bukib 5 soniya tuting (2x10, 45 s dam).",
            "oropharynx_neck", "suprahyoid_strength", "dysp_shaker", ["bed", "pillow"],
            "2", "10", "5 seconds", "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 5, "hold_max": 5, "rpe_max": 11, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to upright seated CTAR soft ball once active nod is smooth.", 2, {}
        ),
        (
            "V1259_DYSP_011",
            "Submental sEMG-Biofeedback Suprahyoid Peak-Activation Drill",
            "Тренировка надподъязычных мышц с поверхностной ЭМГ-биологической обратной связью",
            "Iyak osti sEMG bio-qayta aloqa bilan suprahyoid mushaklarni faollashtirish",
            "Clinician places clean surface EMG electrodes beneath the chin over submental suprahyoid muscles displaying real-time amplitude trace on screen. Patient performs effortful dry swallows, CTAR squeezes, or Mendelsohn holds targeting a visible threshold line (70-80% peak microvolts) for 20-30 guided trials to accelerate motor learning and cortical swallow neuroplasticity.",
            "Специалист размещает поверхностные ЭМГ-электроды под подбородком с выводом сигнала на экран. Пациент выполняет усиленные сухие глотки, CTAR или удержания Мендельсона, достигая целевой линии (70-80% пика) в 20-30 пробах для ускорения нейропластичности.",
            "Mutaxassis iyak ostiga sEMG elektrodlarini qoʻyib ekranda jonli signalni koʻrsatadi. Bemor kuchli quruq yutinish, CTAR yoki Mendelsohn ushlashida 70-80% maqsadli chiziqqa yetib 20-30 marta mashq qiladi (neyroplastiklikni tezlashtiradi).",
            "oropharynx_neck", "biofeedback_swallow", "dysp_biofeedback", ["semg_biofeedback", "chair"],
            "2-3", "10 trials", "3 seconds", "3-5x/week (clinic)",
            {"sets_min": 2, "sets_max": 3, "reps_min": 10, "reps_max": 10, "hold_min": 3, "hold_max": 5, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Raise sEMG amplitude threshold line by 10% weekly as submental recruitment grows.", 4, {}
        ),
        (
            "V1259_DYSP_012",
            "Hyolaryngeal Elevation Sustained-Falsetto Glide With Chin Tuck",
            "Удерживаемый высокий фальцетный глиссандо с легким наклоном подбородка",
            "Iyakni yengil bukib yuqori falset tovushida halqumni koʻtarish mashqi",
            "Sit tall resting two fingertips gently on your larynx (Adam's apple) to feel upward excursion. Glide voice smoothly from a comfortable pitch up to a high, bright falsetto '/ee/' while slightly tucking chin and sustaining the highest elevated laryngeal position 5 seconds (feel larynx lift high under fingers!), rest 10 seconds, and repeat 10-12 times. Stop for vocal hoarseness.",
            "Сидя прямо, мягко приложите два пальца к гортани для контроля ее подъема. Плавно поднимите голос к высокому фальцетному «и-и-и» с легким наклоном подбородка, удерживая максимальный подъем гортани 5 с, отдых 10 с (10-12 повторов). Прекратите при осиплости.",
            "Tik oʻtirib ikki barmoqni halqumga yengil qoʻyib koʻtarilishini sezing. Iyakni biroz bukib ovozni oddiy ohangdan yuqori «i-i-i» falsetga koʻtaring va halqumning eng yuqori nuqtasini 5 soniya tuting (10 s dam, 10-12 marta). Ovoz xirillasa toʻxtating.",
            "oropharynx_neck", "hyolaryngeal_elevation", "dysp_laryngeal", ["chair"],
            "2", "10-12 glides", "5 seconds", "2-3x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 12, "hold_min": 5, "hold_max": 5, "rpe_max": 11, "rest_seconds": 15, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Maintain clear high elevation without throat squeezing or coughing.", 3, {}
        ),
    ]
    exercises.extend(_pack_dysp(sup_rows, sup_def))

    # 2. Pharyngeal Clearance & Airway-Protection Swallow Maneuvers (12: DYSP_013 .. DYSP_024)
    phar_rows = [
        (
            "V1259_DYSP_013",
            "Dry-Saliva Maximal Effortful Swallow (Posterior Tongue-Base Squeeze)",
            "Усиленный сухой глоток (максимальное сжатие корня языка и глотки)",
            "Quruq soʻlak bilan maksimal kuchli yutinish (til ildizi va halqum siqishi)",
            "Sit upright 90 degrees after moistening mouth lightly. Swallow your own saliva as HARD as you can—squeezing the back of the tongue forcefully against the roof of the mouth and tightening all throat muscles as if swallowing a whole grape—then relax completely 15 seconds between repetitions (3x10 dry swallows). Increases pharyngeal pressure reducing vallecular residue.",
            "Сидя строго прямо (90°), сделайте глоток собственной слюны с МАКСИМАЛЬНЫМ усилием — сильно прижимая корень языка к небу и напрягая мышцы глотки, словно проглатываете целую виноградину, затем отдохните 15 с (3x10 сухих глотков). Уменьшает задержку пищи в валлекулах.",
            "90° tik oʻtirib ogʻizni yengil namlang va oʻz soʻlagingizni butun uzum donasini yutgandek til orqasini tanglayga bor kuch bilan bosib va tomoq mushaklarini qisib yuting, 15 s dam oling (3x10). Halqum qoldiqlarini kamaytiradi.",
            "oropharynx_neck", "pharyngeal_clearance", "dysp_effortful", ["chair"],
            "3", "10 dry swallows", "2 seconds", "3x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 10, "hold_min": 2, "hold_max": 2, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to SLP-cleared bolus effortful swallow only after instrumental confirmation.", 3, {}
        ),
        (
            "V1259_DYSP_014",
            "Effortful Swallow With Visual-Palpation Throat-Squeeze Biofeedback",
            "Усиленный глоток с тактильным/визуальным контролем напряжения глотки",
            "Tomoq siqilishini qoʻl/sEMG nazorati bilan kuchli yutinish mashqi",
            "Place index and middle fingers lightly on the anterior neck above the thyroid cartilage (or use submental sEMG monitor). Perform 2 sets of 10 maximal dry effortful swallows verifying strong crisp upward-forward hyolaryngeal surge under your fingers on every repetition, resting 15 seconds between swallows to avoid pharyngeal fatigue.",
            "Мягко приложите указательный и средний пальцы выше щитовидного хряща (или используйте sEMG). Выполните 2x10 максимальных сухих усиленных глотков, ощущая четкий подъем гортани вверх-вперед при каждом повторении с паузой 15 с.",
            "Koʻrsatkich va oʻrta barmoqlarni qalqonsimon togʻay ustiga yengil qoʻying (yoki sEMG ishlating). Har takrorda halqumning aniq yuqoriga-oldinga koʻtarilishini sezib 15 s pauza bilan 2x10 maksimal quruq yutinish bajaring.",
            "oropharynx_neck", "pharyngeal_clearance", "dysp_effortful", ["chair"],
            "2", "10 dry swallows", "2 seconds", "2-3x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 2, "hold_max": 2, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Transition to independent automatic effortful swallows during meals if SLP-cleared.", 3, {}
        ),
        (
            "V1259_DYSP_015",
            "SLP-Supervised Effortful Swallow With Chin-Tuck Combined Bolus Drill",
            "Усиленный глоток с наклоном подбородка на тестовом болюсе (под контролем логопеда)",
            "Logoped nazoratida iyak bukish bilan kuchli bolus yutinish mashqi",
            "HIGH-RISK BOLUS MANEUVER — strictly under SLP supervision after VFSS/FEES confirms safe bolus viscosity (e.g., IDDSI Level 2/3/4): take a measured 3-5 ml SLP-prescribed bolus, tuck chin down toward chest narrowing the airway entrance, execute a maximal effortful swallow, and check clear vocal quality ('ah') immediately afterward. Stop immediately for cough, wet voice, or SpO2 drop.",
            "МАНИПУЛЯЦИЯ ВЫСОКОГО РИСКА — строго под наблюдением логопеда/врача после инструментальной оценки (VFSS/FEES): возьмите отмеренные 3-5 мл назначенной консистенции IDDSI, наклоните подбородок к груди, выполните усиленный глоток и проверьте чистоту голоса («а-а»). Немедленно прекратите при кашле или влажном голосе.",
            "YUQORI XAVFLI BOLUS MASHQI — qatʼiy VFSS/FEES tasdiqlanganidan soʻng logoped nazoratida: belgilangan IDDSI quyuqlikdagi 3-5 ml bolusni oling, iyakni koʻkrakka egib maksimal kuchli yuting va darhol «a-a» ovoz tozaligini tekshiring. Yoʻtal, nam ovoz yoki SpO2 tushishida darhol toʻxtating.",
            "oropharynx_neck", "bolus_swallow", "dysp_airway_high", ["iddsi_bolus", "spoon", "pulse_oximeter"],
            "1-2", "5-8 measured boluses", None, "SLP therapy sessions",
            {"sets_min": 1, "sets_max": 2, "reps_min": 5, "reps_max": 8, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Advance bolus volume only after consecutive clean swallows verified by SLP.", 6, {"safety": "high", "sup": "direct_clinician_supervision"}
        ),
        (
            "V1259_DYSP_016",
            "Masako Tongue-Hold Anterior-Protrusion Dry Swallow (Posterior Pharyngeal Wall)",
            "Упражнение Масако (глоток с удержанием кончика языка между зубами — без пищи!)",
            "Masako usuli: til uchini tishlar orasida ushlab quruq yutinish (ovqatsiz!)",
            "NEVER perform with food or liquid (strictly dry saliva only!): protrude the front 1 cm of your tongue gently between front teeth/lips holding it softly anchored there (do NOT bite down hard), and perform a dry swallow keeping the tongue tip anchored forward—forcing the posterior pharyngeal wall to bulge anteriorly to meet the tongue base. Perform 2x10 with 15s rest.",
            "НИКОГДА не выполняйте с пищей или водой (строго только сухой глоток!): мягко высуньте кончик языка на 1 см и удерживайте между зубами/губами (не прикусывая сильно), выполните сухой глоток — это тренирует переднее движение задней стенки глотки (2x10, пауза 15 с).",
            "HECH QACHON ovqat yoki suv bilan bajarmang (faqat quruq soʻlak!): til uchining 1 sm qismini tishlar/lablar orasida yumshoq tutib (qattiq tishlamang) quruq yutining — bu halqum orqa devorini oldinga harakatlantirib chiniqtiradi (2x10, 15 s dam).",
            "oropharynx_neck", "pharyngeal_clearance", "dysp_masako", ["chair"],
            "2", "10 dry swallows", None, "2-3x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress protrusion depth gradually from 1 cm to 1.5-2 cm for higher pharyngeal load.", 4, {}
        ),
        (
            "V1259_DYSP_017",
            "Masako Graded Tongue-Protrusion Depth Progression (1 cm to 2 cm Dry)",
            "Прогрессия упражнения Масако с увеличением выдвижения языка (1–2 см, без болюса)",
            "Masako mashqini til chiqarish chuqurligini 1 sm dan 2 sm gacha oshirib rivojlantirish",
            "Once 1-cm anterior Masako dry swallows feel smooth and fatigue-free: progressively anchor slightly more tongue blade (1.5 to 2 cm) comfortably between the lips/incisors without jaw clenching and perform 3 sets of 8-10 dry swallows (resting 20 seconds between reps and sipping small water ONLY after relaxing tongue fully!). Maximizes superior pharyngeal constrictor hypertrophy.",
            "Когда базовое Масако (1 см) выполняется легко: постепенно выдвигайте язык на 1.5-2 см между губами/резцами без сжатия челюстей и выполняйте 3x8-10 сухих глотков с паузами 20 с (глоток воды ТОЛЬКО после полного возврата языка!).",
            "1 sm Masako osonlashgach, tilni lablar/tishlar orasida 1.5-2 sm gacha chiqarib (jagʻni siqmasdan) 20 s tanaffus bilan 3x8-10 quruq yutinish bajaring (suvni FAQAT tilni toʻliq ichkariga olgandan keyin iching!).",
            "oropharynx_neck", "pharyngeal_clearance", "dysp_masako", ["chair"],
            "3", "8-10 dry swallows", None, "2x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 8, "reps_max": 10, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Stop immediately for gagging or tongue-tip soreness; never use with boluses.", 5, {}
        ),
        (
            "V1259_DYSP_018",
            "Mendelsohn Maneuver Dry-Swallow 3-Second Laryngeal-Elevation Hold",
            "Маневр Мендельсона (сухой глоток с удержанием гортани в верхней точке 3 с)",
            "Mendelsohn usuli: quruq yutinishda halqumni yuqori nuqtada 3 soniya ushlab turish",
            "Place fingers softly over the larynx (Adam's apple) to feel it rise during a normal dry saliva swallow. Repeat the dry swallow, and precisely at the PEAK of laryngeal lift, squeeze throat muscles actively to HOLD the larynx elevated for 2-3 seconds before letting it drop and finishing the swallow. Prolongs upper esophageal sphincter opening; perform 2x8-10 dry reps with 20s rest.",
            "Положите пальцы на гортань, почувствовав ее подъем при обычном сухом глотке. Повторите глоток и в самой ВЕРХНЕЙ точке активно удержите гортань приподнятой 2-3 секунды, затем завершите глоток и расслабьтесь (2x8-10, отдых 20 с). Удлиняет раскрытие ВПС.",
            "Barmoqlarni halqumga qoʻyib oddiy quruq yutinishda uning koʻtarilishini sezing. Yana yutining va halqum ENG YUQORI nuqtaga chiqqanida tomoq mushaklari bilan 2-3 soniya ushlab turing, soʻng tushirib yakunlang (2x8-10, 20 s dam).",
            "oropharynx_neck", "ues_opening", "dysp_mendelsohn", ["chair"],
            "2", "8-10 dry holds", "2-3 seconds", "2-3x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 10, "hold_min": 2, "hold_max": 3, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress hold cleanly to 3-4 seconds once laryngeal timing is reliable.", 5, {}
        ),
        (
            "V1259_DYSP_019",
            "SLP-Guided Mendelsohn Maneuver With Palpation & Bolus Integration",
            "Маневр Мендельсона с пальпаторным контролем и болюсом (под контролем логопеда)",
            "Logoped nazoratida halqum palpatsiyasi va bolus bilan Mendelsohn usuli",
            "HIGH-RISK ACUTE/ASPIRATION PROTOCOL — SLP-supervised only after VFSS/FEES confirms UES dysfunction and adequate breath control: coach patient to palpate thyroid cartilage while swallowing a small SLP-cleared puree/liquid bolus, voluntarily prolonging peak hyolaryngeal elevation for 2-3 seconds to clear pyriform sinus residue. Monitor SpO2 and post-swallow voice immediately.",
            "ПРОТОКОЛ ВЫСОКОГО РИСКА — строго под контролем логопеда после VFSS/FEES: пациент пальпирует щитовидный хрящ при глотании малого разрешенного болюса, произвольно удерживая подъем гортани 2-3 с для очистки грушевидных синусов. Контроль SpO2 и голоса.",
            "YUQORI XAVFLI PROTOKOL — qatʼiy VFSS/FEES dan keyin logoped nazoratida: bemor kichik ruxsat etilgan bolusni yutayotganda qalqonsimon togʻayni barmoq bilan sezib halqum koʻtarilishini 2-3 s uzaytiradi. SpO2 va ovoz darhol tekshiriladi.",
            "oropharynx_neck", "bolus_swallow", "dysp_airway_high", ["iddsi_bolus", "spoon", "pulse_oximeter"],
            "1-2", "5-8 boluses", "2-3 seconds", "SLP therapy sessions",
            {"sets_min": 1, "sets_max": 2, "reps_min": 5, "reps_max": 8, "hold_min": 2, "hold_max": 3, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Transition to mealtime strategy only after SLP confirms zero aspiration.", 6, {"safety": "high", "sup": "direct_clinician_supervision"}
        ),
        (
            "V1259_DYSP_020",
            "Supraglottic Swallow Airway-Protection Sequence (Breath-Hold-Swallow-Cough)",
            "Надскладочный глоток (Supraglottic): задержка дыхания -> глоток -> кашель",
            "Supraglottik yutinish: nafasni ushlash -> yutinish -> ixtiyoriy yoʻtal (havo yoʻli himoyasi)",
            "HIGH-RISK AIRWAY-PROTECTION MANEUVER — contraindicated in unstable cardiac/coronary patients due to Valsalva BP rise! Strictly SLP-supervised: (1) inhale comfortably and HOLD breath closing vocal folds, (2) keep holding breath while swallowing dry saliva or SLP-cleared bolus, (3) IMMEDIATELY cough gently BEFORE inhaling to clear any supraglottic residue, (4) swallow again. Stop for dizziness or cardiac symptoms.",
            "МАНИПУЛЯЦИЯ ВЫСОКОГО РИСКА — противопоказана при нестабильной ИБС/гипертонии из-за пробы Вальсальвы! Строго с логопедом: (1) вдох и ЗАДЕРЖКА дыхания для смыкания голосовых складок, (2) глоток на задержке, (3) СРАЗУ легкий кашель ДО вдоха, (4) повторный глоток.",
            "YUQORI XAVFLI HAVO YOʻLI HIMOYASI — beqaror yurak/gipertenziyada Valsalva sababli taqiqlanadi! Qatʼiy logoped bilan: (1) nafas olib ovoz boylamlarini yopib USHLANG, (2) nafasni qoʻymay yuting, (3) nafas olishdan OLDIN darhol yengil yoʻtaling, (4) qayta yuting.",
            "oropharynx_neck", "airway_protection", "dysp_airway_high", ["chair", "pulse_oximeter"],
            "1-2", "5-8 sequences", "3 seconds", "SLP-guided sessions",
            {"sets_min": 1, "sets_max": 2, "reps_min": 5, "reps_max": 8, "hold_min": 3, "hold_max": 4, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Monitor HR/BP closely in elderly stroke patients; avoid in uncontrolled CVD.", 7, {"safety": "high", "sup": "direct_clinician_supervision"}
        ),
        (
            "V1259_DYSP_021",
            "Super-Supraglottic Swallow (Effortful Breath-Hold Bear-Down Airway Closure)",
            "Супернадскладочный глоток (усиленная задержка с натуживанием — строго по показаниям)",
            "Super-supraglottik yutinish (kuchli nafas ushlab halqum kirishini yopish)",
            "HIGH-RISK SPECIALIST MANEUVER (typically partial laryngectomy / severe airway-closure deficit — STRICTLY CONTRAINDICATED in CAD, hypertension, or arrhythmia due to strong Valsalva!): SLP-supervised: (1) inhale, hold breath TIGHTLY bearing down firmly to tilt arytenoids forward against epiglottis base, (2) swallow while bearing down, (3) cough crisply BEFORE inhaling, (4) re-swallow. Check BP/HR closely.",
            "МАНИПУЛЯЦИЯ ВЫСОКОГО РИСКА (резекция гортани / тяжелое несмыкание; СТРОГО ПРОТИВОПОКАЗАНА при ИБС, гипертонии, аритмиях из-за выраженной Вальсальвы!): (1) вдох и плотная задержка с натуживанием, (2) глоток, (3) четкий кашель ДО вдоха, (4) повторный глоток.",
            "YUQORI XAVFLI MAXSUS USUL (laringektomiya/ogʻir yopilmaslikda; IYUK, gipertenziya va aritmiyada QATʼIY TAQIQLANADI!): logoped bilan (1) nafas olib qattiq kuchanib ushlang, (2) kuchanishda yuting, (3) nafas olishdan OLDIN aniq yoʻtaling, (4) qayta yuting. BP/pulsni kuzating.",
            "oropharynx_neck", "airway_protection", "dysp_airway_high", ["chair", "bp_cuff", "pulse_oximeter"],
            "1", "5 trials", "3 seconds", "SLP-guided sessions only",
            {"sets_min": 1, "sets_max": 1, "reps_min": 5, "reps_max": 5, "hold_min": 3, "hold_max": 4, "rpe_max": 13, "rest_seconds": 90, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Never prescribe unsupervised or to patients with cardiovascular instability.", 8, {"safety": "high", "sup": "direct_clinician_supervision"}
        ),
        (
            "V1259_DYSP_022",
            "Head-Turn (Chin-Rotation) Toward Paretic Side Bolus-Diversion Maneuver",
            "Поворот головы в пораженную сторону при глотании (отведение болюса в здоровую сторону)",
            "Falajlangan tomonga boshni burib bolusni sogʻlom halqum tomoniga yoʻnaltirish",
            "HIGH-RISK COMPENSATORY POSTURE — verify on VFSS/FEES before bolus use! For unilateral pharyngeal paresis or vocal-fold palsy: turn head 60-80 degrees TOWARD the WEAK/PARETIC side (closing the weak pyriform sinus and pulling cricoid away to open the strong side) while swallowing small cleared boluses, returning head to midline afterward. Monitor voice and SpO2.",
            "КОМПЕНСАТОРНАЯ ПОЗА ВЫСОКОГО РИСКА — подтвердить на VFSS/FEES! При одностороннем парезе глотки или голосовой складки поверните голову на 60-80° В СТОРОНУ СЛАБОЙ СТОРОНЫ (перекрывая слабый синус и направляя болюс по здоровой стороне) во время глотка. Контроль голоса и SpO2.",
            "YUQORI XAVFLI KOMPENSATOR HOLAT — bolusdan oldin VFSS/FEES da tasdiqlang! Bir tomonlama halqum/ovoz boylami falajida boshni 60-80° ZAIF TOMONGA buring (zaif choʻntakni yopib bolusni sogʻlom tomondan oʻtkazadi) va yuting. Ovoz va SpO2 ni tekshiring.",
            "oropharynx_neck", "compensatory_posture", "dysp_airway_high", ["iddsi_bolus", "spoon", "pulse_oximeter"],
            "1-2", "5-8 trials", None, "SLP-cleared meals/sessions",
            {"sets_min": 1, "sets_max": 2, "reps_min": 5, "reps_max": 8, "rpe_max": 11, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Re-verify posture efficacy if unilateral swallow weakness evolves.", 5, {"safety": "high", "sup": "direct_clinician_supervision"}
        ),
        (
            "V1259_DYSP_023",
            "Head-Tilt Toward Stronger-Side Gravitational Oral-Transit Maneuver",
            "Наклон головы к здоровой стороне для гравитационного проведения болюса",
            "Sogʻlom tomonga boshni egib tortishish kuchi bilan ogʻizdan oʻtkazish usuli",
            "HIGH-RISK COMPENSATORY POSTURE — confirm on instrumental swallow study! For unilateral oral/lingual hemiparesis (e.g., hemiglossectomy or lateralized stroke): tilt ear gently 20-30 degrees TOWARD the STRONGER side so gravity guides food along the intact buccal/lingual channel for safe pharyngeal initiation. Check oral pocket clearance afterward.",
            "ПОДТВЕРДИТЬ НА VFSS/FEES! При одностороннем парезе языка/щеки мягко наклоните ухо на 20-30° К ЗДОРОВОЙ СТОРОНЕ, чтобы гравитация направила болюс по сохранной половине полости рта. После глотка проверьте отсутствие остатков за щекой.",
            "VFSS/FEES da tasdiqlang! Bir tomonlama til/yonoq zaifligida quloqni 20-30° SOGʻLOM TOMONGA yumshoq egib, tortishish kuchi bilan bolusni sogʻlom yoʻldan oʻtkazing. Yutishdan keyin yonoq choʻntagida qoldiq qolmasligini tekshiring.",
            "oropharynx_neck", "compensatory_posture", "dysp_airway_high", ["iddsi_bolus", "spoon", "pulse_oximeter"],
            "1-2", "5-8 trials", None, "SLP-cleared meals/sessions",
            {"sets_min": 1, "sets_max": 2, "reps_min": 5, "reps_max": 8, "rpe_max": 11, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Inspect paretic oral sulcus routinely for pocketed food.", 5, {"safety": "high", "sup": "direct_clinician_supervision"}
        ),
        (
            "V1259_DYSP_024",
            "Chin-Down Airway-Entrance Narrowing Swallow Drill (Delayed Trigger)",
            "Поза «подбородок вниз» для сужения входа в гортань при задержке глотательного рефлекса",
            "Yutish refleksi kechikishida halqum kirishini toraytiruvchi «iyak pastga» mashqi",
            "HIGH-RISK COMPENSATORY POSTURE — verify on VFSS/FEES (note: chin-down can worsen aspiration in a subset of patients with pyriform residue!): for delayed pharyngeal swallow trigger, place small SLP-cleared bolus in mouth, tilt chin cleanly downward toward breastbone widening the valleculae and pushing tongue base closer to posterior pharyngeal wall, swallow, then lift head. Check voice clarity.",
            "ПОДТВЕРДИТЬ НА VFSS/FEES (у части пациентов с задержкой в синусах может ухудшать аспирацию!): при задержке запуска глотка опустите подбородок к грудине, сужая вход в гортань, выполните глоток разрешенного болюса и проверьте голос.",
            "VFSS/FEES da tasdiqlang! Yutinish refleksi kechikishida ruxsat etilgan kichik bolus bilan iyakni toʻsh tomon pastga egib yuting (vallekulani kengaytirib nafas yoʻli kirishini himoyalaydi), soʻng boshni koʻtarib ovoz tozaligini tekshiring.",
            "oropharynx_neck", "compensatory_posture", "dysp_airway_high", ["iddsi_bolus", "spoon", "pulse_oximeter"],
            "1-2", "5-10 trials", None, "SLP-cleared meals/sessions",
            {"sets_min": 1, "sets_max": 2, "reps_min": 5, "reps_max": 10, "rpe_max": 11, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Discontinue immediately if coughing or wet voice persists despite chin-down.", 5, {"safety": "high", "sup": "direct_clinician_supervision"}
        ),
    ]
    exercises.extend(_pack_dysp(phar_rows, base_def))

    # 3. Lingual Isometric & Dynamic Resistance Training — IOPI-Style (10: DYSP_025 .. DYSP_034)
    ling_def = dict(base_def)
    ling_def["pmids"] = ["34746431", "39105791", "28766850"]
    ling_rows = [
        (
            "V1259_DYSP_025",
            "Anterior Tongue-Tip Isometric Press Against IOPI Bulb (60-80% Max Pressure)",
            "Изометрическое давление кончиком языка на баллон IOPI (60–80% максимума)",
            "IOPI baloni bilan til oldingi uchini tanglayga 60-80% kuch bilan izometrik bosish",
            "Robbins/Steele IOPI progressive lingual protocol: position air-filled IOPI tongue bulb directly behind the upper alveolar ridge. Press the anterior tongue firmly UPWARD against the bulb to reach 60% (week 1) progressing to 80% of maximum isometric pressure (MIP) holding 2-3 seconds, then relax 5 seconds (3 sets of 10 presses, 3x/day). Improves oral bolus propulsion and reduces pharyngeal residue.",
            "Протокол прогрессивного укрепления языка IOPI: поместите пневмобаллон IOPI сразу за верхними резцами. С силой давите кончиком языка ВВЕРХ на баллон до 60-80% максимального изометрического давления (MIP) на 2-3 с, отдых 5 с (3x10, 3 раза/день).",
            "IOPI bosqichli til kuchaytirish protokoli: havo balonchasini yuqori old tishlar orqasiga qoʻying. Til oldingi uchi bilan balonni tanglayga 60% (1-hafta) dan 80% MIP gacha 2-3 soniya kuchli bosing, 5 s boʻshating (kuniga 3 marta 3x10).",
            "oral_lingual", "lingual_strength", "dysp_iopi", ["iopi_bulb", "chair"],
            "3", "10 presses", "2-3 seconds", "3x/day, 3-5x/week",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 10, "hold_min": 2, "hold_max": 3, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Re-measure anterior MIP biweekly maintaining target zone at 80% MIP.", 4, {}
        ),
        (
            "V1259_DYSP_026",
            "Posterior Tongue-Body Isometric Press Against Hard-Soft Palate Junction (IOPI)",
            "Изометрическое давление задней частью языка на небо (баллон IOPI)",
            "IOPI baloni bilan til orqa qismini tanglayga 60-80% kuch bilan izometrik bosish",
            "Position the IOPI bulb (or clean tongue depressor if IOPI unavailable) further back at the junction of the hard and soft palate. Drive the posterior dorsum of the tongue firmly upward into the bulb reaching 60-80% posterior MIP for 2-3 seconds without gagging, resting 5 seconds between presses (3x10). Directly boosts pharyngeal bolus driving force.",
            "Расположите баллон IOPI глубже — на границе твердого и мягкого неба. С силой прижимайте заднюю спинку языка вверх к баллону до 60-80% MIP на 2-3 с без рвотного рефлекса, пауза 5 с (3x10). Прямо усиливает глоточное проталкивание болюса.",
            "IOPI balonchasini (yoki toza shpatelni) qattiq va yumshoq tanglay chegarasiga chuqurroq joylang. Qayt qilish refleksini qoʻzgʻatmasdan til orqa qismini 60-80% MIP kuch bilan 2-3 s yuqoriga bosing (5 s dam, 3x10).",
            "oral_lingual", "lingual_strength", "dysp_iopi", ["iopi_bulb", "chair"],
            "3", "10 presses", "2-3 seconds", "3x/day, 3-5x/week",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 10, "hold_min": 2, "hold_max": 3, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Re-test posterior MIP every 2 weeks; aim for >=40 kPa functional threshold.", 4, {}
        ),
        (
            "V1259_DYSP_027",
            "Lateral Left-and-Right Lingual Isometric Press Against Depressor/Cheek",
            "Боковое изометрическое давление языком влево и вправо против шпателя/щеки",
            "Tilni chap va oʻng tomonga shpatel yoki yonoqqa qarshi izometrik bosish",
            "Press the lateral edge of the tongue firmly sideways against a clean wooden tongue depressor held just inside the corner of the mouth (or firmly into the inner cheek while your fingers resist gently from outside) holding maximal comfortable effort for 5 seconds, resting 5 seconds (2x10/side). Restores lateral bolus transfer onto molars for chewing.",
            "С силой давите боковым краем языка в сторону против чистого шпателя у угла рта (или в внутреннюю поверхность щеки при легком сопротивлении пальцев снаружи) на 5 с, отдых 5 с (2x10/сторону). Восстанавливает перенос пищи на коренные зубы.",
            "Til yon qirrasini ogʻiz burchagidagi toza shpatelga (yoki tashqaridan barmoq qarshilik bergan yonoq ichiga) 5 soniya kuchli bosing, 5 s dam oling (2x10/tomon). Chaynashda ovqatni oziq tishlarga oʻtkazishni tiklaydi.",
            "oral_lingual", "lingual_strength", "dysp_lingual", ["tongue_depressor", "chair"],
            "2", "10/side", "5 seconds", "2-3x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 5, "hold_max": 5, "rpe_max": 12, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Achieve symmetrical left-right lingual force without jaw deviation.", 3, {"safety": "low"}
        ),
        (
            "V1259_DYSP_028",
            "Anterior-to-Posterior Sequential Lingual Stripping-Wave Press",
            "Последовательная передне-задняя проталкивающая волна языка по небу",
            "Tilning oldindan orqaga ketma-ket toʻlqinsimon tanglayga bosish mashqi",
            "Close lips gently and press the tongue tip firmly against the ridge behind upper teeth, then roll that firm upward pressure smoothly backward along the hard palate toward the soft palate in one continuous squeezing stripping wave (mimicking oral-stage bolus propulsion) finishing with a crisp dry swallow. Perform 2x10 slow controlled waves.",
            "Мягко сомкните губы, плотно прижмите кончик языка за верхними зубами и плавной непрерывной волной перекатывайте сильное давление назад по твердому небу к мягкому (имитируя оральное проталкивание болюса), завершая сухим глотком (2x10).",
            "Lablarni yumshoq yopib, til uchini yuqori tishlar orqasiga mahkam bosing va bu kuchli bosimni qattiq tanglay boʻylab yumshoq tanglay tomon uzluksiz toʻlqin shaklida oʻtkazib quruq yutinish bilan yakunlang (2x10).",
            "oral_lingual", "lingual_coordination", "dysp_lingual", ["chair"],
            "2", "10 waves", "2 seconds", "2-3x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 2, "hold_max": 2, "rpe_max": 11, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Apply deliberately during oral-stage propulsion of soft purees once cleared.", 3, {"safety": "low"}
        ),
        (
            "V1259_DYSP_029",
            "Lingual Protrusion Isometric Press Against Wooden Tongue Depressor",
            "Изометрическое выдвижение языка вперед против деревянного шпателя",
            "Tilni oldinga chiqarib yogʻoch shpatelga qarshi izometrik bosish mashqi",
            "Hold a clean flat wooden tongue depressor vertically directly in front of open lips. Push the tongue straight forward (without deviating left/right or gripping jaw) pressing firmly into the depressor for 5 seconds while breathing through the nose, relax 5 seconds, and repeat 2x10. Targets genioglossus strength and anterior tongue control.",
            "Удерживайте чистый деревянный шпатель вертикально прямо перед открытыми губами. Выдвигайте язык строго вперед (без отклонения в стороны) с плотным давлением на шпатель на 5 с при носовом дыхании, отдых 5 с (2x10). Укрепляет подбородочно-язычную мышцу.",
            "Toza yogʻoch shpatelni ochiq lablar oldida vertikal tuting. Tilni yonlarga ogʻdirmasdan toʻgʻri oldinga chiqarib shpatelga 5 soniya burundan nafas olib kuchli bosing, 5 s dam oling (2x10).",
            "oral_lingual", "lingual_strength", "dysp_lingual", ["tongue_depressor", "chair"],
            "2", "10 presses", "5 seconds", "2-3x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 5, "hold_max": 5, "rpe_max": 12, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Maintain strictly midline protrusion correcting post-stroke tongue deviation.", 3, {"safety": "low"}
        ),
        (
            "V1259_DYSP_030",
            "Lingual-Pressure Submaximal 50%-MVC Endurance Sustained Hold (IOPI)",
            "Тренировка выносливости языка: удержание 50% максимального давления (IOPI)",
            "Til chidamliligi mashqi: IOPI da 50% MVC bosimni uzoq ushlab turish",
            "Meal-time fatigue causes late-meal aspiration in elderly and Parkinson patients: press the anterior tongue upward against an IOPI bulb (or hard palate) at a steady 50% maximal effort and sustain cleanly for 10-15 seconds while breathing calmly through the nose, resting 15 seconds between 5-8 trials. Builds slow-twitch lingual meal endurance.",
            "Утомляемость языка к концу еды вызывает позднюю аспирацию: прижимайте язык к баллону IOPI (или небу) с ровным усилием 50% от максимума в течение 10-15 с при носовом дыхании, отдых 15 с (5-8 раз). Развивает выносливость языка на весь прием пищи.",
            "Ovqat oxirida til charchashi kech aspiratsiyaga sabab boʻladi: til oldingi qismini IOPI baloniga (yoki tanglayga) 50% kuch bilan 10-15 soniya burundan nafas olib barqaror bosing, 15 s dam oling (5-8 marta).",
            "oral_lingual", "lingual_endurance", "dysp_iopi", ["iopi_bulb", "chair"],
            "2", "5-8 holds", "10-15 seconds", "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 5, "reps_max": 8, "hold_min": 10, "hold_max": 15, "rpe_max": 12, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Extend clean 50%-MVC endurance hold toward 20-30 seconds.", 4, {"safety": "low"}
        ),
        (
            "V1259_DYSP_031",
            "Tongue-Tip Alveolar-Ridge Rapid-Tapping Diadochokinesis (/t/-/d/)",
            "Быстрое ритмичное касание кончиком языка альвеолярного отростка (/т/-/д/)",
            "Til uchini yuqori tish ortiga tez-tez tegizish diadoxokineziyasi (/t/-/d/)",
            "Sit tall with jaw relaxed and slightly open (keeping jaw STILL so the tongue does all the work). Rapidly tap the tongue tip crisply against the alveolar ridge behind upper front teeth articulating clear '/ta-ta-ta-ta/' or '/da-da-da/' bursts for 5 seconds per breath across 5 trials. Restores anterior lingual agility for bolus containment and speech.",
            "Сидя прямо с неподвижной слегка приоткрытой челюстью (работает ТОЛЬКО язык!), быстро и четко касайтесь кончиком языка альвеол за верхними зубами, произнося серии «та-та-та» / «да-да-да» по 5 с на выдохе (5 серий). Восстанавливает ловкость кончика языка.",
            "Jagʻni harakatsiz va biroz ochiq tutib (FAQAT til ishlasin!), til uchini yuqori old tishlar ortiga tez va aniq urib 5 soniya davomida «ta-ta-ta» / «da-da-da» ayting (5 seriya). Til chaqqonligi va nutqni tiklaydi.",
            "oral_lingual", "lingual_agility", "dysp_lingual", ["chair"],
            "2", "5x5s bursts", "5 seconds", "2-3x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 5, "reps_max": 5, "hold_min": 5, "hold_max": 5, "rpe_max": 10, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Increase rhythmic speed while keeping consonant bursts sharp and distinct.", 2, {"safety": "low"}
        ),
        (
            "V1259_DYSP_032",
            "Posterior-Tongue Velar-Contact Rapid-Occlusion Drill (/k/-/g/ Base Elevation)",
            "Быстрое смыкание корня языка с мягким небом (артикуляция /к/-/г/)",
            "Til ildizini yumshoq tanglayga tez urish (/k/-/g/ velar yopilish mashqi)",
            "Keep lips slightly parted and jaw quiet. Articulate crisp forceful posterior tongue-base closures producing sharp '/ka-ka-ka/' and '/ga-ga-ga/' bursts (or silent forceful '/k/' holds for 3 seconds) across 3 sets of 10 repetitions. Directly activates posterior tongue-to-palate seal preventing premature liquid spillage into the open airway.",
            "При спокойной челюсти выполняйте четкие энергичные смыкания корня языка с мягким небом, произнося резкие «ка-ка-ка» / «га-га-га» (или беззвучное сильное удержание позиции «к» по 3 с) — 3x10. Укрепляет задний небно-язычный затвор против преждевременного затекания жидкости.",
            "Jagʻni tinch tutib til orqa qismini yumshoq tanglayga aniq va kuchli urib «ka-ka-ka» / «ga-ga-ga» (yoki 3 soniyalik jim kuchli «k» ushlash) bajaring — 3x10. Suyuqlikning erta tomoqqa oqib ketishini oldini oluvchi orqa qulfni mustahkamlaydi.",
            "oral_lingual", "lingual_strength", "dysp_lingual", ["chair"],
            "3", "10 bursts", "2-3 seconds", "2-3x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 10, "hold_min": 2, "hold_max": 3, "rpe_max": 11, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Integrate strong velar seal hold before initiating liquid sips when SLP-cleared.", 3, {"safety": "low"}
        ),
        (
            "V1259_DYSP_033",
            "Tongue-Sweep Oral-Vestibule Sulcus-Clearance Precision Drill",
            "Точечная очистка щечных карманов круговым движением языка",
            "Ogʻiz yonoq choʻntaklarini tozalash uchun til bilan aniq aylanma surish mashqi",
            "Combats post-stroke lateral food pocketing (major delayed-aspiration hazard!): with lips closed calmly, sweep your tongue tip slowly and thoroughly deep into the upper-right, lower-right, lower-left, and upper-left buccal sulci between teeth and cheeks, pausing 2 seconds in the weaker pocket (2x8 full sweeps). Check mirror afterward.",
            "Профилактика застревания пищи за щекой после инсульта (риск отсроченной аспирации!): при сомкнутых губах медленно и тщательно проведите кончиком языка глубоко по всем 4 щечным карманам, задерживаясь на 2 с на пораженной стороне (2x8 полных кругов).",
            "Insultdan keyin yonoq choʻntagida ovqat qolib ketishining oldini olish uchun: lablarni yopib til uchini yuqori-oʻng, pastki-oʻng, pastki-chap va yuqori-chap yonoq choʻntaklari boʻylab chuqur aylantiring, zaif tomonda 2 s tuting (2x8).",
            "oral_lingual", "lingual_coordination", "dysp_lingual", ["mirror", "chair"],
            "2", "8 full sweeps", "2 seconds", "3x/day + post-meal",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 8, "hold_min": 2, "hold_max": 2, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Embed automatic tongue-sweep check after every meal bite.", 2, {"safety": "low"}
        ),
        (
            "V1259_DYSP_034",
            "Tethered Gauze-Roll Oral Bolus-Lateralization to Molars Drill",
            "Тренировка бокового перемещения марлевого валика на нити к коренным зубам",
            "Ipga bogʻlangan doka valikni til bilan oziq tishlarga yon surish mashqi",
            "Safe non-aspiration chewing prep (clinician holds trailing tether string securely outside mouth so object can NEVER be swallowed!): place moistened gauze-wrapped chew roll on mid-tongue, cue patient to roll it smoothly sideways onto right molars, chomp 3 times, transfer via tongue to left molars, and chomp 3 times (5-8 cycles). Trains rotary oral bolus manipulation.",
            "Безопасная тренировка жевания без риска проглатывания (специалист надежно держит страховочную нить снаружи!): поместите влажный марлевый валик на середину языка, перекатите его на правые моляры, 3 жевательных движения, перенесите на левые и 3 движения (5-8 циклов).",
            "Yutib yuborish xavfisiz chaynash tayyorgarligi (mutaxassis ip uchini ogʻiz tashqarisida mahkam ushlab turadi!): namlangan doka valikni til oʻrtasiga qoʻyib oʻng oziq tishlarga suring (3 marta chaynang), soʻng chap oziq tishlarga oʻtkazing (5-8 sikl).",
            "oral_lingual", "bolus_manipulation", "dysp_lingual", ["tethered_gauze_roll", "chair"],
            "1-2", "5-8 transfers", None, "3-5x/week (SLP guided)",
            {"sets_min": 1, "sets_max": 2, "reps_min": 5, "reps_max": 8, "rpe_max": 11, "rest_seconds": 45, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Always keep tether securely gripped outside mouth; progress to SLP-cleared soft solids.", 4, {}
        ),
    ]
    exercises.extend(_pack_dysp(ling_rows, ling_def))

    # 4. Orofacial, Lip-Seal, Buccal & Velopharyngeal Strengthening (10: DYSP_035 .. DYSP_044)
    oro_def = dict(base_def)
    oro_def["safety"] = "low"
    oro_rows = [
        (
            "V1259_DYSP_035",
            "Bilabial Button-Pull Isometric Lip-Seal Resistance Exercise",
            "Изометрическое удержание пуговицы губами против тяги (укрепление смыкания губ)",
            "Lablar zich yopilishini mustahkamlash uchun tugmani ip bilan tortish izometrik mashqi",
            "Place a clean large flat therapy button (3-4 cm, attached to a sturdy waxed thread—NEVER use tiny choking-sized buttons!) strictly in front of the teeth and behind closed lips. Pull gently forward on the string while sealing orbicularis oris tightly to hold the button inside for 5 seconds (3x10, 5s rest). Eliminates anterior drooling and liquid spill.",
            "Поместите чистую крупную плоскую пуговицу 3-4 см на прочной нити строго перед зубами за сомкнутыми губами. Мягко тяните за нить вперед, плотно удерживая пуговицу силой губ 5 с (3x10, пауза 5 с). Устраняет слюнотечение и подтекание жидкости.",
            "3-4 sm li katta toza tugmani mustahkam ipga bogʻlab qatʼiy tishlar oldida va yopiq lablar ortida joylang. Ipni oldinga yengil tortayotganda lablarni mahkam qisib tugmani 5 soniya ichkarida ushlab turing (3x10, 5 s dam). Soʻlak va suyuqlik oqishini bartaraf etadi.",
            "orofacial", "lip_seal", "dysp_orofacial", ["button_pull_trainer", "chair"],
            "3", "10 pulls", "5 seconds", "2-3x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 10, "hold_min": 5, "hold_max": 5, "rpe_max": 11, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Increase gentle pull tension progressively until zero anterior liquid escape.", 3, {}
        ),
        (
            "V1259_DYSP_036",
            "Weighted Wooden-Depressor Isometric Lip-Hold Endurance Drill",
            "Удержание шпателя сомкнутыми губами на выносливость (без помощи зубов)",
            "Tishlarni ishlatmasdan yogʻoch shpatelni lablar bilan gorizontal ushlab turish",
            "Hold a clean flat wooden tongue depressor strictly between your closed LIPS (teeth parted slightly so teeth do NOT clamp the stick!) keeping it horizontal for 15-30 seconds while breathing calmly through the nose (3x3 holds). Add 1-2 light coins taped cleanly to the outer tip for progressive labial overload once 30s is easy.",
            "Удерживайте чистый деревянный шпатель строго сомкнутыми ГУБАМИ (зубы слегка разомкнуты и НЕ прикусывают шпатель!) горизонтально 15-30 с при носовом дыхании (3x3). По мере укрепления добавьте легкий грузик на внешний край.",
            "Tishlarni biroz ochib (shpatelni tishlamang!) toza yogʻoch shpatelni FAQAT yopiq lablar bilan gorizontal holatda 15-30 soniya burundan nafas olib ushlab turing (3x3). Osonlashgach tashqi uchiga yengil ogʻirlik qoʻshing.",
            "orofacial", "lip_seal", "dysp_orofacial", ["tongue_depressor", "chair"],
            "3", "3 holds", "15-30 seconds", "2-3x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 3, "reps_max": 3, "hold_min": 15, "hold_max": 30, "rpe_max": 11, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Achieve 3x30s clean horizontal hold without jaw or neck tension.", 2, {}
        ),
        (
            "V1259_DYSP_037",
            "Exaggerated Pucker-to-Smile Alternating Orbicularis-Oris Mobility",
            "Чередование максимального вытягивания губ («трубочка») и широкой улыбки",
            "Lablarni maksimal naycha qilish va keng tabassumni navbatlab almashtirish",
            "Sit facing a mirror for symmetrical visual feedback. Push lips far forward into a tight exaggerated '/oo/' pucker holding 3 seconds, then smoothly retract both lip corners wide into an exaggerated '/ee/' smile holding 3 seconds (avoiding asymmetric pull in facial palsy by gently guiding the weaker corner). Complete 3x10 slow cycles.",
            "Перед зеркалом для симметрии максимально вытяните губы вперед в плотную «трубочку» (/у/) на 3 с, затем широко растяните уголки губ в улыбку (/и/) на 3 с (при парезе лица мягко направляйте слабый уголок). 3x10 плавных циклов.",
            "Koʻzgu oldida simmetriyani nazorat qilib, lablarni oldinga «u» shakliga 3 s maksimal choʻzing, soʻng ikkala burchakni «i» tabassumiga 3 s kengaytiring (yuz falajida zaif burchakka barmoq bilan yengil yordam bering). 3x10 sikl.",
            "orofacial", "orofacial_mobility", "dysp_orofacial", ["mirror", "chair"],
            "3", "10 cycles", "3 seconds", "3x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 10, "hold_min": 3, "hold_max": 3, "rpe_max": 10, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Improve lip symmetry and brisk alternating '/oo/-/ee/' diadochokinesis.", 2, {}
        ),
        (
            "V1259_DYSP_038",
            "Buccal Puff-and-Hold Bilateral Cheek Inflation (Zero Air Escape)",
            "Надувание обеих щек с удержанием воздуха без утечки через губы и нос",
            "Ikkala yonoqni havo bilan shishirib lab va burundan chiqarmasdan ushlab turish",
            "Close lips tightly and fill both cheeks firmly with air like blowing up a balloon, holding complete airtight pressure for 5 seconds while verifying ZERO air leaks through weak lips or out the nose (tests both labial seal and velopharyngeal closure!), then release gently (3x10). Strengthens buccinator muscles preventing cheek pocketing.",
            "Плотно сомкните губы и надуйте обе щеки воздухом, удерживая герметичное давление 5 с при НУЛЕВОЙ утечке через губы или нос (одновременно тренирует губы, щечные мышцы и небно-глоточный затвор!), затем выпустите воздух (3x10).",
            "Lablarni mahkam yopib ikkala yonoqni havo bilan toʻldiring va lablardan ham, burundan ham ZARRACHA havo chiqmasdan 5 soniya ushlab turing (bu lab, yonoq va tanglay-halqum qulfini birga chiniqtiradi!), soʻng boʻshating (3x10).",
            "orofacial", "buccal_strength", "dysp_orofacial", ["mirror", "chair"],
            "3", "10 holds", "5 seconds", "3x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 10, "hold_min": 5, "hold_max": 5, "rpe_max": 11, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to alternating unilateral cheek air-transfer once airtight 5s hold is clean.", 2, {}
        ),
        (
            "V1259_DYSP_039",
            "Unilateral Alternating Cheek-Puff Air-Transfer Buccinator Drill",
            "Поочередный перенос воздуха из одной щеки в другую для укрепления щечных мышц",
            "Yonoq mushaklarini kuchaytirish uchun havoni bir yonoqdan ikkinchisiga navbatlab oʻtkazish",
            "Inflate the right cheek firmly with air keeping the left cheek completely flat and lips sealed tightly; hold 3 seconds, then squeeze the right buccinator strongly to push the entire pocket of air smoothly across into the left cheek holding 3 seconds without any lip leak (2x10 transfers). Directly restores intraoral buccal pressure for chewing.",
            "Надуйте правую щеку (левая плоская, губы плотно сомкнуты) на 3 с, затем с силой перекатите воздух в левую щеку на 3 с без утечки через губы (2x10 перекатов). Восстанавливает тонус щечных мышц при жевании.",
            "Lablarni mahkam yopib faqat oʻng yonoqni shishiring (chap yonoq tekis), 3 s tuting, soʻng oʻng yonoq mushagi bilan barcha havoni chap yonoqqa oʻtkazib 3 s tuting (2x10). Chaynashda ichki yonoq bosimini tiklaydi.",
            "orofacial", "buccal_strength", "dysp_orofacial", ["mirror", "chair"],
            "2", "10 transfers", "3 seconds", "2-3x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 3, "hold_max": 3, "rpe_max": 11, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Achieve crisp, rapid air transfers with zero paretic corner leak.", 3, {}
        ),
        (
            "V1259_DYSP_040",
            "Cheek-Resistance Finger-Push Outward-Puff Isometric Strengthening",
            "Изометрическое сопротивление щек внешнему нажатию пальцами",
            "Barmoqlarning tashqi bosimiga qarshi yonoqlarni izometrik shishirib turish",
            "Inflate both cheeks with air sealing lips tightly. Place index and middle fingertips gently against the outer cheeks and press moderately inward while resisting strongly outward with your buccinator and orbicularis oris muscles for 5 seconds without letting air pop out through your lips (2x10, 5s rest). High-stimulus buccal strengthening.",
            "Надуйте щеки с плотно сомкнутыми губами. Поставьте кончики пальцев на щеки снаружи и умеренно надавливайте внутрь, активно сопротивляясь щечными мышцами и губами в течение 5 с без выхода воздуха (2x10, пауза 5 с).",
            "Lablarni mahkam yopib yonoqlarni shishiring. Tashqaridan barmoq uchlari bilan yonoqlarni ichkariga oʻrtacha bosib, havo chiqarmasdan yonoq va lab mushaklari bilan 5 soniya tashqariga qarshilik koʻrsating (2x10, 5 s dam).",
            "orofacial", "buccal_strength", "dysp_orofacial", ["chair"],
            "2", "10 presses", "5 seconds", "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 5, "hold_max": 5, "rpe_max": 12, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Gradually increase gentle fingertip resistance while preserving lip seal.", 3, {}
        ),
        (
            "V1259_DYSP_041",
            "Velopharyngeal Straw-Bubble-Blowing Graded Water-Depth Resistance",
            "Выдувание пузырьков через трубочку на заданной глубине воды (небно-глоточный затвор)",
            "Tanglay-halqum qulfini mustahkamlash uchun naycha orqali suvda pufakcha puflash",
            "Submerge a clean drinking straw 4-8 cm into a clear cup of water. Inhale through the nose, seal lips around the straw (do NOT suck water up if aspiration-prone—blow OUT only!), and blow steady continuous streams of bubbles for 4-5 seconds ensuring zero nasal air emission (check with small mirror under nostrils). Performs graded velopharyngeal closure training (3x8 blows).",
            "Опустите чистую трубочку на 4-8 см в стакан с водой. Вдохните носом, обхватите трубочку губами (ТОЛЬКО выдувайте, не втягивайте воду при дисфагии!) и ровно дуйте пузырьки 4-5 с без утечки воздуха через нос (контроль зеркальцем под ноздрями), 3x8.",
            "Toza ichimlik naychasini stakan suvidan 4-8 sm chuqurlikka botiring. Burundan nafas olib naychani lab bilan zich ushlang (FAQAT puflang, suvni tortmang!) va burundan havo chiqmasdan 4-5 soniya bir tekis pufakcha chiqaring (3x8).",
            "oropharynx_neck", "velopharyngeal", "dysp_velopharyngeal", ["straw", "water_cup"],
            "3", "8 steady blows", "4-5 seconds", "2-3x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 8, "reps_max": 8, "hold_min": 4, "hold_max": 5, "rpe_max": 11, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Increase water submergence depth from 4 cm to 8-10 cm as palatal seal strengthens.", 3, {}
        ),
        (
            "V1259_DYSP_042",
            "Velopharyngeal Ping-Pong-Ball Tabletop Directional Blowing Drill",
            "Направленное сдувание легкого шарика для пинг-понга по столу (небно-глоточная тренировка)",
            "Stolda ping-pong koptokchasini yoʻnaltirib puflash (tanglay-halqum mashqi)",
            "Place a clean lightweight ping-pong ball or cotton ball on a smooth tabletop 30 cm from a target goal. Seal lips smoothly around a wide straw (or pursed lips) and direct controlled puffs of oral air to roll the ball across the table into the goal—10-15 trials—training sustained oral-air pressure, lip rounding, and velopharyngeal closure without nasal reflux.",
            "Положите легкий шарик для пинг-понга или ватный шарик на стол в 30 см от цели. Через трубочку или сомкнутые губы направленно сдувайте шарик к цели (10-15 попыток), тренируя оральное давление, округление губ и небно-глоточное смыкание.",
            "Silliq stolga nishondan 30 sm uzoqlikda yengil ping-pong yoki paxta sharchasini qoʻying. Naycha yoki naycha qilingan lablar bilan havo oqimini yoʻnaltirib sharchani nishonga yumalating (10-15 marta) — lab va tanglay-halqum yopilishini chiniqtiradi.",
            "orofacial", "velopharyngeal", "dysp_velopharyngeal", ["ping_pong_ball", "straw", "table"],
            "2", "10-15 blows", None, "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 15, "rpe_max": 10, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Increase target distance from 30 cm to 60 cm for stronger oral expiratory pressure.", 2, {}
        ),
        (
            "V1259_DYSP_043",
            "Dry-Straw Negative-Pressure Paper-Square Suction Lift (Labial-Buccal Seal)",
            "Удержание квадратика бумаги на конце сухой трубочки втягиванием воздуха",
            "Quruq naycha uchida qogʻoz boʻlagini soʻrib koʻtarish (lab-yonoq zichligi mashqi)",
            "Safe aspiration-free suction exercise (ZERO liquids involved!): place a clean 3x3 cm tissue-paper square on a table. Seal lips tightly around a wide dry straw, generate gentle intraoral negative suction to lift the paper square off the table and transfer it into a nearby bowl 10-12 times. Strengthens labial seal and intraoral suction safely before straw drinking.",
            "Безопасная тренировка сосательного давления БЕЗ жидкости: положите чистый бумажный квадрат 3x3 см на стол. Обхватив сухую трубочку губами, мягким втягиванием воздуха поднимите и перенесите квадратик в миску (10-12 раз). Готовит к безопасному питью через трубочку.",
            "Suyuqliksiz xavfsiz soʻrish mashqi: stolga 3x3 sm toza qogʻoz boʻlagini qoʻying. Quruq naychani lablar bilan zich ushlab yumshoq manfiy soʻrish bilan qogʻozni koʻtarib yon idishga oʻtkazing (10-12 marta).",
            "orofacial", "lip_seal", "dysp_orofacial", ["straw", "paper_squares"],
            "2", "10-12 lifts", "2 seconds", "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 12, "hold_min": 2, "hold_max": 3, "rpe_max": 10, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Never introduce liquid straw drinking until SLP clears bolus safety.", 2, {}
        ),
        (
            "V1259_DYSP_044",
            "Controlled Jaw-Lateralization & Rotary Chewing-Pattern Endurance",
            "Контролируемое боковое смещение челюсти и круговые жевательные движения",
            "Jagʻni yonlarga boshqarib siljitish va aylanma chaynash harakatlari chidamliligi",
            "Sit tall facing a mirror with jaw slightly parted. Slowly glide the lower jaw smoothly 5-8 mm to the right (hold 2 seconds), return to midline, glide to the left (hold 2 seconds), then trace 8 smooth figure-of-8 rotary chewing circles clockwise and counterclockwise without TMJ popping or pain (2x10). Restores mastication efficiency for solid diets.",
            "Перед зеркалом со слегка приоткрытым ртом плавно сместите нижнюю челюсть на 5-8 мм вправо (2 с), в центр, влево (2 с), затем выполните 8 плавных круговых жевательных движений в каждую сторону без щелчков и боли в ВНЧС (2x10).",
            "Koʻzgu oldida ogʻizni biroz ochib pastki jagʻni 5-8 mm oʻngga (2 s), markazga, chapga (2 s) silliq siljiting, soʻng TMJ qirsillashisiz har tomonga 8 ta aylanma chaynash harakati bajaring (2x10).",
            "orofacial", "mastication", "dysp_orofacial", ["mirror", "chair"],
            "2", "10 lateral + 8 rotary", "2 seconds", "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 2, "hold_max": 2, "rpe_max": 10, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Stop immediately for TMJ locking or ear-joint pain.", 2, {}
        ),
    ]
    exercises.extend(_pack_dysp(oro_rows, oro_def))

    # 5. Laryngeal Adduction, Vocal-Fold Closure & Pitch-Glide Protocols (8: DYSP_045 .. DYSP_052)
    lar_def = dict(base_def)
    lar_def["pmids"] = ["34746431", "39105791", "21098406"]
    lar_rows = [
        (
            "V1259_DYSP_045",
            "Seated Chair-Pulling Sharp-Glottal-Attack /Ah/ Laryngeal Adduction",
            "Упражнение смыкания голосовых складок с подтягиванием за край стула и звуком /а/",
            "Ovoz boylamlarini yopish uchun stul chetini tortib keskin «a» fonatsiyasi mashqi",
            "For unilateral vocal-fold paresis or breathy glottic insufficiency (avoid in uncontrolled hypertension/CAD): sit upright grasping the underneath edges of your chair seat. Simultaneously pull upward firmly with both hands while voicing a crisp, loud, sharp '/AH!/' for 2 seconds to reflexively drive strong true vocal-fold adduction (3x5 reps, 15s rest). Stop for throat pain or dizziness.",
            "При одностороннем парезе голосовой складки или неполном смыкании (исключить при тяжелой гипертонии/ИБС): сидя, возьмитесь за нижний край сиденья и одновременно с сильной тягой вверх произнесите четкий, громкий, резкий звук «А!» на 2 с (3x5, пауза 15 с).",
            "Bir tomonlama ovoz boylami falaji yoki yopilmasligida (ogʻir gipertenziya/IYUK da taqiqlanadi): stul oʻrindigʻining pastki chetidan ushlab yuqoriga tortish bilan bir vaqtda 2 soniya aniq, baland, keskin «A!» tovushini chiqaring (3x5, 15 s dam).",
            "larynx_pharynx", "laryngeal_adduction", "dysp_laryngeal", ["chair"],
            "3", "5 sharp adductions", "2 seconds", "2x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 5, "reps_max": 5, "hold_min": 2, "hold_max": 2, "rpe_max": 12, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Transition to clean crisp phonation without arm-pulling as glottal closure strengthens.", 4, {}
        ),
        (
            "V1259_DYSP_046",
            "Hard-Glottal-Onset /i/-/a/-/u/ Crisp Vocal-Fold Closure Drill",
            "Твердая голосовая атака гласных /и/-/а/-/у/ для смыкания голосовых складок",
            "Ovoz boylamlarini zich yopish uchun /i/-/a/-/u/ qattiq glottal boshlash mashqi",
            "Sit tall and relaxed. Take a comfortable breath and articulate distinct, crisp hard-onset vowel bursts ('?ee — ?ah — ?oo') pausing 1 second cleanly between each vowel so vocal folds adduct firmly at onset (preventing silent penetration during swallowing). Complete 3 sets of 5 triplets resting 30 seconds; stop if vocal strain or hoarseness worsens.",
            "Сидя прямо, спокойно вдохните и произнесите четкие отрывистые гласные с твердой атакой («и — а — у») с паузой 1 с между ними для плотного смыкания складок (3x5 триплетов, отдых 30 с). Прекратите при осиплости или напряжении горла.",
            "Tik oʻtirib qulay nafas oling va ovoz boylamlari aniq yopilishi uchun 1 soniyalik pauza bilan keskin boshlanuvchi «i — a — u» unlilarini ayting (3x5 uchlik, 30 s dam). Ovoz xirillashi kuchaysa toʻxtating.",
            "larynx_pharynx", "laryngeal_adduction", "dysp_laryngeal", ["chair"],
            "3", "5 vowel triplets", "1 second", "2-3x/day",
            {"sets_min": 3, "sets_max": 3, "reps_min": 5, "reps_max": 5, "hold_min": 1, "hold_max": 2, "rpe_max": 11, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Monitor voice quality daily; discontinue if vocal fold hyperfunction develops.", 3, {}
        ),
        (
            "V1259_DYSP_047",
            "Ascending-Pitch Falsetto Glide (/ee/ Low-to-High) Pharyngeal Shortening",
            "Восходящее глиссандо на звуке /и/ до высокого фальцета (подъем глотки и гортани)",
            "Halqumni qisqartirish va koʻtarish uchun /i/ tovushida pastdan yuqoriga falset sirpanishi",
            "Take a smooth breath and glide smoothly upward on '/ee/' from your lowest comfortable speaking note all the way up to your highest clear falsetto squeak—holding the very top note for 3-5 seconds to engage longitudinal pharyngeal muscles and maximal laryngeal elevation (2x10 glides, 15s rest). Proven to shrink pharyngeal wall space and improve airway elevation.",
            "Спокойно вдохните и плавно скользите голосом на звуке «и» от самой низкой ноты до самого высокого чистого фальцета, удерживая верхнюю ноту 3-5 с для максимального подъема гортани и сокращения глотки (2x10, отдых 15 с).",
            "Silliq nafas olib «i» tovushida eng past qulay ohangdan eng yuqori tiniq falsetgacha uzluksiz koʻtariling va eng yuqori notani 3-5 soniya tutib turing (2x10, 15 s dam). Halqum koʻtarilishini kuchaytiradi.",
            "larynx_pharynx", "pitch_glide", "dysp_laryngeal", ["chair"],
            "2", "10 glides", "3-5 seconds", "2-3x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 3, "hold_max": 5, "rpe_max": 11, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Maintain smooth pitch continuity without voice breaks or throat pain.", 3, {"safety": "low"}
        ),
        (
            "V1259_DYSP_048",
            "Descending-and-Ascending Siren Pitch-Glide Cricothyroid Flexibility",
            "Вокальная «сирена» вверх-вниз для эластичности перстнещитовидных мышц",
            "Halqum elastikligi uchun yuqoriga-pastga «sirena» ohang sirpanishi mashqi",
            "On a relaxed lip-buzz ('brrr') or gentle nasal '/ng/' hum, glide smoothly up like a fire siren from low pitch to high pitch and smoothly back down in one unbroken breath across 10 repetitions (2 sets). Mobilizes cricothyroid and thyroarytenoid vocal-fold length safely without glottal slamming.",
            "На расслабленной вибрации губ («бррр») или мягком звуке «нг» плавно скользите голосом вверх и вниз как сирена на одном выдохе (2x10). Безопасно тренирует эластичность голосовых складок без ударного смыкания.",
            "Boʻshashgan lab tebranishi («brrr») yoki yumshoq «ng» gʻingʻillashida bitta nafasda sirenadek pastdan yuqoriga va yana pastga silliq sirpaning (2x10). Ovoz boylamlari elastikligini xavfsiz oshiradi.",
            "larynx_pharynx", "pitch_glide", "dysp_laryngeal", ["chair"],
            "2", "10 sirens", "4-6 seconds", "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 4, "hold_max": 6, "rpe_max": 10, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Expand comfortable pitch range gradually without throat tension.", 2, {"safety": "low"}
        ),
        (
            "V1259_DYSP_049",
            "Breath-Hold-With-Gentle-Glottal-Release Laryngeal-Valve Awareness",
            "Тренировка осознанного смыкания и размыкания голосовой щели (клапанный контроль)",
            "Halqum qulfini his qilish: nafas ushlab yumshoq glottal ochish mashqi",
            "Prerequisite before supraglottic swallow training: take a quiet comfortable breath, close vocal folds gently (like pausing mid-sentence—NOT strained grunting!) holding 3 seconds feeling the crisp internal valve lock, then release softly with a light whispered '/h/' exhale (2x8 reps, 15s rest). Teaches precise voluntary airway-valve control.",
            "Подготовка к надскладочному глотку: спокойно вдохните, мягко сомкните голосовые складки (без натуживания!) на 3 с, ощущая закрытие клапана, затем мягко отпустите тихим выдохом «х-х» (2x8, пауза 15 с). Обучает точному контролю защиты дыхательных путей.",
            "Supraglottik yutinishdan oldingi tayyorgarlik: sokin nafas olib ovoz boylamlarini kuchanmasdan yumshoq yoping (3 s tutib ichki qulfni his qiling), soʻng mayin «x-x» bilan ochib chiqaring (2x8, 15 s dam).",
            "larynx_pharynx", "laryngeal_adduction", "dysp_laryngeal", ["chair"],
            "2", "8 holds", "3 seconds", "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 8, "hold_min": 3, "hold_max": 3, "rpe_max": 10, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Graduate to SLP-supervised supraglottic swallow once valve timing is effortless.", 2, {"safety": "low"}
        ),
        (
            "V1259_DYSP_050",
            "Maximum-Phonation-Time (MPT) Sustained /Ah/ Glottic-Breath Endurance",
            "Максимальное время фонации (МВФ) на ровном звуке /а/ для выносливости гортани",
            "Halqum va nafas chidamliligi uchun /a/ tovushida maksimal fonatsiya vaqti (MPT)",
            "Sit tall, take a full diaphragmatic breath, and sustain a clear, steady, comfortable-volume '/ahhh/' as long as possible without fading into breathy whisper or squeezing the neck, timing with a stopwatch (goal >=12-18s; 3-5 trials with 30s rest). Directly measures and trains coordinated vocal-fold closure and subglottic air support.",
            "Сидя прямо, сделайте глубокий диафрагмальный вдох и тяните чистый ровный звук «а-а-а» максимально долго без осиплости и напряжения шеи с секундомером (цель >=12-18 с, 3-5 попыток, отдых 30 с). Тренирует смыкание складок и дыхательную опору.",
            "Tik oʻtirib chuqur diafragmal nafas oling va boʻyinni zoʻriqtirmasdan tiniq, barqaror «a-a-a» tovushini sekundomer bilan iloji boricha uzoq choʻzing (maqsad >=12-18 s, 3-5 urinish, 30 s dam).",
            "larynx_pharynx", "phonation_endurance", "dysp_laryngeal", ["timer", "chair"],
            "1", "3-5 sustained trials", "12-18 seconds", "2-3x/day",
            {"sets_min": 1, "sets_max": 1, "reps_min": 3, "reps_max": 5, "hold_min": 10, "hold_max": 20, "rpe_max": 11, "rest_seconds": 30, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Track weekly MPT seconds improving steadily alongside swallow cough strength.", 2, {"safety": "low"}
        ),
        (
            "V1259_DYSP_051",
            "High-Effort Loud Sustained Phonation (LSVT-Inspired Glottic Airway Valving)",
            "Громкая устойчивая фонация (принцип LSVT) для усиления смыкания гортани при Паркинсоне",
            "Parkinson disfagiyasida halqum yopilishini kuchaytiruvchi baland uzoq fonatsiya (LSVT)",
            "Evidence-backed cross-system benefit for Parkinson dysphagia: sit upright, take a deep breath, and project a strong, clear, resonant LOUD '/AHHH/' (using healthy abdominal breath support, never harsh shouting!) sustaining 10-15 seconds across 10-12 repetitions tracking decibel level on a smartphone meter. Simultaneously boosts vocal-fold closure, tongue-base force, and swallow safety.",
            "Доказанный эффект для дисфагии при болезни Паркинсона: сидя прямо после глубокого вдоха, тяните сильный, чистый, ГРОМКИЙ звук «А-А-А» на опоре диафрагмы (без крика и хрипа!) по 10-15 с (10-12 повторов с контролем громкости). Усиливает смыкание гортани и глотание.",
            "Parkinson disfagiyasida tasdiqlangan usul: chuqur nafas olib qorin tayanchi bilan (qichqirmasdan va xirillamasdan!) 10-15 soniya kuchli, tiniq BALAND «A-A-A» tovushini choʻzing (10-12 marta). Ovoz boylami yopilishi va yutinish xavfsizligini birga oshiradi.",
            "larynx_pharynx", "laryngeal_adduction", "dysp_laryngeal", ["chair", "timer"],
            "1", "10-12 loud holds", "10-15 seconds", "4-5x/week",
            {"sets_min": 1, "sets_max": 1, "reps_min": 10, "reps_max": 12, "hold_min": 10, "hold_max": 15, "rpe_max": 12, "rest_seconds": 30, "sessions_per_week_min": 4, "sessions_per_week_max": 5},
            "Hydrate frequently; stop immediately if vocal hoarseness or throat ache occurs.", 3, {"safety": "low"}
        ),
        (
            "V1259_DYSP_052",
            "Semi-Occluded Vocal Tract (SOVT) Straw-Phonation in Water Resonance",
            "Фонация через трубочку в воде (SOVT) для физиологического смыкания складок",
            "Suvga tushirilgan naycha orqali fonatsiya (SOVT) — ovoz boylamlarini xavfsiz yopish",
            "Submerge a clean silicone Lax-Vox/drinking straw 3-5 cm into a cup of water. Seal lips around the straw and hum a smooth resonant '/oo/' blowing steady bubbles while performing gentle pitch glides up-and-down for 3-5 minutes. Acoustic back-pressure balances vocal-fold closure effortlessly with zero throat strain—ideal for post-intubation dysphonia/dysphagia.",
            "Опустите силиконовую/питьевую трубочку на 3-5 см в воду. Плотно обхватите губами и тяните мягкий резонансный звук «у-у-у», пуская ровные пузырьки с плавными переливами высоты 3-5 мин. Акустическое противодавление бережно восстанавливает смыкание складок после интубации.",
            "Toza naychani suvga 3-5 sm botirib, lablar bilan zich ushlang va 3-5 daqiqa davomida bir tekis pufakchalar chiqarib mayin «u-u-u» ohangida yuqoriga-pastga sirpaning. Intubatsiyadan keyingi ovoz va yutinish tiklanishi uchun juda xavfsiz.",
            "larynx_pharynx", "sovt_resonance", "dysp_laryngeal", ["straw", "water_cup"],
            "1-2", "3-5 min SOVT", None, "2-3x/day",
            {"sets_min": 1, "sets_max": 2, "duration_min": 3, "duration_max": 5, "rpe_max": 10, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Never inhale through the submerged straw; breathe strictly through the nose between glides.", 2, {"safety": "low"}
        ),
    ]
    exercises.extend(_pack_dysp(lar_rows, lar_def))

    # 6. EMST Dysphagia-Specific, Cough-Skill & Chemosensory/Trismus Protocols (8: DYSP_053 .. DYSP_060)
    emst_def = dict(base_def)
    emst_def["pmids"] = ["21098406", "29090601", "34746431", "28766850"]
    emst_rows = [
        (
            "V1259_DYSP_053",
            "Dysphagia EMST-150 50%-PEmax Submental-Activation Starter (5x5)",
            "Стартовый протокол EMST-150 (50% PEmax, 5x5) для активации подбородочных мышц при дисфагии",
            "Disfagiyada iyak osti mushaklarini faollashtiruvchi 50% PEmax EMST-150 boshlangʻich (5x5)",
            "Troche et al. Neurology RCT foundation (PMID:21098406): sit upright wearing a noseclip with calibrated EMST-150 dialed to 50% baseline PEmax. Take a deep breath, seal lips firmly around mouthpiece (pinching cheeks softly if facial weakness exists), and blow forcefully to pop valve open (5 sets x 5 breaths, 15-20s between breaths, 60s between sets). Directly recruits suprahyoids for swallow airway protection.",
            "По РКИ Troche (Neurology, PMID:21098406): сидя прямо с носовым зажимом и нагрузкой 50% PEmax, сделайте глубокий вдох, плотно обхватите мундштук и энергично выдохните до щелчка клапана (5x5, паузы 15-20 с между выдохами и 60 с между подходами). Активирует надподъязычные мышцы.",
            "Troche (Neurology, PMID:21098406) RCT asosida: burun qisqichi bilan tik oʻtirib 50% PEmax da chuqur nafas oling va mundshtukni zich ushlab klapan ochilguncha kuchli puflang (5x5, nafaslar orasida 15-20 s, yondashuvlar orasida 60 s dam).",
            "oropharynx_neck", "emst_dysphagia", "dysp_emst", ["emst150_device", "noseclip", "chair"],
            "5", "5 blows", None, "5x/week (weeks 1-2)",
            {"sets_min": 5, "sets_max": 5, "reps_min": 5, "reps_max": 5, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 5},
            "Advance to 75% PEmax target protocol after 2 smooth, headache-free weeks.", 4, {}
        ),
        (
            "V1259_DYSP_054",
            "Dysphagia EMST-150 75%-PEmax Suprahyoid & Hyolaryngeal Peak Protocol",
            "Высокоинтенсивный протокол EMST-150 (75% PEmax, 5x5x5) для профилактики аспирации",
            "Aspiratsiyaning oldini olish uchun 75% PEmax yuqori intensivlikdagi EMST-150 (5x5x5)",
            "Gold-standard dysphagia EMST protocol (PMID:21098406, 29090601): set calibrated EMST-150 to 75% PEmax performing 5 sets of 5 crisp forceful blows 5 days/week for 4-5 weeks, resting 20 seconds between blows and 60-90 seconds between sets. Proven in RCTs to reduce Penetration-Aspiration Scale scores and elevate hyoid displacement during swallowing. Exclude uncontrolled hypertension/recent cranial surgery.",
            "Золотой стандарт EMST при дисфагии (PMID:21098406, 29090601): нагрузка 75% PEmax, 5x5 четких форсированных выдохов 5 дней в неделю (4-5 недель) с отдыхом 20 с между выдохами и 60-90 с между подходами. Доказанно снижает аспирацию по шкале PAS.",
            "Disfagiyada oltin standart EMST (PMID:21098406, 29090601): 75% PEmax da haftada 5 kun 4-5 hafta davomida 5x5 kuchli aniq puflash (orasida 20 s va 60-90 s dam). Aspiratsiya (PAS) darajasini isbotlangan tarzda kamaytiradi.",
            "oropharynx_neck", "emst_dysphagia", "dysp_emst", ["emst150_device", "noseclip", "chair"],
            "5", "5 blows", None, "5x/week (weeks 3-6)",
            {"sets_min": 5, "sets_max": 5, "reps_min": 5, "reps_max": 5, "rpe_max": 14, "rest_seconds": 75, "sessions_per_week_min": 5, "sessions_per_week_max": 5},
            "Transition to 2-3x/week maintenance once PAS/swallow goals are achieved.", 6, {}
        ),
        (
            "V1259_DYSP_055",
            "Dysphagia EMST-75-Lite Low-Resistance Frail & Post-Stroke Initiation",
            "Низкопороговый EMST-75 Lite для ослабленных пациентов с дисфагией после инсульта",
            "Insultdan keyingi zaif disfagiya bemorlari uchun past qarshilikli EMST-75 Lite",
            "For acute/subacute post-stroke or frail geriatric dysphagia patients unable to open standard EMST-150 (minimum 30 cmH2O): use low-threshold EMST-75-Lite calibrated to 15-30 cmH2O (40-50% PEmax) with soft flange mouthpiece for weak lip seal, executing 5x5 crisp blows with 90-second rests. Builds safe foundational submental and cough clearance strength.",
            "Для ослабленных пациентов после инсульта, не способных открыть клапан 30 см H2O: используйте EMST-75 Lite (15-30 см H2O) с фланцевым мундштуком при слабости губ по схеме 5x5 с отдыхом 90 с для безопасного старта укрепления глотания и кашля.",
            "Oddiy EMST-150 (30 cmH2O) ni ocha olmaydigan zaif insult bemorlari uchun: lab zaifligida flanetsli mundshtuk bilan 15-30 cmH2O ga sozlangan EMST-75 Lite da 90 s dam bilan 5x5 puflash bajaring.",
            "oropharynx_neck", "emst_dysphagia", "dysp_emst", ["emst75_device", "noseclip", "chair"],
            "5", "5 blows", None, "5x/week",
            {"sets_min": 5, "sets_max": 5, "reps_min": 5, "reps_max": 5, "rpe_max": 12, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 5},
            "Graduate to standard EMST-150 once 55-65 cmH2O opens crisply.", 3, {}
        ),
        (
            "V1259_DYSP_056",
            "Cough-Skill Training Voluntary Peak-Cough-Flow Airway Defense",
            "Тренировка навыка защитного кашля с целевой пиковой скоростью потока",
            "Aspiratsiyadan himoyalanish uchun ixtiyoriy yoʻtal oqimi koʻnikmasini mashq qilish",
            "Because silent aspiration frequently accompanies blunted cough reflex in Parkinson/stroke: pair a peak-flow meter with explicit SLP coaching ('take a BIG breath, seal glottis tightly, BLAST out one crisp strong cough!') performing 3 sets of 4 single and sequential double coughs hitting a visible target line (10-20% above baseline) with 60s rests.",
            "При сниженном кашлевом рефлексе (Паркинсон/инсульт): с пикфлоуметром и командой специалиста («глубокий вдох -> четкий мощный кашель!») выполните 3x4 одиночных и двойных кашлей с выходом на целевую отметку (+10-20% от исходной), отдых 60 с.",
            "Parkinson/insultda yoʻtal refleksi susayganda: pikfloumetr va mutaxassis koʻrsatmasi («chuqur nafas -> bitta kuchli aniq yoʻtal!») bilan boshlangʻichdan 10-20% yuqori maqsadga yetib 3x4 yakka va qoʻsh yoʻtal bajaring (60 s dam).",
            "thorax", "cough_skill", "dysp_cough", ["peak_flow_meter", "chair"],
            "3", "4 target coughs", None, "4-5x/week",
            {"sets_min": 3, "sets_max": 3, "reps_min": 4, "reps_max": 4, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 4, "sessions_per_week_max": 5},
            "Integrate strong voluntary clearing cough automatically whenever throat feels wet.", 3, {}
        ),
        (
            "V1259_DYSP_057",
            "Thermal-Tactile Application Cold-Mirror Anterior-Faucial-Pillar Stimulation",
            "Термотактильная стимуляция передних небных дужек охлажденным зеркалом",
            "Oldingi tanglay ravogʻini sovutilgan koʻzgu bilan termotaktil stimulyatsiya qilish",
            "HIGH-RISK ACUTE NEUROGENIC DYSPHAGIA PROTOCOL — SLP-performed only! Immerse a clean #00 laryngeal mirror in crushed ice water for 10 seconds, shake off excess droplets completely (zero free water drip into airway!), stroke the left and right anterior faucial pillars gently 3-5 times, remove mirror, and immediately cue an effortful dry swallow to heighten sensory trigger speed. Stop for gagging or aspiration cough.",
            "ПРОТОКОЛ ВЫСОКОГО РИСКА — выполняется ТОЛЬКО специалистом! Охладите чистое гортанное зеркало #00 в воде со льдом 10 с, полностью стряхните капли (без свободной воды!), мягко проведите 3-5 раз по передним небным дужкам и сразу попросите выполнить сухой глоток для ускорения запуска рефлекса.",
            "YUQORI XAVFLI PROTOKOL — FAQAT mutaxassis bajaradi! Toza #00 halqum koʻzgusini muzli suvda 10 s sovuting, tomchilarni toʻliq silking (nafas yoʻliga suv tomchilamasin!), oldingi tanglay ravoqlariga 3-5 marta yumshoq tekkizib darhol quruq yutinishni buyuring.",
            "oropharynx_neck", "sensory_stimulation", "dysp_sensory_high", ["laryngeal_mirror", "ice_cup"],
            "2-3", "5-8 stim-swallows", None, "SLP therapy sessions",
            {"sets_min": 2, "sets_max": 3, "reps_min": 5, "reps_max": 8, "rpe_max": 11, "rest_seconds": 45, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Evaluate pharyngeal trigger latency improvement before advancing oral intake.", 5, {"safety": "high", "sup": "direct_clinician_supervision"}
        ),
        (
            "V1259_DYSP_058",
            "Chemosensory Sour-Swab Swallow-Initiation Sensory Trigger Drill",
            "Хемосенсорная стимуляция кислой пробой для запуска глотательного рефлекса",
            "Yutish refleksini tezlashtirish uchun nordon tampon bilan xemosensor stimulyatsiya",
            "HIGH-RISK SLP-SUPERVISED SENSORY PROTOCOL: lightly dampen (never dripping wet!) a sterile oral swab in diluted lemon/citric-acid solution, touch gently along lateral tongue borders for 2 seconds to activate cranial-nerve VII/IX/X chemosensory pathways, remove swab, and cue an immediate crisp dry swallow (6-8 trials) monitoring SpO2 and voice clarity continuously.",
            "ПРОТОКОЛ ВЫСОКОГО РИСКА — строго с логопедом! Слегка увлажните (без капель!) стерильный тампон в разведенном лимонном растворе, мягко коснитесь боковых краев языка на 2 с для активации хеморецепторов и сразу дайте команду на четкий сухой глоток (6-8 проб). Контроль SpO2 и голоса.",
            "YUQORI XAVFLI LOGOPED PROTOKOLI: steril tamponni suyultirilgan limon eritmasida yengil namlab (tomchilamasin!), til yon chetlariga 2 s tekkizing, tamponni olib darhol aniq quruq yutinishni buyuring (6-8 sinov). SpO2 va ovozni uzluksiz kuzating.",
            "oropharynx_neck", "sensory_stimulation", "dysp_sensory_high", ["oral_swab", "pulse_oximeter"],
            "1-2", "6-8 dry triggers", None, "SLP therapy sessions",
            {"sets_min": 1, "sets_max": 2, "reps_min": 6, "reps_max": 8, "rpe_max": 11, "rest_seconds": 45, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Discontinue immediately if coughing, wet voice, or mucosal irritation appears.", 5, {"safety": "high", "sup": "direct_clinician_supervision"}
        ),
        (
            "V1259_DYSP_059",
            "Post-Swallow Double-Swallow Plus Gentle Throat-Clear Residue Drill",
            "Стратегия двойного глотка и мягкого откашливания для очистки остатков в глотке",
            "Halqum qoldiqlarini tozalash uchun qoʻsh yutinish va yumshoq tomoq tozalash mashqi",
            "For pharyngeal residue causing post-swallow aspiration: practice taking one SLP-cleared small sip/bite, performing a primary swallow, pausing 1 second to execute a SECOND dry effortful clearing swallow immediately before taking the next bite (adding one gentle closed-mouth throat-clear + third dry swallow whenever voice feels mildly wet). Repeat across 10 guided bites.",
            "При остатках в глотке после глотка: выполните основной глоток малого разрешенного болюса, через 1 с сделайте ВТОРОЙ сухой усиленный очищающий глоток до следующей ложки (при легкой влажности голоса — мягкое покашливание и повторный глоток). 10 контролируемых проб.",
            "Halqumda ovqat qoldiqlari qolganda: kichik ruxsat etilgan luqmani yutgach 1 s oʻtib keyingi luqmadan OLDIN darhol IKKINCHI quruq kuchli tozalovchi yutinish bajaring (ovoz biroz nam tuyulsa yumshoq tomoq tozalab yana yuting). 10 nazoratli urinish.",
            "oropharynx_neck", "pharyngeal_clearance", "dysp_strategy", ["chair"],
            "1", "10 guided cycles", None, "Every SLP-cleared meal",
            {"sets_min": 1, "sets_max": 1, "reps_min": 10, "reps_max": 10, "rpe_max": 11, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Pair with post-swallow 'ah' voice check to confirm completely clear pharynx.", 3, {}
        ),
        (
            "V1259_DYSP_060",
            "Head-and-Neck-Cancer Prophylactic Trismus Jaw-Stretch (TheraBite / Stacked Depressors)",
            "Профилактическая растяжка челюсти при тризме (TheraBite / стопка шпателей при раке головы и шеи)",
            "Bosh-boʻyin saratonida trizmning oldini olish uchun jagʻ choʻzish (TheraBite / shpatellar)",
            "Critical during/after head-and-neck chemoradiotherapy (PMID:28766850): sit upright measuring maximal interincisal opening (goal >=35 mm). Place a calibrated TheraBite jaw-motion device (or clean taped stack of wooden tongue depressors) between molars/incisors, gently open to a mild comfortable stretch (never sharp bone/TMJ pain), hold 30 seconds breathing calmly, and release (7 reps x 7 seconds or 5 reps x 30s, 3-5x/day). Stop for osteoradionecrosis/dental pain.",
            "Критически важно при лучевой терапии опухолей головы и шеи (PMID:28766850): контролируя раскрытие между резцами (цель >=35 мм), используйте тренажер TheraBite или скрепленную стопку шпателей, мягко растягивая челюсть до легкого натяжения без острой боли по 30 с (5 раз, 3-5 раз/день). Прекратите при боли в кости/зубах.",
            "Bosh-boʻyin nur terapiyasida oʻta muhim (PMID:28766850): tishlar orasidagi ochilishni (>=35 mm maqsad) oʻlchab, TheraBite yoki bogʻlangan yogʻoch shpatellar yordamida jagʻni oʻtkir ogʻriqsiz yumshoq choʻzilishgacha ochib 30 soniya tuting (kuniga 3-5 marta 5x30 s). Tish/suyak ogʻrigʻida toʻxtating.",
            "orofacial", "trismus_mobility", "dysp_trismus", ["therabite_or_depressors", "chair"],
            "5", "30s gentle stretch", "30 seconds", "3-5x/day",
            {"sets_min": 5, "sets_max": 5, "hold_min": 30, "hold_max": 30, "rpe_max": 11, "rest_seconds": 30, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Add 1 tongue depressor weekly maintaining interincisal opening >=35 mm.", 3, {}
        ),
    ]
    exercises.extend(_pack_dysp(emst_rows, emst_def))

    assert len(exercises) == 60, f"Expected 60, got {len(exercises)}"
    return exercises
