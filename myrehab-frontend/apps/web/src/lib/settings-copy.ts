import type { LanguageCode } from "@/lib/i18n";

/**
 * The tabbed Settings page (components/uz/settings/*): tab names, their
 * one-line descriptions, and the words of the controls that are new on this
 * page. Everything the page already said keeps its corpus key.
 */
export type SettingsCopy = {
  sectionsLabel: string;
  tabProfile: string;
  tabProfileHint: string;
  tabClinic: string;
  tabClinicHint: string;
  tabNotifications: string;
  tabNotificationsHint: string;
  tabAppearance: string;
  tabAppearanceHint: string;
  tabSecurity: string;
  tabSecurityHint: string;
  personalTitle: string;
  personalDescription: string;
  fullName: string;
  phone: string;
  role: string;
  profileStatus: string;
  verificationTitle: string;
  verificationDescription: string;
  currentClinicTitle: string;
  currentClinicDescription: string;
  channelsTitle: string;
  channelsDescription: string;
  scheduleTitle: string;
  scheduleDescription: string;
  languageTitle: string;
  languageDescription: string;
  themeTitle: string;
  themeDescription: string;
  themeLight: string;
  themeDark: string;
  themeSystem: string;
  textSizeTitle: string;
  textSizeDescription: string;
  textNormal: string;
  textLarge: string;
  textXLarge: string;
  deviceOnly: string;
  passwordTitle: string;
  passwordDescription: string;
  passwordAction: string;
  sessionsDescription: string;
  readOnly: string;
};

export const settingsCopy: Record<LanguageCode, SettingsCopy> = {
  en: {
    sectionsLabel: "Settings sections",
    tabProfile: "Profile",
    tabProfileHint: "Name, phone and account status",
    tabClinic: "Clinic",
    tabClinicHint: "Memberships and invitations",
    tabNotifications: "Notifications",
    tabNotificationsHint: "Channels, quiet hours, digests",
    tabAppearance: "Appearance",
    tabAppearanceHint: "Language, theme, text size",
    tabSecurity: "Security",
    tabSecurityHint: "Password and signed-in devices",
    personalTitle: "Personal details",
    personalDescription: "As recorded on your account.",
    fullName: "Full name",
    phone: "Phone",
    role: "Role",
    profileStatus: "Profile",
    verificationTitle: "Verification and access",
    verificationDescription: "Set by your clinic administrator.",
    currentClinicTitle: "Current clinic",
    currentClinicDescription: "The clinic whose workspace you are signed in to.",
    channelsTitle: "Channels",
    channelsDescription: "Where clinical messages and reminders reach you.",
    scheduleTitle: "Quiet hours and digests",
    scheduleDescription: "When nothing but critical alerts may arrive, and when digests are sent.",
    languageTitle: "Language",
    languageDescription: "The language of the whole workspace.",
    themeTitle: "Theme",
    themeDescription: "System follows your device's light or dark setting.",
    themeLight: "Light",
    themeDark: "Dark",
    themeSystem: "System",
    textSizeTitle: "Text size",
    textSizeDescription: "Enlarges the whole workspace without browser zoom.",
    textNormal: "Normal",
    textLarge: "Large",
    textXLarge: "Extra large",
    deviceOnly: "Saved on this device only.",
    passwordTitle: "Password",
    passwordDescription: "Changing it signs you out of every device.",
    passwordAction: "Change password",
    sessionsDescription: "Devices where your account is signed in now.",
    readOnly: "View only",
  },
  uz: {
    sectionsLabel: "Sozlamalar boʻlimlari",
    tabProfile: "Profil",
    tabProfileHint: "Ism, telefon va hisob holati",
    tabClinic: "Klinika",
    tabClinicHint: "Aʼzolik va takliflar",
    tabNotifications: "Bildirishnomalar",
    tabNotificationsHint: "Kanallar, tinch vaqt, dayjestlar",
    tabAppearance: "Koʻrinish",
    tabAppearanceHint: "Til, mavzu, matn oʻlchami",
    tabSecurity: "Xavfsizlik",
    tabSecurityHint: "Parol va kirilgan qurilmalar",
    personalTitle: "Shaxsiy maʼlumotlar",
    personalDescription: "Hisobingizda qayd etilganidek.",
    fullName: "Toʻliq ism",
    phone: "Telefon",
    role: "Rol",
    profileStatus: "Profil",
    verificationTitle: "Tasdiqlash va kirish",
    verificationDescription: "Klinika administratori belgilaydi.",
    currentClinicTitle: "Joriy klinika",
    currentClinicDescription: "Hozir ish maydoniga kirgan klinikangiz.",
    channelsTitle: "Kanallar",
    channelsDescription: "Klinik xabarlar va eslatmalar qayerga keladi.",
    scheduleTitle: "Tinch vaqt va dayjestlar",
    scheduleDescription: "Faqat kritik ogohlantirishlar keladigan vaqt va dayjest yuboriladigan vaqt.",
    languageTitle: "Til",
    languageDescription: "Butun ish maydonining tili.",
    themeTitle: "Mavzu",
    themeDescription: "Tizim — qurilmangizdagi yorugʻ yoki qorongʻi sozlamaga ergashadi.",
    themeLight: "Yorugʻ",
    themeDark: "Qorongʻi",
    themeSystem: "Tizim",
    textSizeTitle: "Matn oʻlchami",
    textSizeDescription: "Brauzerni kattalashtirmasdan butun ish maydonini kattalashtiradi.",
    textNormal: "Oddiy",
    textLarge: "Katta",
    textXLarge: "Juda katta",
    deviceOnly: "Faqat shu qurilmada saqlanadi.",
    passwordTitle: "Parol",
    passwordDescription: "Oʻzgartirilsa, barcha qurilmalardan chiqiladi.",
    passwordAction: "Parolni oʻzgartirish",
    sessionsDescription: "Hisobingiz hozir ochiq turgan qurilmalar.",
    readOnly: "Faqat koʻrish",
  },
  ru: {
    sectionsLabel: "Разделы настроек",
    tabProfile: "Профиль",
    tabProfileHint: "Имя, телефон и статус учётной записи",
    tabClinic: "Клиника",
    tabClinicHint: "Членство и приглашения",
    tabNotifications: "Уведомления",
    tabNotificationsHint: "Каналы, тихие часы, дайджесты",
    tabAppearance: "Внешний вид",
    tabAppearanceHint: "Язык, тема, размер текста",
    tabSecurity: "Безопасность",
    tabSecurityHint: "Пароль и устройства со входом",
    personalTitle: "Личные данные",
    personalDescription: "Как указано в вашей учётной записи.",
    fullName: "Полное имя",
    phone: "Телефон",
    role: "Роль",
    profileStatus: "Профиль",
    verificationTitle: "Подтверждение и доступ",
    verificationDescription: "Устанавливает администратор клиники.",
    currentClinicTitle: "Текущая клиника",
    currentClinicDescription: "Клиника, в рабочее пространство которой вы вошли.",
    channelsTitle: "Каналы",
    channelsDescription: "Куда приходят клинические сообщения и напоминания.",
    scheduleTitle: "Тихие часы и дайджесты",
    scheduleDescription: "Когда приходят только критические оповещения и когда отправляются дайджесты.",
    languageTitle: "Язык",
    languageDescription: "Язык всего рабочего пространства.",
    themeTitle: "Тема",
    themeDescription: "Системная — следует светлой или тёмной настройке устройства.",
    themeLight: "Светлая",
    themeDark: "Тёмная",
    themeSystem: "Системная",
    textSizeTitle: "Размер текста",
    textSizeDescription: "Увеличивает всё рабочее пространство без масштабирования браузера.",
    textNormal: "Обычный",
    textLarge: "Крупный",
    textXLarge: "Очень крупный",
    deviceOnly: "Сохраняется только на этом устройстве.",
    passwordTitle: "Пароль",
    passwordDescription: "После смены вы выйдете на всех устройствах.",
    passwordAction: "Сменить пароль",
    sessionsDescription: "Устройства, на которых сейчас выполнен вход.",
    readOnly: "Только просмотр",
  },
  "uz-Cyrl": {
    sectionsLabel: "Созламалар бўлимлари",
    tabProfile: "Профил",
    tabProfileHint: "Исм, телефон ва ҳисоб ҳолати",
    tabClinic: "Клиника",
    tabClinicHint: "Аъзолик ва таклифлар",
    tabNotifications: "Билдиришномалар",
    tabNotificationsHint: "Каналлар, тинч вақт, дайжестлар",
    tabAppearance: "Кўриниш",
    tabAppearanceHint: "Тил, мавзу, матн ўлчами",
    tabSecurity: "Хавфсизлик",
    tabSecurityHint: "Парол ва кирилган қурилмалар",
    personalTitle: "Шахсий маълумотлар",
    personalDescription: "Ҳисобингизда қайд этилганидек.",
    fullName: "Тўлиқ исм",
    phone: "Телефон",
    role: "Рол",
    profileStatus: "Профил",
    verificationTitle: "Тасдиқлаш ва кириш",
    verificationDescription: "Клиника администратори белгилайди.",
    currentClinicTitle: "Жорий клиника",
    currentClinicDescription: "Ҳозир иш майдонига кирган клиникангиз.",
    channelsTitle: "Каналлар",
    channelsDescription: "Клиник хабарлар ва эслатмалар қаерга келади.",
    scheduleTitle: "Тинч вақт ва дайжестлар",
    scheduleDescription: "Фақат критик огоҳлантиришлар келадиган вақт ва дайжест юбориладиган вақт.",
    languageTitle: "Тил",
    languageDescription: "Бутун иш майдонининг тили.",
    themeTitle: "Мавзу",
    themeDescription: "Тизим — қурилмангиздаги ёруғ ёки қоронғи созламага эргашади.",
    themeLight: "Ёруғ",
    themeDark: "Қоронғи",
    themeSystem: "Тизим",
    textSizeTitle: "Матн ўлчами",
    textSizeDescription: "Браузерни катталаштирмасдан бутун иш майдонини катталаштиради.",
    textNormal: "Оддий",
    textLarge: "Катта",
    textXLarge: "Жуда катта",
    deviceOnly: "Фақат шу қурилмада сақланади.",
    passwordTitle: "Парол",
    passwordDescription: "Ўзгартирилса, барча қурилмалардан чиқилади.",
    passwordAction: "Паролни ўзгартириш",
    sessionsDescription: "Ҳисобингиз ҳозир очиқ турган қурилмалар.",
    readOnly: "Фақат кўриш",
  },
};
