import type { LanguageCode } from "@/lib/i18n";

type Copy = {
  diagnosis: string; editDiagnosis: string; nameRequired: string;
  /** The record's DRAFT_HAS_NO_PLAN task's one action into writing (owner rule 2026-10-17). */
  writePlan: string;
  acuteMissing: string; reviewSummary: string; monitoring: string;
  nav: { overview: string; goals: string; phases: string; meds: string; monitoring: string; diet: string; evidence: string };
  review: string; requirements: string; details: string; criteria: string;
  /* The owner's reference structure (2026-10-11): five tabs, the Overview's
     phase plan and "Doctor attention" panel, where the decision count is said
     once (web r9: the head link, the tab badge and "All review tasks (n)" said
     it three more times). */
  tabs: { overview: string; rehab: string; safety: string; meds: string; review: string };
  attention: string; attentionNone: string; safetyBar: string;
  phasePlan: string; openPrescription: string; allPhases: string; phaseOf: string;
  patient: string; patientRecord: string; born: string;
  sex: { female: string; male: string; other: string; unknown: string };
  /* The sticky review panel and the at-a-glance line (owner directive 2026-10-17). */
  rail: { title: string; status: string; attention: string; attentionNone: string; jump: string; resolve: string; completeness: string; languages: string; evidence: string; evidenceNone: string; saved: string; saving: string; unsaved: string; readiness: string; ready: string; blocked: string; unavailable: string; open: string; close: string; blocksApproval: string };
  glance: { label: string; goal: string; goalListed: string; phases: string; duration: string; monitoring: string; concern: string; showAll: string; showLess: string };
};

export const PLAN_WORKSTATION_COPY: Record<LanguageCode, Copy> = {
  en: {
    diagnosis: "Diagnosis", editDiagnosis: "Edit diagnosis", nameRequired: "Enter the exercise name.", writePlan: "Write the plan",
    acuteMissing: "Acute safety review is required. Clinical detail is unavailable; inspect the source record before deciding.", reviewSummary: "Doctor review: decisions recorded {decided}/{total} · notes {notes}", monitoring: "Monitoring",
    nav: {"overview": "Overview", "goals": "Goals", "phases": "Phases & exercises", "meds": "Medications", "monitoring": "Monitoring", "diet": "Nutrition", "evidence": "Evidence"},

    review: "Clinical review", requirements: "Unresolved approval requirements: {n}", details: "Review details", criteria: "Entry, progression and regression criteria",
    tabs: { overview: "Overview", rehab: "Rehabilitation", safety: "Monitoring & safety", meds: "Medicines & nutrition", review: "Evidence & review" },
    safetyBar: "Safety & Doctor attention", attention: "Doctor attention", attentionNone: "No review decisions are pending.",
    phasePlan: "Phase plan", openPrescription: "Exercise prescriptions", allPhases: "All phases", phaseOf: "Phase {n}",
    patient: "Patient", patientRecord: "Patient record {id}", born: "born {date}",
    sex: { female: "female", male: "male", other: "other", unknown: "sex not recorded" },
    rail: { title: "Doctor review", status: "Plan status", attention: "Needs your attention", attentionNone: "Nothing is waiting for a decision.", jump: "Go to", resolve: "Decide", completeness: "Decisions recorded", languages: "Language versions", evidence: "Evidence · references", evidenceNone: "No evidence records", saved: "Saved", saving: "Saving…", unsaved: "Unsaved edits open", readiness: "Approval", ready: "Ready to approve", blocked: "Blocked by", unavailable: "Unavailable", open: "Open the review panel", close: "Close the review panel", blocksApproval: "blocks approval" },
    glance: { label: "Plan at a glance", goal: "Primary goal", goalListed: "Goal", phases: "Phases", duration: "Duration", monitoring: "Monitoring", concern: "Key safety concern", showAll: "Show all", showLess: "Show less" },
  },
  ru: {
    diagnosis: "Диагноз", editDiagnosis: "Изменить диагноз", nameRequired: "Введите название упражнения.", writePlan: "Написать план",
    acuteMissing: "Требуется проверка острого состояния. Клинические подробности недоступны; перед решением проверьте исходную запись.", reviewSummary: "Проверка врача: решений принято {decided}/{total} · примечаний {notes}", monitoring: "Наблюдение",
    nav: {"overview": "Обзор", "goals": "Цели", "phases": "Фазы и упражнения", "meds": "Лекарства", "monitoring": "Наблюдение", "diet": "Питание", "evidence": "Доказательства"},

    review: "Клиническая проверка", requirements: "Невыполненные условия утверждения: {n}", details: "Сведения о проверке", criteria: "Критерии начала, прогрессирования и регресса",
    tabs: { overview: "Обзор", rehab: "Реабилитация", safety: "Наблюдение и безопасность", meds: "Лекарства и питание", review: "Доказательства и проверка" },
    safetyBar: "Безопасность и внимание врача", attention: "Требует внимания врача", attentionNone: "Нет вопросов, ожидающих решения.",
    phasePlan: "План по фазам", openPrescription: "Назначения упражнений", allPhases: "Все фазы", phaseOf: "Фаза {n}",
    patient: "Пациент", patientRecord: "Карта пациента {id}", born: "дата рождения {date}",
    sex: { female: "женский", male: "мужской", other: "другой", unknown: "пол не указан" },
    rail: { title: "Проверка врача", status: "Статус плана", attention: "Требует вашего внимания", attentionNone: "Решений, ожидающих вас, нет.", jump: "Перейти", resolve: "Решить", completeness: "Зафиксировано решений", languages: "Языковые версии", evidence: "Доказательства · источники", evidenceNone: "Записей о доказательствах нет", saved: "Сохранено", saving: "Сохранение…", unsaved: "Есть несохранённые правки", readiness: "Утверждение", ready: "Готов к утверждению", blocked: "Блокируется", unavailable: "Недоступно", open: "Открыть панель проверки", close: "Закрыть панель проверки", blocksApproval: "блокирует утверждение" },
    glance: { label: "План кратко", goal: "Главная цель", goalListed: "Цель", phases: "Фазы", duration: "Длительность", monitoring: "Наблюдение", concern: "Ключевой риск", showAll: "Показать полностью", showLess: "Свернуть" },
  },
  uz: {
    diagnosis: "Tashxis", editDiagnosis: "Tashxisni tahrirlash", nameRequired: "Mashq nomini kiriting.", writePlan: "Rejani yozish",
    acuteMissing: "Oʻtkir holat xavfsizligini tekshirish talab etiladi. Klinik tafsilotlar mavjud emas; qaror qabul qilishdan oldin asl yozuvni tekshiring.", reviewSummary: "Shifokor tekshiruvi: qayd etilgan qarorlar {decided}/{total} · izohlar {notes}", monitoring: "Kuzatuv",
    nav: {"overview": "Umumiy koʻrinish", "goals": "Maqsadlar", "phases": "Bosqichlar va mashqlar", "meds": "Dorilar", "monitoring": "Kuzatuv", "diet": "Ovqatlanish", "evidence": "Dalillar"},

    review: "Klinik tekshiruv", requirements: "Tasdiqlash uchun bajarilmagan shartlar: {n}", details: "Tekshiruv tafsilotlari", criteria: "Boshlash, rivojlantirish va ortga qaytish mezonlari",
    tabs: { overview: "Umumiy koʻrinish", rehab: "Reabilitatsiya", safety: "Kuzatuv va xavfsizlik", meds: "Dorilar va ovqatlanish", review: "Dalillar va tekshiruv" },
    safetyBar: "Xavfsizlik va shifokor eʼtibori", attention: "Shifokor eʼtibori", attentionNone: "Qaror kutilayotgan savollar yoʻq.",
    phasePlan: "Bosqichlar rejasi", openPrescription: "Mashq tayinlovlari", allPhases: "Barcha bosqichlar", phaseOf: "{n}-bosqich",
    patient: "Bemor", patientRecord: "Bemor kartasi {id}", born: "tugʻilgan sana {date}",
    sex: { female: "ayol", male: "erkak", other: "boshqa", unknown: "jinsi koʻrsatilmagan" },
    rail: { title: "Shifokor tekshiruvi", status: "Reja holati", attention: "Eʼtiboringiz kerak", attentionNone: "Qaror kutayotgan savollar yoʻq.", jump: "Oʻtish", resolve: "Qaror qilish", completeness: "Qayd etilgan qarorlar", languages: "Til versiyalari", evidence: "Dalillar · manbalar", evidenceNone: "Dalil yozuvlari yoʻq", saved: "Saqlandi", saving: "Saqlanmoqda…", unsaved: "Saqlanmagan tahrirlar bor", readiness: "Tasdiqlash", ready: "Tasdiqlashga tayyor", blocked: "Toʻsiq", unavailable: "Mavjud emas", open: "Tekshiruv panelini ochish", close: "Tekshiruv panelini yopish", blocksApproval: "tasdiqlashni toʻsadi" },
    glance: { label: "Reja bir qarashda", goal: "Asosiy maqsad", goalListed: "Maqsad", phases: "Bosqichlar", duration: "Davomiyligi", monitoring: "Kuzatuv", concern: "Asosiy xavf", showAll: "Toʻliq koʻrsatish", showLess: "Yigʻish" },
  },
  "uz-Cyrl": {
    diagnosis: "Ташхис", editDiagnosis: "Ташхисни таҳрирлаш", nameRequired: "Машқ номини киритинг.", writePlan: "Режани ёзиш",
    acuteMissing: "Ўткир ҳолат хавфсизлигини текшириш талаб этилади. Клиник тафсилотлар мавжуд эмас; қарор қабул қилишдан олдин асл ёзувни текширинг.", reviewSummary: "Шифокор текшируви: қайд этилган қарорлар {decided}/{total} · изоҳлар {notes}", monitoring: "Кузатув",
    nav: {"overview": "Умумий кўриниш", "goals": "Мақсадлар", "phases": "Босқичлар ва машқлар", "meds": "Дорилар", "monitoring": "Кузатув", "diet": "Овқатланиш", "evidence": "Далиллар"},

    review: "Клиник текширув", requirements: "Тасдиқлаш учун бажарилмаган шартлар: {n}", details: "Текширув тафсилотлари", criteria: "Бошлаш, ривожлантириш ва ортга қайтиш мезонлари",
    tabs: { overview: "Умумий кўриниш", rehab: "Реабилитация", safety: "Кузатув ва хавфсизлик", meds: "Дорилар ва овқатланиш", review: "Далиллар ва текширув" },
    safetyBar: "Хавфсизлик ва шифокор эътибори", attention: "Шифокор эътибори", attentionNone: "Қарор кутилаётган саволлар йўқ.",
    phasePlan: "Босқичлар режаси", openPrescription: "Машқ тайинловлари", allPhases: "Барча босқичлар", phaseOf: "{n}-босқич",
    patient: "Бемор", patientRecord: "Бемор картаси {id}", born: "туғилган сана {date}",
    sex: { female: "аёл", male: "эркак", other: "бошқа", unknown: "жинси кўрсатилмаган" },
    rail: { title: "Шифокор текшируви", status: "Режа ҳолати", attention: "Эътиборингиз керак", attentionNone: "Қарор кутаётган саволлар йўқ.", jump: "Ўтиш", resolve: "Қарор қилиш", completeness: "Қайд этилган қарорлар", languages: "Тил версиялари", evidence: "Далиллар · манбалар", evidenceNone: "Далил ёзувлари йўқ", saved: "Сақланди", saving: "Сақланмоқда…", unsaved: "Сақланмаган таҳрирлар бор", readiness: "Тасдиқлаш", ready: "Тасдиқлашга тайёр", blocked: "Тўсиқ", unavailable: "Мавжуд эмас", open: "Текширув панелини очиш", close: "Текширув панелини ёпиш", blocksApproval: "тасдиқлашни тўсади" },
    glance: { label: "Режа бир қарашда", goal: "Асосий мақсад", goalListed: "Мақсад", phases: "Босқичлар", duration: "Давомийлиги", monitoring: "Кузатув", concern: "Асосий хавф", showAll: "Тўлиқ кўрсатиш", showLess: "Йиғиш" },
  },
};
