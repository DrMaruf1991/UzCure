"use client";

import type { ReactNode } from "react";

import { useLanguage } from "@/lib/i18n";
import { bcp47OfPlanLanguage } from "@/lib/plan-language";

/**
 * The recorded language of a generated plan — as a fact about its CLINICAL
 * TEXT, never as the language of the interface around it.
 *
 * This used to re-scope every label inside the plan to the plan's language
 * (421e7f7b). Measured on the plan screen (four interface languages × four
 * plan languages), that put 167–181 interface strings per screen — Print,
 * Patient, every section title, column head and status pill — in a language
 * the doctor had not chosen, beside the app's own chrome in the one they had:
 * a Russian interface read "Print / Patient / Proceed", an Uzbek Cyrillic one
 * read Latin labels. One screen, two interface languages.
 *
 * The rule now: every label follows the reader's interface language; the
 * generated clinical text is the plan's own words, stored in the plan's
 * language, and each fragment carries that language tag where it is rendered
 * (plan-workspace Clin, the held detail's detailLang) so assistive technology
 * pronounces it correctly. Nothing here translates, regenerates or modifies
 * clinical content.
 */
export function PlanDocumentLocale({ language, children }: { language?: string | null; children: ReactNode }) {
  const { t } = useLanguage();
  const recorded = bcp47OfPlanLanguage(language);
  if (!recorded) {
    return (
      <div className="contents" data-plan-language-state="unavailable">
        <p role="note">{t("planDocumentLanguageMissing", "The plan language is unavailable. Labels use your interface language; the stored clinical text is unchanged.")}</p>
        {children}
      </div>
    );
  }
  return <div className="contents" data-plan-language={recorded} data-plan-language-state="recorded">{children}</div>;
}
