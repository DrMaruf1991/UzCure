import type { LanguageCode } from "@/lib/i18n";

/** The workspace's last-resort error boundary (app/dashboard/error.tsx). */
export const systemCopy: Record<LanguageCode, { errorEyebrow: string; errorBody: string }> = {
  en: {
    errorEyebrow: "Workspace interrupted",
    errorBody:
      "No clinical data was loaded and nothing was changed. This is a display failure, not an empty record set — do not read it as “no items”. Try again, or return to your workspace.",
  },
  uz: {
    errorEyebrow: "Ish maydoni toʻxtadi",
    errorBody:
      "Hech qanday klinik maʼlumot yuklanmadi va hech narsa oʻzgartirilmadi. Bu koʻrsatishdagi nosozlik, boʻsh roʻyxat emas — uni “yozuv yoʻq” deb oʻqimang. Qayta urinib koʻring yoki ish maydoniga qayting.",
  },
  ru: {
    errorEyebrow: "Работа прервана",
    errorBody:
      "Клинические данные не загружены, ничего не изменено. Это сбой отображения, а не пустой список — не считайте его «записей нет». Повторите попытку или вернитесь в рабочее пространство.",
  },
  "uz-Cyrl": {
    errorEyebrow: "Иш майдони тўхтади",
    errorBody:
      "Ҳеч қандай клиник маълумот юкланмади ва ҳеч нарса ўзгартирилмади. Бу кўрсатишдаги носозлик, бўш рўйхат эмас — уни «ёзув йўқ» деб ўқиманг. Қайта уриниб кўринг ёки иш майдонига қайтинг.",
  },
};
