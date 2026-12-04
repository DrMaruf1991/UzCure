import type { LanguageCode } from "@/lib/i18n";

/**
 * The workspace shell's own words — menu groups, breadcrumbs, quick search,
 * notifications and the account menu — in all four languages.
 *
 * A local table rather than corpus keys: these are chrome the React app words
 * itself, and a table keyed by LanguageCode makes a missing translation a type
 * error instead of an English string reaching a Russian reader.
 */
type ShellCopy = {
  navGroups: { main: string; clinical: string; other: string };
  collapse: string;
  expand: string;
  breadcrumbAria: string;
  home: string;
  searchPlaceholder: string;
  /** Roles whose quick search covers pages only (no patient roster). */
  searchPagesPlaceholder: string;
  searchLabel: string;
  /** The header's search field, where the full placeholder does not fit. */
  searchShort: string;
  paletteTitle: string;
  palettePages: string;
  palettePatients: string;
  paletteEmpty: string;
  palettePatientsLoading: string;
  palettePatientsFailed: string;
  paletteHint: string;
  notifications: string;
  unread: string;
  notificationsEmpty: string;
  notificationsFailed: string;
  notificationsAll: string;
  /** The footer link of a role's bell that opens its alerts page. */
  notificationsSeeAll: string;
  /** A clinic administrator's bell: a doctor's pending join request. */
  joinRequest: string;
  account: string;
  accountSettings: string;
};

export const shellCopy: Record<LanguageCode, ShellCopy> = {
  en: {
    navGroups: { main: "Main", clinical: "Clinical work", other: "Other" },
    collapse: "Collapse menu",
    expand: "Expand menu",
    breadcrumbAria: "Breadcrumb",
    home: "Home",
    searchPlaceholder: "Search patients or pages…",
    searchPagesPlaceholder: "Search pages…",
    searchLabel: "Search",
    searchShort: "Search…",
    paletteTitle: "Quick search",
    palettePages: "Pages",
    palettePatients: "Patients",
    paletteEmpty: "Nothing matches “{q}”.",
    palettePatientsLoading: "Loading patients…",
    palettePatientsFailed: "Patients could not be loaded, so only pages are searched.",
    paletteHint: "↑↓ move · Enter open · Esc close",
    notifications: "Notifications",
    unread: "{n} unread",
    notificationsEmpty: "No notifications yet.",
    notificationsFailed: "Notifications could not be loaded. This does not mean there are none.",
    notificationsAll: "Open inbox",
    notificationsSeeAll: "See all",
    joinRequest: "Asks to join the clinic",
    account: "Account",
    accountSettings: "Account settings",
  },
  uz: {
    navGroups: { main: "Asosiy", clinical: "Klinik ish", other: "Boshqa" },
    collapse: "Menyuni yigʻish",
    expand: "Menyuni yoyish",
    breadcrumbAria: "Navigatsiya yoʻli",
    home: "Bosh sahifa",
    searchPlaceholder: "Bemor yoki sahifani qidiring…",
    searchPagesPlaceholder: "Sahifani qidiring…",
    searchLabel: "Qidiruv",
    searchShort: "Qidirish…",
    paletteTitle: "Tezkor qidiruv",
    palettePages: "Sahifalar",
    palettePatients: "Bemorlar",
    paletteEmpty: "“{q}” boʻyicha hech narsa topilmadi.",
    palettePatientsLoading: "Bemorlar yuklanmoqda…",
    palettePatientsFailed: "Bemorlar yuklanmadi, shuning uchun faqat sahifalar qidirilmoqda.",
    paletteHint: "↑↓ tanlash · Enter ochish · Esc yopish",
    notifications: "Bildirishnomalar",
    unread: "{n} ta oʻqilmagan",
    notificationsEmpty: "Hozircha bildirishnoma yoʻq.",
    notificationsFailed: "Bildirishnomalar yuklanmadi. Bu ular yoʻq degani emas.",
    notificationsAll: "Barchasini koʻrish",
    notificationsSeeAll: "Barchasini koʻrish",
    joinRequest: "Klinikaga qoʻshilishni soʻramoqda",
    account: "Hisob",
    accountSettings: "Hisob sozlamalari",
  },
  ru: {
    navGroups: { main: "Основное", clinical: "Клиническая работа", other: "Прочее" },
    collapse: "Свернуть меню",
    expand: "Развернуть меню",
    breadcrumbAria: "Навигационная цепочка",
    home: "Главная",
    searchPlaceholder: "Поиск пациентов или страниц…",
    searchPagesPlaceholder: "Поиск страниц…",
    searchLabel: "Поиск",
    searchShort: "Поиск…",
    paletteTitle: "Быстрый поиск",
    palettePages: "Страницы",
    palettePatients: "Пациенты",
    paletteEmpty: "По запросу «{q}» ничего не найдено.",
    palettePatientsLoading: "Загрузка пациентов…",
    palettePatientsFailed: "Пациенты не загрузились, поэтому поиск идёт только по страницам.",
    paletteHint: "↑↓ выбор · Enter открыть · Esc закрыть",
    notifications: "Уведомления",
    unread: "Непрочитанных: {n}",
    notificationsEmpty: "Уведомлений пока нет.",
    notificationsFailed: "Не удалось загрузить уведомления. Это не значит, что их нет.",
    notificationsAll: "Открыть входящие",
    notificationsSeeAll: "Смотреть все",
    joinRequest: "Просит присоединиться к клинике",
    account: "Аккаунт",
    accountSettings: "Настройки аккаунта",
  },
  "uz-Cyrl": {
    navGroups: { main: "Асосий", clinical: "Клиник иш", other: "Бошқа" },
    collapse: "Менюни йиғиш",
    expand: "Менюни ёйиш",
    breadcrumbAria: "Навигация йўли",
    home: "Бош саҳифа",
    searchPlaceholder: "Бемор ёки саҳифани қидиринг…",
    searchPagesPlaceholder: "Саҳифани қидиринг…",
    searchLabel: "Қидирув",
    searchShort: "Қидириш…",
    paletteTitle: "Тезкор қидирув",
    palettePages: "Саҳифалар",
    palettePatients: "Беморлар",
    paletteEmpty: "“{q}” бўйича ҳеч нарса топилмади.",
    palettePatientsLoading: "Беморлар юкланмоқда…",
    palettePatientsFailed: "Беморлар юкланмади, шунинг учун фақат саҳифалар қидирилмоқда.",
    paletteHint: "↑↓ танлаш · Enter очиш · Esc ёпиш",
    notifications: "Билдиришномалар",
    unread: "{n} та ўқилмаган",
    notificationsEmpty: "Ҳозирча билдиришнома йўқ.",
    notificationsFailed: "Билдиришномалар юкланмади. Бу улар йўқ дегани эмас.",
    notificationsAll: "Барчасини кўриш",
    notificationsSeeAll: "Барчасини кўриш",
    joinRequest: "Клиникага қўшилишни сўрамоқда",
    account: "Ҳисоб",
    accountSettings: "Ҳисоб созламалари",
  },
};
