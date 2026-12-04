"""Wave 3 Long COVID Rehabilitation Exercises (V1259_LCVD_001 .. V1259_LCVD_040).

Covers:
- PESE-Safe Energy-Envelope Pacing & Micro-Rest Protocols (8: LCVD_001..008)
- Recumbent & Supine POTS Autonomic Reconditioning — Levine-Adapted (10: LCVD_009..018)
- Diaphragmatic, Nasal & Vagal Breathing Retraining (8: LCVD_019..026)
- Symptom-Titrated Functional Walking & Orthostatic Transitions (8: LCVD_027..034)
- Low-Load Core, Mobility & Neuromuscular Reconditioning (6: LCVD_035..040)
Total: 40 genuinely distinct Long COVID / post-COVID-19 condition exercises.
"""
from __future__ import annotations

from wave3_common import make_ex

# Verified PMIDs for Long COVID / POTS / Post-COVID Rehab:
# 37586104 (ACSM MSSE 2024 Long COVID Exercise Meta-Analysis),
# 20579544 (JACC 2010 Levine POTS Cardiac Origins),
# 26690066 (Heart Rhythm 2016 International POTS Registry),
# 37581410 (ATS 2023 PR incl. Post-COVID), 32860412 (ESC Cardiology Exercise)

_LCVD_CONTRA = [
    "active_post_exertional_symptom_exacerbation_pese_crash_or_myocarditis_red_flags",
    "unexplained_resting_tachycardia_chest_pain_or_exertional_desaturation_spo2_under_90",
    "syncope_or_severe_uncontrolled_orthostatic_hypotension",
]
_LCVD_PREC = [
    "screen_for_pese_pem_before_every_session_never_apply_fixed_graded_exercise_therapy_get",
    "stay_strictly_within_symptom_free_energy_envelope_and_monitor_24_to_48h_delayed_flare",
    "prioritize_horizontal_recumbent_postures_hydration_and_hr_ceiling_in_pots_dysautonomia",
]


def _pack_lcvd(rows: list[tuple], defaults: dict) -> list[dict]:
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
            specialty="long_covid",
            canonical_name=en,
            name_ru=ru,
            name_uzl=uzl,
            instr_en=ien,
            instr_ru=iru,
            instr_uzl=iuzl,
            body_system="MULTISYSTEM",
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


def build_long_covid() -> list[dict]:
    exercises: list[dict] = []

    base_def = {
        "phases": ["subacute", "chronic", "maintenance"],
        "conds": ["long_covid", "post_covid_19_condition", "pese_pem", "post_covid_pots_dysautonomia"],
        "contra": _LCVD_CONTRA,
        "prec": _LCVD_PREC,
        "sup": "minimal_supervision",
        "safety": "low",
        "ev": "B",
        "pmids": ["37586104", "37581410", "20579544", "26690066"],
        "icf": ["b455", "b130", "b420", "b440", "d230"],
    }

    # 1. PESE-Safe Energy-Envelope Pacing & Micro-Rest Protocols (8: LCVD_001 .. LCVD_008)
    pese_rows = [
        (
            "V1259_LCVD_001",
            "Heart-Rate-Monitor Anaerobic-Threshold Ceiling Pacing Protocol",
            "Пейсинг активности с порогом ЧСС ниже анаэробного порога при постковиде (PESE)",
            "PESE da yurak urishini anaerob chegaradan pastda ushlab faollikni meʼyorlash",
            "Set a wrist/chest HR monitor alert at your PESE-safe ceiling (typically resting HR + 15 bpm or <=55-60% age-predicted HRmax—strictly below anaerobic threshold). Perform daily activities pausing horizontally for 2-5 minutes whenever the HR alarm chirps to avoid crossing into delayed 24-48h post-exertional crash. Stop all exertion during active PEM flare.",
            "Настройте сигнал пульсометра на безопасный порог PESE (обычно ЧСС покоя + 15 уд/мин или <=55-60% ЧССмакс — строго ниже анаэробного порога). При срабатывании сигнала немедленно ложитесь на 2-5 минут, чтобы избежать отсроченного ухудшения через 24-48 часов.",
            "Puls oʻlchagich signalini PESE xavfsiz chegarasiga (odatda tinchlikdagi puls + 15 yoki <=55-60% HRmax — anaerob chegaradan past) sozlang. Signal chalinganda 24-48 soatlik kechikkan xuruj (PEM) oldini olish uchun darhol 2-5 daqiqa gorizontal dam oling.",
            "multisystem", "energy_pacing", "lcvd_pese", ["hr_monitor"],
            "Continuous", "Daily HR-capped ADLs", None, "Daily",
            {"sets_min": 1, "sets_max": 1, "duration_min": 15, "duration_max": 30, "rpe_max": 11, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Maintain zero 48-hour PEM crashes for 2 consecutive weeks before expanding envelope.", 2, {}
        ),
        (
            "V1259_LCVD_002",
            "5-Minute-Activity / 10-Minute-Horizontal-Rest Micro-Pacing Cycle",
            "Микропейсинг: 5 минут легкой активности / 10 минут горизонтального отдыха",
            "5 daqiqa yengil faollik / 10 daqiqa gorizontal dam olish mikro-peysing sikli",
            "Break light household or gentle mobility tasks strictly into 5-minute timed segments followed immediately by 10 minutes lying flat in a quiet dim room—stopping BEFORE fatigue, brain fog, or tachycardia begins ('stop at 50% battery'). Prevents cumulative autonomic overload in moderate-to-severe PESE.",
            "Разбейте легкие бытовые или двигательные задачи строго на 5-минутные интервалы по таймеру, после каждого сразу ложитесь в тихой комнате на 10 минут — останавливаясь ДО появления усталости, тумана в голове или тахикардии («стоп на 50% заряда»).",
            "Yengil uy yoki harakat vazifalarini taymer bilan qatʼiy 5 daqiqalik boʻlaklarga ajrating va charchoq, tuman yoki taxikardiya boshlanmasidan OLDIN («50% quvvatda toʻxta») darhol 10 daqiqa sokin xonada gorizontal dam oling.",
            "multisystem", "energy_pacing", "lcvd_pese", ["timer", "bed"],
            "3-5 cycles", "5 min task / 10 min lie flat", "10 min rest", "Daily",
            {"sets_min": 3, "sets_max": 5, "duration_min": 15, "duration_max": 25, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Lengthen activity block to 7 minutes only after 14 completely crash-free days.", 1, {}
        ),
        (
            "V1259_LCVD_003",
            "48-Hour Delayed-PEM Traffic-Light Symptom-Titration Audit",
            "Светофорная оценка отсроченных симптомов (24–48 ч) для титрования нагрузки",
            "24-48 soatlik kechikkan PEM belgilarini svetofor usulida baholash va yuklamani moslash",
            "Every morning rate fatigue, orthostatic HR, brain fog, sore throat, and unrefreshing sleep from 0-10: GREEN (stable baseline 2 days -> maintain current gentle plan), AMBER (mild uptick -> halve volume and add extra horizontal rest), RED (PEM crash/flu-like malaise -> rest-only pacing until baseline returns). Never push through Amber or Red.",
            "Каждое утро оценивайте усталость, ортостатический пульс, туман в голове и сон (0-10): ЗЕЛЕНЫЙ (стабильно 2 дня — сохраняйте объем), ЖЕЛТЫЙ (легкий подъем — сократите объем вдвое и добавьте отдых лежа), КРАСНЫЙ (обострение PEM — только режим покоя).",
            "Har tong charchoq, ortostatik puls, bosh tumani va uyquni 0-10 baholang: YASHIL (2 kun barqaror — joriy yengil reja), SARIQ (ozgina kuchayish — hajmni yarmiga kamaytirib gorizontal dam qoʻshing), QIZIL (PEM xuruji — toʻliq dam olish). Sariq/Qizilda zoʻriqmang.",
            "multisystem", "energy_pacing", "lcvd_pese", ["symptom_diary"],
            "1", "3-5 min daily check", None, "Daily",
            {"sets_min": 1, "sets_max": 1, "duration_min": 3, "duration_max": 5, "rpe_max": 9, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Use objective 48h Green streaks to guide all physical or cognitive progression.", 1, {}
        ),
        (
            "V1259_LCVD_004",
            "Seated-Task Substitution Kitchen-and-Grooming Orthostatic Conservation",
            "Замена стоячих бытовых задач на сидячие (кухня, уход) для экономии энергии",
            "Oshxona va shaxsiy parvarishda tik turishni oʻtirib bajarishga almashtirish",
            "Eliminate hidden orthostatic energy drain that consumes your daily envelope before rehab starts: place a sturdy high stool at the kitchen prep counter, bathroom sink, and shower (shower chair + lukewarm water, avoiding hot steam which dilates veins and spikes POTS HR). Keep tasks calm and nasal-breathed.",
            "Устраните скрытый ортостатический расход энергии: используйте устойчивый высокий табурет на кухне, у раковины и стул в душе (теплая, не горячая вода, чтобы избежать расширения сосудов и тахикардии при POTS). Выполняйте дела спокойно с носовым дыханием.",
            "Kunlik quvvatni yashirincha tugatuvchi uzoq tik turishni kamaytiring: oshxona stoli, rakvina va dushda stuldan foydalaning (POTS pulsini oshiruvchi issiq bugʻ oʻrniga iliq suv). Harakatlarni sokin burun nafasi bilan bajaring.",
            "multisystem", "functional_adl", "lcvd_pese", ["chair"],
            "Daily", "Seated ADL blocks", None, "Daily",
            {"sets_min": 1, "sets_max": 3, "duration_min": 10, "duration_max": 20, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Preserves energy budget for structured recumbent autonomic conditioning.", 1, {}
        ),
        (
            "V1259_LCVD_005",
            "Cognitive-Physical Alternating-Block Daily Energy Budgeting",
            "Чередование легких когнитивных и физических блоков для профилактики перегрузки",
            "Aqliy va jismoniy yengil bloklarni navbatlab kunlik energiya byudjetini boshqarish",
            "Remember that mental, emotional, and sensory effort draw from the EXACT same PESE energy pool as physical exercise: alternate 15-minute quiet cognitive tasks with 15 minutes eyes-closed sensory rest before attempting any 5-10 minute recumbent mobility session. Never stack heavy screen-work and exercise back-to-back.",
            "Помните, что умственная и сенсорная нагрузка расходует тот же энергетический пул PESE, что и физическая: чередуйте 15 мин спокойной умственной работы с 15 мин тихого отдыха с закрытыми глазами до любой 5-10-минутной лежачей разминки.",
            "Aqliy va hissiy yuklama ham jismoniy mashq bilan bir xil PESE energiya zaxirasini sarflaydi: 15 daqiqa tinch aqliy ishdan soʻng 15 daqiqa koʻzni yumib sokin dam oling, shundan keyingina 5-10 daqiqa yotgan harakat mashqini bajaring.",
            "multisystem", "energy_pacing", "lcvd_pese", ["timer"],
            "Daily", "15 min alternating blocks", None, "Daily",
            {"sets_min": 2, "sets_max": 4, "duration_min": 15, "duration_max": 30, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Maintain zero evening cognitive-fatigue rebound across 14 consecutive days.", 1, {}
        ),
        (
            "V1259_LCVD_006",
            "Supine Sensory-Quiet 15-Minute Parasympathetic Autonomic Reset",
            "15-минутная горизонтальная сенсорная разгрузка для парасимпатического восстановления",
            "Parasimpatik avtonom tiklanish uchun 15 daqiqalik sokin gorizontal dam olish",
            "Lie supine with calves elevated slightly on pillows (enhancing venous return), eyes softly covered, phone silenced (no scrolling/podcasts—true zero sensory input), letting breathing soften passively for 15 minutes midday and post-exertion. Lowers sympathetic overdrive and prevents afternoon Long COVID crashes.",
            "Лягте на спину со слегка приподнятыми на подушке голенями (улучшает венозный возврат), прикройте глаза в тишине без экрана и аудио на 15 минут в середине дня и после нагрузок для снижения симпатической гиперактивации и профилактики срывов.",
            "Venoz qaytishni yaxshilash uchun boldirlarni yostiqqa biroz koʻtarib chalqancha yoting, koʻzlarni yuming, telefon va ovozsiz (toʻliq sensor sokinlikda) kun oʻrtasi va mashqdan keyin 15 daqiqa tinch dam oling; bu simpatik zoʻriqishni pasaytiradi.",
            "multisystem", "autonomic_recovery", "lcvd_pese", ["bed", "pillow"],
            "1-2", "15 min true quiet rest", "15 min", "Daily",
            {"sets_min": 1, "sets_max": 2, "duration_min": 15, "duration_max": 20, "rpe_max": 9, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Keep as permanent daily autonomic anchor throughout Long COVID recovery.", 1, {}
        ),
        (
            "V1259_LCVD_007",
            "Pre-Emptive Scheduled Horizontal Rest Prior to Essential Exertion",
            "Превентивный плановый отдых лежа перед необходимой активностью (постковид)",
            "Zarur faollikdan oldin oldindan rejalashtirilgan gorizontal dam olish",
            "Before unavoidable appointments, showering, or gentle clinic visits, schedule 20 minutes of calm supine hydration (electrolyte water) and quiet nasal breathing BEFORE starting rather than waiting until symptoms flare. Proactive banking cuts post-appointment PEM severity dramatically.",
            "Перед неизбежным визитом к врачу или душем заранее запланируйте 20 минут спокойного отдыха лежа с электролитным питьем и тихим дыханием ДО начала нагрузки, не дожидаясь нарастания симптомов. Значительно снижает риск постнагрузочного срыва.",
            "Shifokor qabuli yoki dush kabi zarur tadbirlardan OLDIN belgilar kuchayishini kutmasdan 20 daqiqa elektrolitli suv ichib sokin gorizontal dam oling. Oldindan quvvat toʻplash keyingi PEM xavfini keskin kamaytiradi.",
            "multisystem", "energy_pacing", "lcvd_pese", ["bed", "water_bottle"],
            "1", "20 min pre-exertion", "20 min", "Before high-demand days",
            {"sets_min": 1, "sets_max": 1, "duration_min": 15, "duration_max": 20, "rpe_max": 9, "sessions_per_week_min": 3, "sessions_per_week_max": 7},
            "Combine with post-appointment 20-minute horizontal recovery.", 1, {}
        ),
        (
            "V1259_LCVD_008",
            "Symptom-Gated 10%-Maximum Weekly Volume-Cap Progression Audit",
            "Симптом-ориентированное правило прогрессии не более +10% объема в неделю",
            "Belgilar barqarorligiga qarab haftalik hajmni koʻpi bilan 10% oshirish nazorati",
            "Never escalate exercise on a rigid calendar: increase total weekly recumbent duration or repetitions by AT MOST 10% ONLY after completing 10-14 consecutive Green-zone days with zero delayed 24-48h fatigue, heart-rate rebound, or sleep worsening. If any PEM symptom surfaces, immediately step back to the last stable volume.",
            "Никогда не наращивайте нагрузку по жесткому календарю: увеличивайте недельный объем НЕ БОЛЕЕ чем на 10% и ТОЛЬКО после 10-14 подряд стабильных дней без отсроченной усталости через 24-48 ч или ухудшения сна. При любых признаках PEM сразу вернитесь на шаг назад.",
            "Yuklamani hech qachon qatʼiy taqvim boʻyicha oshirmang: faqat 10-14 kun ketma-ket 24-48 soatlik kechikkan charchoqsiz va uyqu buzilishisiz yashil kunlardan keyingina haftalik hajmni KOʻPI BILAN 10% oshiring. PEM belgisi chiqsa darhol oldingi darajaga qayting.",
            "multisystem", "energy_pacing", "lcvd_pese", ["symptom_diary"],
            "1", "Weekly pacing review", None, "1x/week",
            {"sets_min": 1, "sets_max": 1, "duration_min": 5, "duration_max": 10, "rpe_max": 9, "sessions_per_week_min": 1, "sessions_per_week_max": 1},
            "Enforces safe, individualized, PESE-respecting autonomic progression.", 2, {}
        ),
    ]
    exercises.extend(_pack_lcvd(pese_rows, base_def))

    # 2. Recumbent & Supine POTS Autonomic Reconditioning — Levine-Adapted (10: LCVD_009 .. LCVD_018)
    pots_def = dict(base_def)
    pots_def["pmids"] = ["20579544", "26690066", "37586104"]
    pots_def["conds"] = ["post_covid_pots_dysautonomia", "pots", "orthostatic_intolerance", "long_covid"]
    pots_rows = [
        (
            "V1259_LCVD_009",
            "Supine Flat-Mat Ankle-Pump and Calf-Squeeze Venous-Return Primer",
            "Активация венозного возврата (насос стоп и сжатие икр) лежа при постковидном POTS",
            "Post-kovid POTS da gorizontal gilamchada toʻpiq nasosi va boldir siqish mashqi",
            "Lie completely flat on a mat (zero orthostatic pooling) with a glass of electrolyte water consumed 20 minutes prior. Perform rhythmic bilateral ankle dorsiflexion-plantarflexion pumps alternating with 3-second gentle calf squeezes while breathing softly through the nose (2x15, 60s quiet rest) to prime stroke volume safely.",
            "Лягте полностью горизонтально на коврик (нулевой ортостатический застой), выпив электролитной воды за 20 мин до занятия. Чередуйте ритмичные движения стопами и мягкие 3-секундные напряжения икр при спокойном носовом дыхании (2x15, отдых 60 с).",
            "20 daqiqa oldin elektrolitli suv ichib, gilamchada toʻliq gorizontal yoting (ortostatik dimlanishsiz). Burun orqali sokin nafas olib ritmik toʻpiq nasosi va 3 soniyalik yumshoq boldir siqishni navbatlang (2x15, 60 s dam).",
            "ankle_foot", "autonomic_reconditioning", "lcvd_pots_supine", ["mat"],
            "2", "15 pumps", "3 seconds", "5x/week",
            {"sets_min": 2, "sets_max": 2, "reps_min": 15, "reps_max": 15, "hold_min": 3, "hold_max": 3, "rpe_max": 10, "rest_seconds": 60, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Progress to supine alternating straight-leg raises once 14 days crash-free.", 1, {}
        ),
        (
            "V1259_LCVD_010",
            "Supine Hook-Lying Slow Alternating Straight-Leg Raise (Zero Orthostasis)",
            "Медленные поочередные подъемы прямой ноги лежа без ортостатической нагрузки (POTS)",
            "POTS da ortostatik stresssiz chalqancha yotib tekis oyoqni navbatma-navbat sekin koʻtarish",
            "Lie flat with left knee bent (foot flat protecting low back) and right leg straight. Exhale softly lifting the straight right leg slowly to match the height of the bent knee (45 degrees) without gripping neck or holding breath, pause 1 second, and lower over 3 seconds (1-2x6-8/side, 90s supine rest). Builds quadriceps pump horizontally.",
            "Лягте ровно: левое колено согнуто (стопа на коврике), правая нога прямая. На мягком выдохе медленно поднимите прямую правую ногу до уровня согнутого колена (45°), удержите 1 с и опустите за 3 с (1-2x6-8/нога, отдых 90 с). Укрепляет мышцы ног без вертикальной нагрузки.",
            "Chap tizzani bukib, oʻng oyoqni tekis uzatib chalqancha yoting. Nafasni ushlamasdan yumshoq chiqarishda tekis oʻng oyoqni bukilgan tizza sathigacha (45°) sekin koʻtaring, 1 s tutib 3 s da tushiring (1-2x6-8/oyoq, 90 s dam).",
            "lower_extremity", "strength_supine", "lcvd_pots_supine", ["mat"],
            "1-2", "6-8/side", "1 second", "2-3x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 6, "reps_max": 8, "hold_min": 1, "hold_max": 1, "rpe_max": 11, "rest_seconds": 90, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Progress cautiously to 2x10/side only with zero 48-hour PEM symptom uptick.", 2, {}
        ),
        (
            "V1259_LCVD_011",
            "Supine Low-Rep Glute Bridge (Autonomic-Safe Posterior-Chain Pump)",
            "Низкоповторный ягодичный мост лежа для венозной помпы при постковидном POTS",
            "Post-kovid POTS da avtonom-xavfsiz kam takrorli chalqancha dumba koʻprigi",
            "Lie flat with knees bent and feet hip-width. Exhale gently pressing through heels to lift hips smoothly into a low-to-mid bridge (avoid extreme lumbar arch or breath-holding), pause 2 seconds activating glutes and hamstrings—the body's largest venous blood reservoir pumps—and lower slowly over 3 seconds (1-2x6-8, 90s quiet rest).",
            "Лягте ровно с согнутыми коленями. На мягком выдохе плавно поднимите таз через опору на пятки до комфортного невысокого моста, удержите 2 с, активируя ягодицы и заднюю поверхность бедер (главный мышечный насос), и опустите за 3 с (1-2x6-8, отдых 90 с).",
            "Tizzalarni bukib tekis yoting. Nafasni ushlamasdan yumshoq chiqarib tovonlarga tayanib tosni oʻrtacha koʻprikka koʻtaring, 2 s tuting (dumba-son eng katta venoz nasos) va 3 s da sekin tushiring (1-2x6-8, 90 s tinch dam).",
            "hip_pelvis", "strength_supine", "lcvd_pots_supine", ["mat"],
            "1-2", "6-8", "2 seconds", "2-3x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 6, "reps_max": 8, "hold_min": 2, "hold_max": 2, "rpe_max": 11, "rest_seconds": 90, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Add 2 reps every 2 crash-free weeks up to 2x12.", 2, {}
        ),
        (
            "V1259_LCVD_012",
            "Supine Elastic-Band Horizontal Bilateral Leg Press (Levine Strength)",
            "Горизонтальный жим ногами с лентой лежа (силовой блок протокола Левина)",
            "Levine protokoli boʻyicha chalqancha yotib elastik tasma bilan gorizontal oyoq itarish",
            "Levine POTS protocol emphasizes horizontal lower-limb strengthening to expand skeletal-muscle venous compression: lie flat looping a light resistance band around both soles holding ends at hips. Exhale smoothly extending legs straight forward at 45 degrees over 2 seconds, return over 3 seconds (2x8-10, 90s flat rest). Keep HR inside POTS Zone-1 cap.",
            "Протокол Левина делает акцент на горизонтальном укреплении ног для улучшения венозного возврата: лежа ровно с легкой лентой на стопах, на выдохе плавно выпрямляйте ноги под углом 45° за 2 с и возвращайте за 3 с (2x8-10, отдых 90 с лежа). Контролируйте пульс.",
            "Levine POTS protokoli gorizontal oyoq kuchini oshirishga tayanadi: chalqancha yotib yengil tasmani ikkala tovonga iling, nafas chiqarishda oyoqlarni 45° burchakda 2 s oldinga itaring va 3 s da qaytaring (2x8-10, 90 s gorizontal dam).",
            "lower_extremity", "strength_supine", "lcvd_pots_supine", ["mat", "resistance_band"],
            "2", "8-10", None, "2x/week",
            {"sets_min": 2, "sets_max": 2, "reps_min": 8, "reps_max": 10, "rpe_max": 12, "rest_seconds": 90, "sessions_per_week_min": 2, "sessions_per_week_max": 2},
            "Progress band tension gently once 2x12 stays completely PEM-free.", 3, {}
        ),
        (
            "V1259_LCVD_013",
            "Sidelying Hip-Abduction Clamshell (Zero-Orthostatic-Stress Glute Pump)",
            "«Ракушка» лежа на боку для укрепления ягодиц без ортостатической нагрузки",
            "Ortostatik stresssiz yonboshlab yotib chigʻanoq (clamshell) son ochish mashqi",
            "Lie comfortably on your side with head supported on a pillow, hips stacked, knees bent 45 degrees and ankles together. Exhale calmly lifting the top knee smoothly 20-30 cm without rolling your pelvis backward, pause 2 seconds, and lower slowly (1-2x8-10/side, 60s rest). Strengthens hip stabilizers with zero standing tachycardia.",
            "Лягте удобно на бок с подушкой под головой, согнув колени под 45° и соединив лодыжки. На спокойном выдохе плавно поднимите верхнее колено на 20-30 см без завала таза назад, удержите 2 с и опустите (1-2x8-10/сторону, отдых 60 с).",
            "Bosh ostiga yostiq qoʻyib yonboshlab yoting, tizzalarni 45° bukib toʻpiqlarni birlashtiring. Tosni orqaga burmasdan sokin nafas chiqarishda ustki tizzani 20-30 sm koʻtaring, 2 s tuting va sekin tushiring (1-2x8-10/tomon, 60 s dam).",
            "hip_pelvis", "strength_supine", "lcvd_pots_supine", ["mat", "pillow"],
            "1-2", "8-10/side", "2 seconds", "2-3x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 8, "reps_max": 10, "hold_min": 2, "hold_max": 2, "rpe_max": 11, "rest_seconds": 60, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Add ultra-light loop band above knees only after 2 weeks crash-free.", 2, {}
        ),
        (
            "V1259_LCVD_014",
            "Supine Elastic-Band Upper-Back Pull-Apart (Postural Horizontal Activation)",
            "Разведение легкой ленты лежа на спине для активации мышц спины при POTS",
            "POTS da chalqancha yotib yengil tasmani ikki tomonga kerish (yuqori bel faollashuvi)",
            "Lie supine with knees bent holding a very light resistance band straight above chest width with soft elbows. Exhale gently widening hands apart 15-20 cm drawing shoulder blades smoothly down into the mat (never shrugging or breath-holding), pause 1 second, and return slowly (1-2x8-10). Rebuilds postural endurance horizontally.",
            "Лежа на спине с согнутыми коленями, держите очень легкую ленту над грудью со слегка мягкими локтями. На мягком выдохе разведите кисти на 15-20 см, мягко прижимая лопатки к коврику (1 с), и плавно верните (1-2x8-10).",
            "Tizzalarni bukib chalqancha yoting, koʻkrak ustida juda yengil tasmani ushlang. Nafas chiqarishda qoʻllarni 15-20 sm yonlarga kerib kuraklarni gilamchaga yumshoq bosing (1 s) va sekin qaytaring (1-2x8-10).",
            "upper_back", "strength_supine", "lcvd_pots_supine", ["mat", "resistance_band"],
            "1-2", "8-10", "1 second", "2x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 8, "reps_max": 10, "hold_min": 1, "hold_max": 2, "rpe_max": 11, "rest_seconds": 60, "sessions_per_week_min": 2, "sessions_per_week_max": 2},
            "Progress to seated band rows once upright tolerance improves.", 2, {}
        ),
        (
            "V1259_LCVD_015",
            "Recumbent Stationary-Cycle Month-1 Levine Base-Pace Conditioning (POTS)",
            "Горизонтальный велотренажер (Месяц 1 протокола Левина: базовый темп при POTS)",
            "Levine 1-oy protokoli: POTS da yotiq velotrenajyorda past zona bazaviy mashqi",
            "Core Levine/Dallas POTS protocol (PMID:20579544, 26690066 — ONLY for patients cleared of severe PEM): wear compression socks, hydrate beforehand, and ride a fully recumbent bike 3 min very easy warm-up, 8-12 min gentle Zone-1 base pace (Borg RPE 11-12, strictly conversational, HR below PESE cap), and 3 min slow cool-down, followed by 10 min supine recovery.",
            "Базовый протокол Левина (PMID:20579544, 26690066 — только при отсутствии тяжелого PEM): в компрессионных гольфах после гидратации выполните на горизонтальном велотренажере 3 мин разминки, 8-12 мин базовой зоны (RPE 11-12) и 3 мин заминки, затем 10 мин лежа.",
            "Asosiy Levine/Dallas POTS protokoli (PMID:20579544, 26690066 — faqat ogʻir PEM yoʻqligi tasdiqlanganda): kompressiya paypoq va yetarli suv bilan yotiq velotrenajyorda 3 daq qizdirish, 8-12 daq yengil bazaviy zona (Borg RPE 11-12) va 3 daq sovutish, soʻng 10 daq yotib dam olish.",
            "cardiovascular", "aerobic_recumbent", "lcvd_pots_recumbent", ["recumbent_bike", "hr_monitor"],
            "1", "8-12 min main (+warm/cool)", None, "3x/week (non-consecutive)",
            {"sets_min": 1, "sets_max": 1, "duration_min": 12, "duration_max": 18, "rpe_max": 12, "sessions_per_week_min": 3, "sessions_per_week_max": 3},
            "Add 2 minutes every 2 crash-free weeks targeting 25-30 min recumbent before upright transition.", 4, {"safety": "moderate", "sup": "therapist_supervised"}
        ),
        (
            "V1259_LCVD_016",
            "Recumbent Seated-Rower Horizontal Rhythmic Autonomic Conditioning",
            "Ритмичная гребля в горизонтальной посадке для вегетативной адаптации при POTS",
            "POTS da avtonom moslashuv uchun gorizontal eshkak ergometrida ritmik mashq",
            "Levine-recommended horizontal full-body modality (non-PEM POTS): set rowing damper ultra-low (level 1-2) and take smooth rhythmic strokes at 16-20 strokes/min emphasizing gentle leg drive and nasal/exhale control for 8-15 minutes at RPE 11-12, avoiding hard sprints. Expands plasma volume and cardiac stroke volume without gravity pooling.",
            "Рекомендуемый протоколом Левина горизонтальный тренажер: установите заслонку на 1-2 и выполняйте плавные ритмичные гребки (16-20/мин) с мягким толчком ногами 8-15 минут при RPE 11-12. Способствует росту объема плазмы и ударного объема сердца без ортостатического застоя.",
            "Levine tavsiya etgan gorizontal usul: qarshilikni 1-2 darajaga qoʻyib 16-20 zarba/daq silliq ritmda 8-15 daqiqa (RPE 11-12) ishlang. Tortishish kuchi dimlanishisiz plazma hajmi va yurak zarb hajmini oshiradi.",
            "cardiovascular", "aerobic_recumbent", "lcvd_pots_recumbent", ["rowing_ergometer", "hr_monitor"],
            "1", "8-15 min", None, "2-3x/week",
            {"sets_min": 1, "sets_max": 1, "duration_min": 8, "duration_max": 15, "rpe_max": 12, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Progress duration by 2 minutes biweekly only with zero 48-hour symptom flare.", 4, {"safety": "moderate"}
        ),
        (
            "V1259_LCVD_017",
            "Chest-Deep Cool-to-Neutral Aquatic Walking (Hydrostatic-Compression POTS Cardio)",
            "Ходьба по грудь в прохладно-нейтральной воде (гидростатическая компрессия при POTS)",
            "POTS da gidrostatik siqish beruvchi salqin-neytral suvda koʻkrak chuqurligida yurish",
            "Water at 27-29 C (NEVER hot spas/jacuzzis >32 C which worsen POTS pooling!) provides uniform hydrostatic pressure around the legs and abdomen acting like a full-body compression garment, sharply blunting orthostatic HR rise. Walk calmly chest-deep 10-15 minutes at RPE 11-12, exiting slowly with immediate cool electrolyte hydration.",
            "Вода 27-29 C (НИКОГДА не горячий бассейн >32 C!) создает равномерное гидростатическое давление на ноги и живот, действуя как компрессионный костюм и снижая тахикардию при POTS. Спокойно идите по грудь в воде 10-15 минут (RPE 11-12), выходя плавно.",
            "27-29 C suv (hech qachon >32 C issiq hovuz emas!) oyoq va qorinni bir tekis gidrostatik bosib kompressiya vazifasini bajaradi va POTS taxikardiyasini pasaytiradi. Koʻkrak chuqurligida 10-15 daqiqa (RPE 11-12) sekin yuring va asta chiqing.",
            "cardiovascular", "aerobic_aquatic", "lcvd_pots_aquatic", ["swimming_pool"],
            "1", "10-15 min", None, "2x/week",
            {"sets_min": 1, "sets_max": 1, "duration_min": 10, "duration_max": 15, "rpe_max": 12, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Extend to 20 minutes gradually if completely free of post-swim fatigue crash.", 3, {}
        ),
        (
            "V1259_LCVD_018",
            "Month-3 Graded Semi-Recumbent-to-Upright Stationary Cycling Transition",
            "Переход к вертикальному велотренажеру с 3-го месяца адаптации при POTS",
            "POTS moslashuvining 3-oyida yotiqdan vertikal velotrenajyorga bosqichli oʻtish",
            "Initiate ONLY after 8-12 weeks of stable symptom-free recumbent conditioning (25-30 min): replace ONE weekly recumbent session with a semi-upright or upright stationary bike starting at 10-15 minutes low watts (RPE 11-12), monitoring upright HR delta and 48h PEM status closely before adding additional upright sessions.",
            "Начинайте ТОЛЬКО после 8-12 недель стабильных горизонтальных тренировок по 25-30 мин: замените ОДНУ сессию в неделю на вертикальный велотренажер (10-15 мин при RPE 11-12), строго контролируя прирост ЧСС и состояние через 48 ч.",
            "FAQAT 8-12 hafta davomida 25-30 daqiqalik barqaror yotiq mashqlardan soʻng boshlang: haftada BITTA mashgʻulotni 10-15 daqiqalik past yuklamali vertikal velotrenajyorga (RPE 11-12) almashtirib, puls oʻsishi va 48 soatlik holatni kuzating.",
            "cardiovascular", "aerobic_transition", "lcvd_pots_upright", ["stationary_bike", "hr_monitor"],
            "1", "10-15 min upright trial", None, "1-2x/week (Month 3+)",
            {"sets_min": 1, "sets_max": 1, "duration_min": 10, "duration_max": 15, "rpe_max": 12, "sessions_per_week_min": 1, "sessions_per_week_max": 2},
            "Gradually shift ratio to 2 upright + 1 recumbent once orthostatic HR normalizes.", 5, {"safety": "moderate", "sup": "therapist_supervised"}
        ),
    ]
    exercises.extend(_pack_lcvd(pots_rows, pots_def))

    # 3. Diaphragmatic, Nasal & Vagal Breathing Retraining (8: LCVD_019 .. LCVD_026)
    br_rows = [
        (
            "V1259_LCVD_019",
            "Supine 4-Second Nasal Inhale / 6-Second Nasal Exhale Vagal Pacing",
            "Вагальное носовое дыхание лежа 4 с вдох / 6 с выдох при постковиде",
            "Post-kovidda chalqancha yotib 4 s burun nafas olish / 6 s chiqarish vagal ritmi",
            "Lie comfortably supine with knees supported over a pillow and one hand resting lightly over the diaphragm. Inhale quietly through the nose for 4 seconds allowing gentle belly rise, then exhale softly through the nose for 6 seconds (~6 breaths/min) for 8-10 minutes to quiet sympathetic arousal and stabilize disordered Long COVID breathing patterns.",
            "Лягте удобно на спину с валиком под коленями и рукой на диафрагме. Тихо вдохните носом на 4 секунды с мягким движением живота, затем плавно выдохните носом на 6 секунд (~6 вдохов/мин) 8-10 минут для нормализации вегетативного баланса при постковиде.",
            "Tizzalar ostiga yostiq qoʻyib qulay yoting, bir qoʻl qorinda. 8-10 daqiqa davomida burundan 4 soniya sokin nafas olib 6 soniya yumshoq chiqaring (~6 sikl/daq); bu simpatik zoʻriqish va buzilgan nafas ritmini barqarorlashtiradi.",
            "thorax", "breathing_vagal", "lcvd_breathing", ["mat", "pillow"],
            "1", "8-10 min", None, "1-2x/day",
            {"sets_min": 1, "sets_max": 1, "duration_min": 8, "duration_max": 10, "rpe_max": 9, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Use daily morning/evening and whenever palpitations or air-hunger surface.", 1, {}
        ),
        (
            "V1259_LCVD_020",
            "Sidelying Rib-Cage Lateral-Expansion Gentle Mobility Breathing",
            "Мягкое боковое расширение ребер лежа на боку при постковидной одышке",
            "Post-kovid hansirashida yonboshlab yotib qovurgʻalarni yumshoq yon kengaytirish nafasi",
            "Lie comfortably on your left side with head cushioned and knees softly bent, placing your right palm lightly over the upper right lateral ribs. Inhale gently through the nose directing soft expansion sideways into your palm (never forcing a deep gasp), exhale silently and effortlessly for 6-8 breaths, then roll gently onto the opposite side.",
            "Лягте удобно на левый бок с согнутыми коленями, положив правую ладонь на боковые ребра сверху. На мягком носовом вдохе направьте плавное расширение под ладонь без форсированного усилия, спокойно выдохните (6-8 вдохов), затем повернитесь на другой бок.",
            "Chap yoningizda tizzalarni bukib yoting, oʻng kaftni ustki oʻng qovurgʻalarga yengil qoʻying. Kuchanmasdan burundan yumshoq nafas olib qovurgʻalarni kaft tomon kengaytiring va jim chiqaring (6-8 nafas), soʻng ikkinchi yonga buriling.",
            "thorax", "breathing_mobility", "lcvd_breathing", ["mat", "pillow"],
            "2", "6-8 breaths/side", None, "Daily",
            {"sets_min": 2, "sets_max": 2, "reps_min": 6, "reps_max": 8, "rpe_max": 10, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Restores effortless lateral rib excursion in post-COVID dysfunctional breathing.", 2, {}
        ),
        (
            "V1259_LCVD_021",
            "Seated Relaxed-Shoulder Nasal-Breathing Speaking-Cadence Coordination",
            "Координация носового дыхания и спокойной речи сидя при постковиде",
            "Post-kovidda oʻtirib yelkalarni boʻshatib burun nafasi va nutq ritmini moslash",
            "Many Long COVID patients experience 'talking breathlessness' from upper-chest mouth-gasping: sit supported dropping shoulders, take one quiet nasal breath before reading aloud a short 6-to-8-word phrase calmly, pause 1 second to inhale silently through the nose again, and continue for 3-5 minutes without rushing or shoulder hiking.",
            "При постковиде часто возникает одышка при разговоре из-за ротового верхнегрудного дыхания: сидя с опущенными плечами, делайте тихий вдох носом, спокойно произносите фразу из 6-8 слов, пауза 1 с на тихий вдох носом (3-5 мин).",
            "Post-kovidda koʻp bemorlar ogʻizdan tez nafas olish sababli gaplashganda hansiraydi: yelkalarni tushirib oʻtiring, jim burun nafasi olib 6-8 soʻzli gapni osoyishta ayting, 1 s tanaffusda yana burundan nafas oling (3-5 daq).",
            "thorax", "breathing_coordination", "lcvd_breathing", ["chair"],
            "1-2", "3-5 min", None, "Daily",
            {"sets_min": 1, "sets_max": 2, "duration_min": 3, "duration_max": 5, "rpe_max": 10, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Apply naturally during phone calls and workplace meetings.", 2, {}
        ),
        (
            "V1259_LCVD_022",
            "Gentle Humming Bhramari Nasal-Exhale Nitric-Oxide Resonance Drill",
            "Мягкое носовое гудение на выдохе (Бхрамари) для вагусной релаксации при постковиде",
            "Post-kovidda vagal tinchlanish uchun burun orqali yumshoq gʻingʻillab chiqarish (Bhramari)",
            "Sit comfortably tall with lips gently closed and tongue resting behind upper teeth. Inhale softly through the nose for 3-4 seconds, then exhale slowly through the nose producing a soft, low, soothing 'mmmm' hum for 6-8 seconds feeling gentle vibration across nasal sinuses and throat (boosts endogenous nasal nitric oxide and vagal tone). Perform 6-8 calm cycles.",
            "Сядьте удобно с мягко сомкнутыми губами. Тихо вдохните носом на 3-4 с, затем медленно выдыхайте через нос с мягким низким гудением «м-м-м» на 6-8 с, ощущая легкую вибрацию в пазухах и горле (повышает назальный оксид азота и вагусный тонус). 6-8 циклов.",
            "Lablarni yumshoq yopib qulay oʻtiring. Burundan 3-4 s sokin nafas oling, soʻng burun orqali 6-8 soniya past yumshoq «mmm» tovushi bilan gʻingʻillab chiqaring (burun boʻshligʻida yengil tebranish sezilsin — vagal tonusni oshiradi). 6-8 sikl.",
            "thorax", "breathing_vagal", "lcvd_breathing", ["chair"],
            "1-2", "6-8 hums", "6-8 seconds", "Daily",
            {"sets_min": 1, "sets_max": 2, "reps_min": 6, "reps_max": 8, "hold_min": 6, "hold_max": 8, "rpe_max": 9, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Stop immediately if mild dizziness occurs; never force lung emptying.", 1, {}
        ),
        (
            "V1259_LCVD_023",
            "Supine Abdominal-Relaxation Sigh-Release for Disordered Breathing Pattern",
            "Расслабление живота и мягкий сброс напряжения дыхания лежа при постковиде",
            "Buzilgan nafas ritmida chalqancha yotib qorinni boʻshatish va yengil xoʻrsinish mashqi",
            "Post-COVID breathing pattern disorder (BPD) often involves unconscious chronic abdominal gripping and frequent deep sighing: lie flat with knees over pillows, consciously let the belly go completely soft and heavy ('un-brace'), take 1 quiet nasal inhale followed by an effortless silent let-go exhalation with a 2-second natural rest pause at bottom (5-8 min).",
            "Постковидная дисфункция дыхания часто сопровождается хроническим напряжением живота: лежа с валиком под коленями, осознанно полностью расслабьте мышцы живота, выполняйте тихий вдох носом и полностью пассивный сброс выдоха с естественной 2-секундной паузой покоя (5-8 мин).",
            "Post-kovid nafas buzilishida qorin mushagi doimiy tarang turadi: tizzalar ostiga yostiq qoʻyib yoting, qorinni ongli ravishda toʻliq boʻshating, sokin burun nafasidan soʻng kuchanmasdan chiqarib oxirida 2 soniya tabiiy tinch pauza qiling (5-8 daq).",
            "thorax", "breathing_retraining", "lcvd_breathing", ["mat", "pillow"],
            "1", "5-8 min", "2 seconds", "Daily",
            {"sets_min": 1, "sets_max": 1, "duration_min": 5, "duration_max": 8, "hold_min": 2, "hold_max": 2, "rpe_max": 9, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Eliminate unconscious upper-chest sighing and abdominal bracing habits.", 1, {}
        ),
        (
            "V1259_LCVD_024",
            "Supported Semi-Prone Posterior-Basal Quiet Expansion Breathing",
            "Спокойное заднебазальное дыхание в полупронационном положении на подушках",
            "Yostiqlarda yarim-qorin holatida orqa-pastki oʻpka sokin nafas mashqi",
            "Lie comfortably in a gentle three-quarter prone position hugging a supportive pillow beneath chest and knee (avoiding neck twist or shoulder strain). Breathe softly through the nose feeling subtle warmth and movement along the lower back ribs for 5 minutes—improving dorsal ventilation-perfusion matching comfortably with zero exertion.",
            "Лягте удобно на три четверти на живот, обхватив подушку под грудью и согнутым коленом без скручивания шеи. Дышите мягко через нос, ощущая спокойное движение нижних задних ребер 5 минут для улучшения вентиляции задних отделов легких.",
            "Boʻyinni buramasdan koʻkrak va bukilgan tizza ostiga yostiq qoʻyib uch-chorak qorin holatida qulay yoting. 5 daqiqa davomida burundan yumshoq nafas olib beldagi pastki qovurgʻalar harakatini his qiling.",
            "thorax", "breathing_mechanics", "lcvd_breathing", ["bed", "pillow"],
            "1", "5 min/side", "5 min", "Daily",
            {"sets_min": 1, "sets_max": 1, "duration_min": 5, "duration_max": 10, "rpe_max": 9, "sessions_per_week_min": 5, "sessions_per_week_max": 7},
            "Skip if prone triggers reflux, chest tightness, or neck discomfort.", 1, {}
        ),
        (
            "V1259_LCVD_025",
            "Sidelying Open-Book Thoracic Stretch Synchronized With Slow Exhale",
            "«Открытая книга» лежа на боку с синхронизацией медленного выдоха (постковид)",
            "Yonboshlab yotib sekin nafas chiqarish bilan «ochiq kitob» koʻkrak choʻzishi",
            "Lie on your side with knees bent 90 degrees stacked on a pillow and both arms extended straight forward palm-to-palm. Inhale calmly, then exhale slowly opening the top arm smoothly across your chest in a gentle arc only as far as comfortable (no forcing), take 2 quiet breaths in the open position, and close back smoothly (4-5 reps/side).",
            "Лягте на бок с согнутыми под 90° коленями и вытянутыми вперед ладонями вместе. Спокойно вдохните, на медленном выдохе плавно раскройте верхнюю руку дугой назад в комфортной амплитуде, сделайте 2 тихих вдоха и плавно вернитесь (4-5 раз на сторону).",
            "Yonboshlab tizzalarni 90° bukib qoʻllarni oldinga kaftma-kaft uzating. Tinch nafas olib, sekin chiqarishda ustki qoʻlni qulay darajagacha yoy boʻylab oching, ochiq holatda 2 sokin nafas olib qaytaring (4-5/tomon).",
            "thoracic_spine", "mobility", "lcvd_mobility", ["mat", "pillow"],
            "1", "4-5/side", "6 seconds", "3-5x/week",
            {"sets_min": 1, "sets_max": 1, "reps_min": 4, "reps_max": 5, "hold_min": 5, "hold_max": 8, "rpe_max": 10, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Relieves thoracic cage stiffness that restricts easy diaphragmatic descent.", 2, {}
        ),
        (
            "V1259_LCVD_026",
            "Supine Progressive Muscle Relaxation (Jaw, Neck & Upper-Trapezius Release)",
            "Прогрессивная мышечная релаксация челюсти, шеи и надплечий лежа",
            "Chalqancha yotib jagʻ, boʻyin va yelka tarangligini bosqichma-bosqich boʻshatish",
            "Lie flat with eyes closed. Gently contract ONE small muscle group at only 20-30% effort for 3 seconds (clench jaw softly -> release 10s; lift shoulders 2 cm -> drop heavy 10s; make gentle fists -> open soft 10s) pairing every release with a slow nasal sigh. Downregulates hypervigilant autonomic nervous system without expending energy.",
            "Лежа ровно с закрытыми глазами, мягко напрягайте ОДНУ малую группу мышц на 20-30% усилия на 3 с (челюсть -> сброс 10 с; плечи -> сброс 10 с; кисти -> сброс 10 с), сочетая расслабление с тихим выдохом. Снижает вегетативное напряжение без траты энергии.",
            "Koʻzlarni yumib tekis yoting. Har bir kichik mushak guruhini (jagʻ, yelka, musht) atigi 20-30% kuch bilan 3 soniya yengil taranglashtirib, sekin burun chiqarishi bilan 10 soniya toʻliq ogʻir boʻshating. Energiya sarflamasdan avtonom asabni tinchlantiradi.",
            "cervical_spine", "autonomic_recovery", "lcvd_breathing", ["mat", "pillow"],
            "1", "6-8 min guided", None, "Daily (pre-sleep)",
            {"sets_min": 1, "sets_max": 1, "duration_min": 6, "duration_max": 10, "rpe_max": 9, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Supports deeper restorative sleep and lower morning resting HR.", 1, {}
        ),
    ]
    exercises.extend(_pack_lcvd(br_rows, base_def))

    # 4. Symptom-Titrated Functional Walking & Orthostatic Transitions (8: LCVD_027 .. LCVD_034)
    wk_rows = [
        (
            "V1259_LCVD_027",
            "Three-Stage Orthostatic Transition Pause-and-Calf-Pump Drill (Long COVID)",
            "Трехэтапный подъем с паузами и насосом голени при постковидном POTS",
            "Post-kovid POTS da 3 bosqichli tanaffus va boldir nasosi bilan tik turish",
            "Before getting up from bed or horizontal rest: pause 30 seconds seated performing 15 brisk ankle pumps, stand smoothly beside a counter pausing 20 seconds while gently squeezing calves and glutes without locking knees, and begin walking ONLY once vision is clear and HR spike settles. Immediately sit if presyncope or chest tightness appears.",
            "Перед подъемом с кровати: 30 с посидите на краю с 15 движениями стоп, плавно встаньте у опоры и 20 с мягко сжимайте икры и ягодицы (не блокируя колени), начинайте ходьбу ТОЛЬКО после стабилизации зрения и пульса. При головокружении сразу сядьте.",
            "Yotoqdan turishdan oldin: karavot chetida 30 s oʻtirib 15 marta toʻpiq nasosi qiling, tayanch yonida turib 20 s boldir va dumbani yumshoq qising (tizzani qulflamang), koʻz tinib puls tinchlangach yuring. Bosh aylansa darhol oʻtiring.",
            "cardiovascular", "orthostatic", "lcvd_functional", ["bed"],
            "Daily", "Every rising transition", "20-30 seconds", "Daily",
            {"sets_min": 1, "sets_max": 3, "reps_min": 3, "reps_max": 5, "hold_min": 20, "hold_max": 30, "rpe_max": 10, "sessions_per_week_min": 7, "sessions_per_week_max": 7},
            "Eliminates morning dizziness and standing HR overshoot.", 2, {}
        ),
        (
            "V1259_LCVD_028",
            "Counter-Supported Standing Heel-Raise Venous-Pump Conditioning (POTS)",
            "Подъемы на носки стоя с опорой для венозной помпы при постковиде",
            "Post-kovidda stolchet tayanchida venoz nasos uchun tovon koʻtarish mashqi",
            "Stand facing a sturdy counter wearing compression stockings if prescribed. Exhale gently rising smoothly onto both balls of feet over 2 seconds, hold 1 second activating the calf venous pump, and lower slowly over 3 seconds for strictly 1-2 sets of 8-10 reps resting seated 90 seconds between sets. Stop immediately if standing HR exceeds your PESE cap.",
            "Встаньте у устойчивой столешницы (в компрессионных гольфах, если назначены). На мягком выдохе плавно поднимитесь на носки за 2 с, удержите 1 с и опустите за 3 с (1-2x8-10, отдых сидя 90 с). Немедленно остановитесь при превышении порога ЧСС.",
            "Buyurilgan boʻlsa kompressiya paypoqda stolchet yonida turing. Yumshoq nafas chiqarib 2 s da oyoq uchiga koʻtariling, 1 s tuting va 3 s da tushing (1-2x8-10, 90 s oʻtirib dam). Puls PESE chegarasidan oshsa darhol toʻxtating.",
            "ankle_foot", "strength_upright", "lcvd_functional", ["chair"],
            "1-2", "8-10", "1 second", "2-3x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 8, "reps_max": 10, "hold_min": 1, "hold_max": 1, "rpe_max": 11, "rest_seconds": 90, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Progress cautiously to 2x12 only with zero 48-hour delayed fatigue.", 3, {}
        ),
        (
            "V1259_LCVD_029",
            "3-Minute Flat Indoor Slow-Walk With Pre/Post HR & Symptom Gate",
            "3-минутная спокойная ходьба в помещении с контролем ЧСС и симптомов до/после",
            "Oldin va keyin puls hamda belgi nazorati bilan bino ichida 3 daqiqalik sekin yurish",
            "Entry-level upright walking probe for recovering Long COVID (Green days only): record resting HR and fatigue (0-10), walk slowly indoors on flat ground for strictly 3 minutes breathing smoothly through the nose (RPE <=11, HR below ceiling), then lie horizontal 10 minutes checking HR recovery and logging 24-48h response.",
            "Стартовая проба ходьбы (только в «зеленые» дни): запишите ЧСС покоя и усталость (0-10), спокойно идите 3 минуты по ровному полу с носовым дыханием (RPE <=11, ЧСС ниже порога), затем полежите 10 минут и оцените реакцию через 24-48 ч.",
            "Boshlangʻich yurish sinovi (faqat yashil kunlarda): tinchlikdagi puls va charchoqni (0-10) qayd etib, bino ichida tekis polda burun nafasi bilan qatʼiy 3 daqiqa sekin yuring (RPE <=11), soʻng 10 daqiqa gorizontal dam olib 24-48 soatlik javobni kuzating.",
            "cardiovascular", "aerobic_gentle", "lcvd_walking", ["hr_monitor", "timer"],
            "1", "3 min walk + 10 min rest", None, "3x/week (non-consecutive)",
            {"sets_min": 1, "sets_max": 1, "duration_min": 3, "duration_max": 5, "rpe_max": 11, "sessions_per_week_min": 3, "sessions_per_week_max": 3},
            "Advance to 5-6 minute bench-rest walk after 2 completely Green weeks.", 2, {}
        ),
        (
            "V1259_LCVD_030",
            "6-Minute Shaded Flat Outdoor Walk With Halfway Seated-Bench Rest",
            "6-минутная спокойная прогулка в тени с обязательным отдыхом на скамейке в середине",
            "Soyada tekis yoʻlakda oʻrtada oʻrindiqda dam olish bilan 6 daqiqalik sayr",
            "Avoid hot sunny hours (heat markedly worsens post-COVID dysautonomia): walk flat shaded pavement 3 minutes outbound at an unhurried nasal-breathing pace (RPE 11), sit calmly on a bench 2-3 minutes sipping cool electrolyte water checking HR, then walk 3 minutes back. Stop immediately if legs feel leaden or brain fog thickens.",
            "Избегайте жары (усиливает дисавтономию): пройдите 3 минуты в тени в спокойном темпе с носовым дыханием (RPE 11), посидите на скамейке 2-3 минуты с прохладной водой и проверкой пульса, затем 3 минуты обратно. Прекратите при «ватных» ногах или тумане в голове.",
            "Issiq soatlardan saqlaning (issiq disavtonomiyani kuchaytiradi): soyali tekis yoʻlakda burun nafasi bilan 3 daqiqa sekin yuring (RPE 11), oʻrindiqda 2-3 daqiqa salqin suv ichib pulsni tekshiring va 3 daqiqa qayting.",
            "cardiovascular", "aerobic_gentle", "lcvd_walking", ["hr_monitor", "water_bottle"],
            "2 bouts", "3 min + 2 min bench + 3 min", None, "3x/week",
            {"sets_min": 2, "sets_max": 2, "duration_min": 6, "duration_max": 10, "rpe_max": 11, "sessions_per_week_min": 3, "sessions_per_week_max": 3},
            "Add 1 minute per half every 2 crash-free weeks up to 15-20 minutes.", 3, {}
        ),
        (
            "V1259_LCVD_031",
            "Counter-Supported Weight-Shift & Single-Leg Proprioceptive Balance",
            "Переносы веса и одноопорное проприоцептивное равновесие у опоры (постковид)",
            "Post-kovidda tayanch yonida vazn koʻchirish va bir oyoqli proprioseptiv muvozanat",
            "Stand facing a kitchen counter with light fingertip contact. Slowly shift weight onto the right foot lifting the left heel slightly (or foot 2 cm off floor) for 10 seconds while keeping gaze fixed on a calm stationary point and breathing quietly through the nose, then switch sides (1-2x4/side). Counters post-COVID vestibular/proprioceptive unsteadiness.",
            "Встаньте у столешницы с легким касанием пальцами. Плавно перенесите вес на правую стопу, слегка приподняв левую на 2 см на 10 с, фиксируя взгляд на спокойной точке и ровно дыша носом; смените сторону (1-2x4/сторону).",
            "Stolchetga barmoqlar bilan yengil tegib turing. Nigohni tinch nuqtaga qadab va burundan sokin nafas olib vaznni oʻng oyoqqa oʻtkazing, chap oyoqni 2 sm koʻtarib 10 soniya turing, soʻng almashtiring (1-2x4/tomon).",
            "lower_extremity", "balance", "lcvd_functional", ["chair"],
            "1-2", "4 reps/side", "10 seconds", "3x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 4, "reps_max": 4, "hold_min": 10, "hold_max": 15, "rpe_max": 10, "sessions_per_week_min": 3, "sessions_per_week_max": 4},
            "Extend hold to 20 seconds once dizziness-free.", 3, {}
        ),
        (
            "V1259_LCVD_032",
            "Low-Step (10 cm) Slow 5-Repetition Autonomic-Checked Step-Up",
            "Медленные зашагивания на низкую ступеньку 10 см (5 повторов с проверкой пульса)",
            "Post-kovidda avtonom nazorat bilan 10 sm past zinaga 5 marta sekin chiqish",
            "Only for late-stage recovering patients tolerating 15 minutes flat walking crash-free: holding a rail lightly, step slowly up onto a 10-cm step exhaling softly and step down smoothly for strictly 5 reps per leg (1 set initially), then sit 2 minutes checking HR recovery and symptoms before deciding on a second set.",
            "Только на этапе восстановления при хорошей переносимости 15 мин ходьбы: держась за поручень, выполните 5 медленных зашагиваний на ступеньку 10 см с мягким выдохом на каждую ногу (сначала 1 подход), затем отдохните сидя 2 мин с проверкой ЧСС.",
            "Faqat 15 daqiqa tekis yurishni xurujsiz bajaruvchi bemorlar uchun: tutqichdan yengil ushlab 10 sm zinaga yumshoq nafas chiqarib har oyoqda qatʼiy 5 marta sekin chiqib tushing (avval 1 yondashuv), 2 daq oʻtirib pulsni tekshiring.",
            "lower_extremity", "functional_strength", "lcvd_functional", ["step", "hr_monitor"],
            "1-2", "5/side", None, "2x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 5, "reps_max": 5, "rpe_max": 12, "rest_seconds": 120, "sessions_per_week_min": 2, "sessions_per_week_max": 2},
            "Progress cautiously to 2x8/side only after 2 weeks free of delayed fatigue.", 4, {}
        ),
        (
            "V1259_LCVD_033",
            "Light Symmetric Tote-Bag Short-Carry Functional Energy-Paced Drill",
            "Короткий симметричный перенос легкой сумки с контролем пульса при постковиде",
            "Post-kovidda yengil sumkalarni simmetrik qisqa masofaga koʻtarib yurish mashqi",
            "Practice graded return to errands: hold two light 1-kg tote bags (one in each hand so trunk stays upright without unilateral strain), walk calmly 15 meters breathing smoothly through the nose keeping HR under ceiling, set bags on a waist-high table, and rest seated 90 seconds (2 rounds). Stop immediately for HR spike or heavy fatigue.",
            "Отработайте постепенное возвращение к покупкам: возьмите две легкие сумки по 1 кг симметрично, пройдите спокойно 15 метров с носовым дыханием (ЧСС ниже порога), поставьте на стол и отдохните сидя 90 с (2 раунда).",
            "Kundalik yumushlarga bosqichma-bosqich qaytish: har qoʻlda 1 kg dan yengil sumka ushlab burun nafasi bilan 15 metr sokin yuring (puls chegaradan pastda), stolga qoʻyib 90 soniya oʻtirib dam oling (2 raund).",
            "multisystem", "functional_adl", "lcvd_functional", ["light_object", "chair"],
            "2 rounds", "15 m carry / 90s rest", None, "2x/week",
            {"sets_min": 2, "sets_max": 2, "reps_min": 2, "reps_max": 2, "rpe_max": 11, "rest_seconds": 90, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Increase carry distance or light load by <=10% every 2 crash-free weeks.", 3, {}
        ),
        (
            "V1259_LCVD_034",
            "Seated-to-Standing Semi-Tandem Vestibular-Autonomic Stabilization",
            "Переход из положения сидя в полутандемную стойку с фиксацией взгляда (постковид)",
            "Oʻtirishdan yarim-tandem holatiga nigoh barqarorligi bilan avtonom-vestibulyar oʻtish",
            "Sit beside a sturdy counter focusing gaze softly on a stationary wall target at eye level. Rise slowly on a calm exhale, step into gentle semi-tandem stance hovering fingertips above support, hold quiet steady focus 15 seconds while nasal breathing, and sit back calmly for 45 seconds rest (3-4 trials). Eases post-COVID orthostatic-vestibular wooziness.",
            "Сядьте у столешницы, сфокусировав взгляд на спокойной метке на уровне глаз. Медленно встаньте на выдохе, примите полутандемную стойку с пальцами над опорой, удерживайте спокойный взгляд 15 с при носовом дыхании и сядьте на 45 с отдыха (3-4 раза).",
            "Stolchet yonida oʻtirib koʻz balandligidagi tinch nuqtaga qarang. Sokin nafas chiqarib sekin turing, barmoqlarni tayanch ustida tutib yarim-tandemda 15 s burun nafasi bilan turing va 45 s oʻtirib dam oling (3-4 marta).",
            "lower_extremity", "balance", "lcvd_functional", ["chair"],
            "1", "3-4 trials", "15 seconds", "3x/week",
            {"sets_min": 1, "sets_max": 1, "reps_min": 3, "reps_max": 4, "hold_min": 15, "hold_max": 20, "rpe_max": 11, "rest_seconds": 45, "sessions_per_week_min": 3, "sessions_per_week_max": 4},
            "Extend calm gaze-steady upright hold to 30 seconds as orthostatic tolerance builds.", 3, {}
        ),
    ]
    exercises.extend(_pack_lcvd(wk_rows, base_def))

    # 5. Low-Load Core, Mobility & Neuromuscular Reconditioning (6: LCVD_035 .. LCVD_040)
    core_rows = [
        (
            "V1259_LCVD_035",
            "Quadruped Gentle Cat-Camel Spinal Mobility With Nasal Breathing",
            "Мягкая мобилизация позвоночника «кошка-верблюд» на четвереньках с носовым дыханием",
            "Toʻrt oyoqlab burun nafasi bilan «mushuk-tuya» umurtqa harakatchanligi mashqi",
            "Kneel comfortably on a padded mat on hands and knees (keeping head level—avoid dropping head below heart if dizzy). Inhale slowly allowing the mid-back to soften slightly and chest to open, then exhale smoothly gently rounding the spine upward (6-8 slow fluid cycles). Mobilizes stiff thoracic/lumbar spine at very low metabolic cost.",
            "Встаньте на четвереньки на мягкий коврик (удерживая голову на уровне корпуса без опускания вниз при головокружении). На медленном вдохе мягко прогните грудной отдел, на плавном выдохе мягко округлите спину вверх (6-8 плавных циклов).",
            "Yumshoq gilamchada toʻrt oyoqlab turing (bosh aylanishida boshni yurakdan past tushirmang). Sekin nafas olishda belni yumshoq yozib koʻkrakni oching, silliq chiqarishda umurtqani yumshoq buking (6-8 silliq sikl).",
            "lumbar_spine", "mobility", "lcvd_core", ["mat"],
            "1-2", "6-8 cycles", None, "3-5x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 6, "reps_max": 8, "rpe_max": 10, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Perform seated on a chair if kneeling provokes dizziness or knee pain.", 2, {}
        ),
        (
            "V1259_LCVD_036",
            "Supine Modified Dead-Bug Single-Heel-Tap Low-Load Core Control",
            "Модифицированный «мертвый жук» (касание одной пяткой) лежа с низкой нагрузкой",
            "Chalqancha yotib bir tovon tegizish bilan past yuklamali kor nazorati (Dead-Bug)",
            "Lie completely flat with knees bent and feet on the mat, hands resting lightly on lower belly. Gently engage deep abdominal muscles (only 20% tension while breathing smoothly), slowly slide or tap one heel forward 10-15 cm on a soft exhale keeping low back neutral, and return (1-2x6/side, 60s rest). Zero orthostatic or lactic burn.",
            "Лежа ровно с согнутыми коленями и ладонями на нижней части живота, мягко активируйте глубокие мышцы кора (20% усилия при ровном дыхании), на выдохе медленно выдвиньте одну пятку вперед на 10-15 см без прогиба поясницы и верните (1-2x6/сторону).",
            "Tizzalarni bukib tekis yoting, kaftlar qorin pastida. Chuqur kor mushaklarini atigi 20% kuch bilan yumshoq faollashtirib, sokin nafas chiqarishda bir tovonni 10-15 sm oldinga tegizib qaytaring (1-2x6/tomon, 60 s dam).",
            "trunk", "core_strength", "lcvd_core", ["mat"],
            "1-2", "6/side", None, "2-3x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 6, "reps_max": 6, "rpe_max": 11, "rest_seconds": 60, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Progress cautiously to tabletop-knee heel taps once completely PEM-free.", 3, {}
        ),
        (
            "V1259_LCVD_037",
            "Seated Ultra-Light Band Scapular-Retraction Postural Endurance",
            "Сведение лопаток сидя с ультралегкой лентой для выносливости осанки (постковид)",
            "Post-kovidda qomat chidamliligi uchun oʻtirib juda yengil tasma bilan kurak yaqinlashtirish",
            "Sit tall back-supported holding an ultra-light resistance band anchored ahead at mid-abdomen. Exhale softly drawing elbows smoothly backward to draw shoulder blades gently together, pause 2 seconds, and return slowly (1-2x8-10, 60s rest). Counters fatigue-related slumping without provoking arm exhaustion.",
            "Сядьте с опорой спины, держа ультралегкую ленту на уровне живота. На мягком выдохе плавно отведите локти назад, мягко сводя лопатки на 2 с, и медленно верните (1-2x8-10, отдых 60 с). Устраняет сутулость от усталости без перенапряжения рук.",
            "Belni suyab oldindan mahkamlangan juda yengil tasmani ushlang. Yumshoq nafas chiqarishda tirsaklarni orqaga tortib kuraklarni 2 s birlashtiring va sekin qaytaring (1-2x8-10, 60 s dam). Charchoq bukchayishini bartaraf etadi.",
            "upper_back", "strength", "lcvd_core", ["resistance_band", "chair"],
            "1-2", "8-10", "2 seconds", "2x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 8, "reps_max": 10, "hold_min": 2, "hold_max": 2, "rpe_max": 11, "rest_seconds": 60, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Advance to 2x12 only after 2 weeks free of upper-body fatigue flare.", 2, {}
        ),
        (
            "V1259_LCVD_038",
            "Seated Slow-Tempo Single-Set Knee Extension (Zero-Burn Conditioning)",
            "Медленное разгибание колена сидя в 1 подход без мышечного жжения (постковид)",
            "Post-kovidda mushak achishisiz 1 yondashuvda oʻtirib tizzani sekin yozish",
            "In Long COVID mitochondrial/PEM sensitivity, avoid pushing muscles to acidic burning fatigue: sit tall and perform strictly ONE calm set of 8-10 slow bodyweight (or 0.5 kg) knee extensions per leg (2s up, 3s down) exhaling smoothly, finishing while legs still feel fresh and capable of 5+ more reps. Rebuilds neuromuscular activation safely.",
            "При постковидной чувствительности к PEM избегайте мышечного «жжения»: сидя прямо, выполните строго ОДИН спокойный подход по 8-10 медленных разгибаний колена на каждую ногу (2 с вверх, 3 с вниз), останавливаясь с ощущением свежести и запаса сил.",
            "Post-kovid PEM sezgirligida mushak achishishigacha ishlamang: tik oʻtirib har oyoqda qatʼiy BITTA sokin yondashuvda 8-10 marta sekin (2 s yuqoriga, 3 s pastga) tizza yozing va hali zaxira kuch qolganida tugating.",
            "lower_extremity", "strength", "lcvd_core", ["chair"],
            "1", "8-10/side", None, "2-3x/week",
            {"sets_min": 1, "sets_max": 1, "reps_min": 8, "reps_max": 10, "rpe_max": 11, "rest_seconds": 60, "sessions_per_week_min": 2, "sessions_per_week_max": 3},
            "Add a second set only after 14 consecutive crash-free days.", 2, {}
        ),
        (
            "V1259_LCVD_039",
            "Supine Towel-Strap Gentle Hamstring-and-Calf Restorative Stretch",
            "Мягкая восстановительная растяжка задней поверхности бедра и голени ремнем лежа",
            "Chalqancha yotib sochiq-tasma bilan son orqasi va boldirni yumshoq tiklovchi choʻzish",
            "Lie completely flat looping a soft towel or yoga strap around one forefoot while the opposite knee stays bent comfortably. Gently lift the straight leg ONLY to a mild pleasant stretch along the calf and back of thigh (never shaking or forcing), holding 20-25 seconds with slow nasal exhalations, then switch sides. Eases bed-rest stiffness safely.",
            "Лягте полностью ровно, накинув мягкий ремень на одну стопу (другое колено согнуто). Плавно поднимите прямую ногу ТОЛЬКО до мягкого приятного растяжения без дрожи и усилия, удерживая 20-25 с со спокойным носовым выдохом, затем смените ногу.",
            "Bir tizzani bukib tekis yoting, ikkinchi oyoq uchiga yumshoq sochiq-tasma iling. Tekis oyoqni titrashsiz faqat yoqimli yumshoq choʻzilishgacha koʻtarib 20-25 soniya sekin burun nafasi bilan tuting, soʻng oyoqni almashtiring.",
            "lower_extremity", "flexibility", "lcvd_mobility", ["mat", "towel"],
            "1-2", "2/side", "20-25 seconds", "3-5x/week",
            {"sets_min": 1, "sets_max": 2, "reps_min": 2, "reps_max": 2, "hold_min": 20, "hold_max": 25, "rpe_max": 9, "sessions_per_week_min": 3, "sessions_per_week_max": 5},
            "Maintain comfortable posterior-chain mobility with zero energy crash.", 1, {}
        ),
        (
            "V1259_LCVD_040",
            "Wall-Supported Shallow Half-Squat 15-20s Static Hold (Orthostatic-Guarded)",
            "Неглубокое статическое удержание у стены (15–20 с) с ортостатической страховкой",
            "Ortostatik nazorat bilan devorga suyanib 15-20 soniya sayoz yarim choʻkish",
            "Late-phase Long COVID/POTS conditioning (only once standing 10 min is comfortable): lean flat against a smooth wall sliding down slightly to a shallow 140-degree knee angle (not deep 90°). Hold calmly 15-20 seconds breathing smoothly through the nose—strengthening quadriceps venous compression without dynamic jumping—then step upright slowly and sit 90 seconds (1-2 sets).",
            "На позднем этапе восстановления (при комфортном стоянии >=10 мин): прижмите спину к стене и опуститесь слегка до неглубокого угла коленей ~140° (не 90°). Спокойно удерживайте 15-20 с при ровном носовом дыхании, затем сядьте на 90 с отдыха (1-2 подхода).",
            "Kech tiklanish bosqichida (10 daq tik turish qulay boʻlganda): belni devorga tekis suyab tizzalarni ~140° gacha sayoz buking (90° emas), burundan sokin nafas olib 15-20 soniya tuting, soʻng 90 s oʻtirib dam oling (1-2 yondashuv).",
            "lower_extremity", "isometric", "lcvd_core", ["wall", "chair"],
            "1-2", "15-20s hold", "15-20 seconds", "2x/week",
            {"sets_min": 1, "sets_max": 2, "hold_min": 15, "hold_max": 20, "rpe_max": 12, "rest_seconds": 90, "sessions_per_week_min": 2, "sessions_per_week_max": 2},
            "Progress hold duration by 5 seconds biweekly only with zero 48-hour PEM flare.", 4, {}
        ),
    ]
    exercises.extend(_pack_lcvd(core_rows, base_def))

    assert len(exercises) == 40, f"Expected 40, got {len(exercises)}"
    return exercises
