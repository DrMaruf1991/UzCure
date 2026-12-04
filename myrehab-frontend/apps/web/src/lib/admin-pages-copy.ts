import type { LanguageCode } from "@/lib/i18n";

/**
 * The system and clinic administrator screens (Overview, Dashboard, Clinics,
 * Users, Doctors, Clinic admins, Analytics, Audit log, Clinic dashboard and
 * reports): only the words that are new with their redesign. Everything the
 * screens already said keeps its corpus key.
 *
 * `{value}`, `{total}`, `{count}`, `{shown}` are filled with `fill()`.
 */
export type AdminPagesCopy = {
  adminNavTitle: string;
  adminNavDescription: string;
  navClinics: string;
  navUsers: string;
  navDoctors: string;
  navClinicAdmins: string;
  navAnalytics: string;
  navAudit: string;
  verificationTitle: string;
  verificationDescription: string;
  rolesTitle: string;
  rolesDescription: string;
  valueOfTotal: string;
  reviewPending: string;
  pendingCount: string;
  total: string;
  assignmentTitle: string;
  assignmentDescription: string;
  clinicVerificationDescription: string;
  byWeek: string;
  weeklyChart: string;
  clinicSearch: string;
  statusFilter: string;
  shownOf: string;
  doctorSearch: string;
  verificationFilter: string;
  allDoctors: string;
  adminSearch: string;
  contact: string;
  eventDetails: string;
};

export const adminPagesCopy: Record<LanguageCode, AdminPagesCopy> = {
  en: {
    adminNavTitle: "Administration",
    adminNavDescription: "Where each part of the platform is managed",
    navClinics: "Organizations, their staff and status",
    navUsers: "Accounts, roles and access",
    navDoctors: "Licence verification and specialties",
    navClinicAdmins: "Who runs each clinic",
    navAnalytics: "Weekly growth and doctor rewards",
    navAudit: "Administrative actions and sign-ins",
    verificationTitle: "Doctor verification",
    verificationDescription: "Verified and pending doctors among all doctors",
    rolesTitle: "Accounts by role",
    rolesDescription: "Each role's share of all accounts",
    valueOfTotal: "{value} of {total}",
    reviewPending: "Review pending doctors",
    pendingCount: "{count} pending",
    total: "Total",
    assignmentTitle: "Patient assignment",
    assignmentDescription: "Patients without a doctor among all patients",
    clinicVerificationDescription: "Unverified doctors among all doctors",
    byWeek: "By week",
    weeklyChart: "Weekly chart",
    clinicSearch: "Search by clinic or city",
    statusFilter: "Clinic status",
    shownOf: "Shown: {shown} of {total}",
    doctorSearch: "Search by name or phone",
    verificationFilter: "Verification",
    allDoctors: "All doctors",
    adminSearch: "Search by name, phone or clinic",
    contact: "Contact and configuration",
    eventDetails: "Event details",
  },
  uz: {
    adminNavTitle: "Boshqaruv boʻlimlari",
    adminNavDescription: "Platformaning har bir qismi qayerda boshqariladi",
    navClinics: "Tashkilotlar, ularning xodimlari va holati",
    navUsers: "Hisoblar, rollar va kirish huquqi",
    navDoctors: "Litsenziyani tasdiqlash va mutaxassisliklar",
    navClinicAdmins: "Har bir klinikani kim boshqaradi",
    navAnalytics: "Haftalik oʻsish va shifokor mukofotlari",
    navAudit: "Maʼmuriy amallar va tizimga kirishlar",
    verificationTitle: "Shifokorlarni tasdiqlash",
    verificationDescription: "Barcha shifokorlar orasida tasdiqlangan va kutilayotganlar",
    rolesTitle: "Rollar boʻyicha hisoblar",
    rolesDescription: "Har bir rolning barcha hisoblardagi ulushi",
    valueOfTotal: "{total} tadan {value}",
    reviewPending: "Kutilayotgan shifokorlarni koʻrib chiqish",
    pendingCount: "{count} ta kutilmoqda",
    total: "Jami",
    assignmentTitle: "Bemorlarni biriktirish",
    assignmentDescription: "Barcha bemorlar orasida shifokorga biriktirilmaganlar",
    clinicVerificationDescription: "Barcha shifokorlar orasida tasdiqlanmaganlar",
    byWeek: "Haftalar boʻyicha",
    weeklyChart: "Haftalik diagramma",
    clinicSearch: "Klinika yoki shahar boʻyicha qidirish",
    statusFilter: "Klinika holati",
    shownOf: "Koʻrsatilgan: {shown} / {total}",
    doctorSearch: "Ism yoki telefon boʻyicha qidirish",
    verificationFilter: "Tasdiqlash",
    allDoctors: "Barcha shifokorlar",
    adminSearch: "Ism, telefon yoki klinika boʻyicha qidirish",
    contact: "Aloqa va sozlamalar",
    eventDetails: "Hodisa tafsilotlari",
  },
  ru: {
    adminNavTitle: "Разделы администрирования",
    adminNavDescription: "Где управляется каждая часть платформы",
    navClinics: "Организации, их сотрудники и статус",
    navUsers: "Учётные записи, роли и доступ",
    navDoctors: "Проверка лицензий и специальности",
    navClinicAdmins: "Кто управляет каждой клиникой",
    navAnalytics: "Рост по неделям и вознаграждения врачей",
    navAudit: "Административные действия и входы",
    verificationTitle: "Проверка врачей",
    verificationDescription: "Проверенные и ожидающие среди всех врачей",
    rolesTitle: "Учётные записи по ролям",
    rolesDescription: "Доля каждой роли среди всех учётных записей",
    valueOfTotal: "{value} из {total}",
    reviewPending: "Проверить ожидающих врачей",
    pendingCount: "Ожидают: {count}",
    total: "Всего",
    assignmentTitle: "Назначение пациентов",
    assignmentDescription: "Пациенты без врача среди всех пациентов",
    clinicVerificationDescription: "Непроверенные врачи среди всех врачей",
    byWeek: "По неделям",
    weeklyChart: "Диаграмма по неделям",
    clinicSearch: "Поиск по клинике или городу",
    statusFilter: "Статус клиники",
    shownOf: "Показано: {shown} из {total}",
    doctorSearch: "Поиск по имени или телефону",
    verificationFilter: "Проверка",
    allDoctors: "Все врачи",
    adminSearch: "Поиск по имени, телефону или клинике",
    contact: "Контакты и настройки",
    eventDetails: "Сведения о событии",
  },
  "uz-Cyrl": {
    adminNavTitle: "Бошқарув бўлимлари",
    adminNavDescription: "Платформанинг ҳар бир қисми қаерда бошқарилади",
    navClinics: "Ташкилотлар, уларнинг ходимлари ва ҳолати",
    navUsers: "Ҳисоблар, роллар ва кириш ҳуқуқи",
    navDoctors: "Лицензияни тасдиқлаш ва мутахассисликлар",
    navClinicAdmins: "Ҳар бир клиникани ким бошқаради",
    navAnalytics: "Ҳафталик ўсиш ва шифокор мукофотлари",
    navAudit: "Маъмурий амаллар ва тизимга киришлар",
    verificationTitle: "Шифокорларни тасдиқлаш",
    verificationDescription: "Барча шифокорлар орасида тасдиқланган ва кутилаётганлар",
    rolesTitle: "Роллар бўйича ҳисоблар",
    rolesDescription: "Ҳар бир ролнинг барча ҳисоблардаги улуши",
    valueOfTotal: "{total} тадан {value}",
    reviewPending: "Кутилаётган шифокорларни кўриб чиқиш",
    pendingCount: "{count} та кутилмоқда",
    total: "Жами",
    assignmentTitle: "Беморларни бириктириш",
    assignmentDescription: "Барча беморлар орасида шифокорга бириктирилмаганлар",
    clinicVerificationDescription: "Барча шифокорлар орасида тасдиқланмаганлар",
    byWeek: "Ҳафталар бўйича",
    weeklyChart: "Ҳафталик диаграмма",
    clinicSearch: "Клиника ёки шаҳар бўйича қидириш",
    statusFilter: "Клиника ҳолати",
    shownOf: "Кўрсатилган: {shown} / {total}",
    doctorSearch: "Исм ёки телефон бўйича қидириш",
    verificationFilter: "Тасдиқлаш",
    allDoctors: "Барча шифокорлар",
    adminSearch: "Исм, телефон ёки клиника бўйича қидириш",
    contact: "Алоқа ва созламалар",
    eventDetails: "Ҳодиса тафсилотлари",
  },
};
