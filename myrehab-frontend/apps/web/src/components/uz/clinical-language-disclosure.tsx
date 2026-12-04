"use client";

import { fill, type LanguageCode, useLanguage } from "@/lib/i18n";

import { Alert } from "./ui/alert";

/**
 * Preserve compatibility with historical stored aliases. Uzbek Latin and
 * Cyrillic deliberately remain distinct reading requirements.
 */
export function normalizeClinicalLanguage(value: string | null | undefined): LanguageCode | null {
  const normalized = value?.trim().toLowerCase().replaceAll("_", "-");
  if (!normalized) return null;
  if (["en", "english", "eng", "en-us", "en-gb"].includes(normalized)) return "en";
  if (["ru", "russian", "rus", "ru-ru"].includes(normalized)) return "ru";
  if (
    [
      "uz-cyrl",
      "uzc",
      "uzbek-cyrillic",
      "uzbek cyrillic",
      "kiril",
      "kirill",
      "cyrillic",
    ].includes(normalized)
  ) {
    return "uz-Cyrl";
  }
  if (["uz", "uzbek", "uzb", "o'zbek", "ozbek", "uz-latn", "uz-uz"].includes(normalized)) {
    return "uz";
  }
  return null;
}

const languageNameKeys: Record<LanguageCode, string> = {
  en: "clinicalLanguageEnglish",
  uz: "clinicalLanguageUzbekLatin",
  ru: "clinicalLanguageRussian",
  "uz-Cyrl": "clinicalLanguageUzbekCyrillic",
};

export function ClinicalLanguageDisclosure({ outputLanguage }: { outputLanguage?: string | null }) {
  const { lang, t } = useLanguage();
  const clinicalLanguage = normalizeClinicalLanguage(outputLanguage);
  if (!clinicalLanguage || clinicalLanguage === lang) return null;

  const clinicalLanguageName = t(languageNameKeys[clinicalLanguage], clinicalLanguage);
  const interfaceLanguageName = t(languageNameKeys[lang], lang);

  /* A standing notice, not an interruption: the kit Alert, warning, with the
     language as its title and what it means under it. `role="status"` so it
     is announced once when the page lands. */
  return (
    <Alert
      data-testid="clinical-language-mismatch"
      role="status"
      size="large"
      status="warning"
      title={fill(t("clinicalLanguageMismatchTitle", "This clinical plan is in {language}."), {
        language: clinicalLanguageName,
      })}
    >
      <p className="text-pretty">
        {fill(
          t(
            "clinicalLanguageMismatchBody",
            "Your interface is in {interfaceLanguage}. The clinical text below is shown exactly as your clinician approved it and has not been translated. If you cannot read it, contact your care team before following it.",
          ),
          { interfaceLanguage: interfaceLanguageName },
        )}
      </p>
    </Alert>
  );
}
