import type { LanguageCode } from "@/lib/i18n";
import { counter, type CountFn } from "@/lib/i18n/counted";

/**
 * The clinical plan composer's intake screen (doctor-plans-gate.tsx and the
 * uz/composer-* parts): the words the redesigned workbench added. Everything
 * the screen already said keeps its own corpus key or its entry in the gate's
 * copy table.
 */
export type ComposerCopy = {
  /** Accessible name of the patient list under the patient field. */
  patientList: string;
  /** The list has nothing for what was typed. */
  noPatientMatch: string;
  /** The patient field's clear button. */
  clearPatient: string;
  /** One line under the patient list: how to use it from the keyboard. */
  keyboardHint: string;
  /** Empty roster: the title of the state. */
  emptyRosterTitle: string;
  /** Empty roster: the way to the patient list. */
  openPatients: string;
  /** Registration dialog: what the action will do, said before it does it. */
  registerBody: string;
  /** An attached document that is still being read. */
  uploading: string;
  /** How much text a document gave, e.g. "1,240 characters read". */
  extracted: CountFn;
  /** The attachments row's own name, one word: it shares the line with the four buttons. */
  attach: string;
  /** Under the attached files: where their text went. (The corpus sentence
      said files upload on Generate; they upload the moment they are chosen.) */
  extractedNote: string;
  /** Short name of the readiness panel's steps list. */
  stepsLabel: string;
  /** Previous plans panel, when loading failed. */
  historyFailedTitle: string;
  /** The rail's first card: its title. */
  readinessTitle: string;
  /** The rail's status badge when the case can be generated. */
  statusReady: string;
  /** The rail's status badge when the record carries an acute signal. */
  statusAcute: string;
  /** The readiness sentence while a required step is still open. */
  readinessNeeds: string;
  /** Under Generate before a patient is chosen (the patient's name goes there once bound). */
  noPatientYet: string;
  /** The attachments bar before a patient is chosen: why its buttons are off. */
  attachNeedsPatient: string;
  /** The record line's overflow control, inside the group named "From the
      patient record" — so it never repeats that phrase: "Show 3 more". */
  recordMore: string;
  /** The readiness meter's caption: "1 of 2 required steps done". */
  requiredDone: CountFn;
  /** The patient card's sub-line before a patient is chosen. */
  patientCardHint: string;
};

export const composerCopy: Record<LanguageCode, ComposerCopy> = {
  en: {
    patientList: "Your patients",
    noPatientMatch: "No patient on your list matches this search.",
    clearPatient: "Clear the patient",
    keyboardHint: "↑ ↓ to move · Enter to choose · Esc to close",
    emptyRosterTitle: "No patients on your list yet",
    openPatients: "Open patients",
    registerBody: "Creates the patient's record in this clinic and assigns them to you, so you can write their case here.",
    uploading: "Reading the document…",
    extracted: counter("en", { one: "{n} character read", other: "{n} characters read" }),
    attach: "Attach",
    extractedNote: "Each document is sent with the case as its own source. Open it below to read the extracted text before generating.",
    stepsLabel: "Steps before generating",
    historyFailedTitle: "Previous plans did not load",
    readinessTitle: "Readiness",
    statusReady: "Ready",
    statusAcute: "Acute signal",
    readinessNeeds: "Complete the required steps to generate",
    noPatientYet: "No patient chosen yet",
    attachNeedsPatient: "Choose a patient to attach documents",
    recordMore: "Show {count} more",
    requiredDone: counter("en", { one: "{done} of {n} required step done", other: "{done} of {n} required steps done" }),
    patientCardHint: "Search your list by name or ID, or register a new patient.",
  },
  uz: {
    patientList: "Bemorlaringiz",
    noPatientMatch: "Roʻyxatingizda bu qidiruvga mos bemor yoʻq.",
    clearPatient: "Bemorni tozalash",
    keyboardHint: "↑ ↓ — tanlash · Enter — belgilash · Esc — yopish",
    emptyRosterTitle: "Roʻyxatingizda hali bemor yoʻq",
    openPatients: "Bemorlarni ochish",
    registerBody: "Bemor yozuvi shu klinikada yaratiladi va sizga biriktiriladi, shunda uning holatini shu yerda yozishingiz mumkin.",
    uploading: "Hujjat oʻqilmoqda…",
    extracted: counter("uz", { one: "{n} belgi oʻqildi", other: "{n} belgi oʻqildi" }),
    attach: "Biriktirish",
    extractedNote: "Har bir hujjat holat bilan birga alohida manba sifatida yuboriladi. Yaratishdan oldin olingan matnni oʻqish uchun uni quyida oching.",
    stepsLabel: "Yaratishdan oldingi qadamlar",
    historyFailedTitle: "Oldingi rejalar yuklanmadi",
    readinessTitle: "Tayyorlik",
    statusReady: "Tayyor",
    statusAcute: "Oʻtkir signal",
    readinessNeeds: "Yaratish uchun majburiy qadamlarni bajaring",
    noPatientYet: "Bemor hali tanlanmagan",
    attachNeedsPatient: "Hujjat biriktirish uchun bemorni tanlang",
    recordMore: "Yana {count} tasini koʻrsatish",
    requiredDone: counter("uz", { one: "{n} ta majburiy qadamdan {done} tasi bajarildi", other: "{n} ta majburiy qadamdan {done} tasi bajarildi" }),
    patientCardHint: "Roʻyxatingizdan ism yoki ID boʻyicha qidiring yoki yangi bemor qoʻshing.",
  },
  ru: {
    patientList: "Ваши пациенты",
    noPatientMatch: "В вашем списке нет пациента, подходящего под этот поиск.",
    clearPatient: "Очистить пациента",
    keyboardHint: "↑ ↓ — перемещение · Enter — выбрать · Esc — закрыть",
    emptyRosterTitle: "В вашем списке пока нет пациентов",
    openPatients: "Открыть пациентов",
    registerBody: "Создаёт запись пациента в этой клинике и назначает его вам, чтобы вы могли написать его случай здесь.",
    uploading: "Документ читается…",
    extracted: counter("ru", { one: "Прочитано символов: {n}", few: "Прочитано символов: {n}", many: "Прочитано символов: {n}", other: "Прочитано символов: {n}" }),
    attach: "Прикрепить",
    extractedNote: "Каждый документ отправляется вместе со случаем как отдельный источник. Откройте его ниже, чтобы прочитать извлечённый текст перед созданием.",
    stepsLabel: "Шаги перед созданием",
    historyFailedTitle: "Предыдущие планы не загрузились",
    readinessTitle: "Готовность",
    statusReady: "Готово",
    statusAcute: "Острый сигнал",
    readinessNeeds: "Выполните обязательные шаги, чтобы создать план",
    noPatientYet: "Пациент ещё не выбран",
    attachNeedsPatient: "Выберите пациента, чтобы прикрепить документы",
    recordMore: "Показать ещё {count}",
    requiredDone: counter("ru", { one: "Выполнено обязательных шагов: {done} из {n}", few: "Выполнено обязательных шагов: {done} из {n}", many: "Выполнено обязательных шагов: {done} из {n}", other: "Выполнено обязательных шагов: {done} из {n}" }),
    patientCardHint: "Найдите пациента в списке по имени или ID либо зарегистрируйте нового.",
  },
  "uz-Cyrl": {
    patientList: "Беморларингиз",
    noPatientMatch: "Рўйхатингизда бу қидирувга мос бемор йўқ.",
    clearPatient: "Беморни тозалаш",
    keyboardHint: "↑ ↓ — танлаш · Enter — белгилаш · Esc — ёпиш",
    emptyRosterTitle: "Рўйхатингизда ҳали бемор йўқ",
    openPatients: "Беморларни очиш",
    registerBody: "Бемор ёзуви шу клиникада яратилади ва сизга бириктирилади, шунда унинг ҳолатини шу ерда ёзишингиз мумкин.",
    uploading: "Ҳужжат ўқилмоқда…",
    extracted: counter("uz-Cyrl", { one: "{n} белги ўқилди", other: "{n} белги ўқилди" }),
    attach: "Бириктириш",
    extractedNote: "Ҳар бир ҳужжат ҳолат билан бирга алоҳида манба сифатида юборилади. Яратишдан олдин олинган матнни ўқиш учун уни қуйида очинг.",
    stepsLabel: "Яратишдан олдинги қадамлар",
    historyFailedTitle: "Олдинги режалар юкланмади",
    readinessTitle: "Тайёрлик",
    statusReady: "Тайёр",
    statusAcute: "Ўткир сигнал",
    readinessNeeds: "Яратиш учун мажбурий қадамларни бажаринг",
    noPatientYet: "Бемор ҳали танланмаган",
    attachNeedsPatient: "Ҳужжат бириктириш учун беморни танланг",
    recordMore: "Яна {count} тасини кўрсатиш",
    requiredDone: counter("uz-Cyrl", { one: "{n} та мажбурий қадамдан {done} таси бажарилди", other: "{n} та мажбурий қадамдан {done} таси бажарилди" }),
    patientCardHint: "Рўйхатингиздан исм ёки ID бўйича қидиринг ёки янги бемор қўшинг.",
  },
};
