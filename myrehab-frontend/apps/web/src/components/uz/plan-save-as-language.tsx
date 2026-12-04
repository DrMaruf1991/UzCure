"use client";

/* EDIT_TEXT_WRONG_SCRIPT is nearly always a text written in another language than the view it was typed into
   (Uzbek typed into the Russian view, staging job d5255278). The editor whose own save was refused shows these
   buttons in its error area; a click runs THAT editor's own save again with its CURRENT text and the named
   sentences declared as the chosen language, so success closes the form like any save. Cyrillic expected -> the
   Latin language is offered; Latin expected -> the two Cyrillic languages. Never English. */
import { useRef } from "react";
import { useLanguage } from "@/lib/i18n";
import { Button } from "@/components/uz/primitives";

const OFFERED: Record<string, string[]> = { ru: ["uz"], "uz-cyrl": ["uz"], uz: ["ru", "uz-cyrl"] };

export function PlanSaveAsLanguage({ language, disabled, onChoose }: { language: string; disabled: boolean; onChoose: (language: string, button: HTMLElement) => void }) {
  const { t } = useLanguage();
  const locked = useRef(false);
  const offered = OFFERED[language];
  if (!offered) return null;
  const nameOf = (code: string) => code === "ru" ? t("planLangRu", "Russian") : code === "uz" ? t("planLangUz", "Uzbek (Latin)") : t("planLangUzCyrl", "Uzbek (Cyrillic)");
  return (
    <span className="mt-1 grid gap-1" data-save-as-language="">
      <span className="text-paragraph-sm" data-save-as-language-hint="">
        {t("planSaveAsHint", "Only use “Save as …” if the text is really written in that language ({language}). If it is in another language, rewrite it in {view}.")
          .replace("{language}", offered.map(nameOf).join(" / ")).replace("{view}", nameOf(language))}
      </span>
      <span className="flex flex-wrap gap-2">
        {offered.map(code => (
          <Button data-save-as-language-option={code} disabled={disabled} key={code} size="sm" type="button" variant="ghost"
            onClick={event => {
              if (locked.current) return; // a double click posts once
              locked.current = true;
              window.setTimeout(() => { locked.current = false; }, 1500);
              onChoose(code, event.currentTarget);
            }}>
            {t("planSaveAs", "Save as {language}").replace("{language}", nameOf(code))}
          </Button>
        ))}
      </span>
    </span>
  );
}
