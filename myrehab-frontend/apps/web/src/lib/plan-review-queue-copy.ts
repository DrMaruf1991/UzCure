import type { LanguageCode } from '@/lib/i18n';
import type { ReviewKind, ReviewSeverity } from './plan-review-contract';
export type ReviewGate = 'safety_decision' | 'editable_field' | 'record';
export type PlanReviewQueueLanguage = LanguageCode | 'uz_cyrl';
type Copy = {
  title: string; progress: string; unavailable: string; blockingTasks: string; pendingRequest: string;
  open: string; empty: string; blocks: string; doesNotBlock: string;
  noDecision: string; decisionRecorded: string; contextFallback: string;
  phase: string; exercise: string; invalidated: string; invalidatedThenReviewed: string;
  kinds: Record<ReviewKind, string>; severity: Record<ReviewSeverity, string>;
  sections: Record<string, string>; decisions: Record<string, string>;
  /* plan-review/1.2.0: the server's gate per task. Only a safety decision blocks approval as a decision. */
  gates: Record<ReviewGate, string>; gateCount: string; nothingToDecide: string;
};
const en: Copy = {
  title: 'Review tasks', progress: 'Recorded decisions: {decided}/{total}', unavailable: 'Review status unavailable',
  blockingTasks: 'Approval-blocking tasks: {n}', pendingRequest: 'Choices are sent with the approval request; recorded counts update after saving.',
  open: 'Open', empty: 'No review tasks recorded.', blocks: 'Blocks approval', doesNotBlock: 'Does not block approval',
  noDecision: 'No decision recorded', decisionRecorded: 'Decision recorded', contextFallback: 'Open the related review section for context.',
  invalidated: 'The previous decision was invalidated after an edit. Review this item again.',
  invalidatedThenReviewed: 'A previous decision was invalidated after an edit. The current decision is recorded below.',
  phase: 'Phase {n}', exercise: 'Exercise {n}',
  kinds: { acute_review: 'Acute safety review', critical_interaction: 'Critical medicine interaction', safety_alert: 'Safety alert', required_content: 'Required plan content', finding_group: 'Verification findings', timeline: 'Programme timeline', exercise_draft: 'Exercise draft', disclosure: 'Disclosure review', source_preparation: 'Source preparation review', start_date: 'Start date' },
  severity: { critical: 'Critical', attention: 'Needs attention', none: 'No severity flag' },
  gates: { safety_decision: 'Safety decisions', editable_field: 'To complete in the plan', record: 'Recorded for your information' },
  gateCount: '{decided} of {total} decided', nothingToDecide: 'No safety decision is waiting.',
  sections: { overview: 'Overview', context: 'Case information', goals: 'Goals', phases: 'Prescription', meds: 'Medicines', interactions: 'Medicine interactions', diet: 'Nutrition', safety: 'Safety', findings: 'Verification findings', assessments: 'Assessments', evidence: 'Evidence and sources' },
  decisions: { ACTIVATION_PERMITTED: 'Activation permitted', ACTIVATION_REJECTED: 'Activation rejected', acknowledged: 'Acknowledged', amended: 'Amended', stopped: 'Stopped', confirmed: 'Confirmed', reviewed: 'Review recorded', accept_without_video: 'Accepted without video' },
};
const ru: Copy = {
  title: 'Задачи проверки', progress: 'Зафиксировано решений: {decided}/{total}', unavailable: 'Статус проверки недоступен',
  blockingTasks: 'Задачи, блокирующие утверждение: {n}', pendingRequest: 'Выбор отправляется с запросом на утверждение; число зафиксированных решений обновится после сохранения.',
  open: 'Открыть', empty: 'Задачи проверки не зафиксированы.', blocks: 'Блокирует утверждение', doesNotBlock: 'Не блокирует утверждение',
  noDecision: 'Решение не зафиксировано', decisionRecorded: 'Решение зафиксировано', contextFallback: 'Откройте соответствующий раздел проверки для уточнения.',
  invalidated: 'Предыдущее решение стало недействительным после изменения. Проверьте этот пункт повторно.',
  invalidatedThenReviewed: 'Предыдущее решение стало недействительным после изменения. Текущее решение указано ниже.',
  phase: 'Фаза {n}', exercise: 'Упражнение {n}',
  kinds: { acute_review: 'Проверка острых рисков', critical_interaction: 'Критическое взаимодействие лекарств', safety_alert: 'Предупреждение по безопасности', required_content: 'Обязательные сведения плана', finding_group: 'Замечания проверки', timeline: 'Сроки программы', exercise_draft: 'Черновик упражнения', disclosure: 'Проверка раскрытых сведений', source_preparation: 'Проверка подготовки источника', start_date: 'Дата начала' },
  severity: { critical: 'Критично', attention: 'Требует внимания', none: 'Без отметки серьёзности' },
  gates: { safety_decision: 'Решения по безопасности', editable_field: 'Дополнить в плане', record: 'Записано для сведения' },
  gateCount: 'Решено {decided} из {total}', nothingToDecide: 'Решений по безопасности не ожидается.',
  sections: { overview: 'Обзор', context: 'Сведения о пациенте', goals: 'Цели', phases: 'Назначения', meds: 'Лекарства', interactions: 'Взаимодействия лекарств', diet: 'Питание', safety: 'Безопасность', findings: 'Замечания проверки', assessments: 'Оценки', evidence: 'Доказательства и источники' },
  decisions: { ACTIVATION_PERMITTED: 'Активация разрешена', ACTIVATION_REJECTED: 'Активация отклонена', acknowledged: 'Принято к сведению', amended: 'Исправлено', stopped: 'Остановлено', confirmed: 'Подтверждено', reviewed: 'Проверка зафиксирована', accept_without_video: 'Принято без видео' },
};
const uz: Copy = {
  title: 'Tekshiruv vazifalari', progress: 'Qayd etilgan qarorlar: {decided}/{total}', unavailable: 'Tekshiruv holati mavjud emas',
  blockingTasks: 'Tasdiqlashga toʻsqinlik qilayotgan vazifalar: {n}', pendingRequest: 'Tanlovlar tasdiqlash soʻrovi bilan yuboriladi; qayd etilgan qarorlar soni saqlangandan soʻng yangilanadi.',
  open: 'Ochish', empty: 'Tekshiruv vazifalari qayd etilmagan.', blocks: 'Tasdiqlashga toʻsqinlik qiladi', doesNotBlock: 'Tasdiqlashga toʻsqinlik qilmaydi',
  noDecision: 'Qaror qayd etilmagan', decisionRecorded: 'Qaror qayd etilgan', contextFallback: 'Tafsilotlar uchun tegishli tekshiruv boʻlimini oching.',
  invalidated: 'Tahrirdan keyin oldingi qaror bekor qilindi. Bu bandni qayta tekshiring.',
  invalidatedThenReviewed: 'Tahrirdan keyin oldingi qaror bekor qilindi. Joriy qaror quyida qayd etilgan.',
  phase: '{n}-bosqich', exercise: '{n}-mashq',
  kinds: { acute_review: 'Oʻtkir xavflarni tekshirish', critical_interaction: 'Dorilarning kritik oʻzaro taʼsiri', safety_alert: 'Xavfsizlik ogohlantirishi', required_content: 'Rejaning majburiy maʼlumotlari', finding_group: 'Tekshiruv qaydlari', timeline: 'Dastur muddatlari', exercise_draft: 'Mashq qoralamasi', disclosure: 'Oshkor qilingan maʼlumotlarni tekshirish', source_preparation: 'Manba tayyorlanishini tekshirish', start_date: 'Boshlanish sanasi' },
  severity: { critical: 'Kritik', attention: 'Eʼtibor talab qiladi', none: 'Jiddiylik belgisi yoʻq' },
  gates: { safety_decision: 'Xavfsizlik qarorlari', editable_field: 'Rejada toʻldirish', record: 'Maʼlumot uchun qayd etilgan' },
  gateCount: '{total} tadan {decided} tasi hal qilindi', nothingToDecide: 'Kutilayotgan xavfsizlik qarori yoʻq.',
  sections: { overview: 'Umumiy koʻrinish', context: 'Bemor maʼlumotlari', goals: 'Maqsadlar', phases: 'Tayinlovlar', meds: 'Dorilar', interactions: 'Dorilar oʻzaro taʼsiri', diet: 'Ovqatlanish', safety: 'Xavfsizlik', findings: 'Tekshiruv qaydlari', assessments: 'Baholashlar', evidence: 'Dalillar va manbalar' },
  decisions: { ACTIVATION_PERMITTED: 'Faollashtirishga ruxsat berilgan', ACTIVATION_REJECTED: 'Faollashtirish rad etilgan', acknowledged: 'Qayd inobatga olingan', amended: 'Tuzatilgan', stopped: 'Toʻxtatilgan', confirmed: 'Tasdiqlangan', reviewed: 'Tekshiruv qayd etilgan', accept_without_video: 'Videosiz qabul qilingan' },
};
const cyrl: Copy = {
  title: 'Текширув вазифалари', progress: 'Қайд этилган қарорлар: {decided}/{total}', unavailable: 'Текширув ҳолати мавжуд эмас',
  blockingTasks: 'Тасдиқлашга тўсқинлик қилаётган вазифалар: {n}', pendingRequest: 'Танловлар тасдиқлаш сўрови билан юборилади; қайд этилган қарорлар сони сақлангандан сўнг янгиланади.',
  open: 'Очиш', empty: 'Текширув вазифалари қайд этилмаган.', blocks: 'Тасдиқлашга тўсқинлик қилади', doesNotBlock: 'Тасдиқлашга тўсқинлик қилмайди',
  noDecision: 'Қарор қайд этилмаган', decisionRecorded: 'Қарор қайд этилган', contextFallback: 'Тафсилотлар учун тегишли текширув бўлимини очинг.',
  invalidated: 'Таҳрирдан кейин олдинги қарор бекор қилинди. Бу бандни қайта текширинг.',
  invalidatedThenReviewed: 'Таҳрирдан кейин олдинги қарор бекор қилинди. Жорий қарор қуйида қайд этилган.',
  phase: '{n}-босқич', exercise: '{n}-машқ',
  kinds: { acute_review: 'Ўткир хавфларни текшириш', critical_interaction: 'Дориларнинг критик ўзаро таъсири', safety_alert: 'Хавфсизлик огоҳлантириши', required_content: 'Режанинг мажбурий маълумотлари', finding_group: 'Текширув қайдлари', timeline: 'Дастур муддатлари', exercise_draft: 'Машқ қораламаси', disclosure: 'Ошкор қилинган маълумотларни текшириш', source_preparation: 'Манба тайёрланишини текшириш', start_date: 'Бошланиш санаси' },
  severity: { critical: 'Критик', attention: 'Эътибор талаб қилади', none: 'Жиддийлик белгиси йўқ' },
  gates: { safety_decision: 'Хавфсизлик қарорлари', editable_field: 'Режада тўлдириш', record: 'Маълумот учун қайд этилган' },
  gateCount: '{total} тадан {decided} таси ҳал қилинди', nothingToDecide: 'Кутилаётган хавфсизлик қарори йўқ.',
  sections: { overview: 'Умумий кўриниш', context: 'Бемор маълумотлари', goals: 'Мақсадлар', phases: 'Тайинловлар', meds: 'Дорилар', interactions: 'Дорилар ўзаро таъсири', diet: 'Овқатланиш', safety: 'Хавфсизлик', findings: 'Текширув қайдлари', assessments: 'Баҳолашлар', evidence: 'Далиллар ва манбалар' },
  decisions: { ACTIVATION_PERMITTED: 'Фаоллаштиришга рухсат берилган', ACTIVATION_REJECTED: 'Фаоллаштириш рад этилган', acknowledged: 'Қайд инобатга олинган', amended: 'Тузатилган', stopped: 'Тўхтатилган', confirmed: 'Тасдиқланган', reviewed: 'Текширув қайд этилган', accept_without_video: 'Видеосиз қабул қилинган' },
};
export const PLAN_REVIEW_QUEUE_COPY: Record<PlanReviewQueueLanguage, Copy> = { en, ru, uz, 'uz-Cyrl': cyrl, uz_cyrl: cyrl };
