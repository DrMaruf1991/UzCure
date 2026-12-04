import type { LanguageCode } from "@/lib/i18n";
import { counter, type CountFn } from "@/lib/i18n/counted";

/**
 * Words the redesigned nurse and caregiver pages say that the corpus does not
 * already hold (components/nurse-*-gate.tsx, components/caregiver-*-gate.tsx).
 * Everything those pages said before keeps its corpus key; the three tables
 * the caregiver gates used to declare inline (reminders, progress, red flags)
 * moved here unchanged so each gate reads one copy source.
 */
export type CommunityCareCopy = {
  showing: string;
  patientNumber: string;
  status: string;
  priority: string;
  when: string;
  openRecord: string;
  listPages: string;
  shiftProgress: string;
  completedOfTotal: CountFn;
  flaggedHint: string;
  withOpenVisit: string;
  searchPatients: string;
  filterScheduled: string;
  filterUnscheduled: string;
  searchVisits: string;
  urgentAlerts: string;
  mostSevereFirst: string;
  noUnreadAlerts: string;
  searchRecords: string;
  withVitals: string;
  recordsTitle: string;
  outcome: string;
  peopleInCare: string;
  exerciseAccess: string;
  progressAccess: string;
  sharedWithYou: string;
  doneOfTotal: string;
  onHold: string;
  logTitle: string;
  yesterday: string;
  whatToDoTitle: string;
  whatToDoBody: string;
  reminders: {
    loading: string;
    title: string;
    body: string;
    total: string;
    unread: string;
    read: string;
    attention: string;
    noSeverity: string;
    noTitle: string;
    unreadNotStated: string;
    empty: string;
  };
  progress: {
    loading: string;
    title: string;
    body: string;
    visible: string;
    connection: string;
    streak: string;
    days: string;
    points: string;
    completion: string;
    completedOf: CountFn;
    notMeasured: string;
    empty: string;
    noStreak: string;
    noPoints: string;
    noCompletion: string;
  };
  redFlags: {
    loading: string;
    title: string;
    body: string;
    total: string;
    unread: string;
    read: string;
    attention: string;
    empty: string;
    noMessage: string;
    noSeverity: string;
  };
};

export const communityCareCopy: Record<LanguageCode, CommunityCareCopy> = {
  en: {
    showing: "Showing {shown} of {total}",
    patientNumber: "Patient #{id}",
    status: "Status",
    priority: "Priority",
    when: "Date and time",
    openRecord: "Open record",
    listPages: "List pages",
    shiftProgress: "Shift progress",
    completedOfTotal: counter("en", { one: "{done} of {n} visit completed", other: "{done} of {n} visits completed" }),
    flaggedHint: "Raised by the clinical service",
    withOpenVisit: "With an open visit",
    searchPatients: "Search by name or ID",
    filterScheduled: "Visit scheduled",
    filterUnscheduled: "No open visit",
    searchVisits: "Search by patient or address",
    urgentAlerts: "High or critical",
    mostSevereFirst: "Most severe first",
    noUnreadAlerts: "No unread alerts",
    searchRecords: "Search by patient",
    withVitals: "With vitals recorded",
    recordsTitle: "Visit records",
    outcome: "Outcome",
    peopleInCare: "People in your care",
    exerciseAccess: "Exercise access granted",
    progressAccess: "Progress access granted",
    sharedWithYou: "Shared with you",
    doneOfTotal: "{done} of {total} done",
    onHold: "On hold",
    logTitle: "Log what you helped with",
    yesterday: "Yesterday",
    whatToDoTitle: "What to do",
    whatToDoBody:
      "Follow the care team's note in each alert and contact the care team if anything is unclear.",
    reminders: {
      loading: "Loading your reminders",
      title: "Updates for your care circle",
      body: "Only alerts permitted by the patient’s active caregiver link are shown.",
      total: "Total reminders",
      unread: "Unread",
      read: "Read",
      attention: "Needs attention",
      noSeverity: "No severity recorded",
      noTitle: "Reminder recorded without a title",
      unreadNotStated: "The service did not state an unread count",
      empty: "No care reminders are currently assigned to your account.",
    },
    progress: {
      loading: "Loading protected progress",
      title: "Progress for your care circle",
      body: "Only patients who explicitly permitted progress access are shown.",
      visible: "Visible patients",
      connection: "Care connection",
      streak: "Streak",
      days: "days",
      points: "Points",
      completion: "Recent completion",
      completedOf: counter("en", { one: "{completed} of {n} recent task completed", other: "{completed} of {n} recent tasks completed" }),
      notMeasured: "No tasks scheduled yet — completion is not measured",
      empty: "No linked patients have granted progress visibility.",
      noStreak: "No streak recorded",
      noPoints: "No points recorded",
      noCompletion: "Completion not measured",
    },
    redFlags: {
      loading: "Loading safety alerts",
      title: "Red flags for your care circle",
      body: "Only alerts explicitly classified by the clinical service as red flags are shown. Caregivers cannot dismiss or replace clinician review.",
      total: "Red flags",
      unread: "Unread",
      read: "Read",
      attention: "Needs clinician attention",
      empty: "No red-flag alerts are currently assigned to your account.",
      noMessage: "No further detail was recorded with this alert.",
      noSeverity: "No severity recorded",
    },
  },
  uz: {
    showing: "{total} tadan {shown} tasi koʻrsatilmoqda",
    patientNumber: "Bemor #{id}",
    status: "Holat",
    priority: "Ustuvorlik",
    when: "Sana va vaqt",
    openRecord: "Yozuvni ochish",
    listPages: "Roʻyxat sahifalari",
    shiftProgress: "Smena borishi",
    completedOfTotal: counter("uz", { one: "{n} ta tashrifdan {done} tasi yakunlangan", other: "{n} ta tashrifdan {done} tasi yakunlangan" }),
    flaggedHint: "Klinik xizmat belgilagan",
    withOpenVisit: "Ochiq tashrifi bor",
    searchPatients: "Ism yoki ID boʻyicha qidirish",
    filterScheduled: "Tashrif rejalashtirilgan",
    filterUnscheduled: "Ochiq tashrif yoʻq",
    searchVisits: "Bemor yoki manzil boʻyicha qidirish",
    urgentAlerts: "Yuqori yoki kritik",
    mostSevereFirst: "Eng jiddiylari birinchi",
    noUnreadAlerts: "Oʻqilmagan ogohlantirishlar yoʻq",
    searchRecords: "Bemor boʻyicha qidirish",
    withVitals: "Koʻrsatkichlar qayd etilgan",
    recordsTitle: "Tashrif yozuvlari",
    outcome: "Natija",
    peopleInCare: "Parvarishingizdagi insonlar",
    exerciseAccess: "Mashqlarga ruxsat berilgan",
    progressAccess: "Natijalarga ruxsat berilgan",
    sharedWithYou: "Siz bilan ulashilgan",
    doneOfTotal: "{total} tadan {done} tasi bajarildi",
    onHold: "Toʻxtatilgan",
    logTitle: "Nimaga yordam berganingizni qayd eting",
    yesterday: "Kecha",
    whatToDoTitle: "Nima qilish kerak",
    whatToDoBody:
      "Har bir ogohlantirishdagi parvarish jamoasi koʻrsatmasiga amal qiling va biror narsa tushunarsiz boʻlsa, jamoaga murojaat qiling.",
    reminders: {
      loading: "Eslatmalar yuklanmoqda",
      title: "Yordam doirangiz uchun yangiliklar",
      body: "Faqat bemorning faol parvarish qiluvchi ruxsati bilan berilgan ogohlantirishlar koʻrsatiladi.",
      total: "Jami eslatmalar",
      unread: "Oʻqilmagan",
      read: "Oʻqilgan",
      attention: "Eʼtibor kerak",
      noSeverity: "Ogohlantirish darajasi qayd etilmagan",
      noTitle: "Eslatma sarlavhasiz qayd etilgan",
      unreadNotStated: "Xizmat oʻqilmaganlar sonini koʻrsatmadi",
      empty: "Hisobingizga hozircha parvarish eslatmalari biriktirilmagan.",
    },
    progress: {
      loading: "Himoyalangan natijalar yuklanmoqda",
      title: "Yordam doirangiz natijalari",
      body: "Faqat natijalarni koʻrishga aniq ruxsat bergan bemorlar koʻrsatiladi.",
      visible: "Koʻrinadigan bemorlar",
      connection: "Parvarish aloqasi",
      streak: "Ketma-ketlik",
      days: "kun",
      points: "Ballar",
      completion: "Soʻnggi bajarilish",
      completedOf: counter("uz", { one: "Soʻnggi {n} ta vazifadan {completed} tasi bajarilgan", other: "Soʻnggi {n} ta vazifadan {completed} tasi bajarilgan" }),
      notMeasured: "Hali rejalashtirilgan vazifa yoʻq — bajarilish oʻlchanmaydi",
      empty: "Bogʻlangan bemorlarning hech biri natijalarni koʻrishga ruxsat bermagan.",
      noStreak: "Ketma-ketlik qayd etilmagan",
      noPoints: "Ballar qayd etilmagan",
      noCompletion: "Bajarilish oʻlchanmagan",
    },
    redFlags: {
      loading: "Xavfsizlik ogohlantirishlari yuklanmoqda",
      title: "Yordam doirangiz uchun xavf belgilari",
      body: "Faqat klinik xizmat aniq xavf belgisi deb tasniflagan ogohlantirishlar koʻrsatiladi. Parvarish qiluvchi ularni yopishi yoki shifokor koʻrigini almashtirishi mumkin emas.",
      total: "Xavf belgilari",
      unread: "Oʻqilmagan",
      read: "Oʻqilgan",
      attention: "Shifokor eʼtibori kerak",
      empty: "Hisobingizga hozircha xavf belgisi ogohlantirishlari biriktirilmagan.",
      noMessage: "Bu ogohlantirish bilan qoʻshimcha tafsilot qayd etilmagan.",
      noSeverity: "Ogohlantirish darajasi qayd etilmagan",
    },
  },
  ru: {
    showing: "Показано {shown} из {total}",
    patientNumber: "Пациент №{id}",
    status: "Статус",
    priority: "Приоритет",
    when: "Дата и время",
    openRecord: "Открыть запись",
    listPages: "Страницы списка",
    shiftProgress: "Ход смены",
    completedOfTotal: counter("ru", { one: "Завершено {done} из {n} визита", few: "Завершено {done} из {n} визитов", many: "Завершено {done} из {n} визитов", other: "Завершено {done} из {n} визита" }),
    flaggedHint: "Отмечено клиническим сервисом",
    withOpenVisit: "С открытым визитом",
    searchPatients: "Поиск по имени или ID",
    filterScheduled: "Визит запланирован",
    filterUnscheduled: "Нет открытого визита",
    searchVisits: "Поиск по пациенту или адресу",
    urgentAlerts: "Высокий или критический",
    mostSevereFirst: "Сначала самые серьёзные",
    noUnreadAlerts: "Непрочитанных оповещений нет",
    searchRecords: "Поиск по пациенту",
    withVitals: "Показатели записаны",
    recordsTitle: "Записи визитов",
    outcome: "Итог",
    peopleInCare: "Люди под вашей опекой",
    exerciseAccess: "Доступ к упражнениям",
    progressAccess: "Доступ к прогрессу",
    sharedWithYou: "Открыто вам",
    doneOfTotal: "Выполнено {done} из {total}",
    onHold: "Приостановлено",
    logTitle: "Отметьте, с чем вы помогли",
    yesterday: "Вчера",
    whatToDoTitle: "Что делать",
    whatToDoBody:
      "Следуйте указаниям лечащей команды в каждом оповещении и обращайтесь к ней, если что-то непонятно.",
    reminders: {
      loading: "Загрузка напоминаний",
      title: "Обновления для круга поддержки",
      body: "Показаны только оповещения, разрешённые действующей связью с пациентом.",
      total: "Всего напоминаний",
      unread: "Непрочитанные",
      read: "Прочитано",
      attention: "Требует внимания",
      noSeverity: "Уровень не записан",
      noTitle: "Напоминание записано без заголовка",
      unreadNotStated: "Сервис не указал число непрочитанных",
      empty: "Сейчас вашему аккаунту не назначены напоминания об уходе.",
    },
    progress: {
      loading: "Загрузка защищённых данных",
      title: "Прогресс вашего круга поддержки",
      body: "Показаны только пациенты, явно разрешившие доступ к прогрессу.",
      visible: "Доступные пациенты",
      connection: "Связь по уходу",
      streak: "Серия",
      days: "дн.",
      points: "Баллы",
      completion: "Недавнее выполнение",
      completedOf: counter("ru", { one: "Выполнено {completed} из {n} недавней задачи", few: "Выполнено {completed} из {n} недавних задач", many: "Выполнено {completed} из {n} недавних задач", other: "Выполнено {completed} из {n} недавней задачи" }),
      notMeasured: "Запланированных задач пока нет — выполнение не измеряется",
      empty: "Ни один связанный пациент не разрешил просмотр прогресса.",
      noStreak: "Серия не записана",
      noPoints: "Баллы не записаны",
      noCompletion: "Выполнение не измерено",
    },
    redFlags: {
      loading: "Загрузка предупреждений безопасности",
      title: "Красные флаги вашего круга поддержки",
      body: "Показаны только оповещения, явно классифицированные клиническим сервером как красные флаги. Ухаживающий не может закрыть их или заменить осмотр врача.",
      total: "Красные флаги",
      unread: "Непрочитанные",
      read: "Прочитано",
      attention: "Требует внимания врача",
      empty: "Сейчас вашему аккаунту не назначены оповещения о красных флагах.",
      noMessage: "С этим оповещением не записаны дополнительные сведения.",
      noSeverity: "Уровень не записан",
    },
  },
  "uz-Cyrl": {
    showing: "{total} тадан {shown} таси кўрсатилмоқда",
    patientNumber: "Бемор #{id}",
    status: "Ҳолат",
    priority: "Устуворлик",
    when: "Сана ва вақт",
    openRecord: "Ёзувни очиш",
    listPages: "Рўйхат саҳифалари",
    shiftProgress: "Смена бориши",
    completedOfTotal: counter("uz-Cyrl", { one: "{n} та ташрифдан {done} таси якунланган", other: "{n} та ташрифдан {done} таси якунланган" }),
    flaggedHint: "Клиник хизмат белгилаган",
    withOpenVisit: "Очиқ ташрифи бор",
    searchPatients: "Исм ёки ID бўйича қидириш",
    filterScheduled: "Ташриф режалаштирилган",
    filterUnscheduled: "Очиқ ташриф йўқ",
    searchVisits: "Бемор ёки манзил бўйича қидириш",
    urgentAlerts: "Юқори ёки критик",
    mostSevereFirst: "Энг жиддийлари биринчи",
    noUnreadAlerts: "Ўқилмаган огоҳлантиришлар йўқ",
    searchRecords: "Бемор бўйича қидириш",
    withVitals: "Кўрсаткичлар қайд этилган",
    recordsTitle: "Ташриф ёзувлари",
    outcome: "Натижа",
    peopleInCare: "Парваришингиздаги инсонлар",
    exerciseAccess: "Машқларга рухсат берилган",
    progressAccess: "Натижаларга рухсат берилган",
    sharedWithYou: "Сиз билан улашилган",
    doneOfTotal: "{total} тадан {done} таси бажарилди",
    onHold: "Тўхтатилган",
    logTitle: "Нимага ёрдам берганингизни қайд этинг",
    yesterday: "Кеча",
    whatToDoTitle: "Нима қилиш керак",
    whatToDoBody:
      "Ҳар бир огоҳлантиришдаги парвариш жамоаси кўрсатмасига амал қилинг ва бирор нарса тушунарсиз бўлса, жамоага мурожаат қилинг.",
    reminders: {
      loading: "Эслатмалар юкланмоқда",
      title: "Ёрдам доирангиз учун янгиликлар",
      body: "Фақат беморнинг фаол парвариш қилувчи рухсати билан берилган огоҳлантиришлар кўрсатилади.",
      total: "Жами эслатмалар",
      unread: "Ўқилмаган",
      read: "Ўқилган",
      attention: "Эътибор керак",
      noSeverity: "Огоҳлантириш даражаси қайд этилмаган",
      noTitle: "Эслатма сарлавҳасиз қайд этилган",
      unreadNotStated: "Хизмат ўқилмаганлар сонини кўрсатмади",
      empty: "Ҳисобингизга ҳозирча парвариш эслатмалари бириктирилмаган.",
    },
    progress: {
      loading: "Ҳимояланган натижалар юкланмоқда",
      title: "Ёрдам доирангиз натижалари",
      body: "Фақат натижаларни кўришга аниқ рухсат берган беморлар кўрсатилади.",
      visible: "Кўринадиган беморлар",
      connection: "Парвариш алоқаси",
      streak: "Кетма-кетлик",
      days: "кун",
      points: "Баллар",
      completion: "Сўнгги бажарилиш",
      completedOf: counter("uz-Cyrl", { one: "Сўнгги {n} та вазифадан {completed} таси бажарилган", other: "Сўнгги {n} та вазифадан {completed} таси бажарилган" }),
      notMeasured: "Ҳали режалаштирилган вазифа йўқ — бажарилиш ўлчанмайди",
      empty: "Боғланган беморларнинг ҳеч бири натижаларни кўришга рухсат бермаган.",
      noStreak: "Кетма-кетлик қайд этилмаган",
      noPoints: "Баллар қайд этилмаган",
      noCompletion: "Бажарилиш ўлчанмаган",
    },
    redFlags: {
      loading: "Хавфсизлик огоҳлантиришлари юкланмоқда",
      title: "Ёрдам доирангиз учун хавф белгилари",
      body: "Фақат клиник хизмат аниқ хавф белгиси деб таснифлаган огоҳлантиришлар кўрсатилади. Парвариш қилувчи уларни ёпиши ёки шифокор кўригини алмаштириши мумкин эмас.",
      total: "Хавф белгилари",
      unread: "Ўқилмаган",
      read: "Ўқилган",
      attention: "Шифокор эътибори керак",
      empty: "Ҳисобингизга ҳозирча хавф белгиси огоҳлантиришлари бириктирилмаган.",
      noMessage: "Бу огоҳлантириш билан қўшимча тафсилот қайд этилмаган.",
      noSeverity: "Огоҳлантириш даражаси қайд этилмаган",
    },
  },
};
