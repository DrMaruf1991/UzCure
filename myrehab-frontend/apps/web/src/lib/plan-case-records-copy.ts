import type { LanguageCode } from '@/lib/i18n';
import { counter, type CountFn } from "@/lib/i18n/counted";

/* The doctor-facing words for the server's case records (engine release
   2026-10-11: medication-review/1, patient_sex_by_source, need-closure/1,
   current_function_schedule, case_restrictions, DrugInteraction
   patient_fact_ids/evidence_ids, SafetyAlert.binds_every_exercise). Every
   state the server writes has a sentence here; an unknown one is said
   generically, never shown as a code. */
type Copy = {
  medicinesTitle: string; medicinesHint: string; medicine: string; inPlan: string; labelRead: string;
  medState: Record<'scheduled' | 'declared_omitted' | 'not_addressed', string>; medUnknown: string;
  labelSections: CountFn; labelNone: string;
  pairsTitle: string; pairState: Record<'interaction_reported' | 'reported_without_evidence' | 'label_read_none_reported' | 'not_assessed', string>; pairUnknown: string;
  sexTitle: string; sexDisagree: string; sex: Record<'male' | 'female', string>; source: Record<'submitted_fields' | 'case_history', string>; sourceOther: string;
  closureTitle: string; closureHint: string; closureState: Record<'served' | 'need_not_served' | 'not_addressed', string>; closureAllServed: string;
  scheduleTitle: string; scheduleRow: string; scheduleState: Record<'day_one' | 'deferred', string>;
  restrictionsTitle: string; restrictionBound: string; restrictionNotBound: string;
  concerns: string; evidenceN: CountFn; everyExercise: string; factMissing: string;
};

const en: Copy = {
  medicinesTitle: 'The patient’s medicines in this plan', medicinesHint: 'Medicines recorded from the case history: where the plan addresses each one and which label sections were read. This list can miss a medicine the history names; check the history before approval.',
  medicine: 'Medicine (as the case states it)', inPlan: 'In the plan', labelRead: 'Label read',
  medState: { scheduled: 'Scheduled', declared_omitted: 'Omission stated', not_addressed: 'Not addressed' }, medUnknown: 'State not recorded',
  labelSections: counter("en", { one: "{n} label section read", other: "{n} label sections read" }), labelNone: 'No label section read',
  pairsTitle: 'Medicine pairs', pairState: { interaction_reported: 'Interaction reported, with evidence', reported_without_evidence: 'Interaction reported without retrieved evidence', label_read_none_reported: 'Labels read; no interaction reported', not_assessed: 'Not assessed: no interaction evidence reached the plan' }, pairUnknown: 'Assessment not recorded',
  sexTitle: 'Sex as each source states it', sexDisagree: 'The sources disagree. Confirm the patient’s sex in the record.',
  sex: { male: 'Male', female: 'Female' }, source: { submitted_fields: 'Clinician-submitted fields', case_history: 'Case history' }, sourceOther: 'Supplied source',
  closureTitle: 'Documented problems and the plan', closureHint: 'Each current problem the case documents, and whether the plan serves it.',
  closureState: { served: 'Served by the plan', need_not_served: 'Need identified, not served by a delivered item', not_addressed: 'Not addressed' }, closureAllServed: 'Every documented problem in scope is served by the plan.',
  scheduleTitle: 'When documented current function is trained', scheduleRow: 'Phase {phase} · day {day}', scheduleState: { day_one: 'From the first day', deferred: 'Deferred to a later phase' },
  restrictionsTitle: 'Restrictions for all activity', restrictionBound: 'Carried by a safety alert that applies to every exercise', restrictionNotBound: 'Not carried by any safety alert: add it before approval',
  concerns: 'Concerns', evidenceN: counter("en", { one: "{n} evidence source", other: "{n} evidence sources" }), everyExercise: 'Applies to every exercise', factMissing: 'A case fact not shown on this screen',
};
const ru: Copy = {
  medicinesTitle: 'Лекарства пациента в этом плане', medicinesHint: 'Лекарства, извлечённые из истории болезни: где план учитывает каждое из них и какие разделы инструкций прочитаны. В списке может не быть лекарства, названного в истории; сверьте с историей перед утверждением.',
  medicine: 'Лекарство (как указано в истории)', inPlan: 'В плане', labelRead: 'Инструкция',
  medState: { scheduled: 'Назначено по схеме', declared_omitted: 'Указано, что не включено', not_addressed: 'Не учтено' }, medUnknown: 'Состояние не зафиксировано',
  labelSections: counter("ru", { one: "Прочитано разделов инструкции: {n}", few: "Прочитано разделов инструкции: {n}", many: "Прочитано разделов инструкции: {n}", other: "Прочитано разделов инструкции: {n}" }), labelNone: 'Разделы инструкции не прочитаны',
  pairsTitle: 'Пары лекарств', pairState: { interaction_reported: 'Взаимодействие указано, с доказательствами', reported_without_evidence: 'Взаимодействие указано без полученных доказательств', label_read_none_reported: 'Инструкции прочитаны; взаимодействие не указано', not_assessed: 'Не оценено: доказательства о взаимодействии в план не поступили' }, pairUnknown: 'Оценка не зафиксирована',
  sexTitle: 'Пол по каждому источнику', sexDisagree: 'Источники расходятся. Уточните пол пациента в карте.',
  sex: { male: 'Мужской', female: 'Женский' }, source: { submitted_fields: 'Поля, заполненные врачом', case_history: 'История болезни' }, sourceOther: 'Предоставленный источник',
  closureTitle: 'Задокументированные проблемы и план', closureHint: 'Каждая текущая проблема из истории болезни и то, охвачена ли она планом.',
  closureState: { served: 'Охвачено планом', need_not_served: 'Потребность выявлена, но не охвачена переданным пунктом', not_addressed: 'Не учтено' }, closureAllServed: 'Все задокументированные проблемы в рамках плана охвачены.',
  scheduleTitle: 'Когда тренируется задокументированная текущая функция', scheduleRow: 'Этап {phase} · день {day}', scheduleState: { day_one: 'С первого дня', deferred: 'Отложено на более поздний этап' },
  restrictionsTitle: 'Ограничения для любой активности', restrictionBound: 'Закреплено предупреждением, действующим для каждого упражнения', restrictionNotBound: 'Не закреплено ни одним предупреждением: добавьте его до утверждения',
  concerns: 'Касается', evidenceN: counter("ru", { one: "Источников доказательств: {n}", few: "Источников доказательств: {n}", many: "Источников доказательств: {n}", other: "Источников доказательств: {n}" }), everyExercise: 'Для каждого упражнения', factMissing: 'Факт из истории, не показанный на этом экране',
};
const uz: Copy = {
  medicinesTitle: 'Bemorning dorilari ushbu rejada', medicinesHint: 'Kasallik tarixidan olingan dorilar: reja har birini qayerda hisobga olgani va yoʻriqnomaning qaysi boʻlimlari oʻqilgani. Roʻyxatda tarixda nomlangan dori boʻlmasligi mumkin; tasdiqlashdan oldin tarix bilan solishtiring.',
  medicine: 'Dori (tarixda yozilganidek)', inPlan: 'Rejada', labelRead: 'Yoʻriqnoma',
  medState: { scheduled: 'Jadvalga kiritilgan', declared_omitted: 'Kiritilmagani aytilgan', not_addressed: 'Hisobga olinmagan' }, medUnknown: 'Holati qayd etilmagan',
  labelSections: counter("uz", { one: "Oʻqilgan yoʻriqnoma boʻlimlari: {n}", other: "Oʻqilgan yoʻriqnoma boʻlimlari: {n}" }), labelNone: 'Yoʻriqnoma boʻlimi oʻqilmagan',
  pairsTitle: 'Dori juftliklari', pairState: { interaction_reported: 'Oʻzaro taʼsir dalil bilan koʻrsatilgan', reported_without_evidence: 'Oʻzaro taʼsir olingan dalilsiz koʻrsatilgan', label_read_none_reported: 'Yoʻriqnomalar oʻqilgan; oʻzaro taʼsir koʻrsatilmagan', not_assessed: 'Baholanmagan: oʻzaro taʼsir dalili rejaga yetib kelmagan' }, pairUnknown: 'Baholash qayd etilmagan',
  sexTitle: 'Har bir manbada koʻrsatilgan jins', sexDisagree: 'Manbalar bir-biriga mos emas. Bemorning jinsini kartada aniqlang.',
  sex: { male: 'Erkak', female: 'Ayol' }, source: { submitted_fields: 'Shifokor toʻldirgan maydonlar', case_history: 'Kasallik tarixi' }, sourceOther: 'Taqdim etilgan manba',
  closureTitle: 'Hujjatlashtirilgan muammolar va reja', closureHint: 'Tarixda hujjatlashtirilgan har bir joriy muammo va u rejada qamralganmi.',
  closureState: { served: 'Rejada qamralgan', need_not_served: 'Ehtiyoj aniqlangan, ammo yetkazilgan band bilan qamralmagan', not_addressed: 'Hisobga olinmagan' }, closureAllServed: 'Doiradagi barcha hujjatlashtirilgan muammolar rejada qamralgan.',
  scheduleTitle: 'Hujjatlashtirilgan joriy funksiya qachon mashq qilinadi', scheduleRow: '{phase}-bosqich · {day}-kun', scheduleState: { day_one: 'Birinchi kundan', deferred: 'Keyingi bosqichga qoldirilgan' },
  restrictionsTitle: 'Barcha faollik uchun cheklovlar', restrictionBound: 'Har bir mashqqa tegishli xavfsizlik ogohlantirishida bor', restrictionNotBound: 'Hech bir xavfsizlik ogohlantirishida yoʻq: tasdiqlashdan oldin qoʻshing',
  concerns: 'Tegishli', evidenceN: counter("uz", { one: "Dalil manbalari: {n}", other: "Dalil manbalari: {n}" }), everyExercise: 'Har bir mashq uchun', factMissing: 'Bu ekranda koʻrsatilmagan tarix fakti',
};
const cyrl: Copy = {
  medicinesTitle: 'Беморнинг дорилари ушбу режада', medicinesHint: 'Касаллик тарихидан олинган дорилар: режа ҳар бирини қаерда ҳисобга олгани ва йўриқноманинг қайси бўлимлари ўқилгани. Рўйхатда тарихда номланган дори бўлмаслиги мумкин; тасдиқлашдан олдин тарих билан солиштиринг.',
  medicine: 'Дори (тарихда ёзилганидек)', inPlan: 'Режада', labelRead: 'Йўриқнома',
  medState: { scheduled: 'Жадвалга киритилган', declared_omitted: 'Киритилмагани айтилган', not_addressed: 'Ҳисобга олинмаган' }, medUnknown: 'Ҳолати қайд этилмаган',
  labelSections: counter("uz-Cyrl", { one: "Ўқилган йўриқнома бўлимлари: {n}", other: "Ўқилган йўриқнома бўлимлари: {n}" }), labelNone: 'Йўриқнома бўлими ўқилмаган',
  pairsTitle: 'Дори жуфтликлари', pairState: { interaction_reported: 'Ўзаро таъсир далил билан кўрсатилган', reported_without_evidence: 'Ўзаро таъсир олинган далилсиз кўрсатилган', label_read_none_reported: 'Йўриқномалар ўқилган; ўзаро таъсир кўрсатилмаган', not_assessed: 'Баҳоланмаган: ўзаро таъсир далили режага етиб келмаган' }, pairUnknown: 'Баҳолаш қайд этилмаган',
  sexTitle: 'Ҳар бир манбада кўрсатилган жинс', sexDisagree: 'Манбалар бир-бирига мос эмас. Беморнинг жинсини картада аниқланг.',
  sex: { male: 'Эркак', female: 'Аёл' }, source: { submitted_fields: 'Шифокор тўлдирган майдонлар', case_history: 'Касаллик тарихи' }, sourceOther: 'Тақдим этилган манба',
  closureTitle: 'Ҳужжатлаштирилган муаммолар ва режа', closureHint: 'Тарихда ҳужжатлаштирилган ҳар бир жорий муаммо ва у режада қамралганми.',
  closureState: { served: 'Режада қамралган', need_not_served: 'Эҳтиёж аниқланган, аммо етказилган банд билан қамралмаган', not_addressed: 'Ҳисобга олинмаган' }, closureAllServed: 'Доирадаги барча ҳужжатлаштирилган муаммолар режада қамралган.',
  scheduleTitle: 'Ҳужжатлаштирилган жорий функция қачон машқ қилинади', scheduleRow: '{phase}-босқич · {day}-кун', scheduleState: { day_one: 'Биринчи кундан', deferred: 'Кейинги босқичга қолдирилган' },
  restrictionsTitle: 'Барча фаоллик учун чекловлар', restrictionBound: 'Ҳар бир машққа тегишли хавфсизлик огоҳлантиришида бор', restrictionNotBound: 'Ҳеч бир хавфсизлик огоҳлантиришида йўқ: тасдиқлашдан олдин қўшинг',
  concerns: 'Тегишли', evidenceN: counter("uz-Cyrl", { one: "Далил манбалари: {n}", other: "Далил манбалари: {n}" }), everyExercise: 'Ҳар бир машқ учун', factMissing: 'Бу экранда кўрсатилмаган тарих факти',
};

export const PLAN_CASE_RECORDS_COPY: Record<LanguageCode, Copy> = { en, ru, uz, 'uz-Cyrl': cyrl };
