"""Wave 3 ICU & Post-Intensive Care Syndrome (PICS) Exercises (V1259_ICU_001 .. V1259_ICU_080).

Covers Physiology-Gated ICU Mobility Scale (IMS) Stages 0-10 + Ventilator-Weaning + Post-ICU PICS:
- IMS 0-1: Passive ROM, Positioning & In-Bed NMES Adjuncts (12: ICU_001..012)
- IMS 1: Active-Assisted & Active In-Bed Limb/Trunk & Cycling (12: ICU_013..024)
- IMS 2-3: Passively Transferred Chair & Edge-of-Bed Static/Dynamic Sitting (12: ICU_025..036)
- IMS 4-5: Tilt-Table Standing & Supported Static Standing/Pivot (10: ICU_037..046)
- IMS 6-10: Marching, Ventilator/Portable-O2 Ambulation & Stairs (10: ICU_047..056)
- ICU Ventilator-Weaning IMT & Post-Extubation Respiratory Rehab (10: ICU_057..066)
- Post-ICU Ward & Home PICS Functional Reconditioning (14: ICU_067..080)
Total: 80 genuinely distinct ICU / PICS exercises.
"""
from __future__ import annotations

from wave3_common import make_ex

# Verified ICU / PICS / Weaning PMIDs:
# 30113379 (SCCM PADIS 2018), 36286256 (TEAM NEJM 2022), 38513675 (Lancet Respir Med 2024),
# 19321554 (NICE CG83), 29584447 (Ann ATS 2018 ICU IMT),
# 37232695 (Crit Care Med 2023 ICU NMES), 30043066 (JAMA 2018 ICU In-Bed Cycling & NMES)

_ICU_ACUTE_CONTRA = [
    "hemodynamic_instability_map_under_65_or_escalating_vasopressors",
    "severe_hypoxemia_fio2_over_0_60_peep_over_10_or_spo2_under_88",
    "unsecured_airway_active_intracranial_hypertension_or_unstable_fracture",
]
_ICU_ACUTE_PREC = [
    "verify_sccm_padis_and_team_physiology_safety_screen_before_every_mobilization",
    "assign_dedicated_clinician_to_guard_ett_tracheostomy_arterial_and_central_lines",
    "stop_immediately_for_map_under_60_spo2_under_88_new_arrhythmia_or_ventilator_asynchrony",
]
_PICS_CONTRA = [
    "unexplained_syncope_resting_spo2_under_88_or_acute_cardiac_ischemia",
    "severe_uncontrolled_orthostatic_hypotension_or_acute_dvt",
    "active_sepsis_recurrence_or_unhealed_surgical_dehiscence",
]
_PICS_PREC = [
    "pace_activity_to_avoid_severe_post_icu_fatigue_and_monitor_orthostatic_bp",
    "guard_balance_closely_due_to_icu_acquired_weakness_and_critical_illness_polyneuropathy",
    "screen_for_pics_delirium_anxiety_ptsd_and_swallowing_voice_impairments",
]


def _pack_icu(rows: list[tuple], defaults: dict) -> list[dict]:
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
            specialty="icu_pics",
            canonical_name=en,
            name_ru=ru,
            name_uzl=uzl,
            instr_en=ien,
            instr_ru=iru,
            instr_uzl=iuzl,
            body_system="CARDIOPULMONARY",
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


def build_icu_pics() -> list[dict]:
    exercises: list[dict] = []

    icu_high = {
        "phases": ["acute", "icu"],
        "conds": ["critical_illness", "mechanical_ventilation", "icu_acquired_weakness", "post_intensive_care_syndrome"],
        "contra": _ICU_ACUTE_CONTRA,
        "prec": _ICU_ACUTE_PREC,
        "sup": "direct_clinician_supervision",
        "safety": "high",
        "ev": "A",
        "pmids": ["30113379", "36286256", "38513675"],
        "icf": ["b710", "b730", "b440", "d410"],
    }

    # 1. IMS 0-1: Passive ROM, Positioning & In-Bed NMES Adjuncts (12: ICU_001 .. ICU_012)
    ims0_rows = [
        (
            "V1259_ICU_001",
            "ICU IMS-0 Passive Ankle Dorsiflexion Equinus-Contracture Prevention",
            "Пассивное тыльное сгибание стоп в ОРИТ (IMS 0) для профилактики эквинусной контрактуры",
            "ICU (IMS 0) da ekvinus kontrakturasining oldini olish uchun passiv toʻpiq bukish",
            "For sedated or profoundly weak ICU adults (RASS -4 to -2): confirm arterial/femoral lines clear, cradle heel neutrally in palm, and smoothly glide ankle into full pain-free dorsiflexion holding 5 seconds at end-range while monitoring HR, MAP, and facial pain score (CPOT). Perform 10 slow repetitions bilaterally to preserve gastrocnemius-soleus length.",
            "Для седированных или крайне ослабленных пациентов ОРИТ (RASS -4..-2): убедитесь в свободе катетеров, поддерживая пятку ладонью, плавно выполните тыльное сгибание стопы с удержанием 5 с под контролем ЧСС, СрАД и шкалы боли CPOT (10 медленных повторов с обеих сторон).",
            "Sedatsiyadagi yoki oʻta zaif ICU bemorlari uchun (RASS -4..-2): kateterlarni tekshiring, tovonni kaftda tutib toʻpiqni ogʻriqsiz toʻliq dorsifleksiyaga olib boring va 5 s tuting; puls, MAP va CPOT ogʻriq shkalasini kuzating (ikki tomonda 10 marta).",
            "ankle_foot", "passive_rom", "icu_ims0_prom", ["icu_bed"],
            "1-2", "10/side", "5 seconds", "1-2x/day",
            {"sets_min": 1, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 5, "hold_max": 5, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Transition to active-assisted ankle pumps once RASS >= -1 and patient follows commands.", 1, {}
        ),
        (
            "V1259_ICU_002",
            "ICU IMS-0 Passive Hip-and-Knee Flexion-Extension Joint Lubrication Glide",
            "Пассивное сгибание-разгибание тазобедренного и коленного суставов в ОРИТ (IMS 0)",
            "ICU (IMS 0) da son va tizza boʻgʻimlarini passiv bukib-yozish mashqi",
            "Verify absence of femoral dialysis/arterial catheters limiting hip flexion >45° and check DVT status. Supporting beneath heel and posterior knee smoothly, guide hip and knee into gentle flexion (capped at 45° if femoral line present, else 90-100°) and back to neutral extension across 8-10 slow repetitions bilaterally, watching monitor waveforms continuously.",
            "Проверьте отсутствие бедренных катетеров (ограничивают сгибание >45°) и ТГВ. Поддерживая под пяткой и коленом, плавно согните тазобедренный и коленный суставы (<=45° при бедренном катетере, иначе 90-100°) и выпрямите (8-10 раз/нога) под контролем монитора.",
            "Son kateteri (>45° bukishni cheklaydi) va DVT yoʻqligini tekshiring. Tovon va tizza ostidan ushlab son-tizzani silliq bukib-yozing (kateter boʻlsa <=45°, boʻlmasa 90-100°), monitor koʻrsatkichlarini kuzatib har oyoqda 8-10 marta bajaring.",
            "lower_extremity", "passive_rom", "icu_ims0_prom", ["icu_bed"],
            "1", "8-10/side", "3 seconds", "1-2x/day",
            {"sets_min": 1, "sets_max": 1, "reps_min": 8, "reps_max": 10, "hold_min": 3, "hold_max": 3, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Advance to active-assisted heel slides on slide sheet when awake.", 1, {}
        ),
        (
            "V1259_ICU_003",
            "ICU IMS-0 Passive Shoulder Scaption and External Rotation Capsule Glide",
            "Пассивная мобилизация плечевого сустава (элевация и наружная ротация) в ОРИТ",
            "ICU (IMS 0) da yelka kapsulasini saqlash uchun passiv koʻtarish va tashqi rotatsiya",
            "Check radial arterial lines, PICC lines, and subclavian central catheters before moving the upper extremity. Supporting forearm and elbow with neutral wrist, glide shoulder gently in the scapular plane to 90-120 degrees (never forcing past subacromial resistance) and 30 degrees external rotation to prevent painful ICU shoulder contracture.",
            "Проверьте лучевой артериальный и подключичный катетеры до начала движений. Поддерживая предплечье и локоть, плавно поднимите плечо в плоскости лопатки до 90-120° и выполните мягкую наружную ротацию 30° для профилактики болевой контрактуры плеча.",
            "Harakatdan oldin radial arterial va markaziy kateterlarni tekshiring. Bilak va tirsakni ushlab yelkani kurak tekisligida 90-120° gacha (qarshilikdan oshirmasdan) va 30° tashqi rotatsiyaga yumshoq harakatlantiring.",
            "shoulder", "passive_rom", "icu_ims0_prom", ["icu_bed"],
            "1", "8-10/side", "3 seconds", "1-2x/day",
            {"sets_min": 1, "sets_max": 1, "reps_min": 8, "reps_max": 10, "hold_min": 3, "hold_max": 3, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Progress to active-assisted supine wand elevation once patient follows commands.", 1, {}
        ),
        (
            "V1259_ICU_004",
            "ICU IMS-0 Passive Elbow, Wrist and Finger Tendon-Gliding Mobilization",
            "Пассивная мобилизация локтя, запястья и скольжение сухожилий пальцев в ОРИТ",
            "ICU (IMS 0) da tirsak, bilak va barmoq paylarini passiv sirpantirish mashqi",
            "Protect any wrist arterial line with neutral splinting; on unencumbered joints gently glide elbow through full flexion-extension, forearm pronation-supination, wrist flexion-extension, and composite finger fist-to-open tendon glides (10 slow reps/limb) to prevent ICU hand edema and flexion contractures.",
            "Сохраняйте нейтральную фиксацию запястья с артериальным катетером; на свободных суставах выполните мягкое сгибание-разгибание локтя, пронацию-супинацию, движения запястьем и пальцами (10 повторений) для профилактики отека и контрактур кисти в ОРИТ.",
            "Arterial kateterli bilakni neytral asrang; boʻsh boʻgʻimlarda tirsak bukib-yozish, bilak pronatsiya-supinatsiyasi va barmoq paylarini ochib-yumishni (10 marta) sekin bajaring — qoʻl shishi va kontrakturasini oldini oladi.",
            "wrist_hand", "passive_rom", "icu_ims0_prom", ["icu_bed"],
            "1", "10/side", "2 seconds", "1-2x/day",
            {"sets_min": 1, "sets_max": 1, "reps_min": 10, "reps_max": 10, "hold_min": 2, "hold_max": 2, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Transition to active sponge-squeeze grip drills when conscious.", 1, {}
        ),
        (
            "V1259_ICU_005",
            "ICU IMS-0 Two-Hour Alternating Lateral-Turn Pressure & V/Q Positioning",
            "Терапевтические повороты на бок каждые 2 часа в ОРИТ (профилактика пролежней и застоя)",
            "ICU (IMS 0) da har 2 soatda navbatlab yonboshlatish (yotoq yarasi va V/Q profilaktikasi)",
            "Coordinate with ICU nurse securing endotracheal tube, ventilator tubing, and vascular lines. Gently turn patient 30-45 degrees onto left or right lateral decubitus supported by foam wedges behind spine and between knees, checking SpO2 and MAP stability over 5 minutes to optimize regional lung ventilation-perfusion and offload sacral pressure.",
            "Совместно с медсестрой ОРИТ зафиксируйте интубационную трубку и линии. Плавно поверните пациента на 30-45° на бок с поролоновыми клиньями под спиной и между коленями, оценивая SpO2 и СрАД в течение 5 минут для улучшения вентиляции и профилактики пролежней.",
            "ICU hamshirasi bilan intubatsiya naychasi va kateterlarni mahkamlab, bemorni 30-45° yonboshga buring, bel va tizzalar orasiga yumshoq yostiqlar qoʻying. 5 daqiqa SpO2 va MAP barqarorligini tekshiring.",
            "trunk", "positioning", "icu_ims0_positioning", ["icu_bed", "positioning_wedges"],
            "1", "Every 2 hours", "2 hours/side", "Continuous ICU protocol",
            {"sets_min": 1, "sets_max": 1, "duration_min": 10, "duration_max": 15, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Progress to active patient-assisted bed rolling once RASS -1 to 0.", 1, {}
        ),
        (
            "V1259_ICU_006",
            "ICU Semi-Recumbent 30-to-45-Degree Head-of-Bed VAP-Prevention Positioning",
            "Полусидячее положение изголовья 30–45° в ОРИТ (профилактика ВАП и ателектазов)",
            "ICU da VAP va atelektaz profilaktikasi uchun karavot boshini 30-45° koʻtarib yotqizish",
            "Maintain ICU bed backrest elevated 30-45 degrees (verified by bed inclinometer unless contraindicated by spinal instability or severe shock) with slight knee gatch to prevent sliding and pillow support under forearms. Reduces ventilator-associated pneumonia, improves functional residual capacity, and prepares orthostatic baroreceptors for upright sitting.",
            "Поддерживайте изголовье кровати ОРИТ на уровне 30-45° по инклинометру (если нет нестабильности позвоночника или шока) со слегка приподнятыми коленями против сползания. Снижает риск ВАП, увеличивает ФОЕ легких и готовит к вертикализации.",
            "Umurtqa beqarorligi yoki shok boʻlmasa karavot boshini inklinometr boʻyicha 30-45° koʻtarib, sirpanmaslik uchun tizzalarni biroz bukib qoʻying. VAP xavfini kamaytirib oʻpka hajmini oshiradi va vertikalizatsiyaga tayyorlaydi.",
            "thorax", "positioning", "icu_ims0_positioning", ["icu_bed"],
            "Continuous", "Maintained 30-45 deg", None, "Daily ICU bundle",
            {"sets_min": 1, "sets_max": 1, "duration_min": 30, "duration_max": 60, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Advance to upright chair-mode bed positioning (60-75 degrees).", 1, {}
        ),
        (
            "V1259_ICU_007",
            "ICU Bilateral Quadriceps NMES Motor-Threshold Contraction Protocol",
            "Нервно-мышечная электростимуляция (НМЭС) квадрицепсов в ОРИТ (профилактика слабости)",
            "ICU da mushak atrofiyasiga qarshi ikki son mushagiga NMES elektr stimulyatsiyasi",
            "Backed by Critical Care Medicine 2023 meta-analysis (PMID:37232695) & JAMA RCT (PMID:30043066): verify intact skin, zero pacemaker/ICD interference, and normal ECG rhythm. Place large gel electrodes over bilateral vastus medialis/rectus femoris delivering biphasic 35-50 Hz pulses (300-400 us, 5s ON / 10s OFF) titrated to visible/palpable contraction for 30-45 min/day to mitigate ICU-acquired weakness.",
            "По мета-анализу Crit Care Med 2023 (PMID:37232695) и РКИ JAMA (PMID:30043066): проверьте кожу и отсутствие ЭКС/ИКД. Разместите электроды на квадрицепсах (35-50 Гц, 300-400 мкс, 5 с вкл / 10 с пауза) до видимого сокращения на 30-45 мин/день для снижения ПИТ-слабости.",
            "Crit Care Med 2023 meta-tahlili (PMID:37232695) va JAMA RCT (PMID:30043066) asosida: teri butunligi va ICD/kardiostimulyator yoʻqligini tekshiring. Son mushaklariga 35-50 Hz (5 s ON / 10 s OFF) elektrodlarni koʻrinadigan qisqarishgacha 30-45 daq/kun qoʻllang.",
            "lower_extremity", "nmes_adjunct", "icu_nmes", ["nmes_stimulator", "icu_bed"],
            "1", "30-45 min (5s on / 10s off)", "5 seconds", "1x/day in ICU",
            {"sets_min": 1, "sets_max": 1, "duration_min": 30, "duration_max": 45, "rpe_max": 11, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Combine NMES with voluntary active quadriceps contraction as patient awakens.", 2, {"pmids": ["37232695", "30043066", "30113379"]}
        ),
        (
            "V1259_ICU_008",
            "ICU Bilateral Tibialis-Anterior NMES Dorsiflexion Preservation",
            "НМЭС передней большеберцовой мышцы в ОРИТ для профилактики свисающей стопы",
            "ICU da oyoq osilib qolishining (foot-drop) oldini olish uchun oldingi boldir NMES",
            "Place clean surface electrodes over the proximal and distal tibialis anterior muscle belly bilaterally (excluding DVT, skin lesions, or cardiac device interference). Deliver 35-45 Hz biphasic pulses (4s ON / 8s OFF) titrated to clear visible ankle dorsiflexion for 20-30 minutes daily to prevent critical-illness peroneal neuropathy foot-drop.",
            "Разместите электроды на передней большеберцовой мышце с обеих сторон (исключите ТГВ и ЭКС/ИКД). Подавайте импульсы 35-45 Гц (4 с вкл / 8 с пауза) до видимого тыльного сгибания стопы 20-30 мин/день для профилактики свисающей стопы при критической полинейропатии.",
            "DVT, teri shikasti va kardiostimulyator yoʻqligini tekshirib, ikki oldingi boldir mushagiga 35-45 Hz (4 s ON / 8 s OFF) NMES ni koʻrinadigan toʻpiq koʻtarilishigacha kuniga 20-30 daqiqa qoʻllang.",
            "ankle_foot", "nmes_adjunct", "icu_nmes", ["nmes_stimulator", "icu_bed"],
            "1", "20-30 min", "4 seconds", "1x/day in ICU",
            {"sets_min": 1, "sets_max": 1, "duration_min": 20, "duration_max": 30, "rpe_max": 10, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Transition to active resisted dorsiflexion once MRC >=3/5.", 2, {"pmids": ["37232695", "30043066"]}
        ),
        (
            "V1259_ICU_009",
            "ICU Upper-Limb Biceps-and-Deltoid NMES Atrophy Mitigation",
            "НМЭС бицепса и дельтовидной мышцы в ОРИТ для сохранения силы рук",
            "ICU da qoʻl atrofiyasini kamaytirish uchun bitseps va deltoid mushaklariga NMES",
            "Avoid vascular catheters, central-line dressings, and ECG leads completely; apply surface NMES pads over biceps brachii and middle deltoid (35-45 Hz, 4s ON / 12s OFF) eliciting gentle palpable contraction for 20-30 minutes daily while monitoring HR/CPOT pain score to preserve upper-limb self-care strength post-ICU.",
            "Избегайте зон катетеров и ЭКГ-электродов; наложите электроды на бицепс и дельтовидную мышцу (35-45 Гц, 4 с вкл / 12 с пауза) до мягкого ощутимого сокращения 20-30 мин/день под контролем ЧСС и CPOT для сохранения силы рук после ОРИТ.",
            "Kateterlar va ECG elektrodlaridan uzoqda bitseps va deltoid mushaklariga 35-45 Hz (4 s ON / 12 s OFF) elektrodlarni yumshoq qisqarishgacha kuniga 20-30 daqiqa qoʻllang, puls va CPOT ni kuzating.",
            "upper_extremity", "nmes_adjunct", "icu_nmes", ["nmes_stimulator", "icu_bed"],
            "1", "20-30 min", "4 seconds", "1x/day in ICU",
            {"sets_min": 1, "sets_max": 1, "duration_min": 20, "duration_max": 30, "rpe_max": 10, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Combine with active-assisted arm elevation as consciousness returns.", 2, {"pmids": ["37232695", "30113379"]}
        ),
        (
            "V1259_ICU_010",
            "ICU IMS-1 Passive Motorized In-Bed Leg-Cycle Ergometry (Sedated/RASS -2 to 0)",
            "Пассивная моторизованная прикроватная велоэргометрия в ОРИТ (RASS -2..0)",
            "ICU (IMS 1) da sedatsiyadagi bemorlar uchun karavotda passiv motorli velotrenajyor",
            "Backed by JAMA ICU cycling RCT (PMID:30043066) & SCCM PADIS: confirm zero femoral arterial/dialysis lines, no acute DVT, and stable vasopressors. Secure feet/calves gently into a bedside motorized cycle ergometer set to passive 20 rpm mode for 15-20 minutes while continuously tracking MAP, HR, SpO2, and ventilator synchrony. Stop immediately for hemodynamic shift.",
            "По РКИ JAMA (PMID:30043066) и SCCM PADIS: исключите бедренные катетеры и ТГВ. Зафиксируйте стопы и голени в прикроватном моторизованном велоэргометре в пассивном режиме 20 об/мин на 15-20 минут под непрерывным контролем СрАД, ЧСС, SpO2 и ИВЛ.",
            "JAMA RCT (PMID:30043066) va SCCM PADIS boʻyicha: son kateteri va DVT yoʻqligini tekshiring. Oyoqlarni karavotdagi motorli velotrenajyorga mahkamlab 20 ayl/daq passiv rejimda 15-20 daqiqa ishlang, MAP, puls, SpO2 va ventilyatorni uzluksiz kuzating.",
            "lower_extremity", "in_bed_cycling", "icu_ims1_cycle", ["bedside_cycle_ergometer", "icu_bed"],
            "1", "15-20 min passive (20 rpm)", None, "1x/day in ICU",
            {"sets_min": 1, "sets_max": 1, "duration_min": 15, "duration_max": 20, "rpe_max": 10, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Switch ergometer to active-assisted mode as soon as patient initiates pedaling.", 2, {"pmids": ["30043066", "30113379", "36286256"]}
        ),
        (
            "V1259_ICU_011",
            "ICU Prone-to-Supine Team-Guarded Airway-and-Limb Repositioning",
            "Командное позиционирование в прон-позиции и возврат на спину в ОРИТ (ОРДС)",
            "ICU (ARDS) da jamoaviy nazoratda qorindan chalqanchaga xavfsiz burish",
            "In ARDS patients managed with prone ventilation: a coordinated 5-person team (airway lead at head) executes swimmer's-position head-and-arm micro-shifts every 2 hours preventing brachial plexus stretch (>90° abduction prohibited!) and facial/ocular pressure injury, plus controlled prone-to-supine return with full ETT/line security and continuous SpO2/ETCO2 monitoring.",
            "У пациентов с ОРДС в прон-позиции: команда из 5 человек (лидер у головы/ЭТТ) каждые 2 часа выполняет смену положения «пловца» (отведение плеча строго <90° для защиты плечевого сплетения!) и контролируемый возврат на спину с мониторингом SpO2 и ETCO2.",
            "ARDS da qorinda ventilyatsiya qilinayotgan bemorlarda: 5 kishilik jamoa (bosh/ETT rahbari bilan) har 2 soatda «suzuvchi» holatini almashtiradi (yelka ochilishi qatʼiy <90°!) va SpO2/ETCO2 nazoratida xavfsiz chalqanchaga qaytaradi.",
            "trunk", "positioning", "icu_ims0_positioning", ["icu_bed", "positioning_wedges"],
            "1", "Team turn + q2h micro-shift", None, "Per ARDS proning protocol",
            {"sets_min": 1, "sets_max": 1, "duration_min": 15, "duration_max": 20, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Initiate supine PROM and active mobilization once oxygenation allows supine weaning.", 2, {}
        ),
        (
            "V1259_ICU_012",
            "ICU Neutral-Ankle Heel-Offloading Splint & Contracture Surveillance",
            "Ортезирование голеностопа в нейтральном положении с разгрузкой пяток в ОРИТ",
            "ICU da toʻpiqni neytral holatda tutish va tovonni yengillashtiruvchi shina nazorati",
            "Fit padded multi-podus ankle-foot offloading boots holding ankles at 90 degrees neutral with heels floating completely clear of the mattress (2 hours ON / 2 hours OFF schedule checking heel and malleolar skin integrity every shift). Prevents irreversible plantarflexion contracture and heel pressure ulcers during prolonged critical illness.",
            "Используйте мягкие разгрузочные ортезы, удерживающие стопы под 90° с полным вывешиванием пяток над матрасом (режим 2 ч надето / 2 ч снято с осмотром кожи пяток и лодыжек каждую смену) для профилактики эквинуса и пролежней пяток.",
            "Toʻpiqni 90° neytral burchakda va tovonni matrasdan toʻliq koʻtarib turuvchi yumshoq ortez botinkasini (2 soat taqib / 2 soat yechib, har smenada terini tekshirib) qoʻllang — tovon yarasi va kontrakturaning oldini oladi.",
            "ankle_foot", "positioning", "icu_ims0_positioning", ["heel_offloading_boot", "icu_bed"],
            "Scheduled", "2h ON / 2h OFF check", None, "Daily ICU bundle",
            {"sets_min": 1, "sets_max": 1, "duration_min": 10, "duration_max": 15, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Discontinue offloading boots once out-of-bed standing and walking resume.", 1, {}
        ),
    ]
    exercises.extend(_pack_icu(ims0_rows, icu_high))

    # 2. IMS 1: Active-Assisted & Active In-Bed Limb/Trunk & Cycling (12: ICU_013 .. ICU_024)
    ims1_rows = [
        (
            "V1259_ICU_013",
            "ICU IMS-1 Active-Assisted Supine Heel Slides on Low-Friction Slide Sheet",
            "Активно-ассистированное скольжение пятками по скользящей простыне в ОРИТ (IMS 1)",
            "ICU (IMS 1) da sirpanchiq choyshabda yordamli tovon sirpantirish mashqi",
            "For awake cooperative ICU patients (RASS -1 to +1, MRC 2-3/5): place a low-friction slide sheet under the heel while therapist guards lines and gently assists knee/hip flexion to 60-90 degrees as the patient actively pulls heel toward buttocks on calm exhalation, then slides back smoothly (2x8/leg). Stop for SpO2 <88% or HR spike >130 bpm.",
            "Для контактных пациентов ОРИТ (RASS -1..+1, MRC 2-3/5): подложите скользящую простыню под пятку; при страховке линий пациент активно подтягивает пятку к ягодицам с мягкой помощью физиотерапевта до 60-90° на выдохе (2x8/нога). Прекратите при SpO2 <88%.",
            "Hushyor va hamkorlik qiluvchi ICU bemorlari uchun (RASS -1..+1, MRC 2-3/5): tovon ostiga sirpanchiq choyshab qoʻyib, kateterlarni himoyalagan holda bemor faol harakatiga yordam berib tizzani 60-90° bukib-yozing (2x8/oyoq). SpO2 <88% da toʻxtating.",
            "lower_extremity", "active_assisted_rom", "icu_ims1_bed", ["slide_sheet", "icu_bed"],
            "2", "8/side", None, "1-2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 8, "rpe_max": 11, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Remove slide sheet once full unassisted active heel slides reach 2x10.", 2, {}
        ),
        (
            "V1259_ICU_014",
            "ICU IMS-1 Active-Assisted Supine Hip-Abduction Slide-Board Glide",
            "Активно-ассистированное отведение бедра по скользящей поверхности лежа в ОРИТ",
            "ICU (IMS 1) da yotgan holda sirpanchiq taxtada sonni yordamli chetga ochish",
            "With a slide board/sheet beneath the leg and toes pointing straight toward the ceiling, cue the awake ICU patient to glide one leg slowly outward 25-30 degrees and back to midline while therapist provides minimal assistive guidance (keeping femoral access clear). Complete 2x8/side monitoring SpO2 and MAP stability.",
            "Подложив скользящую поверхность под ногу (носок направлен вверх), попросите пациента плавно отвести ногу в сторону на 25-30° и вернуть обратно с минимальной помощью специалиста (2x8/сторону), контролируя линии, SpO2 и СрАД.",
            "Oyoq ostiga sirpanchiq taxta qoʻyib (oyoq uchi shiftga qaragan), bemorga oyoqni 25-30° yonga ochib markazga qaytarishda minimal yordam bering (2x8/tomon), kateterlar, SpO2 va MAP ni kuzating.",
            "hip_pelvis", "active_assisted_rom", "icu_ims1_bed", ["slide_sheet", "icu_bed"],
            "2", "8/side", None, "1-2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 8, "rpe_max": 11, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to unassisted active supine abduction and elastic-loop resistance.", 2, {}
        ),
        (
            "V1259_ICU_015",
            "ICU IMS-1 Active Supine Ankle Pumps (DVT Prophylaxis & Calf Activation)",
            "Активный «насос стоп» лежа в ОРИТ для профилактики ТГВ и активации икр",
            "ICU (IMS 1) da tromboz profilaktikasi va boldir faollashuvi uchun faol toʻpiq nasosi",
            "Cue the awake ICU patient to pull both forefeet actively upward toward the shins, hold 2 seconds, and press downward smoothly for 15 repetitions every 1-2 hours while awake—working synergistically with sequential compression devices to prevent venous thromboembolism and prepare the calf pump for edge-of-bed dangling.",
            "Попросите контактного пациента активно тянуть носки на себя на 2 с и плавно опускать (15 повторений каждые 1-2 часа) в дополнение к пневмокомпрессии для профилактики ТГВ и подготовки венозной помпы к вертикализации.",
            "Hushyor bemorga har 1-2 soatda ikkala oyoq panjasini boldir tomon faol tortib 2 s tutish va pastga bosishni (15 marta) bajartiring — DVT profilaktikasi va karavot chetida oʻtirishga tayyorlaydi.",
            "ankle_foot", "circulation", "icu_ims1_bed", ["icu_bed"],
            "2", "15 pumps", "2 seconds", "Every 2 hours while awake",
            {"sets_min": 2, "sets_max": 2, "reps_min": 15, "reps_max": 15, "hold_min": 2, "hold_max": 2, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Progress to light elastic-band resisted ankle pumps once MRC >=4/5.", 1, {"safety": "moderate"}
        ),
        (
            "V1259_ICU_016",
            "ICU IMS-1 Active Isometric Quadriceps-and-Gluteal Bed Sets",
            "Изометрические сокращения квадрицепсов и ягодиц лежа в кровати ОРИТ",
            "ICU (IMS 1) da karavotda son va dumba mushaklarini faol izometrik taranglashtirish",
            "Place a small folded towel under the knees. Cue the awake patient to gently press the backs of the knees into the towel and squeeze buttocks simultaneously for 4 seconds while exhaling calmly (avoiding ventilator peak-pressure spikes from Valsalva), then relax 6 seconds across 2x8 reps. Monitor MAP and ventilator synchrony.",
            "Положите небольшой валик под колени. Попросите пациента мягко прижать подколенные ямки к валику и сжать ягодицы на 4 с на спокойном выдохе (избегая роста пикового давления на ИВЛ от Вальсальвы), затем 6 с расслабления (2x8).",
            "Tizzalar ostiga kichik sochiq qoʻying. Ventilyator bosimini oshiruvchi Valsalvasiz, sokin nafas chiqarishda tizza orqasini sochiqqa bosib dumbani 4 s qising va 6 s boʻshating (2x8). MAP va ventilyator sinxronligini kuzating.",
            "lower_extremity", "isometric", "icu_ims1_bed", ["towel", "icu_bed"],
            "2", "8 reps", "4 seconds", "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 8, "hold_min": 4, "hold_max": 5, "rpe_max": 11, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Advance to hook-lying partial bridging once hip/knee control strengthens.", 2, {"safety": "moderate"}
        ),
        (
            "V1259_ICU_017",
            "ICU IMS-1 Active Hook-Lying Partial Bed-Bridge (Pelvic Lift Prep)",
            "Частичный ягодичный мост лежа в кровати ОРИТ (подготовка к перемещению)",
            "ICU (IMS 1) da karavotda tizzalarni bukib qisman tos koʻtarish (koʻprik)",
            "With knees bent, feet planted flat on the ICU mattress, and clinician guarding abdominal/femoral lines, cue the patient to press heels downward and lift hips 5-10 cm off the sheet on exhalation, holding 2 seconds before lowering gently (1-2x6-8). Rebuilds gluteal power needed for bedpan use and standing transfers; stop for hypotension or ventilator distress.",
            "С согнутыми коленями и стопами на матрасе (при контроле линий) попросите пациента надавить пятками и приподнять таз на 5-10 см на выдохе с удержанием 2 с (1-2x6-8). Развивает силу ягодиц для вставания; прекратите при падении АД или десинхронизации ИВЛ.",
            "Tizzalarni bukib oyoqlarni matrasga qoʻygach (kateterlar nazoratda), nafas chiqarishda tovonlarga tayanib tosni 5-10 sm koʻtarib 2 s tuting va sekin tushiring (1-2x6-8). Turish va parvarish uchun dumba kuchini tiklaydi.",
            "hip_pelvis", "strength", "icu_ims1_bed", ["icu_bed"],
            "1-2", "6-8", "2 seconds", "1-2x/day",
            {"sets_min": 1, "sets_max": 2, "reps_min": 6, "reps_max": 8, "hold_min": 2, "hold_max": 3, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to full-height bridge and edge-of-bed transfer.", 3, {}
        ),
        (
            "V1259_ICU_018",
            "ICU IMS-1 Active Supine Bilateral Overhead-Wand Shoulder Elevation",
            "Активный подъем легкой палки вверх двумя руками лежа в ОРИТ (IMS 1)",
            "ICU (IMS 1) da chalqancha yotib yengil tayoqchani ikki qoʻlda yuqoriga koʻtarish",
            "Ensure subclavian/radial lines have ample slack. Have the awake ICU patient hold a light foam/plastic dowel with both hands at waist level and lift smoothly toward 90-120 degrees overhead while exhaling (avoiding neck strain or rib-line pulling), hold 2 seconds, and lower slowly (2x8). Preserves shoulder strength and chest-wall expansion.",
            "Обеспечьте свободный запас длины сосудистых катетеров. Пациент берет легкую палку обеими руками и на выдохе плавно поднимает до 90-120°, удерживая 2 с, затем медленно опускает (2x8). Сохраняет силу плеч и подвижность грудной клетки.",
            "Kateter simlari tortilmasligini taʼminlang. Bemor yengil tayoqchani ikki qoʻl bilan ushlab nafas chiqarishda 90-120° gacha silliq koʻtaradi, 2 s tutadi va sekin tushiradi (2x8).",
            "shoulder", "active_rom", "icu_ims1_bed", ["dowel", "icu_bed"],
            "2", "8", "2 seconds", "1-2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 8, "hold_min": 2, "hold_max": 2, "rpe_max": 11, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to seated upright overhead reaching at edge of bed.", 2, {}
        ),
        (
            "V1259_ICU_019",
            "ICU IMS-1 Active Supine Elbow Flexion & Soft-Sponge Grip Squeeze",
            "Активное сгибание локтей и сжатие мягкой губки лежа в ОРИТ (IMS 1)",
            "ICU (IMS 1) da yotgan holda tirsak bukish va yumshoq gubkani siqish mashqi",
            "Keeping wrist arterial lines neutral (use opposite unlined hand for full squeeze if needed), cue the patient to squeeze a soft therapy foam sponge for 3 seconds while bending the elbow toward the shoulder on smooth exhalation, then open fingers wide lowering slowly (2x10/arm). Directly combats ICU-acquired distal hand weakness (MRC scoring).",
            "Сохраняя нейтральность запястья с артериальным катетером, попросите пациента сжать мягкую губку на 3 с одновременно со сгибанием локтя к плечу на выдохе, затем широко раскрыть пальцы и опустить руку (2x10/рука). Борется с кистевой слабостью в ОРИТ.",
            "Arterial kateterli bilakni neytral asrab, bemor yumshoq gubkani 3 s siqib tirsakni yelka tomon bukadi, soʻng barmoqlarni keng ochib qoʻlni tushiradi (2x10/qoʻl). ICU qoʻl zaifligiga qarshi ishlaydi.",
            "upper_extremity", "strength", "icu_ims1_bed", ["foam_sponge", "icu_bed"],
            "2", "10/arm", "3 seconds", "2x/day",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "hold_min": 3, "hold_max": 3, "rpe_max": 11, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to light 0.5 kg wrist weights or elastic band once MRC >=4/5.", 2, {"safety": "moderate"}
        ),
        (
            "V1259_ICU_020",
            "ICU IMS-1 Active Bed-Rail Rolling Left-to-Right (Line-Guarded)",
            "Активный поворот со спины на бок с помощью поручня кровати в ОРИТ (IMS 1)",
            "ICU (IMS 1) da kateterlar himoyasida karavot tutqichidan ushlab yonboshga burilish",
            "Assign a clinician to manage ETT/ventilator circuit and central lines while therapist coaches the awake patient to bend the top knee, reach across with the upper arm to grasp the opposite raised bed rail, and roll actively onto their side on exhalation—pausing 5 seconds on each side before returning supine (3-4 rolls/side). Essential milestone before edge-of-bed sitting.",
            "При фиксации ЭТТ и линий медперсоналом обучите контактного пациента согнуть колено, потянуться противоположной рукой к поручню и активно повернуться на бок на выдохе, удерживая позу 5 с перед возвратом (3-4 раза/сторону). Ключевой этап перед посадкой.",
            "Xodimlar ETT va kateterlarni himoyalab turganida, hushyor bemor tizzasini bukib qarama-qarshi tutqichdan ushlab nafas chiqarishda faol yonboshga buriladi va 5 s tutib qaytadi (3-4/tomon). Karavot chetiga oʻtirishdan oldingi asosiy bosqich.",
            "trunk", "bed_mobility", "icu_ims1_bed", ["icu_bed"],
            "1", "3-4 rolls/side", "5 seconds", "1-2x/day",
            {"sets_min": 1, "sets_max": 1, "reps_min": 3, "reps_max": 4, "hold_min": 5, "hold_max": 5, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress directly to IMS-3 assisted edge-of-bed sitting dangle.", 3, {}
        ),
        (
            "V1259_ICU_021",
            "ICU IMS-1 Supine Active Trunk-Rotation & Bed-Scoot Repositioning",
            "Активное смещение таза и корпуса в кровати (подготовка к самостоятельному подъему)",
            "ICU (IMS 1) da karavotda tosni surish va faol gavda burish mashqi",
            "Coach the awake ICU patient to bend both knees, press gently through heels to shift hips 10 cm laterally, then shimmy upper shoulders to realign trunk without pulling IV tubing or dragging skin shear. Perform 3-4 controlled scoot cycles monitoring HR, MAP, and SpO2 >=88%.",
            "Обучите пациента согнуть оба колена, оттолкнуться пятками для сдвига таза на 10 см в сторону и аккуратно подтянуть плечи без натяжения катетеров и трения кожи (3-4 цикла) под контролем ЧСС, СрАД и SpO2 >=88%.",
            "Hushyor bemor tizzalarni bukib tovonlarga tayanib tosni 10 sm yonga suradi, soʻng yelkalarni kateterlarni tortmasdan moslaydi (3-4 sikl); puls, MAP va SpO2 >=88% nazorat qilinadi.",
            "trunk", "bed_mobility", "icu_ims1_bed", ["icu_bed"],
            "1", "3-4 scoots", None, "1-2x/day",
            {"sets_min": 1, "sets_max": 1, "reps_min": 3, "reps_max": 4, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Builds core-hip coordination for independent bed-edge exit.", 3, {}
        ),
        (
            "V1259_ICU_022",
            "ICU IMS-1 Active-Assisted Motorized In-Bed Leg Cycling (Awake/Ventilated)",
            "Активно-ассистированная прикроватная велоэргометрия в ОРИТ (в сознании на ИВЛ)",
            "ICU (IMS 1) da hushyor ventilyatsiyadagi bemorlar uchun yordamli karavot velotrenajyori",
            "Once awake and able to engage legs (MRC >=2-3/5, no femoral catheters): strap legs into bedside ergometer in active-assisted mode so the motor triggers smoothly whenever the patient's pedaling slows, targeting 15-20 minutes at Borg RPE 11-12 while monitoring continuous MAP, HR, SpO2, and ventilator pressures. Stop immediately for dyssynchrony or MAP drop >15%.",
            "Когда пациент в сознании (MRC >=2-3/5, нет бедренных катетеров): зафиксируйте ноги в прикроватном велоэргометре в активно-ассистированном режиме на 15-20 минут (RPE 11-12) под контролем СрАД, ЧСС, SpO2 и ИВЛ. Прекратите при десинхронизации или падении СрАД >15%.",
            "Hushyor bemorda (MRC >=2-3/5, son kateterisiz) oyoqlarni karavot ergometriga faol-yordamli rejimda mahkamlab 15-20 daqiqa (Borg RPE 11-12) ishlang; MAP, puls, SpO2 va ventilyatorni kuzating. MAP >15% tushsa darhol toʻxtating.",
            "lower_extremity", "in_bed_cycling", "icu_ims1_cycle", ["bedside_cycle_ergometer", "icu_bed"],
            "1", "15-20 min active-assisted", None, "1x/day in ICU",
            {"sets_min": 1, "sets_max": 1, "duration_min": 15, "duration_max": 20, "rpe_max": 12, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to active resistive cycling once patient drives >80% of revolutions independently.", 3, {"pmids": ["30043066", "36286256", "30113379"]}
        ),
        (
            "V1259_ICU_023",
            "ICU IMS-1 Active Resistive In-Bed Leg-Cycle Ergometry (Ventilated)",
            "Активная прикроватная велоэргометрия с сопротивлением на ИВЛ (IMS 1)",
            "ICU (IMS 1) da ventilyatsiyadagi bemorlarda karavotda faol qarshilikli velotrenajyor",
            "For stable awake ventilated patients demonstrating consistent active pedaling: set bedside cycle ergometer to light progressive resistance (levels 1-3) for 15-25 minutes (continuous or 3-min bouts with 1-min passive spin) targeting Borg RPE 12-13, SpO2 >=90%, and stable HR/MAP. Counters rapid ICU quadriceps cross-sectional atrophy.",
            "Для стабильных контактных пациентов на ИВЛ: установите легкое сопротивление (уровни 1-3) на 15-25 минут (непрерывно или блоками по 3 мин с 1 мин пассивного вращения) при RPE 12-13, SpO2 >=90% и стабильных СрАД/ЧСС.",
            "Barqaror hushyor ventilyatsiyadagi bemorlar uchun: karavot ergometrida 1-3 yengil qarshilik darajasida 15-25 daqiqa (uzluksiz yoki 3 daq faol / 1 daq passiv) Borg RPE 12-13 va SpO2 >=90% nazoratida ishlang.",
            "lower_extremity", "in_bed_cycling", "icu_ims1_cycle", ["bedside_cycle_ergometer", "icu_bed"],
            "1", "15-25 min resistive", None, "1x/day in ICU",
            {"sets_min": 1, "sets_max": 1, "duration_min": 15, "duration_max": 25, "rpe_max": 13, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Transition to upright chair and standing mobilization once IMS >=3.", 4, {"pmids": ["30043066", "36286256"]}
        ),
        (
            "V1259_ICU_024",
            "ICU IMS-1 Supine Ultra-Light Elastic-Band Upper-Limb Pull-Aparts",
            "Разведение ультралегкой ленты руками лежа в кровати ОРИТ (IMS 1)",
            "ICU (IMS 1) da karavotda chalqancha yotib juda yengil tasmani ikki tomonga kerish",
            "Verify IV/arterial lines are taped safely clear of band contact. Have the awake ICU patient hold an ultra-light yellow elastic band above the chest and gently widen hands 10-15 cm on smooth exhalation squeezing shoulder blades softly into the mattress, then return slowly (2x8-10). Rebuilds upper-body muscle mass early in ICU stay.",
            "Убедитесь, что лента не касается катетеров. Контактный пациент держит ультралегкую желтую ленту над грудью и на выдохе мягко разводит руки на 10-15 см, прижимая лопатки к матрасу (2x8-10). Безопасно запускает силовую активацию рук в ОРИТ.",
            "Tasma kateterlarga tegmasligini tekshiring. Hushyor bemor koʻkrak ustida juda yengil sariq tasmani ushlab nafas chiqarishda 10-15 sm yonlarga keradi va sekin qaytaradi (2x8-10).",
            "upper_extremity", "strength", "icu_ims1_bed", ["resistance_band", "icu_bed"],
            "2", "8-10", "1 second", "1x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 10, "hold_min": 1, "hold_max": 1, "rpe_max": 11, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to seated elastic-band rows at edge of bed.", 2, {}
        ),
    ]
    exercises.extend(_pack_icu(ims1_rows, icu_high))

    # 3. IMS 2-3: Passively Transferred Chair & Edge-of-Bed Static/Dynamic Sitting (12: ICU_025 .. ICU_036)
    ims23_rows = [
        (
            "V1259_ICU_025",
            "ICU IMS-2 Ceiling-Lift Sling Transfer to Cardiac Reclining Chair",
            "Пассивный перевод потолочным подъемником в кардиологическое кресло в ОРИТ (IMS 2)",
            "ICU (IMS 2) da shift koʻtargichi bilan reabilitatsiya kreslosiga passiv oʻtkazish",
            "For ICU patients unable to bear weight or actively sit yet physiologically stable for out-of-bed verticalization (IMS 2): 3-person team secures airway/lines and uses a ceiling hoist sling to transfer patient smoothly into a supportive cardiac reclining chair for 30-60 minutes upright sitting. Monitor MAP, HR, SpO2, and alertness continuously; return to bed immediately for hypotension.",
            "Для стабильных пациентов ОРИТ, не способных сидеть самостоятельно (IMS 2): команда из 3 специалистов при защите дыхательных путей и линий переводит пациента потолочным подъемником в поддерживающее кресло на 30-60 минут под контролем СрАД, ЧСС и SpO2.",
            "Mustaqil oʻtira olmaydigan, ammo barqaror ICU bemorlari uchun (IMS 2): 3 kishilik jamoa nafas yoʻli va kateterlarni himoyalab shift koʻtargichi bilan bemorni kresloga 30-60 daqiqa tik oʻtirishga oʻtkazadi. MAP, puls va SpO2 doimiy kuzatiladi.",
            "cardiopulmonary", "verticalization", "icu_ims2_chair", ["ceiling_hoist", "cardiac_chair"],
            "1", "30-60 min chair sit", "30-60 min", "1-2x/day in ICU",
            {"sets_min": 1, "sets_max": 1, "duration_min": 30, "duration_max": 60, "rpe_max": 11, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to IMS-3 active assisted edge-of-bed sitting once trunk control awakens.", 3, {}
        ),
        (
            "V1259_ICU_026",
            "ICU IMS-3 Two-Clinician Assisted Supine-to-Edge-of-Bed Dangle",
            "Ассистированный переход на край кровати с двумя специалистами в ОРИТ (IMS 3)",
            "ICU (IMS 3) da ikki mutaxassis yordamida karavot chetiga oʻtirish (dangle)",
            "Core IMS-3 milestone: verify physiological readiness (MAP >=65, stable FiO2 <=0.60, RASS -1 to +1). One clinician guards ETT/lines and assists trunk from behind/side while second guides legs smoothly off the mattress onto a firm footstool. Hold upright 3-10 minutes checking orthostatic MAP/HR/SpO2 at 1 and 3 minutes; lay back immediately for MAP <60 or presyncope.",
            "Ключевой этап IMS-3: проверьте физиологический допуск (СрАД >=65, FiO2 <=0.60, RASS -1..+1). Один специалист страхует ЭТТ/линии и корпус, второй спускает ноги на подставку. Удерживайте 3-10 минут с контролем СрАД/ЧСС/SpO2 на 1-й и 3-й мин.",
            "Asosiy IMS-3 bosqichi: fiziologik xavfsizlikni tekshiring (MAP >=65, FiO2 <=0.60, RASS -1..+1). Bir mutaxassis ETT/kateter va gavdani himoyalaydi, ikkinchisi oyoqlarni taglikka tushiradi. 3-10 daqiqa ushlab 1 va 3-daqiqada MAP/puls/SpO2 ni tekshiring.",
            "trunk", "sitting_balance", "icu_ims3_eob", ["icu_bed", "footstool"],
            "1", "3-10 min EOB sit", "3-10 min", "1-2x/day in ICU",
            {"sets_min": 1, "sets_max": 1, "duration_min": 3, "duration_max": 10, "rpe_max": 12, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Advance to unsupported edge-of-bed static sitting balance.", 4, {}
        ),
        (
            "V1259_ICU_027",
            "ICU IMS-3 Edge-of-Bed Static Upright Sitting Postural Alignment Hold",
            "Статическое удержание вертикальной посадки на краю кровати в ОРИТ (IMS 3)",
            "ICU (IMS 3) da karavot chetida tik qomatni statik ushlab oʻtirish",
            "Seated at edge of bed with feet planted firmly on floor/stool and therapist guarding closely, cue patient to lengthen spine tall, stack ribs over pelvis, and gradually reduce hand support from bilateral prop -> one hand -> hands on thighs for 30-to-120-second holds while breathing steadily. Stop for trunk fatigue, SpO2 <88%, or orthostatic drop.",
            "Сидя на краю кровати с надежной опорой стоп и страховкой физиотерапевта, выпрямите спину и постепенно уменьшайте опору руками (две руки -> одна рука -> руки на бедрах) по 30-120 с при ровном дыхании. Прекратите при утомлении корпуса или SpO2 <88%.",
            "Oyoqlar polga/taglikka mahkam qoʻyilgan holda karavot chetida fizioterapevt himoyasida umurtqani tiklab, qoʻl tayanchini asta kamaytirib (ikki qoʻl -> bir qoʻl -> qoʻllar sonda) 30-120 soniya erkin nafas olib oʻtiring. SpO2 <88% da toʻxtating.",
            "trunk", "sitting_balance", "icu_ims3_eob", ["icu_bed"],
            "2-3", "30-120s holds", "30-120 seconds", "1-2x/day in ICU",
            {"sets_min": 2, "sets_max": 3, "hold_min": 30, "hold_max": 120, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to dynamic anterior-posterior and lateral trunk weight-shifts.", 4, {}
        ),
        (
            "V1259_ICU_028",
            "ICU IMS-3 Edge-of-Bed Anterior-Posterior Trunk Weight-Shifts",
            "Переносы веса корпуса вперед-назад сидя на краю кровати в ОРИТ (IMS 3)",
            "ICU (IMS 3) da karavot chetida oʻtirib gavda vaznini oldinga-orqaga koʻchirish",
            "With feet flat and clinician guarding at knees/shoulders, coach patient to lean nose-over-toes smoothly forward on exhale (rehearsing the sit-to-stand weight-shift pattern without lifting off the bed) then control upright return to tall midline across 8-10 slow reps. Builds anterior-posterior core stability essential for IMS-4 standing.",
            "Сидя со стопами на полу при страховке специалиста, на выдохе плавно подайте корпус вперед («нос над носками» — отработка фазы вставания без отрыва таза) и вернитесь в прямую посадку (8-10 повторений). Готовит к вставанию IMS-4.",
            "Oyoqlar polda, mutaxassis himoyasida nafas chiqarib gavdani oldinga («burun oyoq uchi ustida» — turish tayyorgarligi) silliq eging va tik holatga qaytaring (8-10 marta). IMS-4 tik turishga tayyorlaydi.",
            "trunk", "sitting_balance", "icu_ims3_eob", ["icu_bed"],
            "2", "8-10", "2 seconds", "1-2x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 10, "hold_min": 2, "hold_max": 2, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Advance to assisted sit-to-stand once anterior shift is smooth and balanced.", 4, {}
        ),
        (
            "V1259_ICU_029",
            "ICU IMS-3 Edge-of-Bed Dynamic Lateral-Reach Sitting Balance",
            "Динамическое боковое дотягивание сидя на краю кровати в ОРИТ (IMS 3)",
            "ICU (IMS 3) da karavot chetida oʻtirib yon tomonga choʻzilish dinamik muvozanati",
            "Seated upright on the bed edge with therapist guarding closely and lines clear, cue the patient to shift weight onto one buttock reaching 10-15 cm laterally toward the therapist's hand on exhale, then engage lateral obliques to return squarely upright (6-8 reps/side). Rebuilds righting reactions impaired by prolonged critical illness.",
            "Сидя на краю кровати под страховкой физиотерапевта, переносите вес на одну ягодицу, дотягиваясь рукой на 10-15 см в сторону к ладони специалиста на выдохе, затем возвращайтесь в центр (6-8/сторону). Восстанавливает реакции равновесия туловища.",
            "Fizioterapevt himoyasida karavot chetida oʻtirib vaznni bir dumbaga koʻchiring va nafas chiqarishda 10-15 sm yon tomonga choʻzilib markazga qayting (6-8/tomon). Gavda muvozanat reaksiyalarini tiklaydi.",
            "trunk", "sitting_balance", "icu_ims3_eob", ["icu_bed"],
            "2", "6-8/side", None, "1x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 6, "reps_max": 8, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Increase reach distance gradually while maintaining both feet firmly planted.", 4, {}
        ),
        (
            "V1259_ICU_030",
            "ICU IMS-3 Edge-of-Bed Gravity-Resisted Seated Knee Extensions",
            "Активное разгибание коленей против силы тяжести сидя на краю кровати в ОРИТ",
            "ICU (IMS 3) da karavot chetida oʻtirib tortishish kuchiga qarshi tizza yozish",
            "While seated upright on the ICU bed edge (guarded by clinician), cue patient to straighten one knee smoothly against gravity on exhalation, pause 2 seconds activating quadriceps fully, and lower slowly over 3 seconds alternating legs (2x8/side). Directly prepares anti-gravity quadriceps strength required to stand safely.",
            "Сидя на краю кровати под страховкой клинициста, на выдохе плавно выпрямляйте одно колено против силы тяжести, удерживая 2 с, и медленно опускайте за 3 с, чередуя ноги (2x8/сторону). Напрямую готовит квадрицепсы к вставанию.",
            "Klinitsist himoyasida karavot chetida oʻtirib nafas chiqarishda bir tizzani tortishish kuchiga qarshi toʻgʻrilang, 2 s tuting va 3 s da tushiring, oyoqlarni navbatlang (2x8/tomon).",
            "lower_extremity", "strength", "icu_ims3_eob", ["icu_bed"],
            "2", "8/side", "2 seconds", "1-2x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 8, "hold_min": 2, "hold_max": 2, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to light 0.5-1 kg ankle cuff or IMS-4 assisted sit-to-stand.", 4, {}
        ),
        (
            "V1259_ICU_031",
            "ICU IMS-3 Edge-of-Bed Alternating Seated Hip-Flexion Marching",
            "Поочередный марш ногами сидя на краю кровати в ОРИТ (IMS 3)",
            "ICU (IMS 3) da karavot chetida oʻtirib tizzalarni navbatma-navbat koʻtarish",
            "Seated upright at the bed edge with hands resting lightly on the mattress for stability and therapist guarding front/side, lift right knee 5-10 cm off the stool/floor on exhale, lower softly, then lift left knee (2x8-10/leg) while monitoring HR, MAP, and SpO2 >=88%. Trains hip-flexor endurance and single-hip balance shift.",
            "Сидя на краю кровати с легкой опорой кистей о матрас, на выдохе поочередно поднимайте колени на 5-10 см (2x8-10/нога) под контролем ЧСС, СрАД и SpO2 >=88%. Тренирует сгибатели бедра и баланс сидя.",
            "Qoʻllarni matrasga yengil tayab karavot chetida oʻtirib nafas chiqarishda tizzalarni navbat bilan 5-10 sm koʻtarib tushiring (2x8-10/oyoq); puls, MAP va SpO2 >=88% nazorat qilinadi.",
            "hip_pelvis", "strength_endurance", "icu_ims3_eob", ["icu_bed"],
            "2", "8-10/side", None, "1-2x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 10, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Transition to standing marching at bedside once IMS-4 standing is achieved.", 4, {}
        ),
        (
            "V1259_ICU_032",
            "ICU IMS-3 Edge-of-Bed Functional Arm-Elevation & Object-Reach Drill",
            "Функциональное дотягивание руками к предмету сидя на краю кровати в ОРИТ",
            "ICU (IMS 3) da karavot chetida oʻtirib buyumga qoʻl uzatish funksional mashqi",
            "With IV lines guarded and feet firmly supported, hold a lightweight foam cup or ball at chest level and coach the patient to reach forward and slightly upward to tap the therapist's hand on exhale, alternating arms (2x6-8/arm). Integrates dynamic sitting balance with upper-limb ADL initiation.",
            "При защите катетеров и опоре стоп попросите пациента дотягиваться легким стаканчиком/мячом вперед и чуть вверх к ладони физиотерапевта на выдохе (2x6-8/рука). Объединяет динамический баланс сидя и ранние бытовые навыки.",
            "Kateterlar himoyasida va oyoqlar tayanchda ekanida, bemor yengil stakan yoki koptok bilan nafas chiqarishda oldinga va yuqoriga fizioterapevt qoʻliga yetib tegadi (2x6-8/qoʻl).",
            "upper_extremity", "functional_balance", "icu_ims3_eob", ["foam_ball", "icu_bed"],
            "2", "6-8/arm", None, "1x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 6, "reps_max": 8, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Integrate early self-grooming (face wipe, combing) at bedside.", 4, {}
        ),
        (
            "V1259_ICU_033",
            "ICU IMS-3 Edge-of-Bed Upright Deep Breathing & Unsupported Cough Clearance",
            "Глубокое дыхание и тренировка кашля сидя на краю кровати в ОРИТ",
            "ICU (IMS 3) da karavot chetida tik oʻtirib chuqur nafas va balgʻam tozalash",
            "Sitting upright on the bed edge maximizes diaphragmatic descent and basal lung aeration far more than supine bedrest: cue 4-5 deep thoracic-expansion breaths (3-second peak hold) followed by 2 controlled huffs or strong voluntary coughs (with tracheal suction ready if intubated/tracheostomized) across 2 cycles. Monitor SpO2 >=90%.",
            "Посадка на краю кровати резко улучшает аэрацию базальных отделов легких: выполните 4-5 глубоких вдохов с задержкой 3 с, затем 2 контролируемых хаффа или кашля (при наличии санации для трахеостомы/ЭТТ) в 2 цикла при контроле SpO2 >=90%.",
            "Karavot chetida tik oʻtirish oʻpka pastki qismlari shamollatilishini keskin oshiradi: 3 s ushlab turish bilan 4-5 chuqur nafas, soʻng 2 nazoratli xaff yoki yoʻtal (zarur boʻlsa sanatsiya tayyor) — 2 sikl, SpO2 >=90%.",
            "thorax", "airway_clearance", "icu_ims3_resp", ["icu_bed", "tissues"],
            "2 cycles", "5 breaths + 2 huffs", "3 seconds", "1-2x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 5, "reps_max": 5, "hold_min": 3, "hold_max": 3, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Supports spontaneous breathing trial readiness and extubation success.", 4, {}
        ),
        (
            "V1259_ICU_034",
            "ICU Bedside Reclining-Chair Seated Elastic-Band Ankle & Quad Exercise",
            "Упражнения с легкой лентой для стоп и бедер в прикроватном кресле ОРИТ",
            "ICU kreslosida oʻtirib yengil tasma bilan toʻpiq va son mushaklarini mashq qilish",
            "While sitting out of bed in a supportive ICU cardiac chair (IMS 2-3), loop an ultra-light elastic band around one forefoot for 10 smooth plantarflexion presses followed by 8 controlled knee extensions per leg, exhaling steadily without Valsalva and checking vital signs between legs. Converts passive chair time into active strength preservation.",
            "Во время пребывания в прикроватном кресле ОРИТ (IMS 2-3) выполните с ультралегкой лентой 10 подошвенных сгибаний стопы и 8 разгибаний колена на каждую ногу с ровным выдохом без Вальсальвы. Превращает сидение в кресле в активную реабилитацию.",
            "ICU kreslosida oʻtirgan vaqtda (IMS 2-3) juda yengil tasma bilan Valsalvasiz har oyoqda 10 marta oyoq panja bosish va 8 marta tizza yozishni bajaring, oyoqlar orasida koʻrsatkichlarni tekshiring.",
            "lower_extremity", "strength", "icu_ims2_chair", ["resistance_band", "cardiac_chair"],
            "2", "8-10/side", None, "1x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 10, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress band tension once transferred to step-down ward.", 3, {"safety": "moderate"}
        ),
        (
            "V1259_ICU_035",
            "ICU IMS-3 Edge-of-Bed Cross-Midline Contralateral Reach Rotation",
            "Перекрестное дотягивание с мягкой ротацией туловища сидя на краю кровати (IMS 3)",
            "ICU (IMS 3) da karavot chetida oʻtirib oʻrta chiziqdan qarama-qarshi tomonga choʻzilish",
            "Seated at bed edge with clinician guarding anteriorly and vascular lines slack, coach patient to reach right hand gently across midline toward a target held beside left hip/knee on exhale, rotating upper trunk softly and returning tall (5-6 reps/side). Rebuilds oblique trunk control needed for independent dressing and bed transfers.",
            "Сидя на краю кровати при страховке спереди, потянитесь правой рукой по диагонали через среднюю линию к цели у левого колена на выдохе с мягкой ротацией корпуса и вернитесь прямо (5-6/сторону). Восстанавливает ротационный контроль туловища.",
            "Oldindan himoya bilan karavot chetida oʻtirib, nafas chiqarishda oʻng qoʻlni oʻrta chiziqdan chap tizza yonidagi nishonga yengil gavda burilishi bilan choʻzing va tik qayting (5-6/tomon).",
            "trunk", "sitting_balance", "icu_ims3_eob", ["icu_bed"],
            "2", "5-6/side", None, "1x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 5, "reps_max": 6, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to standing functional transfers once upright trunk control stabilizes.", 4, {}
        ),
        (
            "V1259_ICU_036",
            "ICU IMS-3 Upright Edge-of-Bed Delirium-Reorientation & Visual-Tracking Sit",
            "Вертикальная посадка на краю кровати с когнитивной реориентацией и профилактикой делирия",
            "ICU (IMS 3) da karavot chetida tik oʻtirib deliriy profilaktikasi va koʻz kuzatuvi",
            "Per SCCM PADIS ABCDEF bundle: put patient's eyeglasses and hearing aids on, open blinds to natural daylight, sit upright at bed edge (guarded), and engage 5 minutes of calm orientation dialogue (date, location, family photos) paired with slow visual scanning left-right. Upright posture plus sensory orientation sharply reduces ICU delirium duration.",
            "По протоколу SCCM PADIS ABCDEF: наденьте очки и слуховой аппарат пациента, откройте шторы для дневного света и проведите 5 минут спокойной реориентации (дата, место, фото семьи) и плавного слежения глазами сидя на краю кровати. Сокращает длительность делирия.",
            "SCCM PADIS ABCDEF boʻyicha: bemorning koʻzoynak va eshitish apparatini taqing, deraza pardasini oching va karavot chetida tik oʻtirib 5 daqiqa sana, joy va oila suratlari bilan tinch reorientatsiya hamda koʻz kuzatuvi bajaring.",
            "multisystem", "delirium_orientation", "icu_ims3_eob", ["icu_bed"],
            "1", "5-10 min upright", "5-10 min", "1-2x/day in ICU",
            {"sets_min": 1, "sets_max": 1, "duration_min": 5, "duration_max": 10, "rpe_max": 11, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Continue daily ABCDEF bundle until ICU discharge and CAM-ICU negative.", 3, {"safety": "moderate"}
        ),
    ]
    exercises.extend(_pack_icu(ims23_rows, icu_high))

    # 4. IMS 4-5: Tilt-Table Standing & Supported Static Standing/Pivot (10: ICU_037 .. ICU_046)
    ims45_rows = [
        (
            "V1259_ICU_037",
            "ICU IMS-4 Progressive Tilt-Table Verticalization (30 to 70 Degrees)",
            "Постепенная вертикализация на столе-вертикализаторе 30–70° в ОРИТ (IMS 4)",
            "ICU (IMS 4) da tilt-stolda 30 dan 70 darajagacha bosqichma-bosqich vertikalizatsiya",
            "For profound ICU-AW (MRC <3/5) or severe orthostasis unable to stand actively: strap knees, pelvis, and chest securely onto a motorized ICU tilt-table with dedicated airway/line guard. Elevate smoothly from 30° -> 45° -> 60° -> 70° pausing 3 minutes at each angle to verify MAP >=65, HR <130, and SpO2 >=88% (total 15-20 min). Lower immediately for presyncope or MAP drop >=20 mmHg.",
            "При выраженной ПИТ-слабости (MRC <3/5) или тяжелом ортостазе: надежно зафиксируйте колени, таз и грудь на столе-вертикализаторе при контроле ЭТТ/линий. Постепенно поднимайте 30° -> 45° -> 60° -> 70° с паузами по 3 мин (всего 15-20 мин), контролируя СрАД >=65 и SpO2 >=88%.",
            "Ogʻir ICU zaifligida (MRC <3/5) tizza, tos va koʻkrakni motorli tilt-stolga mahkamlab, ETT va kateterlar himoyasida 30° -> 45° -> 60° -> 70° gacha har burchakda 3 daqiqa MAP >=65, puls <130 va SpO2 >=88% ni tekshirib koʻtaring (15-20 daq). MAP >=20 mmHg tushsa darhol tushiring.",
            "cardiopulmonary", "verticalization", "icu_ims4_tilt", ["tilt_table"],
            "1", "15-20 min graded", "3-5 min/angle", "1x/day in ICU",
            {"sets_min": 1, "sets_max": 1, "duration_min": 15, "duration_max": 20, "rpe_max": 12, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Transition to active standing-frame or high-walker standing once 70° x 15 min is normotensive.", 4, {}
        ),
        (
            "V1259_ICU_038",
            "ICU IMS-4 Tilt-Table Standing With Simultaneous Active Ankle-Pump Conditioning",
            "Вертикализация на тилт-столе с активными движениями стоп и коленей в ОРИТ",
            "ICU (IMS 4) da tilt-stolda turib bir vaqtda faol toʻpiq nasosi mashqi",
            "Once stabilized at 50-70 degrees on the ICU tilt-table (chest and pelvic straps snug, knee strap slightly eased for awake MRC >=3/5 patients), cue rhythmic active calf raises/ankle presses against the footboard (3x10) to stimulate lower-limb venous return, prevent orthostatic hypotension, and load antigravity bones/muscles safely.",
            "При стабильной вертикализации 50-70° на тилт-столе попросите контактного пациента (MRC >=3/5) выполнять ритмичные активные нажатия стопами на подножку (3x10) для стимуляции венозного возврата, профилактики гипотензии и осевой нагрузки на мышцы ног.",
            "Tilt-stolda 50-70° da barqaror turgach, hushyor bemor (MRC >=3/5) taglikka qarshi ritmik faol oyoq panja bosishini (3x10) bajaradi — bu venoz qaytishni kuchaytirib ortostatik gipotenziyaning oldini oladi.",
            "lower_extremity", "verticalization_active", "icu_ims4_tilt", ["tilt_table"],
            "3", "10 presses", "2 seconds", "1x/day in ICU",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 10, "hold_min": 2, "hold_max": 2, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Advance to Sara-Plus or high-wheeled frame standing.", 4, {}
        ),
        (
            "V1259_ICU_039",
            "ICU IMS-4 High-Wheeled-Frame Assisted Sit-to-Stand Transfer",
            "Ассистированное вставание с высокими ходунками с опорой предплечий в ОРИТ (IMS 4)",
            "ICU (IMS 4) da baland gʻildirakli rom yordamida stul/karavotdan turish",
            "Position a locked high forearm-gutter wheeled ICU walker in front of the bed edge, raise bed height slightly to reduce knee torque, and guard ETT/lines with 2 staff. Cue patient to rest forearms in gutters, lean nose-over-toes, and exhale driving upright into standing for 30-60 seconds checking MAP, HR, SpO2, and knee stability before sitting smoothly.",
            "Заблокируйте высокие ходунки с опорой под предплечья у края приподнятой кровати (2 специалиста страхуют линии и корпус). Пациент опирается предплечьями, подается вперед и на выдохе встает на 30-60 с под контролем СрАД, ЧСС, SpO2 и устойчивости коленей.",
            "Biroz koʻtarilgan karavot cheti oldida bilak tayanchli baland ICU yurish romini qulflang (2 xodim himoyasida). Bemor bilaklarini tayab oldinga egilib nafas chiqarishda 30-60 soniya tik turadi; MAP, puls, SpO2 va tizza barqarorligi tekshiriladi.",
            "lower_extremity", "standing_transfer", "icu_ims4_stand", ["high_gutter_frame", "icu_bed"],
            "2-3", "30-60s stand", "30-60 seconds", "1-2x/day in ICU",
            {"sets_min": 2, "sets_max": 3, "hold_min": 30, "hold_max": 60, "rpe_max": 12, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to IMS-5 bed-to-chair transfer and IMS-6 bedside marching.", 5, {}
        ),
        (
            "V1259_ICU_040",
            "ICU IMS-4 Hydraulic Standing-Aid (Sara-Plus) Assisted Standing Tolerance",
            "Тренировка стояния с гидравлическим подъемником-вертикализатором (Sara-Plus) в ОРИТ",
            "ICU (IMS 4) da gidravlik tiklovchi (Sara-Plus) yordamida tik turishga chidamlilik",
            "For profoundly weak yet awake ICU patients (MRC 3/5) needing knee-block support: fit thoracic sling snugly around upper back, position shins comfortably against padded knee-blocks, and raise smoothly via powered lift into upright standing for 2-5 minutes while monitoring vitals and encouraging active quadriceps-gluteal co-contraction.",
            "Для ослабленных контактных пациентов (MRC 3/5), нуждающихся в упоре коленей: зафиксируйте грудной строп и голени на мягком упоре подъемника Sara-Plus, плавно поднимите в стойку на 2-5 минут с активным включением мышц ног и контролем витальных показателей.",
            "Tizza tayanchiga muhtoj zaif hushyor ICU bemorlari uchun (MRC 3/5): koʻkrak tasmasini va boldirlarni yumshoq tayanchga joylab, Sara-Plus koʻtargichi bilan 2-5 daqiqa tik holatga chiqaring, faol son-dumba qisqarishini ragʻbatlantiring va koʻrsatkichlarni kuzating.",
            "lower_extremity", "standing_transfer", "icu_ims4_stand", ["sara_plus_lift"],
            "1-2", "2-5 min stand", "2-5 min", "1-2x/day in ICU",
            {"sets_min": 1, "sets_max": 2, "duration_min": 2, "duration_max": 5, "rpe_max": 12, "rest_seconds": 120, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Transition to active non-mechanical standing behind high frame once knee lock is independent.", 4, {}
        ),
        (
            "V1259_ICU_041",
            "ICU IMS-4 Bedside Static Weight-Bearing Standing 60-Second Endurance",
            "Статическое стояние у кровати с опорой на 60 секунд в ОРИТ (IMS 4)",
            "ICU (IMS 4) da karavot yonida tayanch bilan 60 soniya statik tik turish chidamliligi",
            "Standing tall holding a locked rolling walker or high frame with clinician standing immediately behind with gait belt and chair positioned cleanly behind legs: maintain tall symmetrical weight-bearing through both heels for 60-90 seconds taking calm deep breaths while staff tracks SpO2 >=90%, HR, and absence of knee buckling.",
            "Стоя прямо с опорой на заблокированные ходунки (страховочный пояс у физиотерапевта, кресло сразу сзади): удерживайте симметричную опору на обе стопы 60-90 с со спокойным глубоким дыханием под контролем SpO2 >=90%, ЧСС и устойчивости коленей.",
            "Qulflangan yurish romini ushlab (fizioterapevt kamari va orqada kreslo tayyor) ikkala tovonga teng tayanib 60-90 soniya tinch chuqur nafas olib turing; SpO2 >=90%, puls va tizza barqarorligi nazorat qilinadi.",
            "lower_extremity", "standing_balance", "icu_ims4_stand", ["walker", "gait_belt"],
            "2-3", "60-90s stand", "60-90 seconds", "1-2x/day in ICU",
            {"sets_min": 2, "sets_max": 3, "hold_min": 60, "hold_max": 90, "rpe_max": 12, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to dynamic weight-shifts and bedside marching.", 5, {}
        ),
        (
            "V1259_ICU_042",
            "ICU IMS-4 Standing Bilateral Weight-Shifts Side-to-Side Holding Frame",
            "Боковые переносы веса тела стоя с опорой на ходунки в ОРИТ (IMS 4)",
            "ICU (IMS 4) da romdan ushlab tik turib vaznni oʻng-chap oyoqqa navbatlab koʻchirish",
            "Standing upright with gait belt and high walker locked: coach the patient to smoothly transfer 70-80% of bodyweight onto the right leg (unweighting left heel slightly without dropping left hip), pause 3 seconds breathing evenly, then shift calmly onto the left leg (2x6-8 shifts/side). Prepares single-limb stance essential for IMS-6 marching and walking.",
            "Стоя с поясом и заблокированными ходунками: плавно перенесите 70-80% веса на правую ногу (слегка разгрузив левую пятку без проседания таза), удержите 3 с и перенесите вес влево (2x6-8/сторону). Готовит опору на одну ногу для ходьбы.",
            "Qulflangan rom va kamar himoyasida vaznning 70-80% ini oʻng oyoqqa oʻtkazing (chap tovon yengillashsin, tos tushmasin), 3 s tuting va chap oyoqqa oʻtkazing (2x6-8/tomon). Bir oyoq tayanchi va yurishga tayyorlaydi.",
            "lower_extremity", "standing_balance", "icu_ims4_stand", ["walker", "gait_belt"],
            "2", "6-8/side", "3 seconds", "1-2x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 6, "reps_max": 8, "hold_min": 3, "hold_max": 3, "rpe_max": 12, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Advance to IMS-6 bedside marching in place.", 5, {}
        ),
        (
            "V1259_ICU_043",
            "ICU IMS-4 Standing Single-Leg Mini-Unweighting Stepping Prep",
            "Подготовка к шагу: попеременное отрывание пяток стоя у кровати в ОРИТ",
            "ICU (IMS 4) da qadamga tayyorgarlik: karavot yonida tovonlarni navbatlab koʻtarish",
            "Holding a locked bedside walker with clinician guarding, shift weight cleanly onto the stance foot and lift the opposite heel 2-3 cm (toes stay lightly in contact with floor) holding 2 seconds before switching legs (2x8/side). Builds safe dynamic hip-abductor control prior to lifting full foot off the ground.",
            "Держась за заблокированные ходунки со страховкой, перенесите вес на опорную ногу и приподнимите противоположную пятку на 2-3 см (носок остается на полу) на 2 с, чередуя ноги (2x8/сторону). Формирует контроль таза перед полным шагом.",
            "Qulflangan romdan ushlab vaznni tayanch oyoqqa oʻtkazing va qarama-qarshi tovonni 2-3 sm koʻtaring (oyoq uchi polda qolsin), 2 s tutib oyoqlarni almashtiring (2x8/tomon).",
            "lower_extremity", "standing_balance", "icu_ims4_stand", ["walker", "gait_belt"],
            "2", "8/side", "2 seconds", "1-2x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 8, "hold_min": 2, "hold_max": 2, "rpe_max": 12, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress directly to IMS-6 marching in place.", 5, {}
        ),
        (
            "V1259_ICU_044",
            "ICU IMS-5 Active Step-Pivot Transfer Bed-to-Chair (Minimal-Moderate Assist)",
            "Активный перенос шагом-поворотом с кровати в кресло в ОРИТ (IMS 5)",
            "ICU (IMS 5) da karavotdan kresloga faol qadam-burilish bilan oʻtish",
            "Core IMS-5 milestone: place locked ICU reclining chair at 45-90 degrees beside the bed with lines routed cleanly on the pivot side. With gait belt and clinician guarding, stand tall from bed edge, take 2-3 controlled small pivot steps turning until backs of legs feel the chair seat, reach back for armrests, and sit smoothly on exhale. Verify post-transfer vitals.",
            "Ключевой этап IMS-5: поставьте заблокированное кресло под углом 45-90° к кровати, безопасно уложив линии. С поясом и страховкой встаньте с края кровати, сделайте 2-3 мелких поворотных шага до касания кресла голенями и плавно сядьте на выдохе. Проверьте витальные показатели.",
            "Asosiy IMS-5 bosqichi: qulflangan kresloni karavot yoniga 45-90° burchakda qoʻyib kateterlarni burilish tomoniga xavfsiz joylang. Kamar himoyasida turing, 2-3 mayda qadam bilan burilib boldir kresloga tekkach nafas chiqarib sekin oʻtiring.",
            "lower_extremity", "functional_transfer", "icu_ims5_transfer", ["icu_bed", "cardiac_chair", "gait_belt"],
            "1-2", "Bed <-> Chair transfer", None, "1-2x/day in ICU",
            {"sets_min": 1, "sets_max": 2, "reps_min": 2, "reps_max": 4, "rpe_max": 12, "rest_seconds": 120, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Advance to IMS-6 marching in place and IMS-7 assisted ambulation.", 5, {}
        ),
        (
            "V1259_ICU_045",
            "ICU IMS-4/5 Standing Supported Bilateral Heel Raises Holding Walker",
            "Подъемы на носки стоя с опорой на ходунки в ОРИТ (укрепление икр и венозный возврат)",
            "ICU (IMS 4-5) da yurish romidan ushlab tik turib ikki tovonni koʻtarish",
            "While standing securely behind a locked walker with therapist guarding behind via gait belt, cue the patient to rise gently onto the balls of both feet on exhalation, pause 1 second activating calf venous return, and lower slowly (1-2x6-8). Counteracts orthostatic blood pooling during early upright sessions; stop for dizziness or SpO2 <90%.",
            "Стоя за заблокированными ходунками со страховкой поясом, на выдохе плавно поднимитесь на носки, задержитесь на 1 с для стимуляции венозного возврата и медленно опуститесь (1-2x6-8). Противодействует ортостатическому застою крови.",
            "Qulflangan yurish romi orqasida kamar himoyasida nafas chiqarishda ikkala oyoq uchiga koʻtariling, venoz qaytish uchun 1 s tuting va sekin tushing (1-2x6-8). Bosh aylanishi yoki SpO2 <90% da toʻxtating.",
            "ankle_foot", "strength", "icu_ims4_stand", ["walker", "gait_belt"],
            "1-2", "6-8", "1 second", "1x/day in ICU",
            {"sets_min": 1, "sets_max": 2, "reps_min": 6, "reps_max": 8, "hold_min": 1, "hold_max": 1, "rpe_max": 12, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to 2x10 before ICU discharge to step-down ward.", 5, {}
        ),
        (
            "V1259_ICU_046",
            "ICU IMS-4/5 Standing Tall-Posture Basal Lung-Expansion Deep Breathing",
            "Глубокое базальное дыхание в вертикальной стойке у кровати в ОРИТ",
            "ICU (IMS 4-5) da karavot yonida tik turib pastki oʻpka kengaytirish chuqur nafasi",
            "Standing upright maximizes lung volume, functional residual capacity, and posterior-basal alveolar recruitment far beyond supine/sitting: holding a locked walker safely with clinician guard, execute 4-5 unhurried deep nasal inhalations (3-second peak hold) and soft pursed-lip exhalations verifying SpO2 rise and calm HR before returning to chair.",
            "Вертикальное стояние максимально раскрывает заднебазальные отделы легких и ФОЕ: надежно держась за ходунки со страховкой, выполните 4-5 спокойных глубоких вдохов носом (пауза 3 с) и мягких выдохов через губы, отслеживая рост SpO2.",
            "Tik turish oʻpka hajmi va orqa-pastki alveolalar ochilishini eng yuqori darajaga yetkazadi: qulflangan romdan ushlab 3 s pauza bilan 4-5 chuqur burun nafasi va yumshoq lab orqali chiqarishni bajaring, SpO2 oʻsishini kuzating.",
            "thorax", "respiratory", "icu_ims4_stand", ["walker", "pulse_oximeter"],
            "1-2", "4-5 deep breaths", "3 seconds", "1-2x/day in ICU",
            {"sets_min": 1, "sets_max": 2, "reps_min": 4, "reps_max": 5, "hold_min": 3, "hold_max": 3, "rpe_max": 11, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Integrate seamlessly into every early standing and post-extubation session.", 4, {}
        ),
    ]
    exercises.extend(_pack_icu(ims45_rows, icu_high))

    # 5. IMS 6-10: Marching, Ventilator/Portable-O2 Ambulation & Stairs (10: ICU_047 .. ICU_056)
    ims610_rows = [
        (
            "V1259_ICU_047",
            "ICU IMS-6 Bedside Marching-in-Place With High Walker and Telemetry",
            "Марш на месте у кровати с высокими ходунками и телеметрией в ОРИТ (IMS 6)",
            "ICU (IMS 6) da baland rom va telemetriya nazoratida karavot yonida joyida marsh",
            "Core IMS-6 milestone: stand tall holding a locked high ICU frame/walker with chair directly behind and continuous SpO2/ECG monitor visible. Alternately lift right and left feet 3-5 cm completely clear of the floor for 4+ consecutive steps (building to 30-60 seconds marching) at Borg RPE 11-12 before sitting cleanly. Stop for SpO2 <88% or HR >130 bpm.",
            "Ключевой этап IMS-6: стоя за заблокированными ходунками (кресло сразу сзади, монитор SpO2/ЭКГ в поле зрения), поочередно полностью отрывайте стопы на 3-5 см от пола (>=4 шагов, прогрессия до 30-60 с) при RPE 11-12. Прекратите при SpO2 <88%.",
            "Asosiy IMS-6 bosqichi: qulflangan baland rom orqasida (kreslo orqada, SpO2/ECG koʻrinishida) oyoqlarni poldan 3-5 sm toʻliq koʻtarib ketma-ket 4+ qadam (30-60 soniyagacha) Borg RPE 11-12 da marsh qiling. SpO2 <88% da toʻxtating.",
            "lower_extremity", "gait_prep", "icu_ims6_march", ["high_gutter_frame", "pulse_oximeter", "gait_belt"],
            "2-3", "20-60s marching", None, "1-2x/day in ICU",
            {"sets_min": 2, "sets_max": 3, "duration_min": 1, "duration_max": 2, "rpe_max": 12, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress directly to IMS-7 assisted corridor ambulation once 30s steady.", 6, {}
        ),
        (
            "V1259_ICU_048",
            "ICU IMS-7 Assisted Ambulation 5-15 Meters With Portable Ventilator & 2 Staff",
            "Ассистированная ходьба 5–15 метров с портативным аппаратом ИВЛ и 2 специалистами (IMS 7)",
            "ICU (IMS 7) da portativ ventilyator va 2 xodim bilan 5-15 metr yordamli yurish",
            "Landmark IMS-7 team mobilization (TEAM/PADIS safety-screened): 3-person multidisciplinary crew (PT guiding gait belt + high walker, RT managing portable ventilator/tracheostomy/ETT, nurse pushing rolling IV pole + trailing wheelchair). Walk 5-15 meters smoothly stopping immediately onto trailing chair if SpO2 <88%, MAP drops, or ventilator alarm sounds.",
            "Этап IMS-7 (по критериям безопасности TEAM/PADIS): бригада из 3 специалистов (физиотерапевт со страховочным поясом и ходунками, респираторный терапевт с портативным ИВЛ, медсестра с инфузоматом и каталкой следом). Пройдите 5-15 м с немедленной посадкой при SpO2 <88%.",
            "IMS-7 jamoaviy mobilizatsiyasi (TEAM/PADIS xavfsizlik skriningi bilan): 3 kishilik brigada (fizioterapevt kamar/rom bilan, respirator mutaxassis portativ ventilyator bilan, hamshira IV-ustun va orqadan aravacha bilan). 5-15 metr yuring; SpO2 <88% yoki signalda darhol oʻtiring.",
            "cardiopulmonary", "gait_ventilated", "icu_ims7_walk", ["high_gutter_frame", "portable_ventilator", "gait_belt", "wheelchair"],
            "1-2", "5-15 m walk", None, "1x/day in ICU",
            {"sets_min": 1, "sets_max": 2, "duration_min": 2, "duration_max": 5, "rpe_max": 13, "rest_seconds": 120, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Advance distance toward 25-30m and transition to IMS-8 single-person assist.", 7, {}
        ),
        (
            "V1259_ICU_049",
            "ICU IMS-8 Assisted Corridor Walking 15-30 Meters With High-Flow-O2 Rollator",
            "Ассистированная ходьба 15–30 метров с роллатором и высокопоточным O2 в ОРИТ (IMS 8)",
            "ICU (IMS 8) da yuqori oqimli kislorodli rollator bilan 15-30 metr koridor yurishi",
            "For extubated/non-ventilated ICU patients needing high-flow or portable tank O2 and 1-person physical assist: mount O2 cylinder cleanly in wheeled walker/rollator, walk 15-30 meters along ICU hallway keeping SpO2 >=90% and Borg RPE 11-13 with scheduled seated rest halfway and trailing wheelchair ready. Stop for dizziness or tachypnea >30/min.",
            "Для экстубированных пациентов на кислороде с помощью 1 специалиста: закрепите баллон O2 на роллаторе и пройдите 15-30 м по коридору ОРИТ при SpO2 >=90% и RPE 11-13 с отдыхом сидя посередине. Прекратите при тахипноэ >30/мин или головокружении.",
            "Ekstubatsiyadan keyin 1 xodim yordami va kislorod bilan: O2 ballonini rollatorga mahkamlab ICU koridorida 15-30 metr SpO2 >=90% va RPE 11-13 da yuring, yarim yoʻlda oʻtirib dam oling. Nafas >30/daq yoki bosh aylanishida toʻxtating.",
            "cardiopulmonary", "gait", "icu_ims8_walk", ["rollator", "supplemental_oxygen", "pulse_oximeter", "gait_belt"],
            "1-2", "15-30 m walk", None, "1-2x/day in ICU",
            {"sets_min": 1, "sets_max": 2, "duration_min": 3, "duration_max": 6, "rpe_max": 13, "rest_seconds": 120, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to IMS-9 independent rolling-walker ambulation.", 7, {}
        ),
        (
            "V1259_ICU_050",
            "ICU IMS-8 One-Person-Guard Hallway Ambulation With Wheeled IV Pole",
            "Ходьба по коридору со страховкой 1 специалиста и стойкой инфузомата (IMS 8)",
            "ICU (IMS 8) da 1 xodim himoyasida gʻildirakli IV-ustun bilan koridor yurishi",
            "Coach the patient to grip the rolling IV-pump pole comfortably on one side (never pulling IV line taut) while walking 20-40 meters alongside a single clinician guarding gait belt and monitoring portable oximetry. Emphasize smooth heel-strike stride and pursed-lip exhalation keeping RPE <=12-13.",
            "Обучите пациента спокойно вести стойку инфузомата (не натягивая инфузионную линию) при ходьбе 20-40 м под страховкой 1 специалиста с поясом и пульсоксиметром. Следите за перекатом стопы и выдохом через губы (RPE <=12-13).",
            "Bemor IV naychasini tortmasdan gʻildirakli ustunni yonida surib, 1 mutaxassisning kamar himoyasi va pulsoksimetriya nazoratida 20-40 metr yuring. Tovondan qadam va lab orqali nafas chiqarishni saqlang (RPE <=12-13).",
            "cardiopulmonary", "gait", "icu_ims8_walk", ["iv_pole", "gait_belt", "pulse_oximeter"],
            "1-2", "20-40 m walk", None, "1-2x/day",
            {"sets_min": 1, "sets_max": 2, "duration_min": 4, "duration_max": 8, "rpe_max": 13, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Transition to IMS-9 independent walker ambulation once guard is no longer needed.", 6, {}
        ),
        (
            "V1259_ICU_051",
            "ICU IMS-9 Independent Rolling-Walker 50-Meter Unit Walk",
            "Самостоятельная ходьба с роллатором 50 метров по отделению (IMS 9)",
            "ICU/boʻlimda rollator bilan mustaqil 50 metrlik yurish (IMS 9)",
            "IMS-9 milestone: patient walks >=50 meters independently with a rolling walker/frame (standby visual oversight only, no physical contact) along the ICU/step-down corridor keeping upright posture, even stride, SpO2 >=90%, and Borg RPE 12-13, using the walker seat for brief 60-second pursed-lip pauses as needed.",
            "Этап IMS-9: пациент самостоятельно проходит >=50 м с роллатором (визуальный контроль без физической поддержки) с ровной осанкой, SpO2 >=90% и RPE 12-13, при необходимости отдыхая 60 с на сиденье роллатора.",
            "IMS-9 bosqichi: bemor jismoniy yordamsiz (faqat koʻz nazoratida) rollator bilan koridor boʻylab >=50 metr tik qomatda, SpO2 >=90% va RPE 12-13 da mustaqil yuradi, kerak boʻlsa rollator oʻrindigʻida 60 s dam oladi.",
            "cardiopulmonary", "gait", "icu_ims9_walk", ["rollator", "pulse_oximeter"],
            "1-2", "50-75 m (5-8 min)", None, "2x/day",
            {"sets_min": 1, "sets_max": 2, "duration_min": 5, "duration_max": 8, "rpe_max": 13, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to IMS-10 unassisted walking without assistive device once balance clears.", 6, {"safety": "moderate", "sup": "therapist_supervised"}
        ),
        (
            "V1259_ICU_052",
            "ICU IMS-10 Unassisted Supervised 50-Meter Step-Down Ward Walk",
            "Самостоятельная ходьба 50 метров без вспомогательных средств (IMS 10)",
            "Yordamchi vositalarsiz 50 metrlik mustaqil boʻlim yurishi (IMS 10)",
            "Highest ICU Mobility Scale milestone (IMS 10): walk 50-100 meters continuously without walker/cane under therapist visual check on the step-down ward, verifying symmetrical foot clearance (no residual critical-illness foot-drop), stable SpO2 >=92%, and HR recovery. Confirms readiness for ward/home PICS reconditioning.",
            "Высший уровень шкалы мобильности ОРИТ (IMS 10): пройдите 50-100 м без ходунков и трости под визуальным контролем, проверяя четкий вынос стопы (без остаточного свисания стопы), стабильный SpO2 >=92% и восстановление ЧСС.",
            "ICU harakatchanlik shkalasining eng yuqori darajasi (IMS 10): yurish romi va hassasiz 50-100 metr uzluksiz yurish, oyoq panjasining toʻliq koʻtarilishini (foot-drop yoʻqligini), SpO2 >=92% va puls tiklanishini tasdiqlash.",
            "cardiopulmonary", "gait", "icu_ims10_walk", ["pulse_oximeter"],
            "1-2", "50-100 m (6-10 min)", None, "2x/day",
            {"sets_min": 1, "sets_max": 2, "duration_min": 6, "duration_max": 10, "rpe_max": 13, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Advance to stair-climbing discharge check and post-ICU endurance training.", 6, {"safety": "moderate", "sup": "therapist_supervised"}
        ),
        (
            "V1259_ICU_053",
            "ICU Corridor Turn-and-Chair-Rest Interval Gait Endurance",
            "Интервальная ходьба по коридору с разворотами и отдыхом на стуле (пост-ОРИТ)",
            "ICU koridorida burilish va stulda dam olish bilan oraliqli yurish chidamliligi",
            "Place two sturdy chairs 15 meters apart along the step-down hallway. Walk smoothly between chairs executing wide controlled 180-degree turns (no abrupt pivoting which triggers orthostatic dizziness), resting seated 45 seconds every 2 laps across 8-12 minutes total while tracking SpO2 and dyspnea <=3-4/10.",
            "Поставьте два стула в 15 м друг от друга в коридоре. Ходите между стульями с широкими плавными разворотами на 180° (без резких поворотов), отдыхая сидя 45 с каждые 2 круга в течение 8-12 минут под контролем SpO2 и одышки <=3-4/10.",
            "Koridorda 15 metr oraliqda ikkita mustahkam stul qoʻying. Keskin burilmasdan keng 180° aylanishlar bilan yuring, har 2 davrada 45 s oʻtirib dam olib 8-12 daqiqa bajaring; SpO2 va hansirash <=3-4/10.",
            "cardiopulmonary", "gait_interval", "icu_ims9_walk", ["chair", "pulse_oximeter"],
            "4-6 bouts", "8-12 min total", None, "2x/day",
            {"sets_min": 4, "sets_max": 6, "duration_min": 8, "duration_max": 12, "rpe_max": 13, "rest_seconds": 45, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Reduce seated pauses until walking 10 continuous minutes comfortably.", 5, {"safety": "moderate", "sup": "therapist_supervised"}
        ),
        (
            "V1259_ICU_054",
            "Post-ICU Step-Down 5-Repetition Sit-to-Stand Functional Strength Benchmark",
            "Функциональный 5-кратный тест-тренировка вставаний со стула в палате пост-ОРИТ",
            "Post-ICU palatasida 5 marta stuldan turish funksional kuch mashqi",
            "Sit on a standard hospital chair placed flush against the wall. Rise smoothly 5 consecutive times exhaling on each stand with minimal armrest touch (progressing to arms crossed over chest), pause 90 seconds seated verifying HR/BP/SpO2 stability, and complete 2-3 sets. Benchmarks lower-limb recovery from ICU-acquired weakness.",
            "Сядьте на стандартный стул у стены. Выполните 5 плавных вставаний подряд с выдохом на каждом подъеме и минимальной помощью рук (прогрессия — руки скрещены на груди), отдых 90 с с контролем ЧСС/АД/SpO2 (2-3 подхода).",
            "Devorga tirab qoʻyilgan stulda qoʻl yordamini kamaytirib (keyinchalik qoʻllar koʻkrakda) har turishda nafas chiqarib 5 marta ketma-ket turing, 90 s dam olib puls/BP/SpO2 ni tekshiring (2-3 yondashuv).",
            "lower_extremity", "functional_strength", "icu_stepdown", ["chair", "pulse_oximeter"],
            "2-3", "5 reps", None, "1-2x/day",
            {"sets_min": 2, "sets_max": 3, "reps_min": 5, "reps_max": 5, "rpe_max": 13, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Target 5-times sit-to-stand time <15 seconds prior to home discharge.", 5, {"safety": "moderate", "sup": "therapist_supervised"}
        ),
        (
            "V1259_ICU_055",
            "Step-Down Ward Supervised 4-to-8-Step Staircase Climb With O2 Monitoring",
            "Контролируемый подъем на 4–8 ступенек с пульсоксиметрией перед выпиской после ОРИТ",
            "Post-ICU chiqish oldidan SpO2 nazoratida 4-8 zinapoyaga koʻtarilish mashqi",
            "With therapist guarding closely via gait belt (standing one step below during descent) and pulse oximetry attached, climb 4-8 standard stairs holding handrail lightly, exhaling on every step up, pause 30 seconds at landing checking SpO2 >=90% and knee steadiness, then descend slowly. Essential home-discharge readiness gate.",
            "При страховке поясом (на спуске физиотерапевт на ступеньку ниже) и пульсоксиметрии поднимитесь на 4-8 ступенек, слегка держась за перила с выдохом на каждый шаг, проверьте SpO2 >=90% и устойчивость коленей на площадке, затем медленно спуститесь.",
            "Kamar himoyasi (tushishda fizioterapevt bir zina pastda) va pulsoksimetriya bilan tutqichdan yengil ushlab har qadamda nafas chiqarib 4-8 zinaga chiqing, maydonchada 30 s SpO2 >=90% ni tekshiring va sekin tushing.",
            "lower_extremity", "functional_stair", "icu_stepdown", ["stairs", "gait_belt", "pulse_oximeter"],
            "1-2", "4-8 steps", None, "1x/day pre-discharge",
            {"sets_min": 1, "sets_max": 2, "reps_min": 4, "reps_max": 8, "rpe_max": 13, "rest_seconds": 90, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Progress to full 12-step flight with zero knee buckling before home discharge.", 6, {}
        ),
        (
            "V1259_ICU_056",
            "ICU Post-Extubation Early Bedside Standing & Lung-Recruitment Drill",
            "Раннее прикроватное стояние и расправление легких в первые часы после экстубации",
            "Ekstubatsiyadan keyingi ilk soatlarda karavot yonida erta tik turish va oʻpka ochish",
            "Once hemodynamically stable 4-6 hours post-extubation with intact gag/airway patency (no stridor): assist patient smoothly from bed edge to supported bedside standing for 1-2 minutes paired with 4 deep slow basal breaths and gentle cough clearance to prevent post-extubation atelectasis and re-intubation. Stop immediately for stridor, SpO2 <90%, or tachypnea.",
            "Через 4-6 часов после экстубации при стабильной гемодинамике и отсутствии стридора: помогите пациенту плавно встать у кровати на 1-2 минуты, выполнив 4 глубоких базальных вдоха и мягкий кашель для профилактики ателектаза и реинтубации. Немедленно прекратите при стридоре или SpO2 <90%.",
            "Ekstubatsiyadan 4-6 soat oʻtib gemodinamika barqaror va stridor yoʻqligida: bemorni karavot chetidan 1-2 daqiqa tayanchli tik turishga chiqaring, 4 chuqur pastki oʻpka nafasi va yumshoq yoʻtal bajartiring (reintubatsiya profilaktikasi). Stridor yoki SpO2 <90% da darhol toʻxtating.",
            "cardiopulmonary", "standing_respiratory", "icu_post_extubation", ["icu_bed", "walker", "pulse_oximeter"],
            "1-2", "1-2 min stand + 4 breaths", "60-120 seconds", "2x/day (first 48h post-extubation)",
            {"sets_min": 1, "sets_max": 2, "duration_min": 2, "duration_max": 4, "rpe_max": 12, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Advance to assisted corridor walking once post-extubation airway stays fully stable.", 5, {}
        ),
    ]
    exercises.extend(_pack_icu(ims610_rows, icu_high))

    # 6. ICU Ventilator-Weaning IMT & Post-Extubation Respiratory Rehab (10: ICU_057 .. ICU_066)
    wean_def = dict(icu_high)
    wean_def["pmids"] = ["29584447", "30113379", "36606682"]
    wean_rows = [
        (
            "V1259_ICU_057",
            "ICU Ventilator-Weaning High-Intensity Threshold IMT (50% MIP, 6x5 Breaths)",
            "Высокоинтенсивная пороговая IMT для отлучения от ИВЛ (50% MIP, 6x5 вдохов)",
            "Ventilyatordan ajratish uchun yuqori intensivlikdagi ICU IMT (50% MIP, 6x5 nafas)",
            "Landmark Bissett/Ann ATS meta-analysis protocol (PMID:29584447): for difficult-to-wean awake ICU adults (ventilated >=7 days, PEEP <=10, FiO2 <=0.60): disconnect ventilator briefly onto calibrated spring-loaded threshold IMT at 50% MIP (via ETT/tracheostomy adapter with O2 bleed-in) performing 5 sets of 6 maximal breaths with 2-minute ventilator rest between sets. Stop for SpO2 <88%, HR >130, or distress.",
            "Доказанный протокол мета-анализа Ann ATS (PMID:29584447) для трудного отлучения от ИВЛ (>=7 сут, PEEP <=10, FiO2 <=0.60): кратковременно подключите калиброванный тренажер IMT (50% MIP) к ЭТТ/трахеостоме (5x6 максимальных вдохов с 2 мин отдыха на ИВЛ между подходами). Прекратите при SpO2 <88%.",
            "Ann ATS meta-tahlili (PMID:29584447) boʻyicha qiyin ajraluvchi ICU bemorlari (>=7 kun, PEEP <=10, FiO2 <=0.60) uchun: ETT/traxeostoma adapteri orqali 50% MIP IMT da 2 daqiqa ventilyator dami bilan 5x6 (yoki 6x5) maksimal nafas bajaring. SpO2 <88% yoki puls >130 da darhol toʻxtating.",
            "thorax", "ventilator_weaning_imt", "icu_weaning_imt", ["imt_device", "ett_trach_adapter", "pulse_oximeter"],
            "5-6", "5-6 breaths", None, "1x/day in ICU",
            {"sets_min": 5, "sets_max": 6, "reps_min": 5, "reps_max": 6, "rpe_max": 13, "rest_seconds": 120, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Increase threshold load by 2 cmH2O daily as MIP improves until successful extubation.", 6, {}
        ),
        (
            "V1259_ICU_058",
            "ICU Electronic Tapered-Flow IMT During Spontaneous Breathing Trial Prep",
            "Электронная IMT с убывающим сопротивлением при подготовке к пробе самостоятельного дыхания",
            "Mustaqil nafas sinoviga (SBT) tayyorlashda elektron pasayuvchi oqimli ICU IMT",
            "Connect sterile single-patient filter and electronic tapered-flow resistive IMT (POWERbreathe KH2) directly to tracheostomy/ETT hub during daily weaning preparation (30-50% MIP, 4 sets of 6 full-volume inspirations with 2-minute ventilator reconnection between sets). Live flow/volume display confirms complete tidal opening without diaphragm exhaustion.",
            "Подключите стерильный фильтр и электронный тренажер TFRL (POWERbreathe KH2) к трахеостоме/ЭТТ (30-50% MIP, 4x6 полных вдохов с 2 мин подключения к ИВЛ между подходами). Мониторинг объема на экране исключает истощение диафрагмы.",
            "Steril filtr bilan elektron TFRL (POWERbreathe KH2) ni traxeostoma/ETT ga ulab 30-50% MIP da 2 daqiqa ventilyatorga qayta ulanish bilan 4x6 toʻliq hajmli nafas bajaring. Jonli hajm displeyi diafragma toliqmasligini nazorat qiladi.",
            "thorax", "ventilator_weaning_imt", "icu_weaning_imt", ["electronic_imt_device", "ett_trach_adapter", "pulse_oximeter"],
            "4", "6 breaths", None, "1x/day in ICU",
            {"sets_min": 4, "sets_max": 4, "reps_min": 6, "reps_max": 6, "rpe_max": 13, "rest_seconds": 120, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Pair with progressive daily spontaneous breathing trials (SBT) until ventilator-free.", 6, {}
        ),
        (
            "V1259_ICU_059",
            "ICU Tracheostomy-Collar Adapted Threshold IMT Weaning Protocol",
            "Пороговая IMT через трахеостомическую канюлю на этапе отлучения от ИВЛ",
            "Traxeostoma trubkasi orqali ventilyatordan ajratish poʻgʻonali IMT protokoli",
            "For tracheostomized ICU patients off ventilator on humidified tracheostomy collar: inflate cuff (or cap fenestrated tube per RT protocol), attach clean threshold IMT trainer (40-50% MIP) with inline O2 to tracheostomy hub, and execute 5 sets of 6 crisp breaths with 90-second heated-humidified O2 collar rest between sets. Suction secretions first; stop for SpO2 <90%.",
            "У трахеостомированных пациентов на увлажненном кислородном воротнике: после санации подключите пороговый IMT (40-50% MIP) к трахеостоме и выполните 5x6 четких вдохов с 90 с отдыха на увлажненном кислороде между подходами. Прекратите при SpO2 <90%.",
            "Namlangan kislorod yoqasidagi traxeostomali bemorlarda: avval sanatsiya qilib, traxeostomaga 40-50% MIP IMT ni ulang va 90 s namlangan O2 dami bilan 5x6 aniq nafas bajaring. SpO2 <90% da darhol toʻxtating.",
            "thorax", "ventilator_weaning_imt", "icu_weaning_imt", ["imt_device", "ett_trach_adapter", "pulse_oximeter"],
            "5", "6 breaths", None, "1-2x/day",
            {"sets_min": 5, "sets_max": 5, "reps_min": 6, "reps_max": 6, "rpe_max": 13, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Transition to oral mouthpiece IMT once speaking valve / decannulation succeeds.", 5, {}
        ),
        (
            "V1259_ICU_060",
            "ICU Post-Extubation Volume Incentive Spirometry Sustained Inspiration",
            "Объемная стимулирующая спирометрия с удержанием вдоха после экстубации в ОРИТ",
            "ICU da ekstubatsiyadan keyin hajmli stimullovchi spirometriya mashqi",
            "Immediately following safe extubation, sit upright at >=45-60 degrees, exhale calmly, seal lips around the volume-oriented incentive spirometer, and draw a slow steady breath raising the piston as high as comfortable (keeping flow ball low/best), hold 3-5 seconds to prevent post-extubation basal collapse, and exhale gently (10 breaths every waking hour).",
            "Сразу после экстубации сядьте под углом >=45-60°, спокойно выдохните, обхватите мундштук объемного спирометра и выполните медленный глубокий вдох с удержанием 3-5 с для профилактики постэкстубационного ателектаза (10 вдохов каждый час).",
            "Ekstubatsiyadan soʻng >=45-60° tik oʻtirib hajmli spirometr mundshtugini zich ushlang, oqim sharini optimal zonada tutib sekin chuqur nafas oling, 3-5 s ushlab turing va yumshoq chiqaring (har soatda 10 nafas).",
            "thorax", "respiratory", "icu_post_extubation", ["incentive_spirometer", "icu_bed"],
            "1", "10 breaths", "3-5 seconds", "Hourly while awake",
            {"sets_min": 1, "sets_max": 1, "reps_min": 10, "reps_max": 10, "hold_min": 3, "hold_max": 5, "rpe_max": 11, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Track steady daily rise in achieved inspiratory volume (ml).", 2, {"safety": "moderate", "sup": "therapist_supervised"}
        ),
        (
            "V1259_ICU_061",
            "ICU Post-Extubation Diaphragmatic Control & Slow-Expiration Pacing",
            "Диафрагмальный контроль и замедленный выдох после экстубации в ОРИТ",
            "ICU da ekstubatsiyadan keyin diafragmal nazorat va sekin nafas chiqarish",
            "Post-extubation laryngeal edema and anxiety frequently trigger rapid shallow panting: sit propped upright 60 degrees, place palms softly over lower belly, and coach calm 3-second nasal inhalations paired with 5-second gentle pursed-lip exhalations for 5 minutes to slow respiratory rate below 20/min and calm ICU anxiety. Stop if inspiratory stridor appears.",
            "После экстубации тревога и отек гортани часто вызывают поверхностное частое дыхание: сидя под 60° с ладонями на животе, выполните 5 минут спокойных вдохов носом на 3 с и мягких выдохов через губы на 5 с для снижения ЧДД <20/мин. При стридоре немедленно позовите врача.",
            "Ekstubatsiyadan keyin xavotir va halqum shishi tez yuzaki nafas chaqirishi mumkin: 60° tik oʻtirib kaftlarni qoringa qoʻying, 5 daqiqa davomida burundan 3 s nafas olib lab orqali 5 s sekin chiqaring (nafas <20/daq). Stridor boʻlsa darhol shifokorni chaqiring.",
            "thorax", "respiratory", "icu_post_extubation", ["icu_bed"],
            "1", "5 min paced", None, "3-4x/day post-extubation",
            {"sets_min": 1, "sets_max": 1, "duration_min": 5, "duration_max": 8, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Normalize resting breathing pattern prior to ward transfer.", 2, {"safety": "moderate", "sup": "therapist_supervised"}
        ),
        (
            "V1259_ICU_062",
            "ICU Post-Extubation Manually-Assisted Cough Secretion Clearance",
            "Мануально-ассистированный кашель для очистки дыхательных путей после экстубации",
            "ICU da ekstubatsiyadan keyin balgʻam tozalash uchun yordamchi yoʻtal mashqi",
            "Weak cough (PCF <60-160 L/min) is a leading cause of ICU extubation failure: after verifying zero abdominal surgical/rib contraindications, clinician places palms gently over lower lateral ribs or epigastrium and delivers a synchronized gentle inward-upward assist precisely as the patient attempts voluntary cough after a maximal breath, clearing retained secretions safely.",
            "Слабый кашель — главная причина неудачной экстубации: при отсутствии противопоказаний со стороны живота/ребер специалист кладет ладони на нижние ребра или эпигастрий и выполняет синхронную мягкую компрессию точно в момент кашля после глубокого вдоха.",
            "Zaif yoʻtal ekstubatsiya muvaffaqiyatsizligining asosiy sabablaridan biri: qorin/qovurgʻa qarshi koʻrsatmalari yoʻqligida mutaxassis chuqur nafasdan keyingi yoʻtal lahzasida pastki qovurgʻa yoki epigastriyaga sinxron yumshoq bosim berib balgʻamni tozalaydi.",
            "thorax", "airway_clearance", "icu_post_extubation", ["icu_bed", "tissues"],
            "2-3", "2-3 assisted coughs", None, "PRN post-extubation",
            {"sets_min": 2, "sets_max": 3, "reps_min": 2, "reps_max": 3, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Transition to independent FET huffing once abdominal strength recovers.", 5, {}
        ),
        (
            "V1259_ICU_063",
            "ICU Upright-Chair Active Cycle of Breathing Post-Ventilator Clearance",
            "АЦТД (ACBT) сидя в кресле ОРИТ после отлучения от ИВЛ",
            "Ventilyatordan ajralgach ICU kreslosida oʻtirib ACBT nafas yoʻllarini tozalash",
            "Seated upright in the bedside cardiac chair post-extubation: guide 60 seconds calm abdominal breathing control -> 3-4 deep thoracic expansion breaths with 3-second hold -> 2 controlled open-glottis huffs into tissues -> return to breathing control (3 cycles total). Clears retained ICU secretions while keeping SpO2 >=92%.",
            "Сидя прямо в прикроватном кресле после экстубации: 60 с спокойного дыхания -> 3-4 глубоких вдоха с паузой 3 с -> 2 контролируемых хаффа в салфетку -> спокойное дыхание (3 цикла). Безопасно удаляет застойную мокроту при SpO2 >=92%.",
            "Ekstubatsiyadan keyin kresloda tik oʻtirib: 60 s tinch qorin nafasi -> 3 s pauzali 3-4 chuqur koʻkrak kengaytirish -> 2 nazoratli xaff -> tinch nafas (3 sikl). SpO2 >=92% nazoratida balgʻamni tozalaydi.",
            "thorax", "airway_clearance", "icu_post_extubation", ["cardiac_chair", "tissues"],
            "3 cycles", "10-12 min total", "3 seconds", "2-3x/day",
            {"sets_min": 3, "sets_max": 3, "duration_min": 10, "duration_max": 12, "hold_min": 3, "hold_max": 3, "rpe_max": 11, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Continue until lungs auscultate completely clear.", 3, {"safety": "moderate", "sup": "therapist_supervised"}
        ),
        (
            "V1259_ICU_064",
            "ICU Weak-Cough LVR Breath-Stacking Adjunct (Post-Ventilator Neuromuscular)",
            "Набор объема легких (LVR) при слабом кашле после длительной ИВЛ",
            "Uzoq ventilyatsiyadan keyin zaif yoʻtalda LVR havo toʻplash yordamchi mashqi",
            "For ICU-acquired weakness/GBS/myasthenia patients extubated with vital capacity <1.5 L and weak cough: using a one-way-valve LVR resuscitation bag with mask/mouthpiece under direct RT/PT oversight, gently stack 2-3 synchronized breaths to expand collapsed basal alveoli and boost voluntary cough effectiveness (3 stacks, 60s rest). Strictly exclude pneumothorax/bullae.",
            "У пациентов с ПИТ-слабостью или СГБ после экстубации с низкой ЖЕЛ: под прямым контролем специалиста с помощью мешка LVR с односторонним клапаном выполните 2-3 синхронных добора вдоха для расправления легких и усиления кашля (3 цикла). Исключите пневмоторакс.",
            "Uzoq IVL dan keyingi zaiflik yoki GBS da FVC past boʻlganda: mutaxassis nazoratida bir tomonlama klapanli LVR qopchasi bilan 2-3 sinxron havo toʻplash bajarib alveolalarni oching va yoʻtalni kuchaytiring (3 sikl). Pnevmotoraksda qatʼiy taqiqlanadi.",
            "thorax", "lung_volume_recruitment", "icu_weaning_imt", ["lvr_bag_valve", "pulse_oximeter"],
            "2", "3 LVR stacks", "2-3 seconds", "2x/day in ICU",
            {"sets_min": 2, "sets_max": 2, "reps_min": 3, "reps_max": 3, "hold_min": 2, "hold_max": 3, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Discontinue LVR once spontaneous vital capacity and PCF recover >270 L/min.", 5, {}
        ),
        (
            "V1259_ICU_065",
            "ICU Ventilator-Weaning Seated Upper-Limb Endurance Breathing Coordination",
            "Координация легких движений рук и дыхания сидя в период отлучения от ИВЛ",
            "Ventilyatordan ajralish davrida oʻtirib yengil qoʻl harakati va nafas muvofiqligi",
            "During off-ventilator spontaneous breathing trials (SBT) seated in a bedside chair: pair very gentle alternating shoulder flexion (strictly <=80 degrees, zero weights) with calm pursed-lip exhalation (2x6/arm, 90s rest) so upper-limb accessory muscles learn to support daily tasks without triggering weaning tachypnea or dyssynchrony. Stop for RR >30 or SpO2 <90%.",
            "Во время пробы самостоятельного дыхания (SBT) сидя в кресле: сочетайте очень мягкие поочередные подъемы рук без веса (строго <=80°) со спокойным выдохом через губы (2x6/рука, отдых 90 с) под контролем ЧДД <=30 и SpO2 >=90%.",
            "Mustaqil nafas sinovi (SBT) davrida kresloda oʻtirib, ogʻirliksiz va qatʼiy <=80° gacha navbatma-navbat qoʻl koʻtarishni lab orqali nafas chiqarish bilan uygʻunlashtiring (2x6/qoʻl, 90 s dam). Nafas >30 yoki SpO2 <90% da toʻxtating.",
            "upper_extremity", "breathing_coordination", "icu_weaning_imt", ["cardiac_chair", "pulse_oximeter"],
            "2", "6/arm", None, "1x/day during SBT",
            {"sets_min": 2, "sets_max": 2, "reps_min": 6, "reps_max": 6, "rpe_max": 12, "rest_seconds": 90, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress into standard post-ICU upper-limb endurance post-decannulation.", 4, {}
        ),
        (
            "V1259_ICU_066",
            "ICU Post-Tracheostomy Speaking-Valve (Passy-Muir) Phonation & Breath Coordination",
            "Координация дыхания и фонации с голосовым клапаном (Passy-Muir) перед деканюляцией",
            "Traxeostoma dekanulyatsiyasi oldidan ovoz klapani (Passy-Muir) bilan nafas-ovoz mashqi",
            "ONLY with RT/SLP cuff FULLY DEFLATED check (fatal obstruction if placed with inflated cuff!): attach one-way Passy-Muir speaking valve onto deflated tracheostomy hub verifying smooth expiratory air leak around tube through upper larynx. Practice calm diaphragmatic inhales and gentle sustained vowels ('ah', 'oo') plus short phrases for 5-15 min restoring subglottic pressure, cough, and swallow safety.",
            "ТОЛЬКО после проверки ПОЛНОГО СДУТИЯ МАНЖЕТЫ трахеостомы специалистом (смертельно опасно при раздутой манжете!): установите односторонний клапан Passy-Muir, убедитесь в свободном выдохе через гортань и тренируйте мягкую фонацию 5-15 мин для восстановления подскладочного давления и глотания.",
            "FAQAT mutaxassis traxeostoma manjetasi TOʻLIQ BOʻSHATILGANINI tasdiqlagach (puflangan manjetada oʻta xavfli!): bir tomonlama Passy-Muir klapanini ulab halqum orqali erkin chiqishni tekshiring va 5-15 daq yumshoq unli fonatsiya/qisqa soʻzlarni mashq qiling.",
            "thorax", "trach_decannulation", "icu_weaning_imt", ["speaking_valve", "pulse_oximeter"],
            "1-2", "5-15 min trials", None, "1-2x/day (RT/SLP supervised)",
            {"sets_min": 1, "sets_max": 2, "duration_min": 5, "duration_max": 15, "rpe_max": 11, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Remove valve immediately for dyspnea, stridor, or SpO2 drop; progress toward decannulation.", 5, {}
        ),
    ]
    exercises.extend(_pack_icu(wean_rows, wean_def))

    # 7. Post-ICU Ward & Home PICS Functional Reconditioning (14: ICU_067 .. ICU_080)
    pics_def = {
        "phases": ["subacute", "chronic", "maintenance"],
        "conds": ["post_intensive_care_syndrome", "icu_acquired_weakness", "critical_illness_polyneuropathy", "post_hospital_deconditioning"],
        "contra": _PICS_CONTRA,
        "prec": _PICS_PREC,
        "sup": "therapist_supervised",
        "safety": "low",
        "ev": "A",
        "pmids": ["19321554", "38513675", "30113379"],
        "icf": ["b730", "b455", "d450", "d510"],
    }
    pics_rows = [
        (
            "V1259_ICU_067",
            "Post-ICU Ward Progressive Chair-Rise 3x8 Lower-Limb Rebuild",
            "Прогрессивные вставания со стула (3x8) в отделении долечивания после ОРИТ",
            "Post-ICU boʻlimida oyoq kuchini tiklash uchun bosqichli 3x8 stuldan turish",
            "Sit on a firm standard chair against a wall. Lean forward nose-over-toes, exhale smoothly standing upright without using hands (or light touch initially), pause 2 seconds tall checking balance, and lower slowly over 3 seconds (3x8, 90s rest). Directly reverses critical-illness myopathy thigh wasting.",
            "Сядьте на устойчивый стул у стены. Подайте корпус вперед, плавно встаньте на выдохе (сначала с легкой опорой, затем без рук), проверьте баланс 2 с и медленно опуститесь за 3 с (3x8, отдых 90 с). Устраняет атрофию бедер после ОРИТ.",
            "Devorga tirab qoʻyilgan mustahkam stulda oldinga egilib, nafas chiqarishda qoʻl yordamisiz (boshida yengil tegib) tik turing, 2 s muvozanatni tekshiring va 3 s da sekin oʻtiring (3x8, 90 s dam).",
            "lower_extremity", "strength", "pics_ward", ["chair"],
            "3", "8", "2 seconds", "3x/week",
            {"sets_min": 3, "sets_max": 3, "reps_min": 8, "reps_max": 8, "hold_min": 2, "hold_max": 2, "rpe_max": 13, "rest_seconds": 90, "sessions_per_week_min": 3, "sessions_per_week_max": 4},
            "Progress to 3x12 unassisted chair rises before adding light dumbbells.", 4, {}
        ),
        (
            "V1259_ICU_068",
            "Post-ICU Ward Bilateral Elastic-Band Seated Row & Chest-Press Pair",
            "Парная силовая тренировка верха тела с лентой (тяга + жим) в палате пост-ОРИТ",
            "Post-ICU palatasida oʻtirib tasma bilan juftlik mashq (orqaga tortish + oldinga itarish)",
            "Sit tall anchoring a light-to-medium elastic band ahead for 10 controlled rows squeezing shoulder blades together on exhale, rest 60 seconds, then loop behind the chair back for 10 smooth chest presses on exhale (2-3 supersets). Rebuilds upper-body pushing/pulling stamina lost during ICU immobilization.",
            "Сидя прямо, выполните 10 контролируемых тяг ленты к поясу на выдохе (отдых 60 с), затем закрепите ленту за спинкой стула для 10 плавных жимов от груди на выдохе (2-3 суперсета). Восстанавливает силу верхнего плечевого пояса после ОРИТ.",
            "Tik oʻtirib oldindan mahkamlangan oʻrtacha tasma bilan nafas chiqarishda 10 marta orqaga torting (60 s dam), soʻng tasmani suyanchiq orqasidan oʻtkazib 10 marta oldinga itaring (2-3 superset).",
            "upper_extremity", "strength", "pics_ward", ["resistance_band", "chair"],
            "2-3", "10 + 10", None, "3x/week",
            {"sets_min": 2, "sets_max": 3, "reps_min": 10, "reps_max": 10, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 3, "sessions_per_week_max": 3},
            "Advance band tension one color grade once 3x12 stays crisp.", 4, {}
        ),
        (
            "V1259_ICU_069",
            "Post-ICU Ward Tandem & Semi-Tandem Standing Balance Recovery",
            "Восстановление равновесия в полутандемной и тандемной стойке после ОРИТ",
            "Post-ICU da yarim-tandem va tandem tik turish muvozanatini tiklash",
            "Critical-illness polyneuropathy impairs proprioception and ankle strategy: stand beside a wall rail or sturdy table placing one foot slightly ahead of the other (semi-tandem -> heel-to-toe tandem) and hold tall steady posture 20-30 seconds per lead foot breathing evenly, hovering fingertips above support for safety.",
            "Полинейропатия критических состояний нарушает проприоцепцию: встаньте у поручня в полутандемную (затем тандемную) стойку и удерживайте ровный баланс 20-30 с на каждую ногу при спокойном дыхании с пальцами над опорой.",
            "Kritik holat polineyropatiyasi propriosepsiyani susaytiradi: tutqich yonida yarim-tandem (soʻng tovon-uch tandem) holatida barmoqlarni tayanch ustida tutib har oyoqda 20-30 s tinch nafas bilan turing.",
            "lower_extremity", "balance", "pics_ward", ["chair"],
            "2-3", "20-30s/side", "20-30 seconds", "4-5x/week",
            {"sets_min": 2, "sets_max": 3, "reps_min": 2, "reps_max": 3, "hold_min": 20, "hold_max": 30, "rpe_max": 11, "sessions_per_week_min": 4, "sessions_per_week_max": 5},
            "Progress to single-leg supported stance and gentle head turns.", 4, {}
        ),
        (
            "V1259_ICU_070",
            "Post-ICU Ward Graded Hallway Endurance Walking (10-Minute Target)",
            "Поэтапная ходьба по коридору отделения (цель 10 минут) после ОРИТ",
            "Post-ICU boʻlim koridorida 10 daqiqa maqsadli bosqichli yurish",
            "Walk along the hospital ward corridor accumulating 10 minutes of active walking (e.g., 2x5 min or 3x3.5 min with 2-minute seated recovery pauses initially) targeting Borg RPE 12-13 and SpO2 >=92%. Focus on full upright stride and heel-to-toe foot clearance; stop for dizziness, dyspnea >4/10, or tachycardia.",
            "Накапливайте 10 минут активной ходьбы по коридору отделения (сначала 2x5 мин или 3x3.5 мин с паузами сидя 2 мин) при RPE 12-13 и SpO2 >=92%. Следите за ровной осанкой и полным перекатом стопы.",
            "Boʻlim koridorida Borg RPE 12-13 va SpO2 >=92% nazoratida 10 daqiqa faol yurish toʻplang (boshida 2 daq dam bilan 2x5 daq yoki 3x3.5 daq). Tik qomat va toʻliq qadamga eʼtibor bering.",
            "cardiopulmonary", "aerobic", "pics_ward", ["pulse_oximeter"],
            "2-3 bouts", "10 min active total", None, "Daily",
            {"sets_min": 2, "sets_max": 3, "duration_min": 10, "duration_max": 14, "rpe_max": 13, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Extend to continuous 15-20 minute outdoor walking post-discharge.", 4, {}
        ),
        (
            "V1259_ICU_071",
            "Post-ICU Home Low-Step Stair-Ascent Alternating-Leg Rebuild",
            "Восстановление попеременного подъема по ступенькам дома после ОРИТ",
            "Post-ICU dan keyin uyda past zinaga oyoqlarni navbatlab chiqishni tiklash",
            "Using a sturdy 10-15 cm step or bottom stair with handrail support, practice controlled alternating step-ups (right up -> left up -> right down -> left down) synchronizing exhalation on ascent for 2x8-10 reps per lead leg with 60-second rest. Rebuilds eccentric-concentric quadriceps power needed for multi-story home living.",
            "На устойчивой нижней ступеньке 10-15 см с опорой на перила отрабатывайте плавные попеременные зашагивания с выдохом на подъеме (2x8-10 на каждую ведущую ногу, отдых 60 с). Восстанавливает силу бедер для жизни дома.",
            "Tutqichli past 10-15 sm zinada har koʻtarilishda nafas chiqarib oyoqlarni navbatlab chiqib tushing (har yetakchi oyoqda 2x8-10, 60 s dam). Koʻp qavatli uyda yashash uchun son kuchini tiklaydi.",
            "lower_extremity", "functional_stair", "pics_home", ["stairs"],
            "2", "8-10/lead leg", None, "3x/week",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 10, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 3, "sessions_per_week_max": 4},
            "Progress to climbing a full continuous 12-step flight smoothly.", 5, {"sup": "minimal_supervision"}
        ),
        (
            "V1259_ICU_072",
            "Post-ICU Home Kitchen-Counter Mini-Squats & Heel-Raises Combo",
            "Домашний комплекс у столешницы: полуприседания и подъемы на носки (ПИТ-синдром)",
            "Post-ICU da uyda stolchet yonida yarim choʻkish va tovon koʻtarish majmuasi",
            "Stand facing a sturdy kitchen counter holding lightly for balance. Perform 8-10 shallow controlled mini-squats (40° knee bend, hips back, exhale on rise) followed immediately by 10-12 smooth bilateral heel raises, then sit 60-90 seconds to recover (2-3 rounds). Convenient daily strength anchor during home PICS recovery.",
            "Встаньте у кухонной столешницы с легкой опорой. Выполните 8-10 неглубоких полуприседаний (сгибание ~40°, выдох на подъеме) и сразу 10-12 плавных подъемов на носки, затем отдохните сидя 60-90 с (2-3 раунда).",
            "Oshxona stolchetidan yengil ushlab 8-10 ta sayoz yarim choʻkish (40°, koʻtarilishda nafas chiqarish) va darhol 10-12 marta ikki tovonni koʻtarishni bajaring, soʻng 60-90 s oʻtirib dam oling (2-3 raund).",
            "lower_extremity", "strength", "pics_home", ["chair"],
            "2-3 rounds", "10 squats + 12 raises", None, "3-4x/week",
            {"sets_min": 2, "sets_max": 3, "reps_min": 10, "reps_max": 12, "rpe_max": 13, "rest_seconds": 75, "sessions_per_week_min": 3, "sessions_per_week_max": 4},
            "Progress to deeper 60-degree chair squats once effortless.", 4, {"sup": "independent"}
        ),
        (
            "V1259_ICU_073",
            "Post-ICU Home Shoulder-and-Hip Stiffness Reversal Mobility Flow",
            "Домашний комплекс мобильности плеч и тазобедренных суставов после ОРИТ",
            "Post-ICU dan keyin uyda yelka va son qotishini bartaraf etuvchi harakatchanlik mashqi",
            "Counter prolonged ICU bed-rest joint stiffness: spend 10 minutes flowing gently through standing wall calf stretch (20s/side), seated piriformis/hip figure-4 stretch (20s/side), seated thoracic open-arms chest expansion (6 reps), and smooth overhead dowel shoulder flexion (8 reps) breathing calmly throughout. Stop for sharp joint pain.",
            "Для снятия тугоподвижности суставов после длительного пребывания в ОРИТ: 10 минут мягкого комплекса — растяжка икр у стены (20 с), растяжка грушевидной мышцы сидя (20 с), раскрытие грудной клетки (6 раз) и подъем палки вверх (8 раз).",
            "Uzoq ICU yotoq rejimidan keyingi boʻgʻim qotishini yechish uchun 10 daqiqa: devorda boldir choʻzish (20 s), oʻtirib son-dumba choʻzish (20 s), koʻkrakni keng ochish (6 marta) va tayoqchani bosh ustiga koʻtarish (8 marta).",
            "multisystem", "flexibility", "pics_home", ["chair", "dowel", "wall"],
            "1", "10 min full flow", "20 seconds/stretch", "Daily",
            {"sets_min": 1, "sets_max": 1, "duration_min": 10, "duration_max": 12, "hold_min": 20, "hold_max": 25, "rpe_max": 10, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Restore symmetrical pain-free overhead reach and ankle dorsiflexion.", 2, {"sup": "independent"}
        ),
        (
            "V1259_ICU_074",
            "Post-ICU Home Dual-Task Walking-and-Naming Cognitive-Motor Integration",
            "Двухзадачная ходьба с когнитивным называнием слов при когнитивном компоненте ПИТ",
            "PICS kognitiv-motor tiklanishi uchun yurish va soʻz sanash ikki vazifali mashqi",
            "Targets PICS cognitive-executive impairment alongside gait recovery: walk slowly along a clear flat indoor hallway for 3-minute bouts while smoothly naming items in a gentle category (e.g., grocery items, cities, animals) without stopping stride. Rest seated 2 minutes between 3 bouts; pause immediately if gait wobbles or mental fatigue spikes.",
            "Направлено на когнитивный компонент ПИТ-синдрома: спокойно идите по свободному домашнему коридору отрезками по 3 минуты, плавно называя слова заданной категории (продукты, города, животные) без остановки шага (3x3 мин, отдых 2 мин). Прекратите при шаткости.",
            "PICS ning aqliy-ijro buzilishi va yurishni birga tiklaydi: boʻsh tekis uy yoʻlagida 3 daqiqalik boʻlaklarda qadamni toʻxtatmasdan bir toifadagi soʻzlarni (mahsulotlar, shaharlar, hayvonlar) aytib yuring (3x3 daq, 2 daq dam). Muvozanat buzilsa toʻxtating.",
            "multisystem", "dual_task_gait", "pics_home", ["none"],
            "3 bouts", "3 min walk / 2 min rest", None, "3x/week",
            {"sets_min": 3, "sets_max": 3, "duration_min": 9, "duration_max": 15, "rpe_max": 12, "rest_seconds": 120, "sessions_per_week_min": 3, "sessions_per_week_max": 3},
            "Progress to walking outdoors while conversing naturally without slowing.", 4, {"sup": "minimal_supervision"}
        ),
        (
            "V1259_ICU_075",
            "Post-ICU Home Stationary-Cycle 15-Minute Aerobic Rebuild",
            "Домашняя 15-минутная аэробная велотренировка для восстановления после ОРИТ",
            "Post-ICU dan keyin uyda 15 daqiqalik statsionar velotrenajyor aerobik tiklanishi",
            "Warm up 3 minutes unloaded, pedal a recumbent or upright stationary bike for 12-15 minutes (continuous or 3-min work / 1-min easy intervals) targeting Borg RPE 12-13 and comfortable conversational breathing, then cool down 3 minutes. Rebuilds systemic VO2peak and mitochondrial density lost during critical illness.",
            "3 минуты разминки без нагрузки, 12-15 минут на велотренажере (непрерывно или интервалами 3 мин / 1 мин легко) при RPE 12-13 и свободном дыхании, затем 3 минуты заминки. Восстанавливает выносливость после критического состояния.",
            "3 daqiqa yuksiz qizdiring, yotiq yoki vertikal velotrenajyorda 12-15 daqiqa (uzluksiz yoki 3 daq ish / 1 daq yengil) Borg RPE 12-13 va suhbatlasha oladigan nafasda ishlang, 3 daqiqa sovuting.",
            "cardiopulmonary", "aerobic", "pics_home", ["stationary_bike"],
            "1", "15-20 min total", None, "3-4x/week",
            {"sets_min": 1, "sets_max": 1, "duration_min": 15, "duration_max": 20, "rpe_max": 13, "sessions_per_week_min": 3, "sessions_per_week_max": 4},
            "Add 2-3 minutes weekly toward 30 minutes continuous moderate cycling.", 5, {"sup": "independent"}
        ),
        (
            "V1259_ICU_076",
            "Post-ICU Home Graded ADL Dressing & Bathing Pacing Circuit",
            "Дозированная бытовая тренировка одевания и гигиены дома после ОРИТ",
            "Post-ICU dan keyin uyda kiyinish va yuvinishni meʼyorlab bajarish ADL mashqi",
            "Structure morning self-care to prevent early-day PICS exhaustion: lay out clothes beforehand, sit on a firm chair while dressing lower body (exhaling when bending forward), use a shower chair and lukewarm water, and schedule a mandatory 15-minute quiet seated rest with breakfast immediately afterward before attempting walking exercise.",
            "Структурируйте утренний уход для профилактики истощения при ПИТ: разложите одежду заранее, одевайте нижнюю часть сидя (выдох при наклоне), используйте стул в душе и теплую воду, затем обязательный 15-минутный спокойный отдых за завтраком.",
            "Ertalabki parvarishda charchab qolmaslik uchun: kiyimlarni oldindan tayyorlang, shim-paypoqni oʻtirib kiying (egilganda nafas chiqaring), dushda stul va iliq suvdan foydalaning, soʻng nonushta bilan 15 daqiqa tinch dam oling.",
            "multisystem", "functional_adl", "pics_home", ["chair"],
            "Daily", "Paced morning ADL block", None, "Daily",
            {"sets_min": 1, "sets_max": 1, "duration_min": 15, "duration_max": 25, "rpe_max": 11, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Gradually resume independent standing ADLs as stamina returns over weeks 4-12.", 2, {"sup": "independent"}
        ),
        (
            "V1259_ICU_077",
            "Post-ICU Home Light-Dumbbell Overhead-Reach Functional Endurance",
            "Функциональный подъем легких гантелей вверх сидя/стоя дома после ОРИТ",
            "Post-ICU da uyda yengil gantellar bilan bosh ustiga choʻzilish chidamlilik mashqi",
            "Sit tall (progressing to standing) holding 0.5-2 kg dumbbells or water bottles at shoulder level. Exhale steadily pressing arms smoothly overhead to comfortable height over 2 seconds without shrugging or arching the lower back, then lower over 3 seconds (2x10, 60s rest). Restores cupboard-reaching and hair-washing endurance.",
            "Сидя прямо (затем стоя), держите гантели 0.5-2 кг на уровне плеч. На выдохе плавно поднимите руки вверх за 2 с без прогиба поясницы и опустите за 3 с (2x10, отдых 60 с). Восстанавливает выносливость рук для бытовых задач.",
            "Tik oʻtirib (keyinchalik tik turib) 0.5-2 kg gantel yoki suv idishini yelka sathida ushlang. Belni bukmasdan nafas chiqarishda 2 s yuqoriga koʻtaring va 3 s da tushiring (2x10, 60 s dam).",
            "shoulder", "strength", "pics_home", ["dumbbell", "chair"],
            "2", "10", None, "3x/week",
            {"sets_min": 2, "sets_max": 2, "reps_min": 10, "reps_max": 10, "rpe_max": 12, "rest_seconds": 60, "sessions_per_week_min": 3, "sessions_per_week_max": 3},
            "Increase load by 0.5 kg once 3x12 is smooth and pain-free.", 4, {"sup": "independent"}
        ),
        (
            "V1259_ICU_078",
            "Post-ICU Home Evening Diaphragmatic & Sleep-Hygiene Autonomic Recovery",
            "Вечернее диафрагмальное дыхание и восстановление сна при ПИТ-синдроме",
            "PICS da kechki diafragmal nafas va uyqu gigiyenasi avtonom tiklanish mashqi",
            "ICU survivors frequently suffer insomnia, nightmares, and sympathetic hyperarousal (PICS-mental): 20 minutes before bedtime dim lights, silence screens, sit or lie comfortably, and practice 8 minutes of slow 4-second nasal inhale / 6-second soft exhale paired with grounding body-scan relaxation to anchor safe circadian sleep.",
            "Выжившие после ОРИТ часто страдают бессонницей и тревожными снами (ПИТ-психика): за 20 мин до сна приглушите свет, уберите экраны и выполните 8 минут медленного дыхания (4 с вдох носом / 6 с мягкий выдох) с заземляющей релаксацией тела.",
            "ICU dan omon chiqqanlarda uyqusizlik va vahimali tushlar koʻp uchraydi: uyqudan 20 daqiqa oldin chiroqni pasaytiring, ekranlarni oʻchiring va 8 daqiqa sekin 4 s burun nafasi / 6 s yumshoq chiqarish bilan tana boʻshashtirishni bajaring.",
            "thorax", "autonomic_recovery", "pics_home", ["bed"],
            "1", "8-10 min nightly", None, "Nightly",
            {"sets_min": 1, "sets_max": 1, "duration_min": 8, "duration_max": 10, "rpe_max": 9, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Combine with daylight morning walk to resynchronize post-ICU circadian rhythm.", 1, {"sup": "independent"}
        ),
        (
            "V1259_ICU_079",
            "Post-ICU Home Outdoor Flat-Sidewalk 15-Minute Community Walk",
            "Уличная 15-минутная прогулка по ровному тротуару на этапе домашней реабилитации",
            "Post-ICU uyda tiklanishda tekis koʻcha yoʻlagida 15 daqiqalik sayr",
            "Once walking indoors 10 minutes is effortless, progress to flat neighborhood sidewalks wearing supportive closed-toe shoes (and assistive cane/walker if residual neuropathy persists). Walk 15 minutes at conversational Borg RPE 12-13 with 2-minute easy warm-up and cool-down, accompanied by family during initial outdoor outings.",
            "Когда 10 минут ходьбы дома даются легко, переходите к ровным тротуарам в удобной закрытой обуви (с тростью/роллатором при остаточной нейропатии): 15 минут при RPE 12-13 с разминкой и заминкой по 2 мин, первые выходы — с сопровождением.",
            "Bino ichida 10 daqiqa yurish yengillashgach, qulay yopiq poyabzalda (kerak boʻlsa hassa/rollator bilan) tekis koʻcha yoʻlagida dastlab yaqinlar hamrohligida 15 daqiqa Borg RPE 12-13 da yuring.",
            "cardiopulmonary", "aerobic", "pics_home", ["none"],
            "1", "15-20 min", None, "4-5x/week",
            {"sets_min": 1, "sets_max": 1, "duration_min": 15, "duration_max": 20, "rpe_max": 13, "sessions_per_week_min": 4, "sessions_per_week_max": 5},
            "Build steadily toward 30 minutes daily community walking by month 3-6.", 5, {"sup": "minimal_supervision"}
        ),
        (
            "V1259_ICU_080",
            "Post-ICU Home Progressive Hip-Bridge & Wall-Push-Up Total-Body Circuit",
            "Домашний общеукрепляющий комплекс (ягодичный мост + отжимания от стены) после ОРИТ",
            "Post-ICU da uyda umumiy mustahkamlovchi majmua (dumba koʻprigi + devordan itarilish)",
            "Perform 3 balanced full-body rounds pairing 10 supine glute bridges (posterior-chain rebuild), 10 incline wall push-ups (upper-body pushing), 10 seated band rows (posture), and 10 chair sit-to-stands (quadriceps) resting 60 seconds between exercises and exhaling on every effort (RPE 12-13). Restores comprehensive physical function after critical illness.",
            "Выполните 3 сбалансированных круга: 10 ягодичных мостов, 10 отжиманий от стены, 10 тяг ленты сидя и 10 вставаний со стула с отдыхом 60 с между упражнениями и выдохом на усилии (RPE 12-13). Комплексно восстанавливает физическую форму после ОРИТ.",
            "3 muvozanatli davra bajaring: 10 dumba koʻprigi, 10 devordan itarilish, 10 oʻtirib tasma tortish va 10 stuldan turish — mashqlar orasida 60 s dam va har kuchlanishda nafas chiqarish (RPE 12-13). Kritik kasallikdan keyin umumiy quvvatni tiklaydi.",
            "multisystem", "strength_circuit", "pics_home", ["mat", "wall", "resistance_band", "chair"],
            "3 rounds", "10 reps/station", None, "2-3x/week",
            {"sets_min": 3, "sets_max": 3, "reps_min": 10, "reps_max": 10, "rpe_max": 13, "rest_seconds": 60, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Gradually increase resistance and reps to 12-15 as pre-illness strength returns.", 5, {"sup": "independent"}
        ),
    ]
    exercises.extend(_pack_icu(pics_rows, pics_def))

    assert len(exercises) == 80, f"Expected 80, got {len(exercises)}"
    return exercises
