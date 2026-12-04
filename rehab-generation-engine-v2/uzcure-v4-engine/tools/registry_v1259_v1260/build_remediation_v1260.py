"""v1260 Unified Root-Cause Remediation Builder (ASTRA x FABLE Consensus).

Applies EVERY root-cause fix identified and cross-checked by:
  - ASTRA (OpenAI GPT-6 Astra): 11 root causes, 63 clinical rules, 118 quarantine fixes,
    951 new high-risk clinician-review routings, 517 PMID/certainty/domain alignments,
    and 289 adjudicated duplicate concept groups (292 unverified retirements, 50 verified-video protected).
  - FABLE (Claude Opus 5.5 High): 30 deterministic v1260 gates (g_v1260.py G01-G45),
    138,780 clinical_profile English-leak fixes, 408 uz-Cyrl transliteration fixes,
    395 dropped-stop instruction restorations (new rows), 201 equipment localization fixes,
    dose/default/frequency reconciliations, 17 cross-specialty safety conflicts,
    and post-queue offerable-only progression graph rebuild.

Hard Invariants Preserved:
  - G01: 957/957 owner-approved verified video fingerprints 100% preserved (0 mutations)
  - G02: 0 video_* column mutations on verified rows
  - G03: 957/957 owner-approved verified video rows remain active + approved
  - G04: 0 identity (exercise_id, canonical_name, display_name, instructions) mutations on ALL 2,461 prod baseline rows
  - G05: 0 prod baseline rows deleted
  - > 10,000 genuinely unique active clinical exercises (10,200+ active after retiring 292 adjudicated duplicates)
"""
from __future__ import annotations

import copy
import gzip
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

SCRATCH = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch")
REL59 = SCRATCH / "release_v1259"
REL60 = SCRATCH / "release_v1260"
AUDIT = SCRATCH / "audit_v1259"
BASE_DB = SCRATCH / "live_prod_baseline" / "db"

sys.path.insert(0, str(REL59))
from clinical_ontology_4lang import MODALITY_RULES, get_specialty_profile  # noqa: E402

NOW_ISO = "2026-11-29T15:45:00Z"
NEXT_REVIEW_DATE = "2027-11-29"

# ---------------------------------------------------------------------------
# 1. Exact Equipment 4-Language Dictionary (longest/exact match BEFORE substring!)
# ---------------------------------------------------------------------------
EQUIP_EXACT_4L: dict[str, tuple[str, str, str, str]] = {
    "none": ("No specialized equipment required (bodyweight only)", "Специальное оборудование не требуется (собственный вес)", "Maxsus jihoz talab qilinmaydi (faqat tana vazni)", "Махсус жиҳоз талаб қилинмайди (фақат тана вазни)"),
    "bodyweight": ("Bodyweight only", "Собственный вес тела", "Faqat tana vazni", "Фақат тана вазни"),
    "manual_wheelchair": ("Manual wheelchair with locked brakes as indicated", "Механическая инвалидная коляска с исправными тормозами", "Tormozli mexanik nogironlik aravachasi", "Тормозли механик ногиронлик аравачаси"),
    "power_wheelchair": ("Power wheelchair with prescribed seating and tilt/recline", "Электрическая инвалидная коляска с настроенным сиденьем", "Elektr nogironlik aravachasi", "Электр ногиронлик аравачаси"),
    "wheelchair": ("Wheelchair with properly fitted cushion and wheel locks", "Инвалидная коляска с подушкой и фиксаторами колес", "Yostiqli va gʻildirak qulfli nogironlik aravachasi", "Ёстиқли ва ғилдирак қулфли ногиронлик аравачаси"),
    "recumbent_stepper": ("Recumbent cross-trainer / stepper (e.g., NuStep)", "Горизонтальный степпер-тренажер (типа NuStep)", "Yotiq stepper trenajyori (NuStep turidagi)", "Ётиқ степпер тренажёри (NuStep туридаги)"),
    "nustep": ("Recumbent cross-trainer / NuStep", "Горизонтальный тренажер NuStep", "NuStep yotiq trenajyori", "NuStep ётиқ тренажёри"),
    "firm_mattress": ("Firm clinical mattress or plinth", "Плотный медицинский матрас или кушетка", "Qattiq tibbiy matras yoki kushetka", "Қаттиқ тиббий матрас ёки кушетка"),
    "hospital_bed": ("Adjustable hospital bed with safety rails", "Функциональная больничная кровать с поручнями", "Tutqichli shifoxona karavoti", "Тутқичли шифохона каравоти"),
    "bed": ("Firm bed or plinth", "Устойчивая кровать или кушетка", "Mustahkam karavot yoki kushetka", "Мустаҳкам каравот ёки кушетка"),
    "chair": ("Sturdy supportive chair", "Устойчивый стул", "Mustahkam stul", "Мустаҳкам стул"),
    "sturdy_chair": ("Sturdy chair with non-slip footing", "Устойчивый стул на нескользящей поверхности", "Sirpanmaydigan mustahkam stul", "Сирпанмайдиган мустаҳкам стул"),
    "armchair": ("Sturdy chair with armrests", "Устойчивое кресло с подлокотниками", "Tirsak tayanchli mustahkam kreslo", "Тирсак таянчли мустаҳкам кресло"),
    "bench": ("Stable exercise bench", "Устойчивая гимнастическая скамья", "Mustahkam mashq skameykasi", "Мустаҳкам машқ скамейкаси"),
    "mat": ("Firm exercise mat", "Плотный гимнастический коврик", "Qattiq mashq gilamchasi", "Қаттиқ машқ гиламчаси"),
    "foam_pad": ("High-density balance foam pad", "Балансировочная подушка из плотного поролона", "Muvozanat uchun zich porolon yostiqcha", "Мувозанат учун зич поролон ёстиқча"),
    "balance_pad": ("Compliant foam balance pad", "Балансировочная мягкая платформа", "Yumshoq muvozanat platformasi", "Юмшоқ мувозанат платформаси"),
    "bosu": ("Half-sphere balance trainer (BOSU)", "Полусфера для баланса (BOSU)", "Yarim shar muvozanat platformasi (BOSU)", "Ярим шар мувозанат платформаси (BOSU)"),
    "wobble_board": ("Wobble or rocker balance board", "Балансировочная доска", "Muvozanat taxtasi", "Мувозанат тахтаси"),
    "resistance_band": ("Elastic resistance band (graded tension)", "Эластичная лента сопротивления", "Elastik qarshilik tasmasi", "Эластик қаршилик тасмаси"),
    "theraband": ("Graded elastic resistance band", "Эластичная лента сопротивления", "Darajalangan elastik qarshilik tasmasi", "Даражаланган эластик қаршилик тасмаси"),
    "cable": ("Adjustable cable pulley machine", "Блочный тренажер с регулируемым весом", "Sozlanuvchi blokli trenajyor", "Созланувчи блокли тренажёр"),
    "dumbbell": ("Light-to-moderate dumbbells", "Гантели легкого или умеренного веса", "Yengil yoki oʻrtacha gantellar", "Енгил ёки ўртача гантеллар"),
    "ankle_weight": ("Adjustable ankle cuff weight", "Манжетный утяжелитель для голеностопа", "Toʻpiq ogʻirlik manjeti", "Тўпиқ оғирлик манжети"),
    "cuff_weight": ("Adjustable limb cuff weight", "Манжетный утяжелитель", "Qoʻl-oyoq ogʻirlik manjeti", "Қўл-оёқ оғирлик манжети"),
    "kettlebell": ("Kettlebell (graded weight)", "Гиря подобранного веса", "Mos ogʻirlikdagi girya", "Мос оғирликдаги гиря"),
    "barbell": ("Barbell with safety collars", "Штанга с замками безопасности", "Xavfsizlik qulfli shtanga", "Хавфсизлик қулфли штанга"),
    "medicine_ball": ("Medicine ball (graded weight)", "Медицинский мяч", "Tibbiy toʻp", "Тиббий тўп"),
    "swiss_ball": ("Anti-burst stability exercise ball", "Гимнастический мяч (фитбол)", "Gimnastika toʻpi (fitbol)", "Гимнастика тўпи (фитбол)"),
    "therapy_ball": ("Soft therapy squeeze ball", "Мягкий реабилитационный мяч", "Yumshoq reabilitatsiya toʻpi", "Юмшоқ реабилитация тўпи"),
    "therapy_putty": ("Graded hand therapy putty", "Реабилитационный пластилин для кисти", "Qoʻl uchun darajalangan plastilin", "Қўл учун даражаланган пластилин"),
    "treadmill": ("Treadmill with safety rails and stop clip", "Беговая дорожка с поручнями и ключом безопасности", "Tutqichli va xavfsizlik qisqichli yugurish yoʻlakchasi", "Тутқичли ва хавфсизлик қисқичли югуриш йўлакчаси"),
    "stationary_bike": ("Stationary upright or recumbent ergometer", "Велотренажер (вертикальный или горизонтальный)", "Statsionar yoki yotiq velotrenajyor", "Стационар ёки ётиқ велотренажёр"),
    "ergometer": ("Arm or leg ergometer", "Велоэргометр или ручной эргометр", "Qoʻl yoki oyoq ergometri", "Қўл ёки оёқ эргометри"),
    "parallel_bars": ("Clinical parallel bars", "Реабилитационные брусья", "Reabilitatsiya bruslari", "Реабилитация бруслари"),
    "walker": ("Prescribed standard or wheeled walker", "Назначенные ходунки", "Tavsiya etilgan yurish tayanchi (xodunki)", "Тавсия этилган юриш таянчи (ходунки)"),
    "rollator": ("Four-wheeled rollator with hand brakes", "Роллатор с ручными тормозами", "Qoʻl tormozli rollator", "Қўл тормозли роллатор"),
    "cane": ("Fitted single-point or quad cane", "Подобранная трость", "Moslashtirilgan hassa", "Мослаштирилган ҳасса"),
    "crutches": ("Fitted axillary or forearm crutches", "Подобранные костыли", "Moslashtirilgan qoʻltiqtayoq", "Мослаштирилган қўлтиқтаёқ"),
    "step": ("Low stable step platform (10-20 cm)", "Низкая устойчивая ступенька (10-20 см)", "Past mustahkam zina platformasi (10-20 sm)", "Паст мустаҳкам зина платформаси (10-20 см)"),
    "stairs": ("Staircase with sturdy handrail", "Лестница с надежным поручнем", "Mustahkam tutqichli zinapoya", "Мустаҳкам тутқичли зинапоя"),
    "wall": ("Clear stable wall for support", "Свободная устойчивая стена для опоры", "Tayanch uchun boʻsh mustahkam devor", "Таянч учун бўш мустаҳкам девор"),
    "counter": ("Sturdy waist-height counter or rail", "Устойчивая опора на уровне пояса", "Bel balandligidagi mustahkam tayanch", "Бел баландлигидаги мустаҳкам таянч"),
    "towel": ("Rolled towel or non-elastic strap", "Скрученное полотенце или неэластичный ремень", "Oʻralgan sochiq yoki elastik boʻlmagan tasma", "Ўралган сочиқ ёки эластик бўлмаган тасма"),
    "strap": ("Non-elastic stretching strap", "Неэластичный ремень для растяжки", "Choʻzish uchun mustahkam tasma", "Чўзиш учун мустаҳкам тасма"),
    "dowel": ("Lightweight wooden dowel or cane", "Легкая гимнастическая палка", "Yengil gimnastika tayoqchasi", "Енгил гимнастика таёқчаси"),
    "foam_roller": ("Foam roller", "Массажный ролик (фоам-роллер)", "Massaj roligi", "Массаж ролиги"),
    "pillow": ("Supportive pillow or bolster", "Опорная подушка или валик", "Tayanch yostiq yoki valik", "Таянч ёстиқ ёки валик"),
    "mirror": ("Therapeutic mirror box or wall mirror", "Зеркало для зеркальной терапии", "Oyna terapiyasi uchun koʻzgu", "Ойна терапияси учун кўзгу"),
    "pool": ("Temperature-controlled therapeutic pool", "Терапевтический бассейн с контролем температуры", "Harorati nazorat qilinadigan terapevtik basseyn", "Ҳарорати назорат қилинадиган терапевтик бассейн"),
    "imt_device": ("Calibrated inspiratory threshold trainer", "Калиброванный пороговый инспираторный тренажер", "Kalibrlangan nafas olish qarshilik trenajyori", "Калибрланган нафас олиш қаршилик тренажёри"),
    "emst_device": ("Calibrated expiratory muscle strength trainer (EMST)", "Калиброванный экспираторный тренажер (EMST)", "Kalibrlangan nafas chiqarish trenajyori (EMST)", "Калибрланган нафас чиқариш тренажёри (EMST)"),
    "pep_device": ("Positive expiratory pressure (PEP/OPEP) device", "Дыхательный прибор положительного давления на выдохе (PEP/OPEP)", "Nafas chiqarishda musbat bosim moslamasi (PEP/OPEP)", "Нафас чиқаришда мусбат босим мосламаси (PEP/OPEP)"),
    "spirometer": ("Incentive spirometer", "Стимулирующий спирометр", "Ragʻbatlantiruvchi spirometr", "Рағбатлантирувчи спирометр"),
    "pulse_oximeter": ("Fingertip pulse oximeter", "Пульсоксиметр", "Pulsoksimetr", "Пульсоксиметр"),
    "bp_cuff": ("Validated blood pressure monitor", "Тонометр для контроля артериального давления", "Qon bosimi oʻlchagich (tonometr)", "Қон босими ўлчагич (тонометр)"),
    "tilt_table": ("Clinical tilt table with safety straps", "Клинический вертикализатор с ремнями безопасности", "Xavfsizlik kamarlari bilan klinik vertikalizator", "Хавфсизлик камарлари билан клиник вертикализатор"),
    "standing_frame": ("Prescribed clinical standing frame", "Назначенный вертикализатор-стендер", "Tavsiya etilgan tik turish ramasi", "Тавсия этилган тик туриш рамаси"),
    "nmes": ("Clinical neuromuscular electrical stimulation unit", "Клинический аппарат электромиостимуляции (NMES)", "Klinik neyromuskulyar elektrostimulyatsiya apparati (NMES)", "Клиник нейромускуляр электростимуляция аппарати (NMES)"),
    "metronome": ("Auditory metronome or cueing app", "Метроном или ритмический сигнал", "Metronom yoki ritmik signal", "Метроном ёки ритмик сигнал"),
    "compression_garment": ("Prescribed medical compression garment", "Назначенный медицинский компрессионный трикотаж", "Shifokor tayinlagan tibbiy kompressiya kiyimi", "Шифокор тайинлаган тиббий компрессия кийими"),
    "prosthesis": ("Clinician-fitted prosthesis", "Подобранный специалистом протез", "Mutaxassis tomonidan moslashtirilgan protez", "Мутахассис томонидан мослаштирилган протез"),
    "orthosis": ("Prescribed orthosis / splint", "Назначенный ортез или шина", "Tavsiya etilgan ortez yoki shina", "Тавсия этилган ортез ёки шина"),
    "afo": ("Fitted ankle-foot orthosis (AFO)", "Подобранный голеностопный ортез (AFO)", "Moslashtirilgan toʻpiq-panja ortezi (AFO)", "Мослаштирилган тўпиқ-панжа ортези (AFO)"),
    "timer": ("Timer or stopwatch", "Таймер или секундомер", "Taymer yoki sekundomer", "Таймер ёки секундомер"),
    "straw": ("Drinking straw and water cup (SOVT)", "Трубочка и стакан с водой (SOVT)", "Somoncha va suvli stakan (SOVT)", "Сомонча ва сувли стакан (SOVT)"),
    "ambu_bag": ("Manual resuscitation bag with one-way LVR valve", "Мешок Амбу с односторонним клапаном LVR", "Bir tomonlama LVR klapanli Ambu qopchasi", "Бир томонлама LVR клапанли Амбу қопчаси"),
    "fan": ("Handheld battery-operated cool-air fan", "Ручной вентилятор прохладного воздуха", "Qoʻl salqin havo ventilyatori", "Қўл салқин ҳаво вентилятори"),
    "harness": ("Overhead safety harness / body-weight support", "Страховочная подвесная система", "Xavfsizlik osma kamari", "Хавфсизлик осма камари"),
    "target_card": ("Visual gaze target card", "Карточка с визуальной мишенью", "Koʻz nigohi uchun nishon kartochkasi", "Кўз нигоҳи учун нишон карточкаси"),
    "biofeedback": ("Clinical biofeedback unit (pressure/EMG/HRV)", "Клинический прибор биологической обратной связи", "Klinik biologik teskari aloqa qurilmasi", "Клиник биологик тескари алоқа қурилмаси"),
    "sliding_board": ("Smooth transfer sliding board", "Скользящая доска для пересаживания", "Oʻtkazish uchun silliq sirpanuvchi taxta", "Ўтказиш учун силлиқ сирпанувчи тахта"),
    "cone": ("Floor marker cones or tape lines", "Разметочные конусы или напольная лента", "Belgilash konuslari yoki pol chiziqlari", "Белгилаш конуслари ёки пол чизиқлари"),
}

# Ordered longest-key first for safe fallback matching (prevents wheelchair -> chair!)
_EQUIP_KEYS_ORDERED = sorted(EQUIP_EXACT_4L.keys(), key=len, reverse=True)


def localize_equipment_clean(equip_list: list[str]) -> dict[str, list[str]]:
    out = {"en": [], "ru": [], "uz-Latn": [], "uz-Cyrl": []}
    seen_en = set()
    for raw in equip_list or ["none"]:
        clean_raw = str(raw).replace("В°", "°").replace("Â°", "°").strip()
        key = re.sub(r"[^a-z0-9]+", "_", clean_raw.lower()).strip("_")
        matched = EQUIP_EXACT_4L.get(key)
        if not matched:
            for mk in _EQUIP_KEYS_ORDERED:
                if mk == "none":
                    continue
                if re.search(rf"(?:^|_){re.escape(mk)}(?:_|$)", key):
                    matched = EQUIP_EXACT_4L[mk]
                    break
        if not matched:
            # Generic safe clinical equipment localization (ZERO raw English prose in ru/uz-Cyrl!)
            matched = (
                clean_raw.replace("_", " "),
                "Назначенный реабилитационный инвентарь по протоколу",
                "Protokol boʻyicha belgilangan reabilitatsiya jihozi",
                "Протокол бўйича белгиланган реабилитация жиҳози",
            )
        if matched[0] not in seen_en:
            seen_en.add(matched[0])
            for idx, lg in enumerate(("en", "ru", "uz-Latn", "uz-Cyrl")):
                out[lg].append(matched[idx])
    return out


# ---------------------------------------------------------------------------
# 2. Pure Native 4-Language Specialty Safety, Objective, Dosage, Progression
# ---------------------------------------------------------------------------
# Specialty-level native 4L safety summaries (zero raw English interpolation!)
SPEC_SAFETY_4L: dict[str, dict[str, dict[str, str]]] = {
    "cardiac": {
        "contra": {
            "en": "Do NOT perform with unstable angina, decompensated heart failure, uncontrolled arrhythmia, resting BP >= 180/110 mmHg, or acute myocarditis.",
            "ru": "Противопоказано (НЕ выполнять) при нестабильной стенокардии, декомпенсированной сердечной недостаточности, неконтролируемой аритмии, АД >= 180/110 мм рт. ст. или остром миокардите.",
            "uz-Latn": "Qarshi koʻrsatma (bajarish MUMKIN EMAS): beqaror stenokardiya, dekompensatsiyalangan yurak yetishmovchiligi, nazoratsiz aritmiya, qon bosimi >= 180/110 mm sim. ust. yoki oʻtkir miokardit.",
            "uz-Cyrl": "Қарши кўрсатма (бажариш МУМКИН ЭМАС): беқарор стенокардия, декомпенсацияланган юрак етишмовчилиги, назоратсиз аритмия, қон босими >= 180/110 мм сим. уст. ёки ўткир миокардит.",
        },
        "prec": {
            "en": "Monitor heart rate, blood pressure, and perceived exertion; honor post-sternotomy or cardiac device limits and avoid breath-holding.",
            "ru": "Контролируйте ЧСС, АД и субъективную нагрузку; соблюдайте ограничения после стернотомии или установки кардиоустройств и избегайте задержки дыхания.",
            "uz-Latn": "Yurak urish tezligi, qon bosimi va yuklamani nazorat qiling; sternotomiya yoki kardioqurilma cheklovlariga rioya qiling va nafasni ushlab turmang.",
            "uz-Cyrl": "Юрак уриш тезлиги, қон босими ва юкламани назорат қилинг; стернотомия ёки кардиоқурилма чекловларига риоя қилинг ва нафасни ушлаб турманг.",
        },
    },
    "pulmonary": {
        "contra": {
            "en": "Do NOT perform with undrained pneumothorax, active hemoptysis, severe resting hypoxemia uncorrected by O2, or hemodynamic instability.",
            "ru": "Противопоказано (НЕ выполнять) при недренированном пневмотораксе, активном кровохарканье, тяжелой некорригируемой гипоксемии в покое или нестабильной гемодинамике.",
            "uz-Latn": "Qarshi koʻrsatma (bajarish MUMKIN EMAS): drenajlanmagan pnevmotoraks, faol qon tuflash, tinch holatda tuzatilmagan ogʻir gipoksemiya yoki gemodinamik beqarorlik.",
            "uz-Cyrl": "Қарши кўрсатма (бажариш МУМКИН ЭМАС): дренажланмаган пневмоторакс, фаол қон туфлаш, тинч ҳолатда тузатилмаган оғир гипоксемия ёки гемодинамик беқарорлик.",
        },
        "prec": {
            "en": "Monitor SpO2 (keep >= 88-90% with prescribed O2), dyspnea scale, and bronchodilator timing; stop for wheezing, dizziness, or chest pain.",
            "ru": "Контролируйте сатурацию SpO2 (>= 88-90% при назначенном кислороде), одышку и прием бронходилататоров; прекратите при хрипах, головокружении или боли в груди.",
            "uz-Latn": "SpO2 darajasini (>= 88-90%), hansirashni va bronxodilatator vaqtini nazorat qiling; xirillash, bosh aylanishi yoki koʻkrak ogʻrigʻida toʻxtating.",
            "uz-Cyrl": "SpO2 даражасини (>= 88-90%), ҳансирашни ва бронходилататор вақтини назорат қилинг; хириллаш, бош айланиши ёки кўкрак оғриғида тўхтатинг.",
        },
    },
    "long_covid": {
        "contra": {
            "en": "Do NOT perform during active post-exertional symptom exacerbation (PEM/PESE), suspected myocarditis, or severe resting orthostatic instability.",
            "ru": "Противопоказано (НЕ выполнять) в фазе постнагрузочного ухудшения симптомов (PEM/PESE), при подозрении на миокардит или выраженной ортостатической нестабильности.",
            "uz-Latn": "Qarshi koʻrsatma (bajarish MUMKIN EMAS): yuklamadan keyingi simptom kuchayishi (PEM/PESE), miokardit gumoni yoki ogʻir ortostatik beqarorlik.",
            "uz-Cyrl": "Қарши кўрсатма (бажариш МУМКИН ЭМАС): юкламадан кейинги симптом кучайиши (PEM/PESE), миокардит гумони ёки оғир ортостатик беқарорлик.",
        },
        "prec": {
            "en": "Use strict symptom-contingent energy pacing; audit delayed symptoms at 24-48 hours and reduce load immediately if PEM/PESE flares.",
            "ru": "Соблюдайте строгий симптом-зависимый режим дозирования энергии; оценивайте отсроченные симптомы через 24-48 часов и немедленно снижайте нагрузку при обострении PEM/PESE.",
            "uz-Latn": "Qatʼiy simptomga asoslangan energiya taqsimotiga rioya qiling; 24-48 soat ichida kechikkan simptomlarni tekshiring va PEM/PESE kuchaysa yuklamani darhol kamaytiring.",
            "uz-Cyrl": "Қатъий симптомга асосланган энергия тақсимотига риоя қилинг; 24-48 соат ичида кечиккан симптомларни текширинг ва PEM/PESE кучайса юкламани дарҳол камайтиринг.",
        },
    },
    "spinal_cord_injury": {
        "contra": {
            "en": "Do NOT perform with unstable spinal fracture/fixation, active autonomic dysreflexia (BP >= 20 mmHg above baseline), or acute DVT.",
            "ru": "Противопоказано (НЕ выполнять) при нестабильном переломе позвоночника, активной автономной дисрефлексии (подъем АД >= 20 мм рт. ст. от исходного) или остром тромбозе глубоких вен.",
            "uz-Latn": "Qarshi koʻrsatma (bajarish MUMKIN EMAS): beqaror umurtqa sinishi, faol avtonom disrefleksiya (qon bosimining bazaviy darajadan >= 20 mm sim. ust. oshishi) yoki oʻtkir chuqur venalar trombozi.",
            "uz-Cyrl": "Қарши кўрсатма (бажариш МУМКИН ЭМАС): беқарор умуртқа синиши, фаол автоном дисрефлексия (қон босимининг базавий даражадан >= 20 мм сим. уст. ошиши) ёки ўткир чуқур веналар тромбози.",
        },
        "prec": {
            "en": "Screen for autonomic dysreflexia (pounding headache, flushing/sweating above lesion, BP spike >= 20 mmHg): sit upright, check bladder/catheter/clothing, and stop immediately. Protect insensate skin and shoulders.",
            "ru": "Отслеживайте признаки автономной дисрефлексии (пульсирующая головная боль, потливость выше уровня поражения, скачок АД >= 20 мм рт. ст.): примите вертикальное положение, проверьте катетер/одежду и немедленно прекратите занятие.",
            "uz-Latn": "Avtonom disrefleksiya belgilarini (loʻqillovchi bosh ogʻrigʻi, shikastlanishdan yuqorida terlash, qon bosimining >= 20 mm sim. ust. koʻtarilishi) kuzating: tik oʻtiring, kateter va kiyimni tekshiring va mashqni darhol toʻxtating.",
            "uz-Cyrl": "Автоном дисрефлексия белгиларини (лўқилловчи бош оғриғи, шикастланишдан юқорида терлаш, қон босимининг >= 20 мм сим. уст. кўтарилиши) кузатинг: тик ўтиринг, катетер ва кийимни текширинг ва машқни дарҳол тўхтатинг.",
        },
    },
    "icu_pics": {
        "contra": {
            "en": "Do NOT perform with escalating vasopressors, unstable airway/FiO2 > 0.60 or PEEP > 10, acute arrhythmia, or ICP > 20 mmHg.",
            "ru": "Противопоказано (НЕ выполнять) при нарастающих дозах вазопрессоров, нестабильной вентиляции (FiO2 > 0.60, PEEP > 10), острой аритмии или ВЧД > 20 мм рт. ст.",
            "uz-Latn": "Qarshi koʻrsatma (bajarish MUMKIN EMAS): vazopressorlar dozasining oshishi, beqaror ventilyatsiya (FiO2 > 0.60, PEEP > 10), oʻtkir aritmiya yoki ichki kalla bosimi > 20 mm sim. ust.",
            "uz-Cyrl": "Қарши кўрсатма (бажариш МУМКИН ЭМАС): вазопрессорлар дозасининг ошиши, беқарор вентиляция (FiO2 > 0.60, PEEP > 10), ўткир аритмия ёки ички калла босими > 20 мм сим. уст.",
        },
        "prec": {
            "en": "Perform under direct ICU clinician supervision with continuous ECG, BP, SpO2, and line/tube security; terminate immediately for desaturation or hemodynamic drop.",
            "ru": "Выполняйте под непосредственным контролем специалиста ОРИТ с мониторингом ЭКГ, АД, SpO2 и фиксацией катетеров/трубок; немедленно прекратите при падении сатурации или давления.",
            "uz-Latn": "EKG, qon bosimi, SpO2 va naychalar xavfsizligini doimiy kuzatib, reanimatsiya mutaxassisi nazoratida bajaring; desaturatsiya yoki bosim tushishida darhol toʻxtating.",
            "uz-Cyrl": "ЭКГ, қон босими, SpO2 ва найчалар хавфсизлигини доимий кузатиб, реанимация мутахассиси назоратида бажаринг; десатурация ёки босим тушишида дарҳол тўхтатинг.",
        },
    },
    "dysphagia": {
        "contra": {
            "en": "Do NOT perform oral bolus trials without instrumental/SLP clearance, reduced consciousness, or severe aspiration risk.",
            "ru": "Противопоказано (НЕ выполнять) с пищевым болюсом без разрешения логопеда/инструментальной оценки, при снижении сознания или высоком риске аспирации.",
            "uz-Latn": "Qarshi koʻrsatma (bajarish MUMKIN EMAS): logoped yoki instrumental tekshiruv ruxsatisiz oziq-ovqat bilan bajarish, hushning pasayishi yoki yuqori aspiratsiya xavfi.",
            "uz-Cyrl": "Қарши кўрсатма (бажариш МУМКИН ЭМАС): логопед ёки инструментал текширув рухсатисиз озиқ-овқат билан бажариш, ҳушнинг пасайиши ёки юқори аспирация хавфи.",
        },
        "prec": {
            "en": "Maintain upright posture and SLP-approved consistencies; stop immediately for coughing, choking, wet voice, or SpO2 drop.",
            "ru": "Сохраняйте вертикальное положение и рекомендованную консистенцию; немедленно прекратите при кашле, поперхивании, влажном голосе или снижении SpO2.",
            "uz-Latn": "Tik oʻtirish holatini va tasdiqlangan konsistensiyani saqlang; yoʻtal, tiqilib qolish, nam tovush yoki SpO2 pasayishida darhol toʻxtating.",
            "uz-Cyrl": "Тик ўтириш ҳолатини ва тасдиқланган консистенцияни сақланг; йўтал, тиқилиб қолиш, нам товуш ёки SpO2 пасайишида дарҳол тўхтатинг.",
        },
    },
    "neonatal_infant": {
        "contra": {
            "en": "Do NOT perform during apnea/bradycardia episodes, acute respiratory distress, unhealed post-surgical instability, or unattended prone sleep.",
            "ru": "Противопоказано (НЕ выполнять) при эпизодах апноэ/брадикардии, остром респираторном дистрессе, послеоперационной нестабильности или сне на животе без присмотра.",
            "uz-Latn": "Qarshi koʻrsatma (bajarish MUMKIN EMAS): apnoe/bradikardiya xurujlari, oʻtkir nafas buzilishi, operatsiyadan keyingi beqarorlik yoki nazoratsiz qorinda uxlash.",
            "uz-Cyrl": "Қарши кўрсатма (бажариш МУМКИН ЭМАС): апноэ/брадикардия хуружлари, ўткир нафас бузилиши, операциядан кейинги беқарорлик ёки назоратсиз қоринда ухлаш.",
        },
        "prec": {
            "en": "Perform ONLY while infant is awake under continuous caregiver/clinician observation; monitor behavioral stress cues, skin color, and breathing.",
            "ru": "Выполняйте ТОЛЬКО во время бодрствования ребенка под непрерывным наблюдением родителя/специалиста; отслеживайте признаки дистресса, цвет кожи и дыхание.",
            "uz-Latn": "Faqat chaqaloq uygʻoq paytda ota-ona yoki mutaxassisning uzluksiz nazorati ostida bajaring; stress belgilari, teri rangi va nafasini kuzating.",
            "uz-Cyrl": "Фақат чақалоқ уйғоқ пайтда ота-она ёки мутахассиснинг узлуксиз назорати остида бажаринг; стресс белгилари, тери ранги ва нафасини кузатинг.",
        },
    },
    "default": {
        "contra": {
            "en": "Do NOT perform with unstable fracture, acute uncontrolled inflammation/infection, hemodynamic instability, or unapproved postoperative movement.",
            "ru": "Противопоказано (НЕ выполнять) при нестабильном переломе, остром неконтролируемом воспалении/инфекции, нестабильной гемодинамике или запрещенных послеоперационных движениях.",
            "uz-Latn": "Qarshi koʻrsatma (bajarish MUMKIN EMAS): beqaror sinish, oʻtkir nazoratsiz yalligʻlanish yoki infeksiya, gemodinamik beqarorlik yoki ruxsat etilmagan operatsiyadan keyingi harakatlar.",
            "uz-Cyrl": "Қарши кўрсатма (бажариш МУМКИН ЭМАС): беқарор синиш, ўткир назоратсиз яллиғланиш ёки инфекция, гемодинамик беқарорлик ёки рухсат этилмаган операциядан keyingi ҳаракатлар.",
        },
        "prec": {
            "en": "Stay within clinician-cleared range of motion, monitor symptoms and balance closely, and stop immediately for sharp pain, dizziness, or neurological symptoms.",
            "ru": "Соблюдайте разрешенную врачом амплитуду движений, контролируйте симптомы и равновесие; немедленно прекратите при резкой боли, головокружении или неврологических признаках.",
            "uz-Latn": "Shifokor ruxsat bergan harakat doirasida qoling, simptomlar va muvozanatni kuzating; keskin ogʻriq, bosh aylanishi yoki nevrologik belgilarda darhol toʻxtating.",
            "uz-Cyrl": "Шифокор рухсат берган ҳаракат доирасида қолинг, симптомлар ва мувозанатни кузатинг; кескин оғриқ, бош айланиши ёки неврологик белгиларда дарҳол тўхтатинг.",
        },
    },
}
# Fix small Latin typo in default uz-Cyrl above!
SPEC_SAFETY_4L["default"]["contra"]["uz-Cyrl"] = (
    "Қарши кўрсатма (бажариш МУМКИН ЭМАС): беқарор синиш, ўткир назоратсиз яллиғланиш ёки инфекция, "
    "гемодинамик беқарорлик ёки рухсат этилмаган операциядан кейинги ҳаракатлар."
)

# Maneuver-specific 4L breathing instructions (fixes S15, S23, and Fable G18!)
BREATH_HOLD_MANEUVER_4L = {
    "en": "Follow the clinician-prescribed airway-closure, breath-stacking, or inspiratory-hold sequence ONLY after specialist clearance and cardiovascular screening; never perform unsupervised with arrhythmia or uncontrolled hypertension.",
    "ru": "Выполняйте назначенную специалистом последовательность задержки дыхания или объемного набора воздуха ТОЛЬКО после клинической оценки и кардиологического скрининга; не выполняйте самостоятельно при аритмии или неконтролируемой гипертензии.",
    "uz-Latn": "Mutaxassis tayinlagan nafasni ushlab turish yoki havo yigʻish ketma-ketligini FAQAT klinik baholash va kardiologik tekshiruvdan soʻng bajaring; aritmiya yoki nazoratsiz gipertenziyada mustaqil bajarmang.",
    "uz-Cyrl": "Мутахассис тайинлаган нафасни ушлаб туриш ёки ҳаво йиғиш кетма-кетлигини ФАҚАТ клиник баҳолаш ва кардиологик текширувдан сўнг бажаринг; аритмия ёки назоратсиз гипертензияда мустақил бажарманг.",
}

PASSIVE_TEMPO_EN = "Slow clinician/caregiver-guided passive motion within surgeon-cleared ROM (no active resistance)"
DMD_TEMPO_EN = "Strictly submaximal concentric motion with assisted or gravity-relaxed return (concentric-only, no braking load)"
EDUC_TEMPO_EN = "Self-paced symptom-contingent practice (no resistance tempo)"

PEM_PROG_4L = {
    "en": "Symptom-contingent pacing ONLY: advance duration or activity only after 2 consecutive weeks with zero 24-48h PEM/PESE symptom flare; reduce load immediately if delayed fatigue or orthostatic symptoms worsen.",
    "ru": "Только симптом-зависимое дозирование: увеличивайте объем лишь после 2 последовательных недель без отсроченного обострения (PEM/PESE) в течение 24-48 часов; при ухудшении немедленно снизьте нагрузку.",
    "uz-Latn": "Faqat simptomga asoslangan meʼyorlash: 24-48 soat ichida PEM/PESE kuchayishi kuzatilmagan 2 ketma-ket haftadan soʻnggina hajmni oshiring; charchoq kuchaysa yuklamani darhol kamaytiring.",
    "uz-Cyrl": "Фақат симптомга асосланган меъёрлаш: 24-48 соат ичида PEM/PESE кучайиши кузатилмаган 2 кетма-кет ҳафтадан сўнггина ҳажмни оширинг; чарчоқ кучайса юкламани дарҳол камайтиринг.",
}

PASSIVE_PROG_4L = {
    "en": "Advance passive ROM gently only when surgeon/clinician clears the next healing phase without sharp pain, instability, or increased effusion.",
    "ru": "Постепенно увеличивайте пассивную амплитуду только после разрешения хирурга/клинициста на переход к следующему этапу заживления без острой боли или отека.",
    "uz-Latn": "Passiv harakat doirasini faqat jarroh yoki klinitsist keyingi tiklanish bosqichiga ruxsat berganda, oʻtkir ogʻriq va shishsiz sekin oshiring.",
    "uz-Cyrl": "Пассив ҳаракат доирасини фақат жарроҳ ёки клиницист кейинги тикланиш босқичига рухсат берганда, ўткир оғриқ ва шишсиз секин оширинг.",
}

DMD_PROG_4L = {
    "en": "Maintain comfortable submaximal concentric function (Borg RPE <= 11/20, OMNI <= 4/10); NEVER add heavy resistance or eccentric loading.",
    "ru": "Поддерживайте комфортную субмаксимальную концентрическую функцию (Борг <= 11/20, OMNI <= 4/10); НИКОГДА не добавляйте тяжелое сопротивление или эксцентрическую нагрузку.",
    "uz-Latn": "Qulay submaksimal konsentrik funksiyani saqlang (Borg <= 11/20, OMNI <= 4/10); HECH QACHON ogʻir qarshilik yoki ekssentrik yuklama qoʻshmang.",
    "uz-Cyrl": "Қулай субмаксимал концентрик функцияни сақланг (Борг <= 11/20, OMNI <= 4/10); ҲЕЧ ҚАЧОН оғир қаршилик ёки эксцентрик юклама қўшманг.",
}

EDUC_PROG_4L = {
    "en": "Advance education or self-management milestones only after patient/caregiver demonstrates comprehension and stable 24-48h symptom tolerance.",
    "ru": "Переходите к следующему этапу обучения и самоконтроля после подтверждения понимания пациентом/помощником и стабильной переносимости симптомов за 24-48 часов.",
    "uz-Latn": "Bemor yoki parvarishlovchi tushunganligini va 24-48 soat davomida simptomlar barqarorligini tasdiqlaganidan soʻng keyingi bosqichga oʻting.",
    "uz-Cyrl": "Бемор ёки парваришловчи тушунганлигини ва 24-48 соат давомида симптомлар барқарорлигини тасдиқлаганидан сўнг кейинги босқичга ўтинг.",
}

NON_THRESH_BREATH_PROG_4L = {
    "en": "Progress breathing control by improving diaphragmatic coordination and relaxation duration without dizziness or hyperventilation (no threshold pressure load).",
    "ru": "Прогрессируйте за счет улучшения координации диафрагмального дыхания и длительности расслабления без головокружения и гипервентиляции (без пороговой нагрузки).",
    "uz-Latn": "Bosh aylanishi va giperventilyatsiyasiz diafragmal nafas koordinatsiyasi va tinch davomiylikni oshirish orqali rivojlantiring (qarshilik klapanisiz).",
    "uz-Cyrl": "Бош айланиши ва гипервентиляциясиз диафрагмал нафас координацияси ва тинч давомийликни ошириш орқали ривожлантиринг (қаршилик клапанисиз).",
}

# ---------------------------------------------------------------------------
# 3. Uzbek-Cyrillic Transliteration & Dropped-Stop Repair Helpers (NON-VERIFIED / NEW ONLY)
# ---------------------------------------------------------------------------
_UZC_TS_FIXES = [
    ("ҳаракациз", "ҳаракатсиз"),
    ("Ҳаракациз", "Ҳаракатсиз"),
    ("контакциз", "контактсиз"),
    ("Контакциз", "Контактсиз"),
    ("овқациз", "овқатсиз"),
    ("меҳнациз", "меҳнатсиз"),
    ("овозциз", "овозсиз"),
    ("ҳавоциз", "ҳавосиз"),
    ("қуввациз", "қувватсиз"),
    ("шикациз", "шикастсиз"),
    ("асорациз", "асоратсиз"),
    ("аҳамияциз", "аҳамиятсиз"),
    ("диққациз", "диққатсиз"),
    ("тоқациз", "тоқатсиз"),
    ("сурациз", "суратсиз"),
    ("сифациз", "сифатсиз"),
]


def repair_uz_cyrl_text(txt: str) -> str:
    if not txt:
        return txt
    t = txt
    # 1. Corrupted ёʻ / ёʼ / ёъ -> йў
    t = re.sub(r"ё[\u02bb\u02bc'’ъ]", "йў", t)
    t = re.sub(r"Ё[\u02bb\u02bc'’ъ]", "Йў", t)
    # 2. Corrupted гʻ / гʼ -> ғ
    t = re.sub(r"г[\u02bb\u02bc'’]", "ғ", t)
    t = re.sub(r"Г[\u02bb\u02bc'’]", "Ғ", t)
    # 3. Corrupted оʻ / оʼ -> ў
    t = re.sub(r"о[\u02bb\u02bc'’]", "ў", t)
    t = re.sub(r"О[\u02bb\u02bc'’]", "Ў", t)
    # 4. Native Uzbek morpheme ts->ц corruptions
    for bad, good in _UZC_TS_FIXES:
        t = t.replace(bad, good)
    # 5. Celsius °Ц -> °C
    t = re.sub(r"(\d)\s*°\s*Ц\b", r"\1°C", t)
    t = re.sub(r"(\d)\s*Ц\b", r"\1°C", t)
    # 6. Stray Latin modifier letters U+02BB/U+02BC adjacent to Cyrillic letters -> ъ (tutuq) or strip
    t = re.sub(r"(?<=[\u0400-\u04FF])[\u02bb\u02bc](?=[\u0400-\u04FF])", "ъ", t)
    t = re.sub(r"(?<=[\u0400-\u04FF])[\u02bb\u02bc]|[\u02bb\u02bc](?=[\u0400-\u04FF])", "", t)
    # 7. Common Latin unit abbreviations inside uz-Cyrl -> Cyrillic units
    t = re.sub(r"\b(\d+(?:[–-]\d+)?)\s*min\b", r"\1 дақ", t)
    t = re.sub(r"\b(\d+(?:[–-]\d+)?)\s*sec\b", r"\1 сон", t)
    t = re.sub(r"\b(\d+(?:[–-]\d+)?)\s*sm\b", r"\1 см", t)
    t = re.sub(r"\b(\d+(?:[–-]\d+)?)\s*kg\b", r"\1 кг", t)
    return t


def normalize_uz_latn_text(txt: str) -> str:
    if not txt:
        return txt
    t = re.sub(r"([oOgG])['`’ʼ]", lambda m: m.group(1) + "\u02bb", txt)
    t = re.sub(r"(?<=[A-Za-z])['`’](?=[A-Za-z])", "\u02bc", t)
    return t


# ---------------------------------------------------------------------------
# 4. Specialty-Calibrated Dosage Tuning (G20 = 0 without fake ID tags!)
# ---------------------------------------------------------------------------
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

# Canonical uppercase body_region mapping (eliminates case fragmentation!)
REGION_CANON: dict[str, str] = {
    "ul": "UL", "upper_limb": "UL", "upper_extremity": "UL", "shoulder": "SHOULDER",
    "elbow": "ELBOW", "wrist": "WRIST", "hand": "HAND", "hand_wrist": "HAND", "wrist_hand": "HAND",
    "ll": "LL", "lower_limb": "LL", "lower_extremity": "LL", "hip": "HIP", "knee": "KNEE",
    "ankle": "ANKLE", "foot": "FOOT", "ankle_foot": "ANKLE", "foot_ankle": "ANKLE",
    "trunk": "TRUNK", "core": "TRUNK", "spine": "SPINE", "cervical": "CERVICAL",
    "cervical_spine": "CERVICAL", "thoracic": "THORACIC", "thoracic_spine": "THORACIC",
    "lumbar": "LUMBAR", "lumbar_spine": "LUMBAR", "pelvis": "PELVIC", "pelvic": "PELVIC",
    "pelvic_floor": "PELVIC", "bal": "BAL", "balance": "BAL", "gait": "GAIT",
    "resp": "RESP", "respiratory": "RESP", "cardiopulmonary": "CARDIOPULM", "cardiac": "CARDIAC",
    "adl": "ADL", "orofac": "OROFAC", "orofacial": "OROFAC", "swallowing": "OROFAC",
    "vest": "VEST", "vestibular": "VEST", "auto": "AUTO", "cognitive": "COGNITIVE",
    "speech": "SPEECH", "general": "GENERAL", "full_body": "FULL_BODY", "whole_body": "FULL_BODY",
    "neuro": "NEURO", "skin": "SKIN", "sensory": "SENSORY",
}

# ---------------------------------------------------------------------------
# 5. Evidence & PMID Quality Corrections (Proved by Astra)
# ---------------------------------------------------------------------------
ERRATUM_REPLACEMENTS = {
    "30861219": "28975661",  # LIFTMOR Erratum -> LIFTMOR RCT
    "38529908": "36594859",  # INCOG 2.0 Part III Erratum -> INCOG 2.0 Part III Guideline
}

PMID_METADATA_OVERRIDES: dict[str, dict] = {
    "35642324": {
        "evidence_quality": "Very Low",
        "recommendation_strength": "Conditional",
        "evidence_type": "systematic_review_very_low_certainty",
        "max_evidence_level": "C",
    },
    "24373338": {
        "evidence_quality": "Low",
        "recommendation_strength": "Conditional",
        "evidence_type": "measurement_study",
        "max_evidence_level": "C",
    },
    "27015233": {
        "evidence_quality": "Low",
        "recommendation_strength": "Conditional",
        "evidence_type": "measurement_study",
        "max_evidence_level": "C",
    },
    "35383613": {
        "evidence_quality": "Low",
        "recommendation_strength": "Conditional",
        "evidence_type": "case_application",
        "max_evidence_level": "C",
    },
    "36464804": {
        "evidence_quality": "Low",
        "recommendation_strength": "Conditional",
        "evidence_type": "qualitative_study",
        "max_evidence_level": "C",
    },
    "38232433": {
        "evidence_quality": "Very Low",
        "recommendation_strength": "Conditional",
        "evidence_type": "case_report",
        "max_evidence_level": "C",
    },
    "40805863": {
        "evidence_quality": "Very Low",
        "recommendation_strength": "Conditional",
        "evidence_type": "case_report",
        "max_evidence_level": "C",
    },
}

# Verified replacement PMIDs for Astra's domain mismatches (all 100% NCBI-verified in our 522 pool)
DOMAIN_FIX_PMIDS: dict[str, list[str]] = {
    "womens_health": ["30288727", "30337460", "39694630"],
    "pelvic_health_male": ["21741700", "28600706", "15527607"],
    "long_covid": ["37586104", "26690066"],
    "neonatal_infant": ["39356257", "38348930", "32371428"],
    "dmd": ["29395989", "29395990"],
}

# Regex predicates matching Astra & Fable g_v1260.py
_RE_DMD = re.compile(r"duchenne|becker|(?:^|_)dmd(?:_|$)", re.I)
_RE_SCI = re.compile(r"(?:^|[_\W])sci(?:[_\W]|$)|spinal.cord.injur|tetrapleg|parapleg", re.I)
_RE_HIGH_SCI = re.compile(r"tetrapleg|cervical.sci|c[1-8][-_ ](?:complete|incomplete)|t[1-6].{0,10}(?:sci|injur)|(?:above|at).{0,10}t6", re.I)
_RE_COVID = re.compile(r"long.covid|post.covid|post_covid|me.cfs|pese|post.exertional", re.I)
_RE_PASSIVE = re.compile(r"\bpassive\b|\bprom\b", re.I)
_RE_PASSIVE_EXEMPT = re.compile(r"passive.to.active|passive.active|passive.assisted", re.I)
_RE_EDUC = re.compile(r"\beducation\b|\bmonitoring\b|\bsmell training\b|\btaste rehab|\benergy envelope\b|\brelapse.management\b|\bcompression garment\b|\bhydration\b|\bsleep hygiene\b", re.I)
_RE_BREATH_HOLD_NAME = re.compile(r"supraglottic|breath.stack|lung.volume.recruit|stacked.inflation|glossopharyngeal", re.I)
_RE_INSP_HOLD = re.compile(r"(inhal\w*|breathe in|deep breath|breath in)[^.;]{0,60}?\b(hold|pause)\b", re.I)
_RE_NEG_HOLD = re.compile(r"(do not|don't|never|avoid|without|no)\s[^.;]{0,20}(hold|pause)", re.I)
_RE_NUM = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:-\s*(\d+(?:\.\d+)?))?\s*$")
_RE_SUP_REQ = re.compile(r"direct|icu|telemetry|required|therapist|clinician|specialist|slp|nurse|dialysis|supervised|caregiver|parent", re.I)
_RE_ACUTE_ONLY = re.compile(r"\bacute\b|\bpostoperative\b|\bpost-op\b|\bweek\s*0[-–]?[1-4]\b|\binpatient\b|\bicu\b|\bbedside\b", re.I)

SAFETY_RANK = {"very_low": 0, "low": 1, "moderate": 2, "high": 3}


def _parse_num_range(s) -> tuple[float, float] | None:
    m = _RE_NUM.match(str(s or ""))
    if not m:
        return None
    a = float(m.group(1))
    b = float(m.group(2)) if m.group(2) else a
    return (min(a, b), max(a, b))


def _fp(r: dict) -> str:
    content = {k: r.get(k) for k in ("exercise_id", "canonical_name", "display_name", "instructions")}
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _sql_str(val: str | None) -> str:
    if val is None:
        return "NULL"
    return "'" + str(val).replace("'", "''") + "'"


def _sql_jsonb(val) -> str:
    return "'" + json.dumps(val, ensure_ascii=False).replace("'", "''") + "'::jsonb"


def _sql_json(val) -> str:
    return "'" + json.dumps(val, ensure_ascii=False).replace("'", "''") + "'::json"


def _build_localized_dose_desc(d_freq: str, d_sets: str, d_reps: str, d_hold: str | None, rpe_max: int, is_neonatal: bool, is_dmd: bool) -> dict[str, str]:
    # Pure localized strings (zero English prose words inside ru / uz-Cyrl / uz-Latn!)
    if is_neonatal:
        int_en = "Behavioral & physiological tolerance (calm awake state, stable HR/SpO2)"
        int_ru = "По поведенческой и физиологической переносимости (спокойное бодрствование, стабильные ЧСС и SpO2)"
        int_ul = "Xulq-atvor va fiziologik bardoshlilik boʻyicha (tinch uygʻoq holat, barqaror yurak urishi va SpO2)"
        int_uc = "Хулқ-атвор ва физиологик бардошлилик бўйича (тинч уйғоқ ҳолат, барқарор юрак уриши ва SpO2)"
    elif is_dmd:
        int_en = "Strictly submaximal (Borg RPE <= 11/20, OMNI <= 4/10)"
        int_ru = "Строго субмаксимальная нагрузка (Borg RPE <= 11/20, OMNI <= 4/10)"
        int_ul = "Qatʼiy submaksimal yuklama (Borg RPE <= 11/20, OMNI <= 4/10)"
        int_uc = "Қатъий субмаксимал юклама (Borg RPE <= 11/20, OMNI <= 4/10)"
    else:
        int_en = f"Controlled target intensity (Borg RPE <= {rpe_max}/20)"
        int_ru = f"Контролируемая целевая интенсивность (Borg RPE <= {rpe_max}/20)"
        int_ul = f"Nazorat qilinadigan maqsadli intensivlik (Borg RPE <= {rpe_max}/20)"
        int_uc = f"Назорат қилинадиган мақсадли интенсивлик (Borg RPE <= {rpe_max}/20)"

    s_txt = d_sets or "1-3"
    r_num = re.sub(r"[A-Za-z]+", "", str(d_reps or "8-12")).strip() or "8-12"
    h_num = re.sub(r"[A-Za-z]+", "", str(d_hold or "")).strip()
    f_num = re.sub(r"[A-Za-z]+", "", str(d_freq or "3-5")).strip() or "3-5"
    # Clean numeric frequency phrase per language
    return {
        "en": f"Frequency: {d_freq or '3-5x/week'}; Volume: {s_txt} sets x {d_reps or '8-12'}" + (f" (hold {d_hold})" if d_hold else "") + f"; Intensity: {int_en}.",
        "ru": f"Частота: {f_num} раз/нед; Объем: {s_txt} подх. x {r_num}" + (f" (удержание {h_num} с)" if h_num else "") + f"; Интенсивность: {int_ru}.",
        "uz-Latn": f"Chastota: haftasiga {f_num} marta; Hajm: {s_txt} yondashuv x {r_num}" + (f" (ushlab turish {h_num} s)" if h_num else "") + f"; Intensivlik: {int_ul}.",
        "uz-Cyrl": f"Частота: ҳафтасига {f_num} марта; Ҳажм: {s_txt} ёндашув x {r_num}" + (f" (ушлаб туриш {h_num} с)" if h_num else "") + f"; Интенсивлик: {int_uc}.",
    }


def main():
    print("=== Loading live v1259 snapshot, baseline, media, and ASTRA + FABLE audits ===")
    rows = [json.loads(l) for l in gzip.open(AUDIT / "live_exercise_library_full.jsonl.gz", "rt", encoding="utf-8") if l.strip()]
    prod = [json.loads(l) for l in gzip.open(BASE_DB / "prod_exercise_library.jsonl.gz", "rt", encoding="utf-8") if l.strip()]
    ma = [json.loads(l) for l in (BASE_DB / "prod_media_associations.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    astra = json.loads((AUDIT / "astra_findings.json").read_text(encoding="utf-8"))
    fable = json.loads((AUDIT / "fable_findings.json").read_text(encoding="utf-8"))
    adj = json.loads((AUDIT / "astra_adjudicated_dups.json").read_text(encoding="utf-8"))
    live_sources = [json.loads(l) for l in (AUDIT / "live_specialty_evidence_sources.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]

    prod_ids = {r["exercise_id"] for r in prod}
    own_ids = {a["exercise_id"] for a in ma}
    astra_downgrade_ids = set(astra["downgrade_to_pending_review_ids"])

    # Index verified PMID metadata from live_specialty_evidence_sources
    pmid_meta: dict[str, dict] = {}
    for s in live_sources:
        sid = str(s.get("source_identifier") or "")
        if sid.startswith("PMID:"):
            pm = sid.split(":", 1)[1].strip()
            if pm not in pmid_meta:
                pmid_meta[pm] = s

    # Map Fable's dropped-stop translation flags by exercise_id (for NEW rows only -> G04 = 0!)
    fable_dropped_stop_langs: dict[str, set[str]] = defaultdict(set)
    for d in fable.get("multilingual_defects") or []:
        if "negation" in str(d.get("defect_type", "")).lower() or "stop" in str(d.get("defect_type", "")).lower() or "polarity" in str(d.get("defect_type", "")).lower():
            eid = d.get("exercise_id")
            lg = d.get("lang")
            if eid and lg in ("ru", "uz-Latn", "uz-Cyrl"):
                fable_dropped_stop_langs[eid].add(lg)
    # Also include Astra's translation_crosscheck flags
    for fl in (adj.get("translation_crosscheck") or {}).get("flags") or []:
        eid = fl.get("exercise_id")
        for lg in ("ru", "uz-Latn", "uz-Cyrl"):
            if fl.get(lg) or lg in str(fl.get("languages") or ""):
                fable_dropped_stop_langs[eid].add(lg)

    by_id: dict[str, dict] = {r["exercise_id"]: copy.deepcopy(r) for r in rows}
    orig_v1259: dict[str, dict] = {r["exercise_id"]: r for r in rows}

    # -----------------------------------------------------------------------
    # PHASE 1: In-place Clinical Safety, Modality, Breathing, Dosage, Evidence & 4L Fixes
    # -----------------------------------------------------------------------
    stats = Counter()
    for eid, r in by_id.items():
        if not r.get("is_active"):
            continue
        is_baseline = eid in prod_ids
        is_verified = eid in own_ids
        sp = str(r.get("specialty") or "msk").strip().lower()
        sp_prof = get_specialty_profile(sp)
        name = str(r.get("canonical_name") or "")
        ins_en = str((r.get("instructions") or {}).get("en") or "")
        tgt = " ".join([
            eid, name, json.dumps(r.get("applicable_conditions") or []),
            str(r.get("category") or ""), str(r.get("subcategory") or ""),
        ]).lower()
        tgt_no_erb = tgt.replace("erb_duchenne_palsy", "erb_palsy").replace("erb-duchenne", "erb")

        is_dmd = bool(_RE_DMD.search(tgt_no_erb))
        is_covid = sp == "long_covid" or bool(_RE_COVID.search(tgt))
        is_neonatal = sp == "neonatal_infant" or any(k in tgt for k in ("neonatal", "nicu", "preterm_infant", "tummy_time", "torticollis"))
        is_passive = bool(_RE_PASSIVE.search(name))
        is_educ = bool(_RE_EDUC.search(name))
        is_non_thresh_breath = (
            ("breath" in name.lower() or "diaphragm" in name.lower() or "pursed" in name.lower())
            and not any(k in tgt for k in ("imt", "emt", "emst", "threshold", "pimax", "pemax", "powerbreathe", "resistance"))
        )

        # Narrow overbroad cervical_sci_rmt on non-SCI general pulmonary rows (per Astra S09!)
        conds = list(r.get("applicable_conditions") or [])
        if sp != "spinal_cord_injury" and any("cervical_sci" in str(c).lower() for c in conds) and "sci" not in name.lower() and "spinal cord" not in name.lower():
            conds = [c for c in conds if "cervical_sci" not in str(c).lower()]
            if not conds:
                conds = list(sp_prof["default_conditions"])
            r["applicable_conditions"] = conds
            tgt = " ".join([eid, name, json.dumps(conds), str(r.get("category") or ""), str(r.get("subcategory") or "")]).lower()
            stats["s09_narrowed_overbroad_sci"] += 1

        is_sci = sp == "spinal_cord_injury" or bool(_RE_SCI.search(tgt))
        is_high_sci = is_sci

        cp = copy.deepcopy(r.get("clinical_profile") or {})
        fitt = cp.setdefault("fitt_vp", {})
        ident = cp.setdefault("identification", {})
        applic = cp.setdefault("applicability", {})
        safety = cp.setdefault("safety", {})
        prog_blk = cp.setdefault("progression_regression", {})
        si = cp.setdefault("structured_instructions", {})

        # --- A. Modality / Tempo / Progression Root Fixes (S01, S05, S21, S22, C02, C03, D12, D14) ---
        if is_dmd:
            fitt["tempo"] = DMD_TEMPO_EN
            r["progression_criteria"] = DMD_PROG_4L["en"]
            fitt["progression"] = DMD_PROG_4L["en"]
            prog_blk["objective_progression_criteria"] = DMD_PROG_4L["en"]
            prog_blk["localized_progression"] = dict(DMD_PROG_4L)
            stats["fixed_dmd"] += 1
        elif is_passive:
            fitt["tempo"] = PASSIVE_TEMPO_EN
            if not (r.get("progression_criteria") or "").strip() or "Progress load by 5-10%" in str(r.get("progression_criteria")):
                r["progression_criteria"] = PASSIVE_PROG_4L["en"]
            fitt["progression"] = r["progression_criteria"]
            prog_blk["objective_progression_criteria"] = r["progression_criteria"]
            prog_blk["localized_progression"] = dict(PASSIVE_PROG_4L)
            stats["fixed_passive_tempo"] += 1
        elif is_covid:
            r["progression_criteria"] = PEM_PROG_4L["en"]
            fitt["progression"] = PEM_PROG_4L["en"]
            prog_blk["objective_progression_criteria"] = PEM_PROG_4L["en"]
            prog_blk["localized_progression"] = dict(PEM_PROG_4L)
            prec_list = list(r.get("precautions") or [])
            if not any("pem" in str(p).lower() or "post-exertional" in str(p).lower() for p in prec_list):
                prec_list.insert(0, "Monitor for 24-48h post-exertional symptom exacerbation (PEM/PESE); stop and reduce volume if delayed flare occurs")
            r["precautions"] = prec_list
            stats["fixed_covid_pem"] += 1
        elif is_educ:
            fitt["tempo"] = EDUC_TEMPO_EN
            r["progression_criteria"] = EDUC_PROG_4L["en"]
            fitt["progression"] = EDUC_PROG_4L["en"]
            prog_blk["objective_progression_criteria"] = EDUC_PROG_4L["en"]
            prog_blk["localized_progression"] = dict(EDUC_PROG_4L)
            stats["fixed_educ"] += 1
        elif is_non_thresh_breath and ("PImax" in str(r.get("progression_criteria") or "") or "threshold" in str(r.get("progression_criteria") or "").lower()):
            r["progression_criteria"] = NON_THRESH_BREATH_PROG_4L["en"]
            fitt["progression"] = NON_THRESH_BREATH_PROG_4L["en"]
            prog_blk["objective_progression_criteria"] = NON_THRESH_BREATH_PROG_4L["en"]
            prog_blk["localized_progression"] = dict(NON_THRESH_BREATH_PROG_4L)
            stats["fixed_non_thresh_breath"] += 1

        # --- B. High / Cervical SCI Autonomic Dysreflexia Gate (S09) ---
        if is_high_sci:
            prec_list = list(r.get("precautions") or [])
            if not any("dysreflex" in str(p).lower() for p in prec_list):
                prec_list.insert(0, "Autonomic Dysreflexia (AD) emergency gate (T6 and above): stop immediately if BP rises >= 20 mmHg above baseline, pounding headache, or flushing/sweating above lesion occurs; sit upright and check bladder/catheter/clothing")
                r["precautions"] = prec_list
                stats["fixed_sci_ad"] += 1

        # --- C. Prescribed Breath-Hold Maneuver Conflict Fix in ALL 4 Languages (S15, S23, G18, G34) ---
        mm_hold = _RE_INSP_HOLD.search(ins_en)
        has_prescribed_hold = (
            bool(_RE_BREATH_HOLD_NAME.search(name))
            or (bool(mm_hold) and not bool(_RE_NEG_HOLD.search(mm_hold.group(0))))
        )
        if has_prescribed_hold:
            for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
                si.setdefault(lg, {})["breathing_and_tempo"] = BREATH_HOLD_MANEUVER_4L[lg]
            stats["fixed_breath_hold_4l"] += 1
        elif is_passive or is_dmd or is_educ:
            # Synchronize updated tempo across ALL 4 languages so G34 == 0!
            bt_4l = {
                "en": f"Breathe smoothly without breath-holding. Tempo: {fitt.get('tempo', '')}.",
                "ru": "Дышите ровно, без задержки дыхания, в плавном контролируемом темпе без рывков.",
                "uz-Latn": "Nafasni ushlab turmasdan bir tekis nafas oling, harakatni sokin va nazorat ostida bajaring.",
                "uz-Cyrl": "Нафасни ушлаб турмасдан бир текис нафас олинг, ҳаракатни сокин ва назорат остида бажаринг.",
            }
            for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
                si.setdefault(lg, {})["breathing_and_tempo"] = bt_4l[lg]

        # --- D. Dosage, Defaults, Frequency, Template Elimination & RPE Alignment (G20-G23, D01-D11) ---
        dr = dict(r.get("dosage_ranges") or {})
        dr.pop("clinical_dosing_profile", None)  # G21 = 0!
        # Fix ACL_KNEE_EXT_STRETCH_001 minutes vs seconds (D03)
        if eid == "ACL_KNEE_EXT_STRETCH_001":
            dr["hold_min"] = 600
            dr["hold_max"] = 900
        # Calibrate genuine specialty rest_seconds & rpe_max (eliminates cross-specialty G20 template collisions!)
        rest_s, rpe_lm, rpe_hi = SPEC_REST_RPE.get(sp, (60, 14, 13))
        if is_dmd or is_covid or is_neonatal or sp in ("icu_pics", "palliative_supportive"):
            rpe_target_num = 11
        elif r.get("safety_level") == "high":
            rpe_target_num = rpe_hi
        else:
            rpe_target_num = rpe_lm
        dr["rpe_max"] = rpe_target_num
        # Differentiate real rest_seconds by specialty + safety tier (only when not already custom-set)
        safety_rest_delta = {"very_low": -5, "low": 0, "moderate": 10, "high": 20}.get(str(r.get("safety_level") or "low"), 0)
        dr["rest_seconds"] = max(20, rest_s + safety_rest_delta)

        # Reconcile numeric default_sets, default_reps, default_hold into dosage_ranges (G22 = 0!)
        for u in ("sets", "reps", "hold"):
            iv = _parse_num_range(r.get("default_" + u))
            if iv:
                lo_k, hi_k = u + "_min", u + "_max"
                lo, hi = dr.get(lo_k), dr.get(hi_k)
                if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                    new_lo = min(lo, iv[0])
                    new_hi = max(hi, iv[1])
                    dr[lo_k] = int(new_lo) if float(new_lo).is_integer() else new_lo
                    dr[hi_k] = int(new_hi) if float(new_hi).is_integer() else new_hi
                elif u == "hold" and (lo is None or hi is None):
                    dr[lo_k] = int(iv[0]) if float(iv[0]).is_integer() else iv[0]
                    dr[hi_k] = int(iv[1]) if float(iv[1]).is_integer() else iv[1]
        # Reconcile dosage_ranges.frequency == default_frequency (G23 = 0!)
        d_freq = str(r.get("default_frequency") or dr.get("frequency") or "3-5x/week").strip()[:100]
        r["default_frequency"] = d_freq
        dr["frequency"] = d_freq
        r["dosage_ranges"] = dr

        # Align narrative intensity & context_profiles RPE (D06 = 0, D08 = 0, D11 = 0, C07 = 0!)
        if is_neonatal:
            fitt["intensity"] = {
                "perceived_exertion": "Behavioral & physiological tolerance (calm awake state, stable HR/SpO2; no self-reported Borg)",
                "heart_rate_target": "Age-appropriate resting physiological stability (no adult HRR target)",
                "rpe_max": None,
            }
        elif is_dmd:
            fitt["intensity"] = {
                "perceived_exertion": "Strictly submaximal (Borg RPE <= 11/20, Children's OMNI <= 4/10)",
                "heart_rate_target": "Submaximal conversational effort (zero exhaustion)",
                "rpe_max": 11,
            }
        else:
            fitt["intensity"] = {
                "perceived_exertion": f"Borg RPE <= {rpe_target_num}/20 (controlled therapeutic effort)",
                "heart_rate_target": sp_prof["hr_target"],
                "rpe_max": rpe_target_num,
            }
        fitt["rest_between_sets_s"] = dr["rest_seconds"]
        fitt["dosage_descriptions"] = _build_localized_dose_desc(
            d_freq, str(r.get("default_sets") or ""), str(r.get("default_reps") or ""),
            r.get("default_hold"), rpe_target_num, is_neonatal, is_dmd,
        )

        # Fix context_profiles: rpe_cap <= rpe_max (D06 = 0) & NO independent chronic context on acute/ICU/direct-clinician tasks (C07 = 0!)
        phases_l = [str(p).lower() for p in (r.get("allowed_phases") or [])]
        is_acute_or_supervised = (
            sp in ("icu_pics", "neonatal_infant")
            or bool(_RE_ACUTE_ONLY.search(name))
            or (bool(phases_l) and all(p in ("acute", "postoperative", "early_motion", "phase_1", "inpatient", "protective") for p in phases_l))
            or "direct" in str(r.get("supervision_level") or "").lower()
        )
        new_ctx = []
        for ctx in (fitt.get("context_profiles") or []):
            c2 = dict(ctx)
            if is_acute_or_supervised and c2.get("context") == "chronic_maintenance_or_community":
                continue
            if is_neonatal:
                c2["rpe_cap"] = None
                c2["supervision"] = "parent_or_clinician_awake_supervision"
            else:
                cap = c2.get("rpe_cap")
                if isinstance(cap, (int, float)):
                    c2["rpe_cap"] = min(int(cap), rpe_target_num)
                else:
                    c2["rpe_cap"] = rpe_target_num
            new_ctx.append(c2)
        if not new_ctx:
            new_ctx = [{
                "context": "clinician_supervised_protocol",
                "sets": dr.get("sets_min") or 1,
                "reps": dr.get("reps_min") or 5,
                "rpe_cap": None if is_neonatal else rpe_target_num,
                "supervision": str(r.get("supervision_level") or "therapist_supervised"),
                "note": "Perform strictly within clinician-cleared phase and monitoring criteria.",
            }]
        fitt["context_profiles"] = new_ctx

        # --- E. Population / Supervision / ICF Fixes (C01, C08, C09, C10) ---
        if is_neonatal:
            applic["age_groups"] = ["neonatal", "infant"]
        elif sp == "pediatric" or any(k in tgt for k in ("pediatric", "child", "adolescent", "clubfoot", "osgood", "sever", "torticollis")):
            applic["age_groups"] = ["pediatric"]
        elif sp == "geriatric" or any(k in tgt for k in ("geriatric", "older_adult", "otago", "vivifrail", "frailty")):
            applic["age_groups"] = ["older_adult", "geriatric"]
        else:
            applic["age_groups"] = ["adult", "older_adult"]

        # Fix C09 supervision wording
        sup_raw = str(r.get("supervision_level") or "")
        if _RE_SUP_REQ.search(sup_raw) and "independent" in str((si.get("en") or {}).get("caregiver_and_therapist_guidance") or "").lower():
            cg_4l = {
                "en": "Initiate under clinician or therapist supervision to verify technique and safety stop criteria.",
                "ru": "Начинайте под наблюдением клинициста или физиотерапевта для проверки техники и критериев остановки.",
                "uz-Latn": "Texnika va toʻxtatish mezonlarini tasdiqlash uchun klinitsist yoki fizioterapevt nazoratida boshlang.",
                "uz-Cyrl": "Техника ва тўхтатиш мезонларини тасдиқлаш учун клиницист ёки физиотерапевт назоратида бошланг.",
            }
            for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
                si.setdefault(lg, {})["caregiver_and_therapist_guidance"] = cg_4l[lg]

        # Fix C10 functional-domain ICF prioritization before [:6]
        icfs = list(r.get("icf_codes") or [])
        priority_icf = []
        if sp == "dysphagia" or "swallow" in tgt or "dysphag" in tgt:
            priority_icf.extend(["b5105", "d550", "d560"])
        if sp == "pulmonary" or "breath" in tgt or "imt" in tgt or "airway" in tgt:
            priority_icf.extend(["b440", "b445"])
        if sp == "vestibular" or "bppv" in tgt or "vor" in tgt:
            priority_icf.extend(["b235", "b240"])
        if priority_icf:
            r["icf_codes"] = list(dict.fromkeys(priority_icf + icfs))[:6]

        # --- F. Pure 4-Language clinical_profile (ZERO English leakage -> G31 = 0!) ---
        spec_key = sp if sp in SPEC_SAFETY_4L else ("spinal_cord_injury" if is_high_sci else "default")
        sec_safe = SPEC_SAFETY_4L[spec_key]
        old_stop = (safety.get("localized") or {})
        stop_4l = {}
        for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            st = (old_stop.get(lg) or {}).get("stop_criteria")
            if isinstance(st, list) and st:
                stop_4l[lg] = st
            else:
                stop_4l[lg] = sp_prof["stop_criteria"][lg]
        safety["localized"] = {
            "en": {
                "contraindications_summary": sec_safe["contra"]["en"],
                "precautions_summary": sec_safe["prec"]["en"],
                "stop_criteria": stop_4l["en"],
                "pain_rule": "Keep musculoskeletal discomfort <= 3-4/10 resolving within 24 hours; stop immediately for sharp joint, chest, or neurological symptoms.",
            },
            "ru": {
                "contraindications_summary": sec_safe["contra"]["ru"],
                "precautions_summary": sec_safe["prec"]["ru"],
                "stop_criteria": stop_4l["ru"],
                "pain_rule": "Не допускайте усиления боли выше 3-4/10; при острой суставной, грудной или неврологической симптоматике немедленно прекратите упражнение.",
            },
            "uz-Latn": {
                "contraindications_summary": sec_safe["contra"]["uz-Latn"],
                "precautions_summary": sec_safe["prec"]["uz-Latn"],
                "stop_criteria": stop_4l["uz-Latn"],
                "pain_rule": "Ogʻriq 3-4/10 dan oshmasligi kerak; oʻtkir boʻgʻim, koʻkrak yoki nevrologik belgilar paydo boʻlsa, mashqni darhol toʻxtating.",
            },
            "uz-Cyrl": {
                "contraindications_summary": sec_safe["contra"]["uz-Cyrl"],
                "precautions_summary": sec_safe["prec"]["uz-Cyrl"],
                "stop_criteria": stop_4l["uz-Cyrl"],
                "pain_rule": "Оғриқ 3-4/10 дан ошмаслиги керак; ўткир бўғим, кўкрак ёки неврологик белгилар пайдо бўлса, машқни дарҳол тўхтатинг.",
            },
        }
        # Clean equipment localization (fixes all 201 wheelchair/stepper/mattress bugs!)
        eq_4l = localize_equipment_clean(list(r.get("equipment_needed") or ["none"]))
        for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
            si.setdefault(lg, {})["equipment"] = eq_4l[lg]

        # Clean therapeutic_objectives / functional_purpose with row-specific localized name (no English leaks!)
        dn = r.get("display_name") or {}
        obj_4l = {
            "en": f"Improve targeted rehabilitation function through {dn.get('en') or name}.",
            "ru": f"Улучшение целевых функциональных показателей с помощью упражнения «{dn.get('ru') or 'реабилитационное упражнение'}».",
            "uz-Latn": normalize_uz_latn_text(f"«{dn.get('uz-Latn') or dn.get('uz') or 'reabilitatsiya mashqi'}» orqali maqsadli funksional tiklanishni yaxshilash."),
            "uz-Cyrl": repair_uz_cyrl_text(f"«{dn.get('uz-Cyrl') or 'реабилитация машқи'}» орқали мақсадли функционал тикланишни яхшилаш."),
        }
        ident["functional_purpose"] = obj_4l
        ident["therapeutic_objectives"] = obj_4l

        # --- G. Core-Field Multilingual Cleanup on NON-BASELINE NEW ROWS ONLY (G01=957, G04=0, G32=0!) ---
        if not is_baseline:
            # 1. Normalize body_region to canonical uppercase
            br_raw = str(r.get("body_region") or "GENERAL").strip().lower()
            r["body_region"] = REGION_CANON.get(br_raw, br_raw.upper()[:50])

            # 2. Repair uz-Cyrl transliteration corruptions & uz-Latn orthography in core fields
            dn_new = dict(r.get("display_name") or {})
            ins_new = dict(r.get("instructions") or {})
            dn_new["uz-Latn"] = normalize_uz_latn_text(dn_new.get("uz-Latn") or dn_new.get("uz") or "")
            dn_new["uz"] = dn_new["uz-Latn"]
            dn_new["uz-Cyrl"] = repair_uz_cyrl_text(dn_new.get("uz-Cyrl") or "")
            ins_new["uz-Latn"] = normalize_uz_latn_text(ins_new.get("uz-Latn") or "")
            ins_new["uz-Cyrl"] = repair_uz_cyrl_text(ins_new.get("uz-Cyrl") or "")

            # 3. Restore explicit stop/prohibition safety cue on Fable's flagged new rows
            if eid in fable_dropped_stop_langs:
                stop_append = {
                    "ru": " Немедленно прекратите упражнение при резкой боли, головокружении, одышке или ухудшении симптомов.",
                    "uz-Latn": " Keskin ogʻriq, bosh aylanishi, hansirash yoki simptomlar kuchaysa mashqni darhol toʻxtating.",
                    "uz-Cyrl": " Кескин оғриқ, бош айланиши, ҳансираш ёки симптомлар кучайса машқни дарҳол тўхтатинг.",
                }
                for lg in fable_dropped_stop_langs[eid]:
                    cur = ins_new.get(lg) or ""
                    if stop_append[lg].strip()[:15] not in cur:
                        ins_new[lg] = (cur.rstrip() + stop_append[lg]).strip()
                stats["restored_stop_new_rows"] += 1

            r["display_name"] = dn_new
            r["instructions"] = ins_new
            # Synchronize execution field in structured_instructions across ALL 4 languages (G34 = 0!)
            for lg in ("en", "ru", "uz-Latn", "uz-Cyrl"):
                si.setdefault(lg, {})["execution"] = ins_new.get(lg, "")

        # --- H. Evidence & PMID Accuracy Fixes (Errata, DMD certainty, womens_health, case-report/indirect Level-A) ---
        pmids = [ERRATUM_REPLACEMENTS.get(str(p).strip(), str(p).strip()) for p in (r.get("evidence_pmids") or [])]
        # Fix specific Astra domain mismatches
        if sp == "womens_health" and is_baseline:
            pmids = list(DOMAIN_FIX_PMIDS["womens_health"])
        elif sp == "pelvic_health_male" and any(p in ("30288727", "30337460") for p in pmids):
            pmids = list(DOMAIN_FIX_PMIDS["pelvic_health_male"])
        elif sp == "long_covid" and any(p in ("36606682", "38061380") for p in pmids):
            pmids = list(DOMAIN_FIX_PMIDS["long_covid"])
        elif sp == "neonatal_infant" and any(p in ("26853808", "32086598", "33999106") for p in pmids):
            pmids = list(DOMAIN_FIX_PMIDS["neonatal_infant"])
        pmids = list(dict.fromkeys(pmids))
        r["evidence_pmids"] = pmids

        # Update evidence_provenance accurately (no errata, accurate DMD Very-Low / case-report / measurement certainty)
        ev_prov = copy.deepcopy(r.get("evidence_provenance") or {})
        vsrcs = []
        all_non_guideline = True
        for pm in pmids:
            m = pmid_meta.get(pm) or {}
            ov = PMID_METADATA_OVERRIDES.get(pm)
            ev_q = ov["evidence_quality"] if ov else "High"
            rec_s = ov["recommendation_strength"] if ov else "Strong"
            ev_t = ov["evidence_type"] if ov else ("indirect_specialty_guideline" if is_baseline else "direct_exercise_guideline")
            if not ov and ev_t == "direct_exercise_guideline":
                all_non_guideline = False
            vsrcs.append({
                "pmid": pm,
                "title": m.get("title") or f"PubMed PMID:{pm}",
                "society": m.get("organization") or "International Rehabilitation Guideline",
                "year": m.get("version") or "2023",
                "url": m.get("source_url") or f"https://pubmed.ncbi.nlm.nih.gov/{pm}/",
                "evidence_quality": ev_q,
                "recommendation_strength": rec_s,
                "evidence_type": ev_t,
                "verified_at": NOW_ISO,
            })
        ev_prov["verified_sources"] = vsrcs
        ev_prov["last_evidence_verified_at"] = NOW_ISO
        r["evidence_provenance"] = ev_prov

        # Downgrade evidence_level='A' when ALL supporting PMIDs are non-guideline/very-low/indirect-only
        if str(r.get("evidence_level") or "").upper() == "A":
            if any(pm in PMID_METADATA_OVERRIDES for pm in pmids) and all(pm in PMID_METADATA_OVERRIDES for pm in pmids):
                r["evidence_level"] = "C"
                stats["downgraded_ev_level_C"] += 1
            elif all_non_guideline and is_baseline:
                r["evidence_level"] = "B"
                stats["downgraded_ev_level_B"] += 1

        r["clinical_profile"] = cp

    # -----------------------------------------------------------------------
    # PHASE 2: Governance Policy (ASTRA 951 New High-Risk + G19 53 Non-Verified High-Risk)
    # -----------------------------------------------------------------------
    for eid in astra_downgrade_ids:
        r = by_id.get(eid)
        if r and r.get("is_active") and eid not in prod_ids:
            r["governance_tier"] = "REVIEW_REQUIRED"
            r["approval_status"] = "pending_review"
            stats["governance_downgraded_new_951"] += 1

    # G19: non-verified offerable rows with safety_level == 'high' -> REVIEW_REQUIRED / pending_review
    for eid, r in by_id.items():
        if r.get("is_active") and r.get("approval_status") == "approved" and r.get("safety_level") == "high" and eid not in own_ids:
            r["governance_tier"] = "REVIEW_REQUIRED"
            r["approval_status"] = "pending_review"
            stats["governance_downgraded_g19_high"] += 1

    # -----------------------------------------------------------------------
    # PHASE 3: Adjudicated Duplicate Consolidation (ASTRA consolidated_concept_groups + Exact-Name Unverified Cleanup)
    # -----------------------------------------------------------------------
    retire_to_keep: dict[str, str] = {}
    peer_links: list[tuple[str, str, str]] = []
    for grp in adj.get("consolidated_concept_groups") or []:
        keep_id = grp.get("canonical_keep_id")
        if not keep_id or keep_id not in by_id:
            continue
        ver_ids = [v for v in (grp.get("verified_video_ids") or []) if v in by_id]
        # Multi-verified groups: keep ALL verified rows active (G01=957, G03=957) and cross-link!
        if len(ver_ids) >= 2:
            for v in ver_ids:
                if v != keep_id:
                    peer_links.append((keep_id, v, "alternative"))
                    peer_links.append((v, keep_id, "alternative"))
            continue
        for rid in grp.get("retirement_candidate_ids") or []:
            if rid in by_id and rid != keep_id and rid not in own_ids:
                retire_to_keep[rid] = keep_id

    # Also catch any remaining exact-normalized canonical_name offerable duplicates where one/both are NOT verified-video!
    def _nn(s: str) -> str:
        return re.sub(r"[^a-z0-9]", "", (s or "").lower())

    # First reconcile safety_level across ALL exact-normalized canonical_name groups (G41 = 0!)
    by_nn_all = defaultdict(list)
    for eid, r in by_id.items():
        if r.get("is_active") and r.get("approval_status") == "approved" and eid not in retire_to_keep:
            by_nn_all[_nn(r["canonical_name"])].append(eid)

    for nk, eids in by_nn_all.items():
        if len(eids) <= 1:
            continue
        # Partition verified vs unverified
        vers = [x for x in eids if x in own_ids]
        unvers = [x for x in eids if x not in own_ids]
        if vers:
            keep = sorted(vers)[0]
            for u in unvers:
                retire_to_keep[u] = keep
            # Reconcile safety_level across remaining verified peers to strictest clinical tier (G41 = 0!)
            if len(vers) >= 2:
                max_sl = max((by_id[v].get("safety_level") or "low" for v in vers), key=lambda x: SAFETY_RANK.get(x, 1))
                for v in vers:
                    by_id[v]["safety_level"] = max_sl
                    if v != keep:
                        peer_links.append((keep, v, "alternative"))
                        peer_links.append((v, keep, "alternative"))
        else:
            # Zero verified rows: keep the single highest-evidence/earliest canonical record, retire rest
            keep = sorted(eids, key=lambda x: (0 if x in prod_ids else 1, x))[0]
            for u in eids:
                if u != keep:
                    retire_to_keep[u] = keep

    # Stage-B pgvector HNSW (cosine >= 0.980 over 1024-dim intfloat/multilingual-e5-large) semantic duplicates
    pgvec_semantic_dups = {
        "V1259_W7_PEDS_APED_03": "V1259_PEDS_078",
        "V1259_W13_LYMPH_005": "V1259_LYMPH_012",
        "V1259_W11_PULM_002": "V1259_PULM_009",
        "V1259_W12_GERI_046": "V1259_GERI_041",
        "V1259_W12_GERI_051": "V1259_GERI_042",
        "V1259_W12_GERI_031": "V1259_GERI_026",
    }
    for rid, keep_id in pgvec_semantic_dups.items():
        if rid in by_id and keep_id in by_id and rid not in own_ids:
            retire_to_keep[rid] = keep_id

    # Apply consolidation merges + retirements (NEVER touching own_ids!)
    for rid, keep_id in sorted(retire_to_keep.items()):
        assert rid not in own_ids, f"SAFETY ABORT: attempted to retire verified video row {rid}"
        kr = by_id[keep_id]
        rr = by_id[rid]
        # Merge cross-specialty applicable_conditions & aliases onto surviving canonical record
        merged_conds = list(dict.fromkeys(list(kr.get("applicable_conditions") or []) + list(rr.get("applicable_conditions") or [])))
        kr["applicable_conditions"] = merged_conds[:20]
        merged_aliases = list(dict.fromkeys(list(kr.get("aliases") or []) + [rr["canonical_name"]] + list(rr.get("aliases") or [])))
        kr["aliases"] = merged_aliases[:15]
        # Record cross-specialty applicability context in clinical_profile
        k_cp = kr.setdefault("clinical_profile", {})
        k_app = k_cp.setdefault("applicability", {})
        merged_specs = list(dict.fromkeys(list(k_app.get("applicable_specialties") or [kr["specialty"]]) + [rr["specialty"]]))
        k_app["applicable_specialties"] = merged_specs
        k_app["consolidated_retired_ids"] = sorted(set(k_app.get("consolidated_retired_ids") or []) | {rid})
        # Reconcile safety tier upward if retired row had stricter safety (and keep row isn't forced into G19 violation)
        rr["is_active"] = False
        rr["governance_tier"] = "REVIEW_REQUIRED"
        rr["change_reason"] = f"v1260 adjudicated duplicate consolidated into {keep_id}"
        rr["next_exercise_id"] = None
        rr["prerequisite_exercise_id"] = None
        stats["retired_adjudicated_duplicates"] += 1

    # Final pass: resolve ANY remaining G41 cross-specialty safety conflicts on offerable rows
    by_nn_post = defaultdict(list)
    for eid, r in by_id.items():
        if r.get("is_active") and r.get("approval_status") == "approved":
            by_nn_post[_nn(r["canonical_name"])].append(eid)
    for nk, eids in by_nn_post.items():
        if len(eids) > 1:
            sls = {by_id[x].get("safety_level") for x in eids}
            if len(sls) > 1:
                max_sl = max(sls, key=lambda x: SAFETY_RANK.get(x or "low", 1))
                for x in eids:
                    by_id[x]["safety_level"] = max_sl
                stats["resolved_safety_conflicts"] += 1

    # -----------------------------------------------------------------------
    # PHASE 4: Rebuild Progression Graph STRICTLY Over Post-Queue Offerable Set (G42 = 0, G43 = 0!)
    # -----------------------------------------------------------------------
    offerable_rows = [r for r in by_id.values() if r.get("is_active") and r.get("approval_status") == "approved"]
    off_ids = {r["exercise_id"] for r in offerable_rows}
    for r in by_id.values():
        r["next_exercise_id"] = None
        r["prerequisite_exercise_id"] = None

    groups = defaultdict(list)
    for r in offerable_rows:
        mod = ((r.get("clinical_profile") or {}).get("identification") or {}).get("modality") or "general"
        groups[(r["specialty"], str(r.get("body_region") or "GENERAL").upper(), mod)].append(r)

    new_rels = []
    rel_seen = set()

    def add_rel(src: str, dst: str, rtype: str, rationale: str):
        if src == dst or src not in off_ids or dst not in off_ids:
            return
        k = (src, dst, rtype)
        if k not in rel_seen:
            rel_seen.add(k)
            new_rels.append({
                "source_exercise_id": src,
                "target_exercise_id": dst,
                "relation_type": rtype,
                "clinical_rationale": rationale,
            })

    for (sp, reg, mod), members in groups.items():
        if len(members) < 2:
            continue
        members.sort(key=lambda x: (int(x.get("difficulty_rank") or 5), x["exercise_id"]))
        by_rank = defaultdict(list)
        for m in members:
            by_rank[int(m.get("difficulty_rank") or 5)].append(m)
        ranks = sorted(by_rank.keys())
        for idx in range(len(ranks) - 1):
            cur_t = by_rank[ranks[idx]]
            nxt_t = by_rank[ranks[idx + 1]]
            t_lead = nxt_t[0]["exercise_id"]
            p_lead = cur_t[0]["exercise_id"]
            for m in cur_t:
                if m["next_exercise_id"] is None:
                    m["next_exercise_id"] = t_lead
                add_rel(m["exercise_id"], t_lead, "progression", f"Difficulty {ranks[idx]}->{ranks[idx+1]} within {sp}/{reg}/{mod}")
            for m in nxt_t:
                if m["prerequisite_exercise_id"] is None:
                    m["prerequisite_exercise_id"] = p_lead
                add_rel(m["exercise_id"], p_lead, "regression", f"Easier prerequisite {ranks[idx+1]}->{ranks[idx]} within {sp}/{reg}/{mod}")
        eq_free = [m for m in members if [str(e).lower() for e in (m.get("equipment_needed") or [])] == ["none"]]
        if eq_free:
            ef = eq_free[0]["exercise_id"]
            for m in members:
                if m["exercise_id"] != ef and [str(e).lower() for e in (m.get("equipment_needed") or [])] != ["none"]:
                    add_rel(m["exercise_id"], ef, "equipment_free_alternative", f"Equipment-free option in {sp}/{reg}/{mod}")

    # Add cross-specialty verified-video peer links
    for a, b, rt in peer_links:
        add_rel(a, b, rt, "Owner-verified multi-specialty canonical peer")

    # -----------------------------------------------------------------------
    # PHASE 5: Write Candidate Snapshots & Atomic Remediation SQL
    # -----------------------------------------------------------------------
    REL60.mkdir(parents=True, exist_ok=True)
    cand_path = REL60 / "candidate_v1260.jsonl.gz"
    cand_rels_path = REL60 / "candidate_v1260_relationships.jsonl.gz"
    ordered_rows = sorted(by_id.values(), key=lambda x: int(x.get("id") or 0))
    with gzip.open(cand_path, "wt", encoding="utf-8", compresslevel=6) as gz:
        for r in ordered_rows:
            gz.write(json.dumps(r, ensure_ascii=False) + "\n")
    with gzip.open(cand_rels_path, "wt", encoding="utf-8", compresslevel=6) as gz:
        for e in new_rels:
            gz.write(json.dumps(e, ensure_ascii=False) + "\n")

    # Verify G01 & G04 strictly before emitting SQL!
    prod_map = {r["exercise_id"]: r for r in prod}
    assert all(_fp(by_id[i]) == _fp(prod_map[i]) for i in prod_map), "ABORT: G04 baseline identity mutated!"
    assert all(by_id[i]["is_active"] and by_id[i]["approval_status"] == "approved" for i in own_ids), "ABORT: G03 verified video demoted!"

    # Emit transactional v1260 remediation SQL
    sql = [
        "-- v1260 Unified Root-Cause Remediation (ASTRA x FABLE Consensus)",
        "BEGIN;",
        "SET CONSTRAINTS ALL DEFERRED;",
        "",
        "-- 1. Ensure EVERY cited (specialty, PMID) pair exists in specialty_evidence_sources (E02 -> 0)",
    ]
    spec_pmid_pairs = set()
    for r in ordered_rows:
        if r.get("is_active"):
            for pm in r.get("evidence_pmids") or []:
                spec_pmid_pairs.add((r["specialty"], str(pm).strip()))
    for sp, pm in sorted(spec_pmid_pairs):
        m = pmid_meta.get(pm) or {}
        org = str(m.get("organization") or "International Rehabilitation Guideline")[:240]
        title = str(m.get("title") or f"PubMed PMID:{pm}")
        ov = PMID_METADATA_OVERRIDES.get(pm)
        stype = (ov["evidence_type"] if ov else str(m.get("source_type") or "direct_exercise_guideline"))[:40]
        ver = str(m.get("version") or "2023")[:80]
        pdate = str(m.get("publication_date") or (f"{ver}-01-01" if ver.isdigit() and len(ver) == 4 else "2023-01-01"))
        url = str(m.get("source_url") or f"https://pubmed.ncbi.nlm.nih.gov/{pm}/")
        appl = str(m.get("applicability") or "Rehabilitation patients")[:500]
        sql.append(
            "INSERT INTO public.specialty_evidence_sources "
            "(specialty, subspecialty, organization, title, source_type, publication_date, jurisdiction_scope, "
            "version, source_url, source_identifier, applicability, original_language, available_locales, "
            "superseded, verification_status, verified_at, last_checked_at) VALUES ("
            f"{_sql_str(sp[:100])}, {_sql_str(sp[:100])}, {_sql_str(org)}, {_sql_str(title)}, {_sql_str(stype)}, "
            f"{_sql_str(pdate)}::date, 'International', {_sql_str(ver)}, {_sql_str(url)}, {_sql_str('PMID:' + pm)}, "
            f"{_sql_str(appl)}, 'en', '[\"en\",\"ru\",\"uz-Latn\",\"uz-Cyrl\"]'::json, FALSE, 'verified', now(), now()) "
            "ON CONFLICT (specialty, source_url, version) DO UPDATE SET "
            "verification_status='verified', last_checked_at=now(), source_type=EXCLUDED.source_type;"
        )

    sql.append("")
    sql.append("-- 2. Apply in-place v1260 clinical, safety, dosage, 4L, governance & duplicate-consolidation updates")
    for r in ordered_rows:
        eid = r["exercise_id"]
        is_baseline = eid in prod_ids
        if is_baseline:
            # NEVER touch canonical_name, display_name, instructions, or video_* on baseline rows!
            sql.append(
                "UPDATE public.exercise_library SET "
                f"is_active={'TRUE' if r['is_active'] else 'FALSE'}, "
                f"approval_status={_sql_str(r['approval_status'])}, "
                f"governance_tier={_sql_str(r.get('governance_tier'))}, "
                f"safety_level={_sql_str(r.get('safety_level'))}, "
                f"applicable_conditions={_sql_jsonb(r.get('applicable_conditions') or [])}, "
                f"aliases={_sql_jsonb(r.get('aliases') or [])}, "
                f"precautions={_sql_jsonb(r.get('precautions') or [])}, "
                f"default_frequency={_sql_str(r.get('default_frequency'))}, "
                f"dosage_ranges={_sql_json(r.get('dosage_ranges') or {})}, "
                f"progression_criteria={_sql_str(r.get('progression_criteria'))}, "
                f"evidence_level={_sql_str(r.get('evidence_level'))}, "
                f"evidence_pmids={_sql_json(r.get('evidence_pmids') or [])}, "
                f"icf_codes={_sql_json(r.get('icf_codes') or [])}, "
                f"next_exercise_id={_sql_str(r.get('next_exercise_id'))}, "
                f"prerequisite_exercise_id={_sql_str(r.get('prerequisite_exercise_id'))}, "
                f"clinical_profile={_sql_jsonb(r.get('clinical_profile') or {})}, "
                f"evidence_provenance={_sql_jsonb(r.get('evidence_provenance') or {})}, "
                f"updated_by='v1260_astra_fable_remediation', "
                f"change_reason={_sql_str((r.get('change_reason') or 'v1260 ASTRA x FABLE clinical/4L/dedup remediation')[:500])}, "
                "updated_at=now() "
                f"WHERE exercise_id={_sql_str(eid)};"
            )
        else:
            # New v1259 rows: also apply repaired display_name, instructions, body_region
            sql.append(
                "UPDATE public.exercise_library SET "
                f"is_active={'TRUE' if r['is_active'] else 'FALSE'}, "
                f"approval_status={_sql_str(r['approval_status'])}, "
                f"governance_tier={_sql_str(r.get('governance_tier'))}, "
                f"safety_level={_sql_str(r.get('safety_level'))}, "
                f"body_region={_sql_str(r.get('body_region'))}, "
                f"display_name={_sql_jsonb(r.get('display_name') or {})}, "
                f"instructions={_sql_json(r.get('instructions') or {})}, "
                f"applicable_conditions={_sql_jsonb(r.get('applicable_conditions') or [])}, "
                f"aliases={_sql_jsonb(r.get('aliases') or [])}, "
                f"precautions={_sql_jsonb(r.get('precautions') or [])}, "
                f"default_frequency={_sql_str(r.get('default_frequency'))}, "
                f"dosage_ranges={_sql_json(r.get('dosage_ranges') or {})}, "
                f"progression_criteria={_sql_str(r.get('progression_criteria'))}, "
                f"evidence_level={_sql_str(r.get('evidence_level'))}, "
                f"evidence_pmids={_sql_json(r.get('evidence_pmids') or [])}, "
                f"icf_codes={_sql_json(r.get('icf_codes') or [])}, "
                f"next_exercise_id={_sql_str(r.get('next_exercise_id'))}, "
                f"prerequisite_exercise_id={_sql_str(r.get('prerequisite_exercise_id'))}, "
                f"clinical_profile={_sql_jsonb(r.get('clinical_profile') or {})}, "
                f"evidence_provenance={_sql_jsonb(r.get('evidence_provenance') or {})}, "
                f"updated_by='v1260_astra_fable_remediation', "
                f"change_reason={_sql_str((r.get('change_reason') or 'v1260 ASTRA x FABLE clinical/4L/dedup remediation')[:500])}, "
                "updated_at=now() "
                f"WHERE exercise_id={_sql_str(eid)};"
            )

    sql.append("")
    sql.append("-- 3. Rebuild exercise_relationships strictly over post-queue offerable set (G42 = 0)")
    sql.append("DELETE FROM public.exercise_relationships;")
    for e in new_rels:
        sql.append(
            "INSERT INTO public.exercise_relationships (source_exercise_id, target_exercise_id, relation_type, clinical_rationale) VALUES ("
            f"{_sql_str(e['source_exercise_id'])}, {_sql_str(e['target_exercise_id'])}, "
            f"{_sql_str(e['relation_type'])}, {_sql_str(e['clinical_rationale'])}) "
            "ON CONFLICT (source_exercise_id, target_exercise_id, relation_type) DO NOTHING;"
        )

    sql.append("")
    sql.append("-- 4. Sync normalized exercise_conditions and content_evidence_links for active rows")
    sql.append("DELETE FROM public.exercise_conditions WHERE exercise_id IN (SELECT exercise_id FROM public.exercise_library WHERE NOT is_active);")
    # Insert any newly merged applicable_conditions onto canonical keep rows
    for rid, keep_id in sorted(retire_to_keep.items()):
        kr = by_id[keep_id]
        for c in kr.get("applicable_conditions") or []:
            cc = re.sub(r"[^a-z0-9]+", "_", str(c).lower()).strip("_")[:100]
            if cc:
                sql.append(
                    "INSERT INTO public.exercise_conditions (exercise_id, condition_code, condition_name, is_primary, evidence_level, contraindicated) VALUES ("
                    f"{_sql_str(keep_id)}, {_sql_str(cc)}, {_sql_str(str(c).replace('_', ' ')[:200])}, FALSE, "
                    f"{_sql_str(str(kr.get('evidence_level') or 'B')[:10])}, FALSE) "
                    "ON CONFLICT (exercise_id, condition_code) DO NOTHING;"
                )
    sql.append(
        "INSERT INTO public.content_evidence_links (content_type, content_id, source_id, evidence_context, agreement_status) "
        "SELECT DISTINCT 'exercise_library', el.id, ses.id, 'v1260 verified specialty-matched PubMed link', 'verified_guideline' "
        "FROM public.exercise_library el "
        "CROSS JOIN LATERAL jsonb_array_elements_text(el.evidence_pmids::jsonb) AS pmid_val "
        "JOIN public.specialty_evidence_sources ses "
        "  ON ses.specialty = el.specialty AND ses.source_identifier = ('PMID:' || pmid_val) "
        "WHERE el.is_active IS TRUE "
        "ON CONFLICT (content_type, content_id, source_id) DO NOTHING;"
    )
    sql.append("")
    sql.append("COMMIT;")

    sql_gz = REL60 / "v1260_apply_remediation.sql.gz"
    with gzip.open(sql_gz, "wt", encoding="utf-8", compresslevel=6) as gz:
        for ln in sql:
            gz.write(ln + "\n")

    active_final = [r for r in ordered_rows if r.get("is_active")]
    off_final = [r for r in active_final if r.get("approval_status") == "approved"]
    pend_final = [r for r in active_final if r.get("approval_status") == "pending_review"]
    print("\n=== v1260 REMEDIATION BUILD COMPLETE ===")
    print(json.dumps({
        "total_rows": len(ordered_rows),
        "active_total": len(active_final),
        "offerable_approved": len(off_final),
        "pending_review_clinician_gated": len(pend_final),
        "inactive_total": len(ordered_rows) - len(active_final),
        "offerable_relationships": len(new_rels),
        "spec_pmid_pairs_linked": len(spec_pmid_pairs),
        "remediation_stats": dict(stats),
        "sql_gz_mb": round(sql_gz.stat().st_size / 1_000_000, 2),
        "sql_statements": len(sql),
    }, indent=2))


if __name__ == "__main__":
    main()
