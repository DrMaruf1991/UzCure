r"""Wave 22 Builder: Pulmonary, Respiratory & Post-Viral Rehabilitation (>=450 net-new unique everyday exercises).

Generates `wave22_pulmonary_respiratory.json` (`V1262_W22_001` ..) using `v1262_common.py`,
with strict validation of:
- >= 450 net-new unique records after `dedupe_wave_records()`
- ~370+ `pulmonary` and ~80+ `long_covid` records
- 100% `long_covid` strictly `is_pem_pacing=True`, `breathing_mode="pacing"`, ZERO fixed 5-10% / GET language
- 100% therapeutic inspiratory-hold exercises strictly `breathing_mode="inspiratory_hold"` with explicit `hold_sec_range`
- 0 `uz-Cyrl` orthography defects (`ёʻ`, `гʻ`, `оʻ`, `°Ц`, stray apostrophes)
- 0 Cyrillic characters inside `uz-Latn` / `uz`
- Valid WHO ICF codes (`^[bsde]\d{3,5}$`), valid equipment codes, valid frequencies, valid specialties
"""
from __future__ import annotations

import json
import re
import sys
from collections import Counter
from pathlib import Path

BASE_DIR = Path(r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch\release_v1262")
sys.path.insert(0, str(BASE_DIR))

from v1262_common import (  # noqa: E402
    EQUIP_LOCALIZED,
    FREQ_MAP,
    VALID_SPECIALTIES,
    build_record,
    dedupe_wave_records,
)

from w22_data_copd import COPD_EXERCISES  # noqa: E402
from w22_data_rmt import RMT_EXERCISES  # noqa: E402
from w22_data_airway import AIRWAY_EXERCISES  # noqa: E402
from w22_data_ild_thoracic import ILD_THORACIC_EXERCISES  # noqa: E402
from w22_data_long_covid import LONG_COVID_EXERCISES  # noqa: E402
from w22_data_pulm_ext1 import PULM_EXT1_EXERCISES  # noqa: E402
from w22_data_airway_ext import AIRWAY_EXT_EXERCISES  # noqa: E402
from w22_data_ild_thoracic_ext import ILD_THORACIC_EXT_EXERCISES  # noqa: E402
from w22_data_pulm_bonus import PULM_BONUS_EXERCISES  # noqa: E402

OUT_PATH = BASE_DIR / "wave22_pulmonary_respiratory.json"

PROFILES = {
    "copd_dyspnea": dict(
        specialty="pulmonary",
        category="breathing_retraining",
        subcategory="dyspnea_recovery",
        body_system="respiratory",
        conditions=["copd", "emphysema", "chronic_bronchitis", "exertional_dyspnea"],
        phases=["acute", "subacute", "chronic", "maintenance"],
        icf=["b440", "b445", "b460", "d415"],
        evidence_level="A",
        safety_level="low",
        supervision_level="independent",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("2 s inhale, 4-5 s pursed-lip exhale", "2 с вдох, 4-5 с выдох через сомкнутые губы", "2 s nafas olish, 4-5 s lablarni qisib chiqarish"),
        ci=["Unstable respiratory failure requiring urgent emergency care", "Acute pneumothorax", "Severe hemodynamic instability"],
        prec=["Maintain comfortable upright or forward-lean support", "Monitor SpO2 if supplemental oxygen is prescribed", "Keep prescribed rescue bronchodilator nearby"],
        ci_ru="Острая декомпенсированная дыхательная недостаточность; активный пневмоторакс; гемодинамическая нестабильность.",
        ci_uzl="Oʻtkir dekompensatsiyalangan nafas yetishmovchiligi; faol pnevmotoraks; gemodinamik beqarorlik.",
        prec_ru="Сохраняйте устойчивую опору; контролируйте SpO2 при кислородотерапии; держите бронхолитик рядом.",
        prec_uzl="Barqaror tayanch holatini saqlang; kislorod terapiyasida SpO2 ni kuzating; shoshilinch bronxolitik doim yaqin boʻlsin.",
        prog=("Extend calm pursed-lip exhalation smoothly from 1:2 toward 1:3 ratio as dyspnea tolerance improves.",
              "Плавно удлиняйте спокойный выдох от соотношения 1:2 к 1:3 по мере улучшения переносимости.",
              "Bardoshlilik yaxshilangani sari tinch chiqarishni 1:2 dan 1:3 nisbatga asta uzaytiring."),
        reg=("Shorten exhalation to a gentle 1:1.5 rhythm and sit supported in forward-lean posture if air hunger appears.",
             "Сократите выдох до мягкого ритма 1:1,5 и примите позу треножника с опорой при чувстве нехватки воздуха.",
             "Havo yetishmasligi sezilsa chiqarishni 1:1,5 ga qisqartiring va oldinga egilib tayanchli oʻtiring."),
    ),
    "copd_walk": dict(
        specialty="pulmonary",
        category="aerobic_endurance",
        subcategory="paced_ambulation",
        body_system="respiratory",
        conditions=["copd", "emphysema", "chronic_bronchitis", "pulmonary_deconditioning"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b455", "d450", "d4500"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="minimal_supervision",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("Steady conversational pace (1:2 step-to-breath)", "Ровный разговорный темп (1:2 шаг-дыхание)", "Barqaror suhbat surʼati (1:2 qadam-nafas)"),
        ci=["Acute COPD exacerbation with resting hypoxemia (SpO2 <88%)", "Unstable angina or uncontrolled arrhythmia", "Acute febrile respiratory infection"],
        prec=["Verify resting SpO2 and prescribed exertional oxygen flow before walking", "Keep rest chair or walker brake accessible", "Maintain Borg dyspnea <=4-5/10"],
        ci_ru="Острое обострение ХОБЛ с гипоксемией покоя (SpO2 <88%); нестабильная стенокардия или аритмия; острая лихорадочная инфекция.",
        ci_uzl="Tinch holatda gipoksemiyali (SpO2 <88%) oʻtkir OʻSOK zoʻrayishi; beqaror stenokardiya yoki aritmiya; oʻtkir isitmali infeksiya.",
        prec_ru="Проверьте SpO2 покоя и поток кислорода перед ходьбой; держите стул для отдыха доступным; одышка по Боргу <=4-5/10.",
        prec_uzl="Yurishdan oldin tinch SpO2 va kislorod oqimini tekshiring; dam olish stuli yaqin boʻlsin; Borg hansirashi <=4-5/10.",
        prog=("Increase walking bout duration by 1-2 minutes once current interval feels manageable with stable SpO2 and rapid recovery.",
              "Увеличивайте длительность отрезка ходьбы на 1-2 минуты при стабильной SpO2 и быстром восстановлении дыхания.",
              "SpO2 barqaror va tiklanish tez boʻlganda yurish bosqichini 1-2 daqiqaga asta oshiring."),
        reg=("Shorten walking bouts to 1-minute intervals alternating with 1-minute seated tripod recovery.",
             "Сократите отрезки ходьбы до 1 минуты с чередованием 1 минуты отдыха сидя в позе треножника.",
             "Yurish oraligʻini 1 daqiqaga qisqartirib 1 daqiqa oʻtirib uch tayanchli tiklanish bilan navbatlashtiring."),
    ),
    "copd_ul": dict(
        specialty="pulmonary",
        category="upper_limb_endurance",
        subcategory="adl_ventilatory_pacing",
        body_system="respiratory",
        conditions=["copd", "emphysema", "chronic_bronchitis", "upper_limb_dyspnea"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b740", "d430", "d540", "d640"],
        evidence_level="A",
        safety_level="low",
        supervision_level="independent",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("2 s exhale-on-lift, 2 s controlled return", "2 с подъём на выдохе, 2 с плавный возврат", "2 s chiqarishda koʻtarish, 2 s nazoratli qaytish"),
        ci=["Acute shoulder dislocation or unhealed upper-limb fracture", "Acute COPD exacerbation with resting distress", "Severe uncontrolled hypertension"],
        prec=["Work unilaterally or with elbow support if bilateral arm work spikes dyspnea", "Keep weights light (0.5-2 kg) and shoulders down"],
        ci_ru="Острый вывих плеча или несросшийся перелом руки; острое обострение ХОБЛ; тяжёлая неконтролируемая гипертония.",
        ci_uzl="Yelka chiqishi yoki bitmagan qoʻl sinishi; oʻtkir OʻSOK zoʻrayishi; ogʻir nazoratsiz gipertoniya.",
        prec_ru="Работайте поочерёдно или с опорой локтей при росте одышки; используйте лёгкие веса (0,5-2 кг) без подъёма плеч.",
        prec_uzl="Hansirash kuchaysa bir qoʻlda yoki tirsak tayanchida ishlang; yengil ogʻirlik (0,5-2 kg) va yelkalarni pastda tuting.",
        prog=("Add 2 repetitions per set or progress light resistance band one gentle grade once breathing stays steady.",
              "Добавляйте по 2 повтора или переходите на чуть более плотную ленту при ровном контроле дыхания.",
              "Nafas barqaror qolganda har yondashuvga 2 takror qoʻshing yoki biroz zichroq lentaga oʻting."),
        reg=("Perform seated with elbows resting on a table and remove external hand weight.",
             "Выполняйте сидя с опорой локтей на стол и без дополнительного веса.",
             "Tirsaklarni stolga tayab oʻtirib qoʻshimcha ogʻirliksiz bajaring."),
    ),
    "copd_stairs": dict(
        specialty="pulmonary",
        category="functional_mobility",
        subcategory="stair_breath_coordination",
        body_system="respiratory",
        conditions=["copd", "chronic_bronchitis", "deconditioning"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b455", "d455", "d4551"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="minimal_supervision",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("1 step per calm pursed-lip exhale", "1 ступенька на спокойный выдох через сомкнутые губы", "Har tinch lablarni qisib chiqarishda 1 zina"),
        ci=["Severe postural instability or high fall risk without handrail/supervision", "Acute knee/hip injury", "Resting hypoxemia (SpO2 <88%)"],
        prec=["Use secure handrail lightly for balance", "Pause every 4-6 steps if dyspnea rises", "Verify non-slip footwear"],
        ci_ru="Выраженная неустойчивость без опоры и страховки; острая травма колена или тазобедренного сустава; гипоксемия покоя (SpO2 <88%).",
        ci_uzl="Tayanch va nazoratsiz kuchli muvozanat buzilishi; oʻtkir tizza/tos shikasti; tinch holatda SpO2 <88%.",
        prec_ru="Используйте перила для равновесия; делайте паузу каждые 4-6 ступеней при одышке; носите нескользящую обувь.",
        prec_uzl="Muvozanat uchun tutqichdan foydalaning; hansirash oshsa har 4-6 zinada toʻxtang; sirpanmaydigan poyabzal kiying.",
        prog=("Progress smoothly from 1 step per exhale to 2 steps per prolonged exhale once balance and recovery are confident.",
              "Плавно переходите от 1 к 2 ступенькам на удлинённый выдох при уверенном равновесии и восстановлении.",
              "Muvozanat va tiklanish ishonchli boʻlgach 1 zinadan 2 zinaga choʻzilgan chiqarishga oʻting."),
        reg=("Use a lower 10 cm rehabilitation step with 20-second recovery pauses every 4 repetitions.",
             "Используйте более низкую ступеньку 10 см с 20-секундными паузами отдыха каждые 4 повтора.",
             "10 sm past zinapoyadan foydalanib har 4 takrorda 20 soniya tiklanish tanaffusi qiling."),
    ),
    "copd_sts": dict(
        specialty="pulmonary",
        category="peripheral_strength",
        subcategory="functional_transfer_pacing",
        body_system="respiratory",
        conditions=["copd", "emphysema", "pulmonary_deconditioning"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b730", "d410", "d415"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="minimal_supervision",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("2 s exhale-on-rise, 3 s controlled lower", "2 с подъём на выдохе, 3 с плавное опускание", "2 s chiqarishda koʻtarilish, 3 s nazoratli tushish"),
        ci=["Acute lower-extremity fracture or deep vein thrombosis", "Uncontrolled orthostatic hypotension", "Resting hypoxemia (SpO2 <88%)"],
        prec=["Brace chair securely against a wall", "Exhale cleanly on standing to prevent Valsalva", "Pause upright briefly if lightheaded"],
        ci_ru="Острый перелом ноги или тромбоз глубоких вен; неконтролируемая ортостатическая гипотензия; SpO2 покоя <88%.",
        ci_uzl="Oyoqning oʻtkir sinishi yoki chuqur venalar trombozi; nazoratsiz ortostatik gipotenziya; tinch SpO2 <88%.",
        prec_ru="Приставьте стул к стене; чётко выдыхайте при вставании без Вальсальвы; сделайте паузу стоя при лёгком головокружении.",
        prec_uzl="Stulni devorga tirab qoʻying; Valsalvasiz turishda aniq chiqaring; bosh aylansa tik turib qisqa toʻxtang.",
        prog=("Reduce armrest assistance or add 2 controlled repetitions per set when breathing stays well paced.",
              "Уменьшайте опору руками или добавляйте по 2 повтора при ровном контроле дыхания.",
              "Nafas barqaror boʻlganda qoʻl tayanchini kamaytiring yoki har yondashuvga 2 takror qoʻshing."),
        reg=("Raise seat height with a firm cushion and use bilateral armrest support.",
             "Увеличьте высоту сиденья плотной подушкой и используйте опору на подлокотники.",
             "Zich yostiq bilan oʻrindiq balandligini oshiring va qoʻltiqlarga tayanib bajaring."),
    ),
    "rmt_imt": dict(
        specialty="pulmonary",
        category="respiratory_muscle_training",
        subcategory="inspiratory_muscle_training",
        body_system="respiratory",
        conditions=["copd", "inspiratory_muscle_weakness", "asthma", "bronchiectasis"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b445", "b455"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="minimal_supervision",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("1.5 s brisk valve-opening inhale, 3-4 s relaxed exhale", "1,5 с энергичный вдох через клапан, 3-4 с спокойный выдох", "1,5 s dadil klapan ochuvchi olish, 3-4 s tinch chiqarish"),
        ci=["Active or recent spontaneous pneumothorax", "Large unstable pulmonary bullae", "Recent tympanic membrane perforation or ocular/thoracic surgery without clearance"],
        prec=["Calibrate resistance to clinician-assessed %PImax", "Pause 60 s between sets to prevent hyperventilation", "Clean mouthpiece regularly"],
        ci_ru="Активный или недавний пневмоторакс; крупные нестабильные буллы; недавняя перфорация барабанной перепонки или операция без разрешения врача.",
        ci_uzl="Faol yoki yaqinda oʻtgan pnevmotoraks; yirik beqaror bullalar; shifokor ruxsatisiz yaqinda oʻtgan quloq pardasi teshilishi yoki jarrohlik.",
        prec_ru="Устанавливайте нагрузку по назначенному %PImax; отдыхайте 60 с между подходами; регулярно очищайте мундштук.",
        prec_uzl="Qarshilikni belgilangan %PImax ga sozlang; yondashuvlar orasida 60 s dam oling; mundshtukni muntazam tozalang.",
        prog=("Increase threshold spring tension by 2-4 cmH2O (approx. 5% PImax) once all reps open the valve cleanly at Borg <=13.",
              "Увеличивайте порог на 2-4 см вод. ст. (~5% PImax), когда все повторы уверенно открывают клапан при Борге <=13.",
              "Barcha takrorlar klapanni aniq ochib Borg <=13 boʻlganda porogni 2-4 sm suv ust. ga oshiring."),
        reg=("Lower spring load by 5-10% PImax and split reps into shorter clusters with 90-second recovery.",
             "Снизьте нагрузку на 5-10% PImax и разделите повторы на более короткие кластеры с отдыхом 90 с.",
             "Yuklamani 5-10% PImax ga pasaytiring va 90 soniyalik tanaffusli qisqa klasterlarga boʻling."),
    ),
    "rmt_emst": dict(
        specialty="pulmonary",
        category="respiratory_muscle_training",
        subcategory="expiratory_cough_conditioning",
        body_system="respiratory",
        conditions=["copd", "bronchiectasis", "expiratory_muscle_weakness", "ineffective_cough"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b445", "b450"],
        evidence_level="B",
        safety_level="moderate",
        supervision_level="minimal_supervision",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("2 s calm nasal inhale, 4-5 s controlled active exhale", "2 с спокойный вдох носом, 4-5 с контролируемый активный выдох", "2 s tinch burun nafasi, 4-5 s nazoratli faol chiqarish"),
        ci=["Uncontrolled severe hypertension (SBP >=180 mmHg)", "Recent intracranial, retinal, or thoracic/abdominal surgery", "Active hemoptysis or untreated pneumothorax"],
        prec=["Avoid cheek puffing and Valsalva straining", "Monitor for lightheadedness and rest 45-60 s between sets"],
        ci_ru="Неконтролируемая тяжёлая гипертония (САД >=180 мм рт. ст.); недавние операции на глазах, голове, груди или животе; кровохарканье или пневмоторакс.",
        ci_uzl="Nazoratsiz ogʻir gipertoniya (SBP >=180 mmHg); yaqinda oʻtgan bosh, koʻz, koʻkrak yoki qorin jarrohligi; qon tuflash yoki pnevmotoraks.",
        prec_ru="Не надувайте щёки и избегайте натуживания по Вальсальве; контролируйте головокружение и отдыхайте 45-60 с.",
        prec_uzl="Yonoqlarni shishirmang va Valsalva kuchanishidan saqlaning; bosh aylanishini kuzating va 45-60 s dam oling.",
        prog=("Extend smooth expiratory duration by 1 second or advance gentle device resistance once effortless control is consistent.",
              "Увеличивайте плавный выдох на 1 секунду или немного повышайте сопротивление прибора при стабильной технике.",
              "Barqaror texnikada ravon chiqarishni 1 soniyaga uzaytiring yoki moslama qarshiligini biroz oshiring."),
        reg=("Reduce resistance to unobstructed pursed-lip or gentle straw blowing with longer recovery breaks.",
             "Снизьте сопротивление до мягкого выдоха через сомкнутые губы или широкую трубочку с удлинённым отдыхом.",
             "Qarshilikni lablarni qisib yoki keng naycha orqali yumshoq chiqarishga tushiring va dam olishni uzaytiring."),
    ),
    "rmt_diaph": dict(
        specialty="pulmonary",
        category="breathing_retraining",
        subcategory="diaphragmatic_costal_expansion",
        body_system="respiratory",
        conditions=["copd", "asthma", "restrictive_lung_disease", "dysfunctional_breathing"],
        phases=["acute", "subacute", "chronic", "maintenance"],
        icf=["b440", "b445", "s4301"],
        evidence_level="A",
        safety_level="low",
        supervision_level="independent",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("2-3 s calm nasal inhale, 4-5 s soft exhale", "2-3 с спокойный вдох носом, 4-5 с мягкий выдох", "2-3 s tinch burun nafasi, 4-5 s yumshoq chiqarish"),
        ci=["Acute severe respiratory distress requiring emergency stabilization", "Acute abdominal peritonitis or fresh painful laparotomy if abdominal cueing hurts"],
        prec=["Keep upper chest and collarbones relaxed", "Avoid forcing excessive tidal volume that causes dizziness"],
        ci_ru="Острый тяжёлый респираторный дистресс; острый перитонит или выраженная боль в свежем абдоминальном шве при тактильном контроле.",
        ci_uzl="Shoshilinch yordam talab qiluvchi oʻtkir ogʻir nafas yetishmovchiligi; qoʻl bosimida ogʻriqli oʻtkir qorin holati.",
        prec_ru="Сохраняйте покой верха груди и ключиц; избегайте избыточных вдохов, вызывающих головокружение.",
        prec_uzl="Koʻkrak yuqorisi va oʻmrovlarni tinch tuting; bosh aylantiruvchi ortiqcha chuqur nafas olmang.",
        prog=("Transition tactile rib-cage control from supine or seated practice into standing and light walking.",
              "Переносите контроль диафрагмы и нижних рёбер из положения лёжа и сидя в стойку и лёгкую ходьбу.",
              "Diafragma va pastki qovurgʻa nazoratini yotish va oʻtirishdan tik turish va yengil yurishga oʻtkazing."),
        reg=("Return to semi-reclined pillow-supported posture with gentle 1:1.5 nasal rhythm.",
             "Вернитесь в положение полулёжа на подушках со спокойным ритмом 1:1,5.",
             "Yostiqlar tayanchida yarim yotgan holatga qaytib yumshoq 1:1,5 ritmda bajaring."),
    ),
    "rmt_hold": dict(
        specialty="pulmonary",
        category="lung_volume_recruitment",
        subcategory="inspiratory_hold_expansion",
        body_system="respiratory",
        conditions=["atelectasis_prevention", "post_pneumonia_recovery", "restrictive_lung_disease", "post_thoracic_surgery"],
        phases=["acute", "subacute", "chronic"],
        icf=["b440", "b445", "s4301"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="minimal_supervision",
        breathing_mode="inspiratory_hold",
        is_pem_pacing=False,
        tempo=("3-4 s slow deep inhale, 3-5 s open-glottis hold, 4 s quiet exhale", "3-4 с медленный глубокий вдох, 3-5 с мягкая пауза, 4 с тихий выдох", "3-4 s sekin chuqur olish, 3-5 s yumshoq ushlab turish, 4 s sokin chiqarish"),
        ci=["Active or undrained pneumothorax", "Large bullous emphysema", "Acute pulmonary hemorrhage or elevated intracranial pressure"],
        prec=["Keep throat/glottis relaxed during hold (never bear down in Valsalva)", "Rest 15 s between deep breaths to prevent dizziness"],
        ci_ru="Активный или недренированный пневмоторакс; крупная буллёзная эмфизема; лёгочное кровотечение или повышенное внутричерепное давление.",
        ci_uzl="Faol yoki drenajlanmagan pnevmotoraks; yirik bullyoz emfizema; oʻpka qonashi yoki yuqori bosh ichki bosimi.",
        prec_ru="Держите гортань расслабленной во время задержки (без Вальсальвы); делайте паузу 15 с между глубокими вдохами.",
        prec_uzl="Ushlab turishda tomoqni boʻsh tuting (Valsalvasiz); bosh aylanishini oldini olish uchun chuqur nafaslar orasida 15 s dam oling.",
        prog=("Gradually increase spirometer target volume by 100-200 mL or lengthen comfortable open-glottis hold toward 4-5 seconds.",
              "Постепенно увеличивайте целевой объём спирометра на 100-200 мл или доводите мягкую паузу до 4-5 секунд.",
              "Spirometr nishon hajmini 100-200 mL ga oshiring yoki yumshoq ushlab turishni 4-5 soniyagacha uzaytiring."),
        reg=("Reduce inspiratory hold to 2 seconds and lower target depth to 70% comfortable capacity with 20-second pauses.",
             "Сократите задержку вдоха до 2 секунд и снизьте глубину до 70% комфортного объёма с 20-секундными паузами.",
             "Nafas ushlab turishni 2 soniyaga qisqartiring va 20 soniyalik tanaffuslar bilan qulay hajmning 70% ida bajaring."),
    ),
    "ac_hold": dict(
        specialty="pulmonary",
        category="airway_clearance",
        subcategory="expansion_hold_clearance",
        body_system="respiratory",
        conditions=["bronchiectasis", "cystic_fibrosis", "chronic_bronchitis", "retained_secretions"],
        phases=["acute", "subacute", "chronic", "maintenance"],
        icf=["b440", "b450", "s4301"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="minimal_supervision",
        breathing_mode="inspiratory_hold",
        is_pem_pacing=False,
        tempo=("3 s slow deep inhale, 2-3 s open-glottis pause, passive quiet exhale", "3 с глубокий вдох, 2-3 с мягкая пауза, пассивный тихий выдох", "3 s sekin chuqur olish, 2-3 s yumshoq pauza, passiv sokin chiqarish"),
        ci=["Undrained pneumothorax", "Active massive hemoptysis", "Unstable acute bronchospasm unresponsive to bronchodilator"],
        prec=["Always alternate deep expansion holds with quiet breathing control", "Avoid performing immediately after a heavy meal"],
        ci_ru="Недренированный пневмоторакс; активное массивное кровохарканье; некупируемый острый бронхоспазм.",
        ci_uzl="Drenajlanmagan pnevmotoraks; faol koʻp qon tuflash; bronxolitikka javob bermaydigan oʻtkir bronxospazm.",
        prec_ru="Обязательно чередуйте глубокие расширения со спокойным контролем дыхания; не выполняйте сразу после обильной еды.",
        prec_uzl="Chuqur kengaytirish pauzalarini doim tinch nafas nazorati bilan navbatlashtiring; toʻyimli ovqatdan darhol keyin bajarmang.",
        prog=("Combine 3-4 expansion holds seamlessly with low-to-high volume huffs until airways sound clear.",
              "Свободно объединяйте 3-4 расширения с паузой и серию хаффов от малого к высокому объёму до чистых дыхательных путей.",
              "Nafas yoʻllari tozalanguncha 3-4 pauzali kengaytirishni pastdan yuqori hajmgacha xaffing bilan uygʻunlashtiring."),
        reg=("Shorten to 2 gentle expansions with 2-second pauses and extend quiet breathing control between cycles.",
             "Сократите до 2 мягких расширений с 2-секундной паузой и удлините спокойный контроль дыхания.",
             "2 soniyalik pauzali 2 yumshoq kengaytirishga qisqartiring va tinch nafas nazoratini uzaytiring."),
    ),
    "ac_huff": dict(
        specialty="pulmonary",
        category="airway_clearance",
        subcategory="acbt_forced_expiration",
        body_system="respiratory",
        conditions=["bronchiectasis", "cystic_fibrosis", "chronic_bronchitis", "retained_secretions"],
        phases=["acute", "subacute", "chronic", "maintenance"],
        icf=["b440", "b450", "s430"],
        evidence_level="A",
        safety_level="low",
        supervision_level="independent",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("Calm inhale, smooth open-throat huff, quiet recovery breaths", "Спокойный вдох, плавный хафф с открытым горлом, тихое восстановление", "Tinch olish, ochiq tomoqli ravon xaffing, sokin tiklanish"),
        ci=["Active significant hemoptysis", "Untreated pneumothorax", "Recent tracheal/esophageal anastomosis without surgical clearance"],
        prec=["Perform max 1-2 huffs before returning to quiet breathing control", "Stay hydrated and pre-medicate with bronchodilator if prescribed"],
        ci_ru="Активное выраженное кровохарканье; недренированный пневмоторакс; недавние операции на трахее/пищеводе без разрешения хирурга.",
        ci_uzl="Faol kuchli qon tuflash; davolanmagan pnevmotoraks; jarroh ruxsatisiz yaqinda oʻtgan traxeya/qiziloʻngach operatsiyasi.",
        prec_ru="Выполняйте не более 1-2 хаффов подряд перед контролем дыхания; поддерживайте гидратацию и режим бронхолитиков.",
        prec_uzl="Tinch nafas nazoratiga qaytishdan oldin ketma-ket koʻpi bilan 1-2 xaffing bajaring; suv ichish va bronxolitik tartibiga rioya qiling.",
        prog=("Progress from single mid-volume huffs to full low-mid-high volume FET clearance sequences independently.",
              "Переходите от одиночных среднеобъёмных хаффов к полным самостоятельным последовательностям от малого к высокому объёму.",
              "Yolgʻiz oʻrta hajmli xaffingdan mustaqil past-oʻrta-yuqori hajmli toʻliq tozalash ketma-ketligiga oʻting."),
        reg=("Use gentler mid-volume sighing huffs with 8-10 quiet breathing-control breaths between each huff.",
             "Используйте более мягкие среднеобъёмные хаффы с 8-10 спокойными циклами контроля дыхания между ними.",
             "Yumshoqroq oʻrta hajmli xaffing qoʻllang va har xaffing orasida 8-10 tinch nafas nazorati bajaring."),
    ),
    "ac_pep": dict(
        specialty="pulmonary",
        category="airway_clearance",
        subcategory="pep_airway_stenting",
        body_system="respiratory",
        conditions=["bronchiectasis", "cystic_fibrosis", "copd_hypersecretion"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b450", "s4301"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="minimal_supervision",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("2 s slightly deep inhale, 3-4 s active smooth PEP exhale", "2 с чуть углублённый вдох, 3-4 с активный плавный выдох PEP", "2 s biroz chuqur olish, 3-4 s faol ravon PEP chiqarish"),
        ci=["Untreated pneumothorax", "Active hemoptysis", "Recent facial, sinus, cranial, or esophageal surgery", "Elevated intracranial pressure"],
        prec=["Keep cheeks firm without puffing", "Always pair PEP sets with breathing control and 1-2 huffs", "Disinfect PEP device after every use"],
        ci_ru="Недренированный пневмоторакс; активное кровохарканье; недавние операции на лице, пазухах, черепе или пищеводе; высокое ВЧД.",
        ci_uzl="Davolanmagan pnevmotoraks; faol qon tuflash; yaqinda yuz, burun boʻshligʻi, bosh yoki qiziloʻngach jarrohligi; yuqori bosh ichki bosimi.",
        prec_ru="Держите щёки плотными без надувания; обязательно сочетайте PEP с контролем дыхания и 1-2 хаффами; дезинфицируйте прибор.",
        prec_uzl="Yonoqlarni shishirmasdan tarang tuting; PEP ni doim tinch nafas va 1-2 xaffing bilan uygʻunlashtiring; moslamani dezinfeksiya qiling.",
        prog=("Increase smoothly from 10 to 15 steady breaths per set or combine with brief aerobic walking intervals.",
              "Плавно увеличивайте серии с 10 до 15 ровных выдохов или сочетайте с короткими интервалами ходьбы.",
              "Yondashuvdagi tekis chiqarishlarni 10 tadan 15 tagacha oshiring yoki qisqa yurish intervallari bilan qoʻshing."),
        reg=("Use the lowest comfortable resistor orifice and reduce to 8 breaths per set with longer breathing control.",
             "Используйте минимальное комфортное сопротивление и сократите серии до 8 выдохов с удлинённым контролем дыхания.",
             "Eng past qulay qarshilikni tanlang va 8 ta chiqarishli qisqaroq yondashuvlarga tushiring."),
    ),
    "ac_asthma": dict(
        specialty="pulmonary",
        category="breathing_retraining",
        subcategory="asthma_ventilatory_control",
        body_system="respiratory",
        conditions=["asthma", "exercise_induced_bronchoconstriction", "dysfunctional_breathing"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b455", "b460"],
        evidence_level="A",
        safety_level="low",
        supervision_level="independent",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("2-3 s quiet nasal inhale, 4 s soft unforced exhale", "2-3 с тихий вдох носом, 4 с мягкий свободный выдох", "2-3 s sokin burun nafasi, 4 s yumshoq erkin chiqarish"),
        ci=["Acute severe asthma exacerbation unresponsive to reliever medication", "Severe status asthmaticus requiring emergency care"],
        prec=["Always maintain prescribed controller/reliever inhaler plan", "Never force anxious air hunger or harsh breath holds"],
        ci_ru="Острый тяжёлый приступ астмы, не купируемый бронхолитиком; астматический статус, требующий скорой помощи.",
        ci_uzl="Shoshilinch dorilarga javob bermaydigan oʻtkir ogʻir astma xuruji; shoshilinch yordam talab qiluvchi astmatik holat.",
        prec_ru="Строго соблюдайте назначенную ингаляционную терапию; не допускайте тревожной нехватки воздуха и жёстких задержек дыхания.",
        prec_uzl="Belgilangan ingalyator rejasiga qatʼiy amal qiling; bezovta qiluvchi havo yetishmasligi va qattiq ushlab turishga yoʻl qoʻymang.",
        prog=("Carry quiet nasal-diaphragmatic rhythm from seated practice into gentle walking and pre-exercise warm-ups.",
              "Переносите тихий носовой диафрагмальный ритм из положения сидя в спокойную ходьбу и разминку.",
              "Sokin burun-diafragmal ritmni oʻtirishdan tinch yurish va mashqdan oldingi isinishga oʻtkazing."),
        reg=("Sit supported with shoulders dropped and shorten rhythm to comfortable 2-second nasal inhale / 3-second soft exhale.",
             "Сядьте с опорой спины, опустите плечи и сократите ритм до комфортных 2 с вдох / 3 с мягкий выдох.",
             "Yelkalarni tushirib suyanib oʻtiring va ritmni qulay 2 s burundan olish / 3 s yumshoq chiqarishga qisqartiring."),
    ),
    "ac_mob": dict(
        specialty="pulmonary",
        category="airway_clearance",
        subcategory="thoracic_mobility_clearance",
        body_system="respiratory",
        conditions=["bronchiectasis", "cystic_fibrosis", "thoracic_stiffness", "retained_secretions"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b450", "b710"],
        evidence_level="B",
        safety_level="low",
        supervision_level="independent",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("3 s smooth opening inhale, 4 s controlled exhale", "3 с плавное раскрытие на вдохе, 4 с контролируемый выдох", "3 s ravon ochilishda olish, 4 s nazoratli chiqarish"),
        ci=["Unstable spinal fracture or severe acute radiculopathy", "Active significant hemoptysis", "Untreated pneumothorax"],
        prec=["Use horizontal modified positions (avoid head-down Trendelenburg with GERD)", "Move strictly within pain-free spinal and shoulder range"],
        ci_ru="Нестабильный перелом позвоночника или острая радикулопатия; активное кровохарканье; недренированный пневмоторакс.",
        ci_uzl="Beqaror umurtqa sinishi yoki oʻtkir radikulopatiya; faol qon tuflash; davolanmagan pnevmotoraks.",
        prec_ru="Используйте модифицированные горизонтальные укладки (без наклона головы вниз при ГЭРБ); двигайтесь строго без боли.",
        prec_uzl="Reflyuksda boshni pastga tushirmasdan moslashtirilgan gorizontal holatlarni qoʻllang; qatʼiy ogʻriqsiz oraliqda harakatlaning.",
        prog=("Increase smooth thoracic mobility arc within pain-free range and pair immediately with 2 clean huffs.",
              "Увеличивайте плавную амплитуду грудной клетки в безболезненном диапазоне с последующими 2 чистыми хаффами.",
              "Ogʻriqsiz oraliqda koʻkrak harakatchanligi amplitudasini oshiring va darhol 2 toza xaffing bilan uygʻunlashtiring."),
        reg=("Perform seated supported with smaller amplitude and omit prone or quadruped positions.",
             "Выполняйте сидя с опорой в меньшей амплитуде, исключив положения на животе или четвереньках.",
             "Kichikroq amplitudada stulga suyanib bajaring hamda qoringa yoki toʻrt oyoqlab turishni chiqarib tashlang."),
    ),
    "ild_aero": dict(
        specialty="pulmonary",
        category="aerobic_endurance",
        subcategory="spo2_monitored_interval_endurance",
        body_system="respiratory",
        conditions=["interstitial_lung_disease", "idiopathic_pulmonary_fibrosis", "exertional_hypoxemia"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b455", "b4550", "d450"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="supervised",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("Unhurried SpO2-guided interval pace", "Спокойный интервальный темп под контролем SpO2", "SpO2 nazoratidagi shoshilmas intervalli surʼat"),
        ci=["Severe resting hypoxemia (SpO2 <88%) uncorrected by prescribed oxygen", "Unstable pulmonary hypertension with exertional syncope", "Acute ILD exacerbation"],
        prec=["Monitor pulse oximeter continuously/every interval and stop if SpO2 <88%", "Use prescribed exertional supplemental oxygen flow", "Rest until SpO2 >=90%"],
        ci_ru="Тяжёлая гипоксемия покоя (SpO2 <88%) без коррекции кислородом; нестабильная лёгочная гипертензия с обмороками; острое обострение ИЗЛ.",
        ci_uzl="Kislorod bilan tuzatilmagan ogʻir tinch gipoksemiya (SpO2 <88%); hushdan ketishli beqaror oʻpka gipertenziyasi; oʻtkir OʻIK zoʻrayishi.",
        prec_ru="Контролируйте SpO2 на каждом интервале и останавливайтесь при SpO2 <88%; соблюдайте назначенный поток кислорода; отдыхайте до SpO2 >=90%.",
        prec_uzl="Har intervalda SpO2 ni kuzating va SpO2 <88% boʻlsa toʻxtang; belgilangan kislorod oqimini ishlating; SpO2 >=90% boʻlguncha dam oling.",
        prog=("Add 30 seconds to walking or cycling intervals only when SpO2 stays >=90% throughout the bout and recovers within 2 minutes.",
              "Увеличивайте интервалы на 30 секунд только при стабильной SpO2 >=90% и восстановлении в пределах 2 минут.",
              "SpO2 butun bosqich davomida >=90% qolib 2 daqiqa ichida tiklangandagina intervallarni 30 soniyaga oshiring."),
        reg=("Shorten active intervals to 45-60 seconds and extend seated oxygen-recovery breaks to 2 full minutes.",
             "Сократите активные отрезки до 45-60 секунд и увеличьте сидячий отдых до полных 2 минут.",
             "Faol bosqichlarni 45-60 soniyaga qisqartiring va oʻtirib tiklanish tanaffusini toʻliq 2 daqiqaga uzaytiring."),
    ),
    "ild_str": dict(
        specialty="pulmonary",
        category="peripheral_strength",
        subcategory="low_desaturation_resistance",
        body_system="respiratory",
        conditions=["interstitial_lung_disease", "idiopathic_pulmonary_fibrosis", "restrictive_lung_disease"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b730", "b740", "d410"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="minimal_supervision",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("2 s exhale-on-effort, 2 s controlled return, single-limb cluster", "2 с усилие на выдохе, 2 с возврат, односторонний кластер", "2 s chiqarishda kuch, 2 s qaytish, bir tomonlama klaster"),
        ci=["Unstable pulmonary hypertension with dizziness/syncope", "Acute ILD flare with resting hypoxemia (SpO2 <88%)", "Acute musculoskeletal tear or fracture"],
        prec=["Train one limb at a time to minimize systemic O2 desaturation", "Check SpO2 between sets and never hold breath (no Valsalva)"],
        ci_ru="Нестабильная лёгочная гипертензия с головокружением/обмороками; острое обострение ИЗЛ с SpO2 <88%; острая травма мышц или костей.",
        ci_uzl="Bosh aylanishi/hushdan ketishli beqaror oʻpka gipertenziyasi; SpO2 <88% li oʻtkir OʻIK zoʻrayishi; oʻtkir mushak yoki suyak shikasti.",
        prec_ru="Тренируйте конечности поочерёдно для сохранения SpO2; проверяйте SpO2 между подходами и избегайте Вальсальвы.",
        prec_uzl="SpO2 ni saqlash uchun qoʻl-oyoqlarni bir tomonlama mashq qiling; yondashuvlar orasida SpO2 ni tekshiring va Valsalvadan saqlaning.",
        prog=("Add 1-2 repetitions per limb or small 0.5 kg weight increment only when SpO2 remains >=90% without cough flares.",
              "Добавляйте 1-2 повтора или 0,5 кг только при стабильной SpO2 >=90% без приступов сухого кашля.",
              "SpO2 >=90% barqaror va quruq yoʻtal xurujisiz boʻlgandagina 1-2 takror yoki 0,5 kg qoʻshing."),
        reg=("Remove external weights, reduce clusters to 4-5 repetitions per limb, and extend rest to 90 seconds.",
             "Уберите утяжелители, сократите кластеры до 4-5 повторов на конечность и увеличьте отдых до 90 секунд.",
             "Tashqi ogʻirliklarni oling, har tomonga 4-5 takrorli qisqa klasterga tushiring va dam olishni 90 soniyaga uzaytiring."),
    ),
    "thoracic_hold": dict(
        specialty="pulmonary",
        category="post_thoracic_surgery",
        subcategory="postoperative_inspiratory_expansion",
        body_system="respiratory",
        conditions=["post_thoracotomy", "post_vats", "post_lobectomy", "atelectasis_prevention"],
        phases=["acute", "subacute"],
        icf=["b440", "b445", "s4301"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="supervised",
        breathing_mode="inspiratory_hold",
        is_pem_pacing=False,
        tempo=("3-4 s slow deep inhale, 3-4 s gentle open-glottis hold, calm exhale", "3-4 с медленный глубокий вдох, 3-4 с мягкая пауза, спокойный выдох", "3-4 s sekin chuqur olish, 3-4 s yumshoq ushlab turish, tinch chiqarish"),
        ci=["Uncontrolled postoperative air leak / expanding pneumothorax", "Active postoperative intrathoracic bleeding", "Severe unmedicated incision pain preventing safe breathing"],
        prec=["Time sessions 30-45 minutes after scheduled analgesia", "Respect surgeon positioning precautions (especially post-pneumonectomy)", "Rest 15 s between deep holds"],
        ci_ru="Неконтролируемый сброс воздуха / нарастающий пневмоторакс; активное послеоперационное кровотечение; некупированная острая боль в шве.",
        ci_uzl="Nazoratsiz havo oqishi / kuchayayotgan pnevmotoraks; operatsiyadan keyingi faol qonash; ogʻriqsizlantirilmagan oʻtkir chok ogʻrigʻi.",
        prec_ru="Выполняйте через 30-45 минут после планового обезболивания; соблюдайте ограничения укладки хирурга; отдыхайте 15 с между глубокими вдохами.",
        prec_uzl="Rejali ogʻriqsizlantirishdan 30-45 daqiqa oʻtib bajaring; jarrohning holat cheklovlariga rioya qiling; chuqur nafaslar orasida 15 s dam oling.",
        prog=("Gradually rebuild incentive spirometer volume toward preoperative baseline while keeping incision comfort well controlled.",
              "Постепенно восстанавливайте объём стимулирующей спирометрии к дооперационному уровню при комфортном контроле боли.",
              "Chok ogʻrigʻini nazoratda tutib spirometriya hajmini operatsiyadan oldingi darajagacha bosqichma-bosqich tiklang."),
        reg=("Shorten end-inspiratory hold to 2 seconds and perform semi-Fowler diaphragmatic expansion until pain settles.",
             "Сократите задержку вдоха до 2 секунд и выполняйте мягкое диафрагмальное расширение полулёжа до стихания боли.",
             "Nafas ushlab turishni 2 soniyaga qisqartiring va ogʻriq kamayguncha yarim yotib yumshoq diafragmal kengaytirish bajaring."),
    ),
    "thoracic_cough": dict(
        specialty="pulmonary",
        category="post_thoracic_surgery",
        subcategory="splinted_clearance_early_mobility",
        body_system="respiratory",
        conditions=["post_thoracotomy", "post_vats", "post_lobectomy"],
        phases=["acute", "subacute"],
        icf=["b440", "b450", "d410", "d450"],
        evidence_level="A",
        safety_level="moderate",
        supervision_level="supervised",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("Splinted controlled effort on exhale, unhurried recovery", "Контролируемое усилие с фиксацией на выдохе, спокойный отдых", "Chokni tutib chiqarishda nazoratli harakat, shoshilmas tiklanish"),
        ci=["Active postoperative hemorrhage or acute hemodynamic instability", "Acute uncontrolled bronchopleural fistula", "Wound dehiscence"],
        prec=["Always splint thoracotomy/VATS incision with pillow or folded towel during huff/cough", "Keep chest drains safely secured below chest level", "Follow postoperative lifting limits"],
        ci_ru="Активное послеоперационное кровотечение или гемодинамическая нестабильность; острый бронхоплевральный свищ; расхождение шва.",
        ci_uzl="Operatsiyadan keyingi faol qonash yoki gemodinamik beqarorlik; oʻtkir bronxoplevral oqma; chok ochilishi.",
        prec_ru="Всегда фиксируйте шов подушкой или полотенцем при хаффе/кашле; держите дренажи ниже уровня груди; соблюдайте ограничения подъёма тяжестей.",
        prec_uzl="Xaffing/yoʻtal paytida chokni doim yostiq yoki sochiq bilan tuting; drenajlarni koʻkrakdan pastda saqlang; ogʻir yuk cheklovlariga amal qiling.",
        prog=("Progress smoothly from bedside splinted huffing and short hallway walks toward 15-minute independent corridor ambulation.",
              "Плавно переходите от прикроватных хаффов и коротких шагов к 15-минутной самостоятельной ходьбе по коридору.",
              "Karavot yonidagi tayanchli xaffing va qisqa yurishdan 15 daqiqalik mustaqil koridor yurishiga asta oʻting."),
        reg=("Use gentle open-throat huffing instead of coughing and keep ambulation to brief supervised 2-3 minute bouts.",
             "Используйте мягкий хафф с открытым горлом вместо кашля и ограничьте ходьбу короткими 2-3-минутными отрезками под контролем.",
             "Yoʻtal oʻrniga yumshoq ochiq tomoqli xaffing qoʻllang va yurishni nazorat ostida 2-3 daqiqalik qisqa bosqichlarda tuting."),
    ),
    "thoracic_rom": dict(
        specialty="pulmonary",
        category="post_thoracic_surgery",
        subcategory="shoulder_thoracic_rom",
        body_system="musculoskeletal",
        conditions=["post_thoracotomy", "post_vats", "post_lobectomy", "thoracic_cage_stiffness"],
        phases=["acute", "subacute", "chronic"],
        icf=["b710", "b730", "d430", "d540"],
        evidence_level="A",
        safety_level="low",
        supervision_level="minimal_supervision",
        breathing_mode="standard",
        is_pem_pacing=False,
        tempo=("3 s smooth pain-free glide, 2-3 s hold, 3 s return", "3 с плавное безболезненное движение, 2-3 с пауза, 3 с возврат", "3 s ravon ogʻriqsiz harakat, 2-3 s tutish, 3 s qaytish"),
        ci=["Fresh unhealed wound dehiscence or active drain-site infection", "Surgeon-restricted ipsilateral shoulder immobilization", "Acute shoulder dislocation"],
        prec=["Move strictly within gentle pulling comfort (never sharp tearing incision pain)", "Prevent shoulder hiking using mirror cues", "Verify incision closure before wide stretches"],
        ci_ru="Расхождение краёв раны или активная инфекция в области дренажа; прямой запрет хирурга на движение плеча; острый вывих плеча.",
        ci_uzl="Yara chetlarining ochilishi yoki drenaj sohasida faol infeksiya; jarrohning yelka harakatiga cheklovi; oʻtkir yelka chiqishi.",
        prec_ru="Двигайтесь только до лёгкого комфортного натяжения (без резкой боли в шве); контролируйте симметрию плеч; убедитесь в заживлении шва перед широкой растяжкой.",
        prec_uzl="Faqat yengil qulay tortilishgacha harakatlaning (oʻtkir chok ogʻrigʻisiz); yelka simmetriyasini kuzating; keng choʻzishdan oldin chok bitishini tekshiring.",
        prog=("Gradually expand pain-free overhead elevation and transition from cane-assisted arcs to light subacute band strengthening after surgeon clearance.",
              "Постепенно увеличивайте безболезненный подъём руки и переходите от упражнений с палкой к лёгкой ленте после разрешения хирурга.",
              "Ogʻriqsiz koʻtarish oraligʻini asta kengaytiring va jarroh ruxsatidan soʻng tayoqdan yengil lenta bilan mustahkamlashga oʻting."),
        reg=("Limit range to gravity-offloaded pendulum swings and table towel slides until incision tenderness eases.",
             "Ограничьтесь маятниковыми движениями и скольжением полотенца по столу до уменьшения болезненности шва.",
             "Chok sezgirligi kamayguncha faqat mayatnik harakatlari va stol ustida sochiq sirgʻaltirish bilan cheklaning."),
    ),
    # --- Long-COVID & Post-Viral Fatigue Pacing (STRICTLY is_pem_pacing=True, breathing_mode="pacing", ZERO GET / ZERO fixed 5-10%) ---
    "lc_auton": dict(
        specialty="long_covid",
        category="autonomic_breathing",
        subcategory="vagal_parasympathetic_pacing",
        body_system="respiratory",
        conditions=["long_covid", "post_viral_fatigue", "post_exertional_malaise", "dysautonomia"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b440", "b4552", "b460", "d415"],
        evidence_level="B",
        safety_level="low",
        supervision_level="minimal_supervision",
        breathing_mode="pacing",
        is_pem_pacing=True,
        tempo=("3-4 s effortless nasal inhale, 5-6 s soft exhale", "3-4 с лёгкий вдох носом, 5-6 с мягкий выдох", "3-4 s oson burun nafasi, 5-6 s yumshoq chiqarish"),
        ci=["Uninvestigated new chest pain, myocarditis suspicion, or acute syncope", "Severe resting hypoxemia (SpO2 <92%) requiring medical evaluation"],
        prec=["Stop before fatigue or air hunger escalates", "Track 24-48 hour post-exertional symptom response (PEM/PESE)", "Use horizontal support on flare days"],
        ci_ru="Необследованная новая боль в груди, подозрение на миокардит или острые обмороки; выраженная гипоксемия покоя (SpO2 <92%).",
        ci_uzl="Tekshirilmagan yangi koʻkrak ogʻrigʻi, miokardit shubhasi yoki oʻtkir hushdan ketish; tinch holatda SpO2 <92%.",
        prec_ru="Останавливайтесь до нарастания усталости; отслеживайте отсроченную реакцию PEM/PESE за 24-48 часов; в дни обострения оставайтесь в горизонтальном покое.",
        prec_uzl="Charchoq kuchaymasidan toʻxtang; 24-48 soatlik kechikkan PEM/PESE javobini kuzating; kuchayish kunlarida gorizontal dam oling.",
        prog=("Progress only when 24-48 hour post-exertional symptom tracking remains stable without PEM/PESE flare.",
              "Увеличивайте нагрузку только при стабильном контроле симптомов в течение 24-48 часов без обострения PEM/PESE.",
              "Yuklamani faqat 24-48 soatlik simptom kuzatuvi PEM/PESE kuchayishisiz barqaror qolganda oshiring."),
        reg=("Drop counting completely and rest quietly in a dark room with natural unforced breathing.",
             "Полностью откажитесь от счёта и тихо отдохните в полутёмной комнате со свободным естественным дыханием.",
             "Sanashni toʻliq toʻxtating va qorongʻiroq xonada tabiiy erkin nafas bilan sokin dam oling."),
    ),
    "lc_micro": dict(
        specialty="long_covid",
        category="energy_conservation_pacing",
        subcategory="energy_envelope_micro_bouts",
        body_system="respiratory",
        conditions=["long_covid", "post_viral_fatigue", "post_exertional_malaise"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b4552", "b460", "d410", "d640"],
        evidence_level="B",
        safety_level="low",
        supervision_level="minimal_supervision",
        breathing_mode="pacing",
        is_pem_pacing=True,
        tempo=("Slow unhurried Stop-Rest-Pace micro-bout", "Медленный неторопливый микроотрезок «Стоп-Отдых-Темп»", "Sekin shoshilmas «Toʻxta-Dam ol-Marom» mikro-bosqichi"),
        ci=["Active post-exertional malaise (PEM/PESE) crash day", "Uninvestigated post-viral myocarditis, pericarditis, or exertional chest pain"],
        prec=["Honor strict timer and heart-rate cap", "Stop BEFORE feeling tired and schedule mandatory horizontal rest", "Never use fixed graded progression (GET)"],
        ci_ru="День активного обострения постнагрузочного недомогания (PEM/PESE); необследованный поствирусный миокардит, перикардит или боль в груди.",
        ci_uzl="Faol PEM/PESE kuchayish kuni; tekshirilmagan virusdan keyingi miokardit, perikardit yoki koʻkrak ogʻrigʻi.",
        prec_ru="Строго соблюдайте таймер и лимит ЧСС; останавливайтесь ДО усталости с обязательным отдыхом лёжа; не применяйте жёсткое наращивание нагрузки (GET).",
        prec_uzl="Taymer va yurak urishi chegarasiga qatʼiy amal qiling; charchashdan OLDIN toʻxtab gorizontal dam oling; qatʼiy yuklama oshirish (GET) qoʻllamang.",
        prog=("Progress only when 24-48 hour post-exertional symptom tracking remains stable without PEM/PESE flare.",
              "Увеличивайте нагрузку только при стабильном контроле симптомов в течение 24-48 часов без обострения PEM/PESE.",
              "Yuklamani faqat 24-48 soatlik simptom kuzatuvi PEM/PESE kuchayishisiz barqaror qolganda oshiring."),
        reg=("Cut micro-bout duration in half or replace entirely with horizontal quiet autonomic rest until PEM fully resolves.",
             "Сократите длительность микроотрезка вдвое или полностью замените спокойным отдыхом лёжа до полного стихания PEM.",
             "Mikro-bosqich vaqtini yarmiga qisqartiring yoki PEM toʻliq bosilguncha gorizontal tinch dam olish bilan almashtiring."),
    ),
    "lc_pots": dict(
        specialty="long_covid",
        category="orthostatic_reconditioning",
        subcategory="recumbent_pots_pacing",
        body_system="cardiovascular",
        conditions=["long_covid", "orthostatic_intolerance", "pots", "post_exertional_malaise"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b420", "b4552", "d410", "d415"],
        evidence_level="B",
        safety_level="low",
        supervision_level="minimal_supervision",
        breathing_mode="pacing",
        is_pem_pacing=True,
        tempo=("Slow horizontal rep with 5-second pause between reps", "Медленное горизонтальное движение с 5-секундной паузой", "Takrorlar orasida 5 soniya pauzali sekin gorizontal harakat"),
        ci=["Active PEM crash or acute pre-syncopal dizziness", "Uninvestigated post-viral cardiac arrhythmia or myocarditis"],
        prec=["Remain strictly horizontal or recumbent until orthostatic symptoms stabilize", "Monitor heart-rate cap and 24-48 hour PEM log", "Hydrate appropriately per clinician"],
        ci_ru="Активное обострение PEM или предобморочное головокружение; необследованная поствирусная аритмия или миокардит.",
        ci_uzl="Faol PEM xuruji yoki hushdan ketish oldi bosh aylanishi; tekshirilmagan virusdan keyingi aritmiya yoki miokardit.",
        prec_ru="Работайте строго горизонтально до стабилизации ортостаза; контролируйте лимит ЧСС и дневник PEM за 24-48 часов.",
        prec_uzl="Ortostatik belgilar barqarorlashguncha qatʼiy gorizontal ishlang; yurak urishi chegarasi va 24-48 soatlik PEM kundaligini kuzating.",
        prog=("Progress only when 24-48 hour post-exertional symptom tracking remains stable without PEM/PESE flare.",
              "Увеличивайте нагрузку только при стабильном контроле симптомов в течение 24-48 часов без обострения PEM/PESE.",
              "Yuklamani faqat 24-48 soatlik simptom kuzatuvi PEM/PESE kuchayishisiz barqaror qolganda oshiring."),
        reg=("Revert strictly to supine legs-elevated rest and passive ankle wiggles until orthostatic heart rate settles.",
             "Вернитесь к отдыху лёжа с приподнятыми ногами и лёгкому шевелению стопами до успокоения пульса.",
             "Yurak urishi tinchlanguncha faqat oyoqlarni koʻtarib yotish va yumshoq toʻpiq qimirlatishga qayting."),
    ),
    "lc_stretch": dict(
        specialty="long_covid",
        category="gentle_mobility",
        subcategory="symptom_tracked_restorative_stretching",
        body_system="musculoskeletal",
        conditions=["long_covid", "post_viral_fatigue", "post_exertional_malaise", "myalgia"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b4552", "b710", "d410", "d415"],
        evidence_level="B",
        safety_level="low",
        supervision_level="independent",
        breathing_mode="pacing",
        is_pem_pacing=True,
        tempo=("Very slow gentle ease-in, calm breathing hold", "Очень плавный мягкий вход, спокойное дыхание на удержании", "Juda sekin yumshoq kirish, tinch nafas bilan tutish"),
        ci=["Active PEM crash where even minimal movement worsens symptoms", "Acute joint inflammation or hypermobility instability"],
        prec=["Stretch only to mild comfortable ease (never deep forceful pulling)", "Keep head supported and avoid rapid positional changes"],
        ci_ru="Выраженный криз PEM, при котором любое движение усиливает симптомы; острое воспаление сустава или нестабильность.",
        ci_uzl="Eng kichik harakat ham simptomlarni kuchaytiradigan ogʻir PEM xuruji; oʻtkir boʻgʻim yalligʻlanishi.",
        prec_ru="Растягивайтесь лишь до мягкого комфортного ощущения без усилий; держите голову на опоре без резких смен позы.",
        prec_uzl="Kuchanmasdan faqat yengil qulay choʻzilishgacha bajaring; boshni tayanchda tutib holatni keskin oʻzgartirmang.",
        prog=("Progress only when 24-48 hour post-exertional symptom tracking remains stable without PEM/PESE flare.",
              "Увеличивайте нагрузку только при стабильном контроле симптомов в течение 24-48 часов без обострения PEM/PESE.",
              "Yuklamani faqat 24-48 soatlik simptom kuzatuvi PEM/PESE kuchayishisiz barqaror qolganda oshiring."),
        reg=("Perform only 1-2 gentle passive pillow-supported positions while breathing quietly.",
             "Ограничьтесь 1-2 мягкими пассивными позами на подушках со спокойным дыханием.",
             "Tinch nafas olib faqat 1-2 ta yumshoq yostiq tayanchli passiv holat bilan cheklaning."),
    ),
    "lc_hrcap": dict(
        specialty="long_covid",
        category="symptom_tracked_mobility",
        subcategory="heart_rate_capped_pacing",
        body_system="respiratory",
        conditions=["long_covid", "post_viral_fatigue", "post_exertional_malaise", "orthostatic_intolerance"],
        phases=["subacute", "chronic", "maintenance"],
        icf=["b4552", "b460", "d415", "d450"],
        evidence_level="B",
        safety_level="low",
        supervision_level="minimal_supervision",
        breathing_mode="pacing",
        is_pem_pacing=True,
        tempo=("Slow HR-capped movement with mandatory seated/reclined recovery", "Медленные движения ниже лимита ЧСС с обязательным отдыхом", "Yurak urishi chegarasida sekin harakat va majburiy dam olish"),
        ci=["Active PEM/PESE flare or resting heart rate elevated >=10 bpm above personal baseline", "Uninvestigated post-viral myocarditis or chest pain"],
        prec=["Stop immediately if heart rate nears individualized anaerobic cap", "Log 24-48 hour delayed symptom status before repeating", "Avoid cognitive multitasking during movement"],
        ci_ru="Активное обострение PEM/PESE или пульс покоя выше нормы на >=10 уд/мин; необследованный миокардит или боль в груди.",
        ci_uzl="Faol PEM/PESE kuchayishi yoki tinch yurak urishi meʼyordan >=10 zarba/daq yuqoriligi; tekshirilmagan miokardit yoki koʻkrak ogʻrigʻi.",
        prec_ru="Немедленно остановитесь при приближении ЧСС к индивидуальному лимиту; фиксируйте состояние за 24-48 часов; избегайте многозадачности.",
        prec_uzl="Yurak urishi shaxsiy chegaraga yaqinlashsa darhol toʻxtang; 24-48 soatlik holatni yozib boring; koʻp vazifali yuklamadan saqlaning.",
        prog=("Progress only when 24-48 hour post-exertional symptom tracking remains stable without PEM/PESE flare.",
              "Увеличивайте нагрузку только при стабильном контроле симптомов в течение 24-48 часов без обострения PEM/PESE.",
              "Yuklamani faqat 24-48 soatlik simptom kuzatuvi PEM/PESE kuchayishisiz barqaror qolganda oshiring."),
        reg=("Transition immediately from standing/seated micro-bouts back to supine breathing rest until baseline returns.",
             "Немедленно перейдите от стоячих/сидячих микроотрезков к спокойному дыхательному отдыху лёжа.",
             "Tik/oʻtirib mikro-bosqichlardan darhol chalqancha tinch nafas dam olishiga qayting."),
    ),
}


def walk_strings(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from walk_strings(v, f"{path}.{k}" if path else k)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from walk_strings(v, f"{path}[{i}]")
    elif isinstance(obj, str):
        yield path, obj


def validate_records(kept: list[dict]) -> None:
    assert len(kept) >= 450, f"Expected >= 450 net-new records, got {len(kept)}"
    spec_counts = Counter(r["specialty"] for r in kept)
    print(f"[wave22] specialty breakdown: {dict(spec_counts)}")
    assert spec_counts["pulmonary"] >= 365, f"Too few pulmonary: {spec_counts['pulmonary']}"
    assert spec_counts["long_covid"] >= 80, f"Too few long_covid: {spec_counts['long_covid']}"

    cyr_re = re.compile(r"[\u0400-\u04FF]")
    icf_re = re.compile(r"^[bsde]\d{3,5}$")
    uzc_defect_re = re.compile(r"(?:[ЁёГгОо][ʻʼ'’‘`´]|°\s*Ц|[\u0400-\u04FF][\u02bb\u02bc][\u0400-\u04FF])")

    uzc_defects = []
    uzl_cyr = []
    pem_violations = []
    hold_violations = []

    for r in kept:
        eid = r["exercise_id"]
        assert r["specialty"] in VALID_SPECIALTIES
        assert r["default_frequency"] in FREQ_MAP
        for eq in r["equipment_needed"]:
            assert eq in EQUIP_LOCALIZED, f"{eid}: invalid equipment {eq}"
        for icf in r["icf_codes"]:
            assert icf_re.match(icf), f"{eid}: invalid ICF {icf}"
        dr = r["dosage_ranges"]
        assert dr["sets_min"] <= dr["sets_max"]
        if "rpe_min" in dr and dr["rpe_min"] is not None:
            assert dr["rpe_min"] <= dr["rpe_max"]
            if r["specialty"] == "long_covid":
                assert 1 <= dr["rpe_min"] <= dr["rpe_max"] <= 3, f"{eid}: Long-COVID RPE must be gentle 1-3/10, got {dr['rpe_min']}-{dr['rpe_max']}"
            else:
                if dr["rpe_max"] <= 10:
                    assert dr["rpe_max"] <= 5, f"{eid}: suspicious high 0-10 RPE {dr['rpe_min']}-{dr['rpe_max']}"
                else:
                    assert 9 <= dr["rpe_min"] <= dr["rpe_max"] <= 15, f"{eid}: Borg 6-20 out of range {dr['rpe_min']}-{dr['rpe_max']}"

        # Check uz-Latn/uz zero Cyrillic & uz-Cyrl zero orthography defects
        for path, text in walk_strings(r):
            if path.endswith(".uz-Latn") or ".uz-Latn." in path or path.endswith(".uz") or ".uz." in path:
                if cyr_re.search(text):
                    uzl_cyr.append((eid, path, text[:80]))
            if path.endswith(".uz-Cyrl") or ".uz-Cyrl." in path:
                if uzc_defect_re.search(text):
                    uzc_defects.append((eid, path, text[:80]))

        # Check Long-COVID PEM pacing invariants
        bt_en = r["clinical_profile"]["structured_instructions"]["en"]["breathing_and_tempo"]
        inst_en = r["clinical_profile"]["structured_instructions"]["en"]["execution"]
        if r["specialty"] == "long_covid":
            if "symptom-titrated pacing" not in bt_en:
                pem_violations.append((eid, "wrong breathing_mode", bt_en))
            if "24-48 hour post-exertional symptom tracking" not in r["progression_criteria"]:
                pem_violations.append((eid, "missing 24-48h PEM progression", r["progression_criteria"]))
            if "5-10%" in r["progression_criteria"].lower() or "graded exercise" in r["progression_criteria"].lower():
                pem_violations.append((eid, "forbidden 5-10%/GET", r["progression_criteria"]))

        # Check inspiratory_hold breathing consistency
        is_hold_mode = "prescribed therapeutic inspiratory hold" in bt_en
        mentions_insp_hold = bool(re.search(
            r"(?:inspiratory hold|inspiratory pause|end-inspiratory|peak inspiration|peak inhalation|peak inflation|peak volume|stacked|breath-stack|open-glottis pause|pause comfortably for \d|hold comfortably at peak)",
            inst_en.lower(),
        ))
        if mentions_insp_hold and not is_hold_mode:
            hold_violations.append((eid, "inst prescribes insp hold without inspiratory_hold mode", inst_en[:120]))
        if is_hold_mode and "without breath-holding" in bt_en.lower():
            hold_violations.append((eid, "contradictory no-breath-hold text in inspiratory_hold mode", bt_en))

    assert not uzc_defects, f"uz-Cyrl defects found ({len(uzc_defects)}): {uzc_defects[:5]}"
    assert not uzl_cyr, f"Cyrillic in uz-Latn found ({len(uzl_cyr)}): {uzl_cyr[:5]}"
    assert not pem_violations, f"Long-COVID PEM violations ({len(pem_violations)}): {pem_violations[:5]}"
    assert not hold_violations, f"Inspiratory hold violations ({len(hold_violations)}): {hold_violations[:5]}"
    print("[wave22] ALL VALIDATION GATES PASSED: 0 uz-Cyrl defects, 0 Cyrillic in uz-Latn, 0 PEM violations, 0 breathing_mode contradictions.")


def main() -> None:
    all_raw = (
        list(COPD_EXERCISES)
        + list(PULM_EXT1_EXERCISES)
        + list(RMT_EXERCISES)
        + list(AIRWAY_EXERCISES)
        + list(AIRWAY_EXT_EXERCISES)
        + list(ILD_THORACIC_EXERCISES)
        + list(ILD_THORACIC_EXT_EXERCISES)
        + list(PULM_BONUS_EXERCISES)
        + list(LONG_COVID_EXERCISES)
    )
    print(f"[wave22] total raw catalog entries: {len(all_raw)}")

    records = []
    for idx, row in enumerate(all_raw, start=1):
        (
            prof_key, en_name, ru_name, uz_name, body_region, eq_codes,
            sets_r, reps_r, dur_r, hold_r, rest_s, freq_k, rpe_r, diff,
            sp_en, sp_ru, sp_uz,
            in_en, in_ru, in_uz,
            av_en, av_ru, av_uz,
        ) = row
        p = PROFILES[prof_key]
        # Align RPE scale cleanly with v1262_common (rpe_hi <= 10 -> RPE 0-10; rpe_hi > 10 -> Borg 6-20)
        if p["specialty"] == "long_covid":
            if prof_key in ("lc_auton", "lc_stretch"):
                eff_rpe = (1, 2)
            elif rpe_r and rpe_r[1] >= 11:
                eff_rpe = (2, 3)
            else:
                eff_rpe = (1, 3)
        else:
            if rpe_r and rpe_r[1] <= 10:
                eff_rpe = (9, 11)  # Very light to light on Borg 6-20
            else:
                eff_rpe = rpe_r
        rec = build_record(
            exercise_id=f"V1262_W22_{idx:03d}",
            canonical_name=en_name,
            name_ru=ru_name,
            name_uz_latn=uz_name,
            specialty=p["specialty"],
            category=p["category"],
            subcategory=p["subcategory"],
            body_region=body_region,
            body_system=p["body_system"],
            applicable_conditions=p["conditions"],
            allowed_phases=p["phases"],
            icf_codes=p["icf"],
            evidence_domain="pulmonary",
            evidence_level=p["evidence_level"],
            safety_level=p["safety_level"],
            supervision_level=p["supervision_level"],
            difficulty_rank=diff,
            equipment_codes=eq_codes,
            sets_range=sets_r,
            reps_range=reps_r,
            duration_min_range=dur_r,
            hold_sec_range=hold_r,
            rest_sec=rest_s,
            frequency_key=freq_k,
            rpe_range=eff_rpe,
            tempo_en=p["tempo"][0],
            tempo_ru=p["tempo"][1],
            tempo_uzl=p["tempo"][2],
            breathing_mode=p["breathing_mode"],
            inst_en=in_en,
            inst_ru=in_ru,
            inst_uzl=in_uz,
            start_pos_en=sp_en,
            start_pos_ru=sp_ru,
            start_pos_uzl=sp_uz,
            avoid_en=av_en,
            avoid_ru=av_ru,
            avoid_uzl=av_uz,
            contraindications=p["ci"],
            precautions=p["prec"],
            ci_ru=p["ci_ru"],
            ci_uzl=p["ci_uzl"],
            prec_ru=p["prec_ru"],
            prec_uzl=p["prec_uzl"],
            prog_en=p["prog"][0],
            prog_ru=p["prog"][1],
            prog_uzl=p["prog"][2],
            reg_en=p["reg"][0],
            reg_ru=p["reg"][1],
            reg_uzl=p["reg"][2],
            pmid_offset=idx,
            is_infant=False,
            is_sci=False,
            is_pem_pacing=p["is_pem_pacing"],
        )
        records.append(rec)

    kept = dedupe_wave_records(records, "wave22")

    # Renumber cleanly V1262_W22_001 .. V1262_W22_NNN if any dupes were dropped
    for new_i, r in enumerate(kept, start=1):
        r["exercise_id"] = f"V1262_W22_{new_i:03d}"

    validate_records(kept)

    # Category summary
    cat_counts = Counter((r["specialty"], r["category"]) for r in kept)
    for (sp, cat), cnt in sorted(cat_counts.items()):
        print(f"  - {sp:12s} / {cat:30s}: {cnt}")
    bm_counts = Counter(
        "inspiratory_hold" if "prescribed therapeutic inspiratory hold" in r["clinical_profile"]["structured_instructions"]["en"]["breathing_and_tempo"]
        else ("pacing" if "symptom-titrated pacing" in r["clinical_profile"]["structured_instructions"]["en"]["breathing_and_tempo"] else "standard")
        for r in kept
    )
    print(f"[wave22] breathing_mode breakdown: {dict(bm_counts)}")

    OUT_PATH.write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[wave22] WROTE {len(kept)} verified records to {OUT_PATH}")


if __name__ == "__main__":
    main()
