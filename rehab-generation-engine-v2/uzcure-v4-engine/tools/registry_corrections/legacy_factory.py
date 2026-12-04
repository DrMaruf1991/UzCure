"""Historical factory fingerprints only; never a prescription authority or executable migration.
Exact definitions extracted from the source hashes in candidate.py.
"""
from __future__ import annotations


MODALITY_RULES: dict[str, dict] = {
    "aerobic": {
        "type": "Aerobic / cardiorespiratory endurance",
        "sets": "1",
        "reps": "10-30 min continuous or interval",
        "hold": None,
        "freq": "3-5x/week",
        "dosage_ranges": {"sets_min": 1, "sets_max": 2, "duration_min": 10, "duration_max": 30, "rest_seconds_min": 60, "rest_seconds_max": 180},
        "tempo": "Rhythmic steady cadence",
        "rest_reps_s": 0,
        "rest_sets_s": 120,
        "icf_extra": ["b455", "d450"],
        "progression_en": "Increase duration by 2-5 min per week before raising speed, grade, or resistance while maintaining target RPE and stable vitals.",
        "progression_ru": "Увеличивайте длительность на 2-5 минут в неделю прежде чем повышать скорость или сопротивление, сохраняя целевую нагрузку и стабильные показатели.",
        "progression_uzl": "Tezlik yoki qarshilikni oshirishdan oldin maqsadli RPE va barqaror koʻrsatkichlarni saqlagan holda davomiylikni haftasiga 2-5 daqiqaga oshiring.",
        "progression_uzc": "Тезлик ёки қаршиликни оширишдан олдин мақсадли RPE ва барқарор кўрсаткичларни сақлаган ҳолда давомийликни ҳафтасига 2-5 дақиқага оширинг.",
    },
    "strength": {
        "type": "Progressive resistance / neuromuscular strengthening",
        "sets": "2-3",
        "reps": "8-12",
        "hold": "1-2 sec peak contraction",
        "freq": "2-3x/week (non-consecutive days)",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 12, "hold_max": 2, "rest_seconds_min": 60, "rest_seconds_max": 120},
        "tempo": "2-1-2 (2s concentric, 1s pause, 2s eccentric)",
        "rest_reps_s": 1,
        "rest_sets_s": 90,
        "icf_extra": ["b730", "b740"],
        "progression_en": "Progress load by 5-10% once 3 sets of 12 controlled repetitions are completed with good form and pain <= 3/10 across 2 consecutive sessions.",
        "progression_ru": "Увеличивайте нагрузку на 5-10% после выполнения 3 подходов по 12 контролируемых повторений с правильной техникой и болью <= 3/10 на 2 занятиях подряд.",
        "progression_uzl": "Ketma-ket 2 mashgʻulotda toʻgʻri texnika va <= 3/10 ogʻriq bilan 12 martadan 3 yondashuv bajarilgach, yuklamani 5-10% ga oshiring.",
        "progression_uzc": "Кетма-кет 2 машғулотда тўғри техника ва <= 3/10 оғриқ билан 12 мартадан 3 ёндашув бажарилгач, юкламани 5-10% га оширинг.",
    },
    "isometric": {
        "type": "Isometric muscular activation / stabilization",
        "sets": "2-3",
        "reps": "6-10",
        "hold": "5-10 seconds",
        "freq": "1-2x/day, 5-7x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 6, "reps_max": 10, "hold_min": 5, "hold_max": 10, "rest_seconds_min": 30, "rest_seconds_max": 60},
        "tempo": "Gradual 2s ramp-up, sustained hold without breath-holding, 2s release",
        "rest_reps_s": 5,
        "rest_sets_s": 45,
        "icf_extra": ["b730", "b715"],
        "progression_en": "Increase hold duration from 5 s toward 10 s without compensatory bracing or Valsalva, then transition to dynamic isotonic loading.",
        "progression_ru": "Увеличивайте удержание с 5 до 10 секунд без компенсаций и задержки дыхания, затем переходите к динамической изотонической нагрузке.",
        "progression_uzl": "Nafasni ushlamasdan va kompensatsiyasiz ushlab turish vaqtini 5 soniyadan 10 soniyagacha oshiring, soʻng dinamik yuklamaga oʻting.",
        "progression_uzc": "Нафасни ушламасдан ва компенсациясиз ушлаб туриш вақтини 5 сониядан 10 сониягача оширинг, сўнг динамик юкламага ўтинг.",
    },
    "mobility_stretch": {
        "type": "Range-of-motion / flexibility / tissue mobilization",
        "sets": "2-3",
        "reps": "4-8",
        "hold": "15-30 seconds",
        "freq": "1-2x/day, 5-7x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 4, "reps_max": 8, "hold_min": 15, "hold_max": 30, "rest_seconds_min": 15, "rest_seconds_max": 30},
        "tempo": "Slow smooth glide to mild stretch tension, steady breathing",
        "rest_reps_s": 5,
        "rest_sets_s": 30,
        "icf_extra": ["b710"],
        "progression_en": "Advance range of motion gradually within pain-free tolerance as end-range stiffness decreases without next-day joint irritation.",
        "progression_ru": "Постепенно увеличивайте амплитуду в безболезненных пределах по мере снижения скованности без раздражения сустава на следующий день.",
        "progression_uzl": "Ertasi kuni boʻgʻim bezovtalanishisiz qotish kamaygani sari ogʻriqsiz chegarada harakat hajmini bosqichma-bosqich oshiring.",
        "progression_uzc": "Эртаси куни бўғим безовталанишисиз қотиш камайгани сари оғриқсиз чегарада ҳаракат ҳажмини босқичма-босқич оширинг.",
    },
    "balance_vestibular": {
        "type": "Balance / postural control / sensorimotor training",
        "sets": "2-3",
        "reps": "3-5 trials",
        "hold": "20-30 seconds",
        "freq": "3-7x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 3, "reps_max": 5, "hold_min": 20, "hold_max": 30, "rest_seconds_min": 30, "rest_seconds_max": 60},
        "tempo": "Controlled postural stabilization with safe support nearby",
        "rest_reps_s": 10,
        "rest_sets_s": 45,
        "icf_extra": ["b755", "b235", "d415"],
        "progression_en": "Progress by narrowing base of support, reducing hand support, adding head turns, or introducing dual-tasking once 30 s holds are steady and safe.",
        "progression_ru": "Усложняйте, сужая площадь опоры, уменьшая поддержку руками, добавляя повороты головы или двойную задачу после уверенного удержания 30 с.",
        "progression_uzl": "30 soniya barqaror va xavfsiz ushlab turilgach, tayanch maydonini toraytirish, qoʻl tayanchini kamaytirish, bosh burish yoki qoʻsh vazifa qoʻshish orqali murakkablashtiring.",
        "progression_uzc": "30 сония барқарор ва хавфсиз ушлаб турилгач, таянч майдонини торайтириш, қўл таянчини камайтириш, бош буриш ёки қўш вазифа қўшиш орқали мураккаблаштиринг.",
    },
    "respiratory": {
        "type": "Respiratory / airway clearance / ventilatory muscle training",
        "sets": "2-3",
        "reps": "6-15 breaths",
        "hold": "2-3 seconds",
        "freq": "1-2x/day, 5-7x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 6, "reps_max": 15, "hold_min": 2, "hold_max": 3, "rest_seconds_min": 45, "rest_seconds_max": 90},
        "tempo": "Slow nasal inspiration, prolonged controlled exhalation (1:2 ratio)",
        "rest_reps_s": 3,
        "rest_sets_s": 60,
        "icf_extra": ["b440", "b445"],
        "progression_en": "Increase breaths per set or inspiratory/expiratory threshold load by 5-10% PImax/PEmax only when SpO2 stays >= 90% and Borg dyspnea <= 4/10.",
        "progression_ru": "Увеличивайте число вдохов или пороговую нагрузку на 5-10% от PImax/PEmax только при SpO2 >= 90% и одышке <= 4/10 по Боргу.",
        "progression_uzl": "Faqat SpO2 >= 90% va Borg nafas qisishi <= 4/10 boʻlganda nafaslar sonini yoki qarshilik yuklamasini PImax/PEmax dan 5-10% ga oshiring.",
        "progression_uzc": "Фақат SpO2 >= 90% ва Borg нафас қисиши <= 4/10 бўлганда нафаслар сонини ёки қаршилик юкламасини PImax/PEmax дан 5-10% га оширинг.",
    },
    "functional_gait": {
        "type": "Task-specific functional mobility / gait / transfer training",
        "sets": "2-3",
        "reps": "8-15 repetitions or 5-15 min practice",
        "hold": None,
        "freq": "3-5x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 15, "duration_min": 5, "duration_max": 15, "rest_seconds_min": 60, "rest_seconds_max": 120},
        "tempo": "Deliberate task-specific cadence prioritizing movement symmetry and safety",
        "rest_reps_s": 2,
        "rest_sets_s": 90,
        "icf_extra": ["d410", "d420", "d450"],
        "progression_en": "Reduce physical/assistive support, increase walking distance/speed, or add turns and obstacles once current level is safe and symmetrical.",
        "progression_ru": "Снижайте степень опоры, увеличивайте дистанцию/скорость ходьбы или добавляйте повороты и препятствия после безопасного и симметричного освоения.",
        "progression_uzl": "Joriy bosqich xavfsiz va simmetrik oʻzlashtirilgach, tayanch darajasini kamaytiring, masofa/tezlikni oshiring yoki burilish va toʻsiqlar qoʻshing.",
        "progression_uzc": "Жорий босқич хавфсиз ва симметрик ўзлаштирилгач, таянч даражасини камайтиринг, масофа/тезликни оширинг ёки бурилиш ва тўсиқлар қўшинг.",
    },
    "pelvic_swallow": {
        "type": "Targeted neuromuscular control (pelvic floor / orofacial swallow)",
        "sets": "2-3",
        "reps": "8-10",
        "hold": "3-8 seconds",
        "freq": "1-3x/day, 5-7x/week",
        "dosage_ranges": {"sets_min": 2, "sets_max": 3, "reps_min": 8, "reps_max": 10, "hold_min": 3, "hold_max": 8, "rest_seconds_min": 45, "rest_seconds_max": 90},
        "tempo": "Controlled isolation, sustained hold, complete equal-duration relaxation",
        "rest_reps_s": 8,
        "rest_sets_s": 60,
        "icf_extra": ["b730", "b740"],
        "progression_en": "Increase hold duration by 1-2 seconds and transition from supine/seated to upright functional integration once complete relaxation between reps is confirmed.",
        "progression_ru": "Увеличивайте удержание на 1-2 секунды и переходите от положения лежа/сидя к функциональному положению после подтверждения полного расслабления между повторениями.",
        "progression_uzl": "Takrorlashlar orasida toʻliq boʻshashish tasdiqlangach, ushlab turish vaqtini 1-2 soniyaga oshiring va yotgan/oʻtirgan holatdan funksional holatga oʻting.",
        "progression_uzc": "Такрорлашлар орасида тўлиқ бўшашиш тасдиқлангач, ушлаб туриш вақтини 1-2 сонияга оширинг ва ётган/ўтирган ҳолатдан функционал ҳолатга ўтинг.",
    },
    "cognitive_pacing": {
        "type": "Cognitive / behavioral pacing / self-management rehabilitation",
        "sets": "1-2",
        "reps": "10-20 min structured session",
        "hold": None,
        "freq": "Daily or 5x/week",
        "dosage_ranges": {"sets_min": 1, "sets_max": 2, "duration_min": 10, "duration_max": 20, "rest_seconds_min": 120, "rest_seconds_max": 300},
        "tempo": "Unrushed, paced with scheduled rest breaks",
        "rest_reps_s": 0,
        "rest_sets_s": 180,
        "icf_extra": ["b140", "b164", "d230"],
        "progression_en": "Increase task duration or environmental complexity by 10-15% per week only after 7 stable days without cognitive overload or symptom flare.",
        "progression_ru": "Увеличивайте длительность или сложность задачи на 10-15% в неделю только после 7 стабильных дней без когнитивной перегрузки или обострения.",
        "progression_uzl": "Kognitiv ortiqcha yuklama yoki alomatlar qoʻzishisiz 7 barqaror kundan keyingina vazifa davomiyligi yoki murakkabligini haftasiga 10-15% ga oshiring.",
        "progression_uzc": "Когнитив ортиқча юклама ёки аломатлар қўзишисиз 7 барқарор кундан кейингина вазифа давомийлиги ёки мураккаблигини ҳафтасига 10-15% га оширинг.",
    },
}

def classify_modality(row: dict) -> str:
    blob = " ".join(
        str(x) for x in [
            row.get("exercise_id", ""),
            row.get("canonical_name", ""),
            row.get("category", ""),
            row.get("subcategory", ""),
            row.get("specialty", ""),
        ]
    ).lower()
    sp = (row.get("specialty") or "").lower()
    if sp in ("dysphagia", "pelvic_health_male") or any(k in blob for k in ("kegel", "pelvic floor", "pfm", "swallow", "shaker", "mendelsohn", "masako", "tongue", "orofacial", "ctar")):
        return "pelvic_swallow"
    if any(k in blob for k in ("breath", "diaphragm", "pursed", "spirom", "imt", "emt", "inspiratory", "expiratory", "cough", "huff", "airway", "acbt", "pep", "autogenic")):
        return "respiratory"
    if sp in ("cognitive_rehab", "mental_psychosocial", "hearing_auditory", "low_vision") or any(k in blob for k in ("pacing", "sleep", "energy conserv", "meditat", "relaxation", "mindful", "cognitive", "memory", "attention", "neglect", "visual scan", "speech", "aphasia")):
        return "cognitive_pacing"
    if sp == "vestibular" or any(k in blob for k in ("balance", "vestib", "bppv", "epley", "vor", "gaze", "tandem", "single leg", "stork", "bosu", "perturbation", "postural", "otago", "fall")):
        return "balance_vestibular"
    if any(k in blob for k in ("isometric", "isom", "quad set", "glute set", "plank", "wall sit", "brace", "stabiliz", "hold")):
        return "isometric"
    if any(k in blob for k in ("walk", "treadmill", "cycling", "bike", "ergometer", "aerobic", "interval", "hiit", "endurance", "swim", "aquatic", "jog", "march")):
        return "aerobic"
    if any(k in blob for k in ("stretch", "rom", "arom", "prom", "aarom", "mobiliz", "glide", "pendulum", "slide", "flexibility", "positioning", "scar", "splint")):
        return "mobility_stretch"
    if any(k in blob for k in ("transfer", "sit to stand", "sit-to-stand", "gait", "stair", "step", "adl", "dressing", "bathing", "wheelchair", "prosthet", "bed mobility", "obstacle", "reaching")):
        return "functional_gait"
    return "strength"

SPEC_REST_RPE: dict[str, tuple[int, int, int]] = {
    # specialty: (rest_seconds, rpe_max_low_mod, rpe_max_high)
    "cardiac": (105, 13, 12),
    "pulmonary": (110, 13, 12),
    "long_covid": (150, 11, 11),
    "icu_pics": (165, 11, 11),
    "dysphagia": (45, 12, 11),
    "neuro": (75, 13, 12),
    "spinal_cord_injury": (95, 13, 12),
    "vestibular": (65, 12, 11),
    "cognitive_rehab": (50, 12, 11),
    "speech_language": (40, 12, 11),
    "msk": (60, 14, 13),
    "sports": (85, 15, 14),
    "hand_therapy": (35, 13, 12),
    "geriatric": (90, 13, 12),
    "pediatric": (55, 12, 11),
    "neonatal_infant": (120, 11, 11),
    "rheumatology": (80, 13, 12),
    "chronic_pain": (100, 12, 11),
    "metabolic": (70, 14, 13),
    "oncology": (105, 13, 12),
    "lymphedema": (85, 12, 11),
    "womens_health": (50, 13, 12),
    "pelvic_health_male": (45, 13, 12),
    "sexuality_fertility": (90, 12, 11),
    "amputee_prosthetic": (95, 13, 12),
    "burns": (65, 13, 12),
    "occupational": (55, 13, 12),
    "vocational_community": (80, 14, 13),
    "wheelchair_seating": (90, 13, 12),
    "assistive_orthotic": (75, 13, 12),
    "renal": (115, 13, 12),
    "transplant": (125, 12, 11),
    "prehabilitation_surgery": (85, 14, 13),
    "palliative_supportive": (180, 11, 11),
    "low_vision": (60, 12, 11),
    "hearing_auditory": (50, 12, 11),
    "mental_psychosocial": (70, 12, 11),
}
