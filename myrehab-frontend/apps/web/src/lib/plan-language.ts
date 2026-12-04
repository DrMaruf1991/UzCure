/**
 * The BCP 47 tag of the language a PLAN BODY is written in.
 *
 * The job reports `output_language` in the backend's own vocabulary ("uz",
 * "uz-cyrl", "uzbek_cyrillic", "russian", ...). Clinical text is marked with
 * this tag (WCAG 3.1.2, language of parts) so a screen reader pronounces a
 * Russian plan in Russian while the interface stays in the reader's language.
 * Unknown values return null: an unmarked fragment is better than a wrong tag.
 */
const TAGS: Readonly<Record<string, string>> = {
  en: "en",
  english: "en",
  ru: "ru",
  russian: "ru",
  uz: "uz",
  uzbek: "uz",
  "uz-latn": "uz",
  "uz-cyrl": "uz-Cyrl",
  uz_cyrl: "uz-Cyrl",
  uzbek_cyrillic: "uz-Cyrl",
  uzbek_cyr: "uz-Cyrl",
};

export function bcp47OfPlanLanguage(value: string | null | undefined): string | null {
  const key = (value ?? "").trim().toLowerCase();
  return key ? (TAGS[key] ?? null) : null;
}
