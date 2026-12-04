import { useId } from "react";
import { FIXTURES, PLAN_LANGUAGES, type PlanLanguage } from "../fixtures";
import { useI18n } from "../i18n";
import { CASE_HISTORY_MAX_WORDS, CASE_HISTORY_MIN_WORDS, caseHistoryState, caseHistoryWordCount } from "../lib/caseHistory";
import { planLang } from "../components/plan/SectionsClinical";

/**
 * Rehab case input. The case text starts as the recorded case of the selected language (the one the
 * live run was given). Generate replays that recorded run; edited text is never sent anywhere and does
 * not change the recorded output, and the screen says so.
 */
export function CaseInput({
  language,
  text,
  onLanguage,
  onText,
  onGenerate,
}: {
  language: PlanLanguage;
  text: string;
  onLanguage: (language: PlanLanguage) => void;
  onText: (text: string) => void;
  onGenerate: () => void;
}) {
  const { t } = useI18n();
  const id = useId();
  const fixture = FIXTURES[language];
  const words = caseHistoryWordCount(text);
  const state = caseHistoryState(text);
  const edited = text !== fixture.case.text;
  return (
    <div className="case-input">
      <section className="section" aria-labelledby={`${id}-patient`}>
        <header className="section-head">
          <h2 id={`${id}-patient`}>{t("case.patientContext")}</h2>
        </header>
        <div className="field-grid">
          <div className="field">
            <div className="field-label">{t("context.patient")}</div>
            <div className="field-value">{t("case.demoPatient")}</div>
          </div>
          <div className="field">
            <div className="field-label">{t("case.sources")}</div>
            <div className="field-value">
              <code>{fixture.case.source_ids.join(", ")}</code>
            </div>
          </div>
          <div className="field">
            <div className="field-label">{t("case.recordedRun")}</div>
            <div className="field-value">{t("case.recordedRunValue", { status: fixture.poll.status, calls: fixture.accounting.physical_calls })}</div>
          </div>
        </div>
      </section>

      <section className="section" aria-labelledby={`${id}-case`}>
        <header className="section-head">
          <h2 id={`${id}-case`}>{t("case.title")}</h2>
        </header>
        <fieldset className="lang-picker">
          <legend>{t("case.planLanguage")}</legend>
          <div className="segmented">
            {PLAN_LANGUAGES.map((code) => (
              <label key={code} className={code === language ? "on" : ""}>
                <input type="radio" name={`${id}-lang`} value={code} checked={code === language} onChange={() => onLanguage(code)} />
                {t(`language.plan.${code}`)}
              </label>
            ))}
          </div>
        </fieldset>
        <label htmlFor={`${id}-text`} className="textarea-label">
          {t("case.historyLabel")}
        </label>
        <textarea
          id={`${id}-text`}
          className="case-text"
          lang={planLang(language)}
          rows={9}
          value={text}
          onChange={(event) => onText(event.target.value)}
          aria-describedby={`${id}-count ${id}-rule`}
          aria-invalid={state !== "ok"}
        />
        <div className="count-row">
          <span id={`${id}-count`} className={`word-count word-count-${state}`} data-testid="word-count" aria-live="polite">
            {t("case.wordCount", { n: words })}
          </span>
          <span id={`${id}-rule`} className="hint">
            {state === "too_short"
              ? t("case.tooShort", { min: CASE_HISTORY_MIN_WORDS, n: words })
              : state === "too_long"
                ? t("case.tooLong", { max: CASE_HISTORY_MAX_WORDS, n: words })
                : t("case.rule", { min: CASE_HISTORY_MIN_WORDS, max: CASE_HISTORY_MAX_WORDS })}
          </span>
        </div>
        {edited ? (
          <p className="notice notice-info" role="status">
            {t("case.editedNotice")}{" "}
            <button type="button" className="btn btn-small" onClick={() => onText(fixture.case.text)}>
              {t("case.restore")}
            </button>
          </p>
        ) : null}
        <div className="screen-actions">
          <button type="button" className="btn btn-primary btn-large" disabled={state !== "ok"} onClick={onGenerate}>
            {t("case.generate")}
          </button>
          <span className="hint">{t("case.generateNote")}</span>
        </div>
      </section>
    </div>
  );
}
