import type { LanguageCode } from "@/lib/i18n";

/**
 * The words the workspace kit itself says (components/uz/ui/*): search inside
 * a select, an empty option list, clearing a value, the empty-state defaults.
 * Keyed by LanguageCode, so a missing translation is a type error.
 */
type KitCopy = {
  selectPlaceholder: string;
  searchPlaceholder: string;
  noOptions: string;
  noMatches: string;
  clear: string;
  clearFilters: string;
  emptyTitle: string;
  emptyDescription: string;
  noResultsTitle: string;
  noResultsDescription: string;
  notReportedTitle: string;
  notReportedDescription: string;
  dropFiles: string;
  /** A file's size: {n} is the number in the reader's own format. */
  sizeMb: string;
  sizeKb: string;
  dropFilesHint: string;
  browse: string;
  removeFile: string;
  increase: string;
  decrease: string;
  /** Read out for a stat whose figure the service did not return (shown as —). */
  noFigure: string;
  view: string;
};

export const kitCopy: Record<LanguageCode, KitCopy> = {
  en: {
    selectPlaceholder: "Select…",
    searchPlaceholder: "Search…",
    noOptions: "No options to choose from.",
    noMatches: "Nothing matches this search.",
    clear: "Clear",
    clearFilters: "Clear filters",
    emptyTitle: "Nothing here yet",
    emptyDescription: "Items appear here as soon as they are recorded.",
    noResultsTitle: "No matches",
    noResultsDescription: "Nothing matches the current search or filters. Try a different term or clear the filters.",
    notReportedTitle: "Not reported",
    notReportedDescription: "The service did not report this information, so nothing is shown in its place.",
    dropFiles: "Drop files here or browse",
    sizeMb: "{n} MB",
    sizeKb: "{n} KB",
    dropFilesHint: "PDF, images or documents",
    browse: "Browse",
    removeFile: "Remove file",
    increase: "Increase",
    decrease: "Decrease",
    noFigure: "No figure recorded",
    view: "View",
  },
  uz: {
    selectPlaceholder: "Tanlang…",
    searchPlaceholder: "Qidirish…",
    noOptions: "Tanlash uchun variant yoʻq.",
    noMatches: "Qidiruvga mos variant topilmadi.",
    clear: "Tozalash",
    clearFilters: "Filtrlarni tozalash",
    emptyTitle: "Hozircha bu yerda hech narsa yoʻq",
    emptyDescription: "Maʼlumot qayd etilishi bilan shu yerda paydo boʻladi.",
    noResultsTitle: "Hech narsa topilmadi",
    noResultsDescription: "Joriy qidiruv yoki filtrlarga mos maʼlumot yoʻq. Boshqa soʻz bilan qidiring yoki filtrlarni tozalang.",
    notReportedTitle: "Maʼlumot berilmagan",
    notReportedDescription: "Xizmat bu maʼlumotni bermadi, shuning uchun uning oʻrniga hech narsa koʻrsatilmadi.",
    dropFiles: "Fayllarni shu yerga tashlang yoki tanlang",
    sizeMb: "{n} MB",
    sizeKb: "{n} KB",
    dropFilesHint: "PDF, rasm yoki hujjat",
    browse: "Tanlash",
    removeFile: "Faylni olib tashlash",
    increase: "Oshirish",
    decrease: "Kamaytirish",
    noFigure: "Son qayd etilmagan",
    view: "Koʻrish",
  },
  ru: {
    selectPlaceholder: "Выберите…",
    searchPlaceholder: "Поиск…",
    noOptions: "Нет вариантов для выбора.",
    noMatches: "По этому запросу ничего не найдено.",
    clear: "Очистить",
    clearFilters: "Сбросить фильтры",
    emptyTitle: "Здесь пока ничего нет",
    emptyDescription: "Записи появятся здесь, как только будут зарегистрированы.",
    noResultsTitle: "Ничего не найдено",
    noResultsDescription: "Ничего не соответствует текущему поиску или фильтрам. Измените запрос или сбросьте фильтры.",
    notReportedTitle: "Нет данных",
    notReportedDescription: "Сервис не передал эти данные, поэтому вместо них ничего не показано.",
    dropFiles: "Перетащите файлы сюда или выберите",
    sizeMb: "{n} МБ",
    sizeKb: "{n} КБ",
    dropFilesHint: "PDF, изображения или документы",
    browse: "Выбрать",
    removeFile: "Удалить файл",
    increase: "Увеличить",
    decrease: "Уменьшить",
    noFigure: "Значение не зарегистрировано",
    view: "Открыть",
  },
  "uz-Cyrl": {
    selectPlaceholder: "Танланг…",
    searchPlaceholder: "Қидириш…",
    noOptions: "Танлаш учун вариант йўқ.",
    noMatches: "Қидирувга мос вариант топилмади.",
    clear: "Тозалаш",
    clearFilters: "Филтрларни тозалаш",
    emptyTitle: "Ҳозирча бу ерда ҳеч нарса йўқ",
    emptyDescription: "Маълумот қайд этилиши билан шу ерда пайдо бўлади.",
    noResultsTitle: "Ҳеч нарса топилмади",
    noResultsDescription: "Жорий қидирув ёки филтрларга мос маълумот йўқ. Бошқа сўз билан қидиринг ёки филтрларни тозаланг.",
    notReportedTitle: "Маълумот берилмаган",
    notReportedDescription: "Хизмат бу маълумотни бермади, шунинг учун унинг ўрнига ҳеч нарса кўрсатилмади.",
    dropFiles: "Файлларни шу ерга ташланг ёки танланг",
    sizeMb: "{n} МБ",
    sizeKb: "{n} КБ",
    dropFilesHint: "PDF, расм ёки ҳужжат",
    browse: "Танлаш",
    removeFile: "Файлни олиб ташлаш",
    increase: "Ошириш",
    decrease: "Камайтириш",
    noFigure: "Сон қайд этилмаган",
    view: "Кўриш",
  },
};
