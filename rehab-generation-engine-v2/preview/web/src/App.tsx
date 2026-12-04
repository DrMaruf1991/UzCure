import { useEffect, useState } from "react";
import { FIXTURES, isPlanLanguage, type PlanLanguage } from "./fixtures";
import { I18nProvider, UI_LOCALES, htmlLang, isUiLocale, useI18n, type UiLocale } from "./i18n";
import { CaseInput } from "./screens/CaseInput";
import { PlanWorkstation } from "./screens/PlanWorkstation";
import { Progression } from "./screens/Progression";

export type Screen = "input" | "progress" | "plan";
const SCREENS: Screen[] = ["input", "progress", "plan"];

const UI_FOR_PLAN: Record<PlanLanguage, UiLocale> = { en: "en", ru: "ru", uz: "uz", "uz-cyrl": "uz-Cyrl" };

interface Initial {
  ui: UiLocale;
  plan: PlanLanguage;
  screen: Screen;
  at: number;
}

export function readInitial(search: string): Initial {
  const params = new URLSearchParams(search);
  const plan = isPlanLanguage(params.get("plan")) ? (params.get("plan") as PlanLanguage) : "en";
  const ui = isUiLocale(params.get("ui")) ? (params.get("ui") as UiLocale) : UI_FOR_PLAN[plan];
  const screen = SCREENS.includes(params.get("screen") as Screen) ? (params.get("screen") as Screen) : "input";
  const at = params.get("at") === "end" ? Number.POSITIVE_INFINITY : Math.max(0, Number(params.get("at") ?? 0) || 0);
  return { ui, plan, screen, at };
}

export function App({ initial = readInitial(typeof window === "undefined" ? "" : window.location.search) }: { initial?: Initial }) {
  const [ui, setUi] = useState<UiLocale>(initial.ui);
  return (
    <I18nProvider locale={ui}>
      <Shell initial={initial} ui={ui} setUi={setUi} />
    </I18nProvider>
  );
}

function Shell({ initial, ui, setUi }: { initial: Initial; ui: UiLocale; setUi: (locale: UiLocale) => void }) {
  const { t } = useI18n();
  const [language, setLanguage] = useState<PlanLanguage>(initial.plan);
  const [text, setText] = useState(FIXTURES[initial.plan].case.text);
  const [screen, setScreen] = useState<Screen>(initial.screen);
  const [generated, setGenerated] = useState(initial.screen !== "input");
  const [run, setRun] = useState(0);
  const fixture = FIXTURES[language];

  useEffect(() => {
    document.documentElement.lang = htmlLang(ui);
    const params = new URLSearchParams({ ui, plan: language, screen });
    window.history.replaceState(null, "", `?${params.toString()}`);
  }, [ui, language, screen]);

  useEffect(() => {
    document.title = t("app.title");
  }, [t]);

  const go = (next: Screen) => {
    setScreen(next);
    window.scrollTo?.({ top: 0 });
  };

  return (
    <div className="app">
      <a className="skip" href="#main">
        {t("app.skip")}
      </a>
      <header className="topbar">
        <div className="brand">
          <span className="brand-mark" aria-hidden="true" />
          <div>
            <div className="brand-name">{t("app.brand")}</div>
            <div className="brand-sub">{t("app.subtitle")}</div>
          </div>
        </div>
        <nav className="screens" aria-label={t("app.screensNav")}>
          {SCREENS.map((name, index) => (
            <button
              key={name}
              type="button"
              className={`screen-tab${screen === name ? " on" : ""}`}
              aria-current={screen === name ? "page" : undefined}
              disabled={name !== "input" && !generated}
              onClick={() => go(name)}
            >
              <span className="tab-no">{index + 1}</span>
              {t(`screen.${name}`)}
            </button>
          ))}
        </nav>
        <label className="ui-lang">
          <span>{t("app.interfaceLanguage")}</span>
          <select value={ui} onChange={(event) => setUi(event.target.value as UiLocale)}>
            {UI_LOCALES.map((code) => (
              <option key={code} value={code}>
                {t(`language.ui.${code}`)}
              </option>
            ))}
          </select>
        </label>
      </header>
      <div className="banner" role="note">
        {t("app.banner")}
      </div>
      <main id="main" className="main" data-screen={screen}>
        <h1 className="screen-title">{t(`screen.${screen}.title`)}</h1>
        {screen === "input" ? (
          <CaseInput
            language={language}
            text={text}
            onLanguage={(next) => {
              setLanguage(next);
              setText(FIXTURES[next].case.text);
              setGenerated(false);
            }}
            onText={setText}
            onGenerate={() => {
              setGenerated(true);
              setRun((value) => value + 1);
              go("progress");
            }}
          />
        ) : screen === "progress" ? (
          <Progression key={`${language}-${run}`} fixture={fixture} initialElapsedMs={run === 0 ? initial.at : 0} onOpenPlan={() => go("plan")} />
        ) : (
          <PlanWorkstation key={`${language}-${run}`} fixture={fixture} />
        )}
      </main>
      <footer className="footer">{t("app.footer", { engine: String(fixture.provenance.engine_commit ?? "").slice(0, 7) })}</footer>
    </div>
  );
}
