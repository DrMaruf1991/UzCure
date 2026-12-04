"use client";

/* 2026-10-30 (staging job d5255278): the doctor typed Uzbek Latin into the Russian view and every translation
   refresh stopped; the screen told them to throw the plan away. These are the doctor's own sentences, saved in
   the language they were written in and still waiting for the English master. Each one is shown with its field,
   the language it was saved as and the doctor's words, to be rewritten in that language or marked for removal
   (a whole list row, never a whole phase). ONE Save applies every change in one plan edit (one revision, one
   refresh to pay for); the server checks it like any edit. There is no revert, because the original English of
   a changed sentence is not kept. The next translation refresh is started by the doctor, never by this control. */
import { useState } from "react";
import { useLanguage } from "@/lib/i18n";
import { fieldLabel } from "@/lib/plan-refusal-details";
import { DECLARABLE, listRowOf } from "@/lib/plan-presentation";
import { Button } from "@/components/uz/primitives";

export function PlanUnconfirmedSentences({ language, languageName, sentences, unconfirmed = [], enabled, onSave }: {
  language: string; languageName: string; sentences: { path: string; text: string; language?: string }[]; unconfirmed?: string[]; enabled: boolean;
  /** Every rewritten sentence, every list row to remove and every sentence whose language the doctor changed, for ONE plan edit. */
  onSave: (rewrites: { path: string; text: string }[], removals: string[], languages: Record<string, string>) => Promise<boolean>;
}) {
  const { t, lang } = useLanguage();
  const [texts, setTexts] = useState<Record<string, string>>(() => Object.fromEntries(sentences.map(row => [row.path, row.text])));
  const [chosen, setChosen] = useState<Record<string, string>>({});
  const [removed, setRemoved] = useState<Record<string, boolean>>({});
  const [working, setWorking] = useState(false);
  const [saved, setSaved] = useState(false);
  if (!sentences.length) return null;
  /* Removing a sentence removes its whole list row: every sentence of that row is then gone (not editable, not checked). */
  const rowOf = (path: string) => listRowOf(path);
  const isGone = (path: string) => { const row = rowOf(path); return Boolean(row && removed[row]); };
  const kept = sentences.filter(row => !isGone(row.path));
  const rewrites = kept.filter(row => (texts[row.path] ?? "").trim() !== row.text.trim()).map(row => ({ path: row.path, text: (texts[row.path] ?? "").trim() }));
  const marked = Object.keys(removed).filter(row => removed[row]);
  /* a removal nested inside another removed row goes with it */
  const removals = marked.filter(row => !marked.some(other => other !== row && row.startsWith(`${other}.`)));
  /* The language each sentence is saved as (the engine's, else the view's) and the one now chosen. */
  const savedLanguage = (row: { language?: string }) => row.language && DECLARABLE.includes(row.language) ? row.language : language;
  const chosenLanguage = (row: { path: string; language?: string }) => chosen[row.path] ?? savedLanguage(row);
  /* A language is sent when it was changed, and also for a rewritten sentence that is not in the view language:
     the engine keeps a stored language only for an unchanged text, so a rewrite has to name it again. */
  const rewritten = new Set(rewrites.map(row => row.path));
  const languages = Object.fromEntries(kept.filter(row => chosenLanguage(row) !== savedLanguage(row) || (rewritten.has(row.path) && chosenLanguage(row) !== language)).map(row => [row.path, chosenLanguage(row)]));
  const blank = kept.some(row => !(texts[row.path] ?? "").trim());
  const canSave = enabled && !working && !blank && (rewrites.length > 0 || removals.length > 0 || Object.keys(languages).length > 0);
  const save = async () => {
    if (!canSave) return;
    if (removals.length && !window.confirm(t("planUnconfirmedRemoveConfirm", "Remove “{row}” from the plan? The whole row is deleted.").replace("{row}", removals.map(row => fieldLabel(row, lang)).join("; ")))) return;
    setWorking(true); setSaved(false);
    try { setSaved(await onSave(rewrites, removals, languages)); } finally { setWorking(false); }
  };
  const markOf = (code: string) => code === "uz-cyrl" ? "uz-Cyrl" : code;
  const nameOf = (code: string) => code === "ru" ? t("planLangRu", "Russian") : code === "uz" ? t("planLangUz", "Uzbek (Latin)") : t("planLangUzCyrl", "Uzbek (Cyrillic)");
  /* The guide names the buttons by their own labels, so its steps match the screen in every language. */
  const guide = (text: string) => text.replaceAll("{language}", languageName).replaceAll("{save}", t("planUnconfirmedRewrite", "Save changes"))
    .replaceAll("{remove}", t("planUnconfirmedRemove", "Remove")).replaceAll("{prepare}", t("planRefreshStart", "Prepare plan translations"));
  return (
    <section aria-labelledby="plan-unconfirmed-title" className="grid min-w-0 gap-3" data-plan-unconfirmed={language}>
      <h3 className="m-0 text-label-md" id="plan-unconfirmed-title">{t("planUnconfirmedTitle", "Sentences that could not be confirmed")}</h3>
      <p className="m-0 text-paragraph-sm text-muted-foreground" data-plan-unconfirmed-why="">
        {t("planUnconfirmedBody", "You wrote these sentences while the plan was open in {language}, so they were saved as {language}. They could not be translated and checked, usually because they are written in another language or are not complete sentences. Until they are fixed, no language version of this plan can be approved.").replaceAll("{language}", languageName)}
      </p>
      {/* 2026-11-02: a doctor who does not write the saved language can only remove the row and add it again in
          their own language once the translations are ready (a pending master takes edits in its own language only). */}
      <div className="grid gap-1" data-plan-unconfirmed-how="">
        <h4 className="m-0 text-label-sm">{t("planUnconfirmedHowTitle", "How to fix it")}</h4>
        <ol className="m-0 grid list-decimal gap-1 pl-5 text-paragraph-sm">
          <li data-plan-unconfirmed-how-step="">{guide(t("planUnconfirmedHowRelabel", "If a sentence is written in another language: choose that language under “Written in”, press “{save}”, then press “{prepare}”."))}</li>
          <li data-plan-unconfirmed-how-step="">{guide(t("planUnconfirmedHowRewrite", "To keep them in {language}: rewrite each sentence in {language}, press “{save}”, then press “{prepare}”."))}</li>
          <li data-plan-unconfirmed-how-step="">{guide(t("planUnconfirmedHowOther", "To remove them instead: mark the row “{remove}”, press “{save}”, then press “{prepare}”."))}</li>
        </ol>
      </div>
      <ol className="m-0 grid list-none gap-3 p-0">
        {sentences.map((row, index) => {
          const label = fieldLabel(row.path, lang);
          const rowPath = listRowOf(row.path);
          const gone = isGone(row.path);
          const mark = markOf(chosenLanguage(row));
          const savedName = nameOf(savedLanguage(row));
          const chosenName = nameOf(chosenLanguage(row));
          return (
            <li className="grid min-w-0 gap-1.5 rounded-lg border border-line p-3" data-plan-unconfirmed-sentence={row.path} data-plan-unconfirmed-flag={unconfirmed.includes(row.path) ? "not-confirmed" : undefined} key={row.path}>
              <span className="text-label-xs text-muted-foreground" data-plan-unconfirmed-field="" id={`unconfirmed-field-${index}`}>{label}</span>
              <span className="text-label-xs text-muted-foreground">{t("planUnconfirmedLanguage", "Saved as {language}").replace("{language}", savedName)}</span>
              {unconfirmed.includes(row.path) ? <span className="text-label-xs text-warning-soft-foreground" data-plan-unconfirmed-badge="">{t("planUnconfirmedNotConfirmed", "Could not be confirmed")}</span> : null}
              <p className="m-0 text-paragraph-sm [overflow-wrap:anywhere]"><span data-clinical-text="" lang={markOf(savedLanguage(row))}>{row.text}</span></p>
              <label className="grid gap-1 text-label-xs text-muted-foreground" htmlFor={`unconfirmed-${index}`}>
                {label} ({chosenName})
                <textarea className="min-h-16 w-full rounded-md border border-line bg-bg p-2 text-paragraph-sm text-foreground"
                  data-plan-unconfirmed-input={row.path} disabled={!enabled || working || gone} id={`unconfirmed-${index}`}
                  lang={mark} maxLength={2000}
                  onChange={event => { setSaved(false); setTexts(value => ({ ...value, [row.path]: event.target.value })); }}
                  value={texts[row.path] ?? ""} />
              </label>
              {gone ? null : <label className="grid gap-1 text-label-xs text-muted-foreground" htmlFor={`unconfirmed-lang-${index}`}>
                {t("planUnconfirmedWrittenIn", "Written in")}
                <select aria-describedby={`unconfirmed-field-${index}`} className="h-11 rounded-md border border-line bg-bg px-2 text-paragraph-sm text-foreground" data-plan-unconfirmed-language={row.path}
                  disabled={!enabled || working} id={`unconfirmed-lang-${index}`}
                  onChange={event => { setSaved(false); setChosen(value => ({ ...value, [row.path]: event.target.value })); }}
                  value={chosenLanguage(row)}>
                  {DECLARABLE.map(code => <option key={code} value={code}>{nameOf(code)}</option>)}
                </select>
              </label>}
              {rowPath ? <div className="flex flex-wrap items-center gap-2">
                <Button aria-describedby={`unconfirmed-field-${index}`} aria-pressed={gone} data-plan-unconfirmed-remove={row.path} disabled={!enabled || working} variant="ghost"
                  onClick={() => { setSaved(false); setRemoved(value => ({ ...value, [rowPath]: !value[rowPath] })); }}>
                  {t("planUnconfirmedRemove", "Remove")}
                </Button>
              </div> : null}
            </li>
          );
        })}
      </ol>
      <div className="flex flex-wrap items-center gap-3">
        <Button data-plan-unconfirmed-save="" disabled={!canSave} onClick={() => void save()}>{t("planUnconfirmedRewrite", "Save changes")}</Button>
        <p aria-live="polite" className="m-0 text-paragraph-sm" data-plan-unconfirmed-status="">{saved ? guide(t("planUnconfirmedSaved", "Saved. Now press “{prepare}”.")) : ""}</p>
      </div>
    </section>
  );
}
