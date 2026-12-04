import type { LanguageCode } from "@/lib/i18n";

/**
 * The messenger (doctor Inbox → Conversations, patient Messages): the words
 * the chat layout adds. The thread's own sentences — sent, read, failed —
 * keep their corpus keys (convo*).
 */
export type MessengerCopy = {
  viewConversations: string;
  viewAlerts: string;
  viewsLabel: string;
  conversations: string;
  searchPlaceholder: string;
  filterAll: string;
  filterUnread: string;
  filterLabel: string;
  noMatchesTitle: string;
  noUnreadTitle: string;
  selectTitle: string;
  selectDescription: string;
  emptyThreadTitle: string;
  emptyThreadDescription: string;
  today: string;
  yesterday: string;
  back: string;
  refresh: string;
  patientId: string;
  attachment: string;
  sendHint: string;
  /** Kebab menu of the open conversation. */
  moreActions: string;
  createPlan: string;
  /** Floating button when the reader has scrolled up from the newest message. */
  jumpToLatest: string;
  /** An attachment's type under its name; {ext} is the upper-case extension. */
  fileImage: string;
  fileDocument: string;
  fileOther: string;
  fileUnknown: string;
  /** Doctor thread pane when the conversation list is empty. */
  inboxEmptyTitle: string;
  inboxEmptyDescription: string;
  openFirstUnread: string;
  clearSearch: string;
};

export const messengerCopy: Record<LanguageCode, MessengerCopy> = {
  en: {
    viewConversations: "Conversations",
    viewAlerts: "Alerts and plans",
    viewsLabel: "Inbox views",
    conversations: "Conversations",
    searchPlaceholder: "Search conversations",
    filterAll: "All",
    filterUnread: "Unread",
    filterLabel: "Show",
    noMatchesTitle: "No conversation matches your search.",
    noUnreadTitle: "Every message has been read.",
    selectTitle: "Choose a conversation",
    selectDescription: "Pick a patient on the left to read the thread and reply.",
    emptyThreadTitle: "No messages yet",
    emptyThreadDescription: "Write the first message below.",
    today: "Today",
    yesterday: "Yesterday",
    back: "Back to conversations",
    refresh: "Check for new messages",
    patientId: "Patient ID {id}",
    attachment: "Attachment",
    sendHint: "Enter for a new line · Ctrl+Enter sends",
    moreActions: "More actions",
    createPlan: "Create a rehabilitation plan",
    jumpToLatest: "Jump to latest messages",
    fileImage: "{ext} image",
    fileDocument: "{ext} document",
    fileOther: "{ext} file",
    fileUnknown: "File",
    inboxEmptyTitle: "Conversations will appear here",
    inboxEmptyDescription: "A conversation opens for each patient assigned to you.",
    openFirstUnread: "Open first unread",
    clearSearch: "Clear search",
  },
  uz: {
    viewConversations: "Suhbatlar",
    viewAlerts: "Ogohlantirishlar va rejalar",
    viewsLabel: "Xabarlar boʻlimlari",
    conversations: "Suhbatlar",
    searchPlaceholder: "Suhbatlarni qidirish",
    filterAll: "Barchasi",
    filterUnread: "Oʻqilmagan",
    filterLabel: "Koʻrsatish",
    noMatchesTitle: "Qidiruvga mos suhbat topilmadi.",
    noUnreadTitle: "Barcha xabarlar oʻqilgan.",
    selectTitle: "Suhbatni tanlang",
    selectDescription: "Oʻqish va javob berish uchun chapdan bemorni tanlang.",
    emptyThreadTitle: "Hali xabar yoʻq",
    emptyThreadDescription: "Birinchi xabarni pastda yozing.",
    today: "Bugun",
    yesterday: "Kecha",
    back: "Suhbatlarga qaytish",
    refresh: "Yangi xabarlarni tekshirish",
    patientId: "Bemor ID {id}",
    attachment: "Ilova",
    sendHint: "Enter — yangi qator · Ctrl+Enter — yuborish",
    moreActions: "Boshqa amallar",
    createPlan: "Reabilitatsiya rejasini tuzish",
    jumpToLatest: "Soʻnggi xabarlarga oʻtish",
    fileImage: "{ext} rasm",
    fileDocument: "{ext} hujjat",
    fileOther: "{ext} fayl",
    fileUnknown: "Fayl",
    inboxEmptyTitle: "Suhbatlar shu yerda koʻrinadi",
    inboxEmptyDescription: "Sizga biriktirilgan har bir bemor bilan suhbat shu yerda ochiladi.",
    openFirstUnread: "Birinchi oʻqilmaganni ochish",
    clearSearch: "Qidiruvni tozalash",
  },
  ru: {
    viewConversations: "Переписки",
    viewAlerts: "Оповещения и планы",
    viewsLabel: "Разделы входящих",
    conversations: "Переписки",
    searchPlaceholder: "Поиск по перепискам",
    filterAll: "Все",
    filterUnread: "Непрочитанные",
    filterLabel: "Показать",
    noMatchesTitle: "Нет переписок по вашему запросу.",
    noUnreadTitle: "Все сообщения прочитаны.",
    selectTitle: "Выберите переписку",
    selectDescription: "Выберите пациента слева, чтобы прочитать и ответить.",
    emptyThreadTitle: "Сообщений пока нет",
    emptyThreadDescription: "Напишите первое сообщение ниже.",
    today: "Сегодня",
    yesterday: "Вчера",
    back: "Назад к перепискам",
    refresh: "Проверить новые сообщения",
    patientId: "ID пациента {id}",
    attachment: "Вложение",
    sendHint: "Enter — новая строка · Ctrl+Enter — отправить",
    moreActions: "Другие действия",
    createPlan: "Создать план реабилитации",
    jumpToLatest: "К последним сообщениям",
    fileImage: "Изображение {ext}",
    fileDocument: "Документ {ext}",
    fileOther: "Файл {ext}",
    fileUnknown: "Файл",
    inboxEmptyTitle: "Здесь появятся переписки",
    inboxEmptyDescription: "Переписка открывается для каждого пациента, закреплённого за вами.",
    openFirstUnread: "Открыть первое непрочитанное",
    clearSearch: "Очистить поиск",
  },
  "uz-Cyrl": {
    viewConversations: "Суҳбатлар",
    viewAlerts: "Огоҳлантиришлар ва режалар",
    viewsLabel: "Хабарлар бўлимлари",
    conversations: "Суҳбатлар",
    searchPlaceholder: "Суҳбатларни қидириш",
    filterAll: "Барчаси",
    filterUnread: "Ўқилмаган",
    filterLabel: "Кўрсатиш",
    noMatchesTitle: "Қидирувга мос суҳбат топилмади.",
    noUnreadTitle: "Барча хабарлар ўқилган.",
    selectTitle: "Суҳбатни танланг",
    selectDescription: "Ўқиш ва жавоб бериш учун чапдан беморни танланг.",
    emptyThreadTitle: "Ҳали хабар йўқ",
    emptyThreadDescription: "Биринчи хабарни пастда ёзинг.",
    today: "Бугун",
    yesterday: "Кеча",
    back: "Суҳбатларга қайтиш",
    refresh: "Янги хабарларни текшириш",
    patientId: "Бемор ID {id}",
    attachment: "Илова",
    sendHint: "Enter — янги қатор · Ctrl+Enter — юбориш",
    moreActions: "Бошқа амаллар",
    createPlan: "Реабилитация режасини тузиш",
    jumpToLatest: "Сўнгги хабарларга ўтиш",
    fileImage: "{ext} расм",
    fileDocument: "{ext} ҳужжат",
    fileOther: "{ext} файл",
    fileUnknown: "Файл",
    inboxEmptyTitle: "Суҳбатлар шу ерда кўринади",
    inboxEmptyDescription: "Сизга бириктирилган ҳар бир бемор билан суҳбат шу ерда очилади.",
    openFirstUnread: "Биринчи ўқилмаганни очиш",
    clearSearch: "Қидирувни тозалаш",
  },
};
