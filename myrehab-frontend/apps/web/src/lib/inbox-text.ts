/**
 * Inbox titles and bodies are written by the server; a few generated terms in
 * them ("AI exercises", "routine") are not the words a clinician is shown
 * anywhere else. Inbox and the header's notification preview both pass the
 * server text through this one table, so the two never word the same item
 * differently.
 */
import type { LanguageCode } from "@/lib/i18n";

const inboxGeneratedTermReplacements: Record<LanguageCode, Array<[RegExp, string]>> = {
  en: [
    [/\bAI exercises?\b/gi, 'generated exercises'],
    [/\bAI mashqlari\b/gi, 'generated exercises'],
    [/\bvideos? without AI\b/gi, 'items without demonstration video'],
    [/\bvideosiz AI mashqlari\b/gi, 'generated exercises without demonstration video'],
    [/\bplan withheld\b/gi, 'plan held for review'],
    [/\bmedication omitted\b/gi, 'medication item omitted'],
    [/\broutine\b/gi, 'standard priority'],
  ],
  uz: [
    [/\bAI exercises?\b/gi, 'yaratilgan mashqlar'],
    [/\bAI mashqlari\b/gi, 'yaratilgan mashqlar'],
    [/\bvideos? without AI\b/gi, 'namoyish videosi yoʻq elementlar'],
    [/\bvideosiz AI mashqlari\b/gi, 'namoyish videosi yoʻq yaratilgan mashqlar'],
    [/\bplan withheld\b/gi, 'reja koʻrib chiqish uchun ushlab turildi'],
    [/\bmedication omitted\b/gi, 'dori bandi kiritilmadi'],
    [/\broutine\b/gi, 'odatiy ustuvorlik'],
  ],
  ru: [
    [/\bAI exercises?\b/gi, 'созданные упражнения'],
    [/\bAI mashqlari\b/gi, 'созданные упражнения'],
    [/\bvideos? without AI\b/gi, 'элементы без демонстрационного видео'],
    [/\bvideosiz AI mashqlari\b/gi, 'созданные упражнения без демонстрационного видео'],
    [/\bplan withheld\b/gi, 'план удержан для проверки'],
    [/\bmedication omitted\b/gi, 'лекарственный пункт не включён'],
    [/\broutine\b/gi, 'обычный приоритет'],
  ],
  'uz-Cyrl': [
    [/\bAI exercises?\b/gi, 'яратилган машқлар'],
    [/\bAI mashqlari\b/gi, 'яратилган машқлар'],
    [/\bvideos? without AI\b/gi, 'намойиш видеоси йўқ элементлар'],
    [/\bvideosiz AI mashqlari\b/gi, 'намойиш видеоси йўқ яратилган машқлар'],
    [/\bplan withheld\b/gi, 'режа кўриб чиқиш учун ушлаб турилди'],
    [/\bmedication omitted\b/gi, 'дори банди киритилмади'],
    [/\broutine\b/gi, 'одатий устуворлик'],
  ],
};

export function clinicianFacingInboxText(value: string, lang: LanguageCode): string {
  return inboxGeneratedTermReplacements[lang].reduce(
    (text, [pattern, replacement]) => text.replace(pattern, replacement),
    value
  );
}
