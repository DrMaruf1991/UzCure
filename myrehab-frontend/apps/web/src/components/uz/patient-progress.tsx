"use client";

/**
 * Patient "Progress" — outcome assessments, adherence and pain trend.
 *
 * GET /api/outcomes/my/summary (app/api/endpoints/outcomes.py) returns:
 *   assessments  latest score per type (pain, rom, strength, function,
 *                quality_of_life) with score_value/score_max/score_unit/tool
 *   compliance   { rate, completed, total, period_days, period }
 *   trends       { pain: improving|stable|worsening, avg_pain_this_week,
 *                  avg_pain_last_week }
 *
 * The previous gate fetched this and rendered a single status sentence,
 * discarding every score — so a patient could not see whether they were
 * improving.
 *
 * LAYOUT (round 4). The four figures in one strip (the pain trend is the
 * server's own word under this week's pain), the pain series as a chart the
 * full width, then the latest assessments as one list: name and how it was
 * measured, a bar of the score against its maximum, the score.
 */
import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { ProgressBar } from "./chart";
import { PatientPainTrend } from "./patient-pain-trend";
import { EmptyState, ErrorState } from "./states";
import { StatCard, StatStrip } from "./ui/layout";
import { WbBody, WbCard, WbHeader, WbList } from "./workbench";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { patientUiCopy } from "@/lib/patient-ui-copy";
import { cn } from "@/lib/utils";
import type { LanguageCode } from "@/lib/i18n";
import { counted } from "@/lib/i18n/counted";

type Assessment = {
  score_value?: number | null;
  score_max?: number | null;
  score_unit?: string | null;
  body_region?: string | null;
  assessed_at?: string | null;
  tool?: string | null;
};

type OutcomeSummary = {
  patient_id?: number;
  assessments?: Record<string, Assessment> | null;
  compliance?: { rate?: number | null; completed?: number | null; total?: number | null; period_days?: number | null; period?: string | null } | null;
  trends?: { pain?: string | null; avg_pain_this_week?: number | null; avg_pain_last_week?: number | null } | null;
};

/** The backend's fixed assessment vocabulary, in clinical reading order. The
 *  labels were a hard-coded English map, so a Russian or Uzbek patient read
 *  "Range of movement" and "Pain score"; the four corpora have carried
 *  `ptOutcomeType_*` for these exact keys without any caller. */
const ASSESSMENT_FALLBACK: Record<string, string> = {
  pain: "Pain",
  rom: "Range of motion",
  strength: "Strength",
  function: "Function",
  quality_of_life: "Quality of life",
};

/* The server's verdict on the pain trend, as text colour. No colour verdict
   is drawn for adherence: 70%/40% cut-offs were invented here once, not
   supplied by the care team, and painted a patient's adherence red on a
   frontend rule. */
const TREND_TEXT: Record<string, string> = {
  improving: "text-success",
  stable: "text-muted-foreground",
  worsening: "text-danger",
};

function formatDate(value: string | null | undefined, locale: LanguageCode): string | null {
  return formatDateTime(locale, value) || null;
}

function ProgressSkeleton({ label }: { label: string }) {
  const bone = "uz-shimmer rounded-full bg-weak";
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="grid grid-cols-2 gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line xl:grid-cols-4">
        {[0, 1, 2, 3].map((cell) => (
          <div className="grid gap-4 bg-surface-1 p-panel" key={cell}>
            <span className={cn(bone, "h-3 w-28")} />
            <span className="uz-shimmer h-7 w-16 rounded-md bg-weak" />
          </div>
        ))}
      </div>
      <WbCard aria-hidden="true" as="div" className="min-h-96">
        <div className="grid gap-2 p-panel">
          <span className={cn(bone, "h-4 w-48")} />
          <span className={cn(bone, "h-3 w-80 max-w-full")} />
        </div>
        <div className="mx-panel mb-panel flex-1 uz-shimmer rounded-lg bg-weak" />
      </WbCard>
    </div>
  );
}

export function PatientProgress() {
  const { t, lang } = useLanguage();
  const copy = patientUiCopy[lang].progress;
  const [nonce, setNonce] = useState(0);
  const [result, setResult] = useState<{ nonce: number; data: OutcomeSummary | null; failed: boolean }>({
    nonce: -1,
    data: null,
    failed: false,
  });
  const retry = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    let active = true;
    const request = nonce;
    (async () => {
      try {
        const response = await apiFetch("/outcomes/my/summary");
        if (!response.ok) throw new Error(`outcomes/my/summary ${response.status}`);
        const payload = (await response.json()) as OutcomeSummary;
        if (active) setResult({ nonce: request, data: payload, failed: false });
      } catch {
        if (active) setResult({ nonce: request, data: null, failed: true });
      }
    })();
    return () => {
      active = false;
    };
  }, [nonce]);

  const settled = result.nonce === nonce;
  if (!settled) return <ProgressSkeleton label={t("ptProgressLoading", "Loading your progress")} />;
  if (result.failed || !result.data) return <ErrorState onRetry={retry} />;

  const data = result.data;
  const compliance = data.compliance ?? {};
  const trends = data.trends ?? {};
  const assessments = Object.entries(data.assessments ?? {}).filter(
    ([, a]) => a && typeof a.score_value === "number",
  );

  // Adherence is completed/total over the period. With nothing scheduled there
  // is no measurement: an API deployed before backend PR #94 still answers
  // `rate: 0, total: 0`, which rendered "Adherence 0%" to a patient who had
  // simply never been given a task. Zero scheduled is absent, not zero.
  const rate =
    typeof compliance.rate === "number" && !(compliance.total === 0)
      ? compliance.rate
      : null;
  const painTrend = trends.pain ?? null;
  const periodDays = typeof compliance.period_days === "number" && Number.isFinite(compliance.period_days)
    ? compliance.period_days
    : Number(compliance.period?.match(/^(\d+) days?$/i)?.[1]);
  const localizedPeriod = Number.isFinite(periodDays) && periodDays > 0
    ? counted(t, lang, "ptProgressPeriodDays", periodDays)
    : undefined;
  const periodHint = localizedPeriod ? t("ptProgressOverLast", "Over the last {period}").replace("{period}", localizedPeriod) : undefined;
  const thisWeek = trends.avg_pain_this_week;
  const lastWeek = trends.avg_pain_last_week;

  if (assessments.length === 0 && rate === null && !painTrend) {
    return (
      <EmptyState
        title={t("ptProgressEmptyTitle2", "No progress recorded yet.")}
        description={t("ptProgressEmptyBody2", "Your scores appear here once your care team records an assessment or you complete exercises.")}
      />
    );
  }

  const outOfTen = (value: number) => `${formatNumber(lang, value)}/10`;

  return (
    <div className="grid min-w-0 gap-section">
      {/* These labels live in JSX ATTRIBUTES, so check-hardcoded-copy.mjs -- which
          scans text between tags -- reported this file clean while the live
          Chrome pass found "Exercises done / Adherence / Over the last" rendering
          identically in uz, ru and uz-Cyrl. A figure the summary did not carry
          is a dash, never a zero. */}
      <StatStrip aria-label={t("ptProgressSummaryAria", "Progress summary")} className="grid-cols-2 xl:grid-cols-4">
        <StatCard
          label={t("ptAdherence", "Adherence")}
          hint={periodHint}
          value={rate !== null ? <span className="tabular-nums">{`${Math.round(rate)}%`}</span> : null}
        />
        <StatCard
          label={t("ptProgressExercisesDone", "Exercises done")}
          hint={periodHint}
          value={typeof compliance.completed === "number" && typeof compliance.total === "number" ? <span className="tabular-nums">{`${compliance.completed}/${compliance.total}`}</span> : null}
        />
        <StatCard
          label={t("ptProgressAvgPainThis", "Avg pain this week")}
          hint={
            painTrend ? (
              <span className={TREND_TEXT[painTrend] ?? "text-muted-foreground"}>
                {t("ptProgressPainTrend", "Pain trend")}: {painTrend in TREND_TEXT ? t(`ptProgressTrend_${painTrend}`, painTrend) : t("ptProgressTrend_unknown", "Unknown")}
              </span>
            ) : undefined
          }
          value={typeof thisWeek === "number" ? <span className="tabular-nums">{outOfTen(thisWeek)}</span> : null}
        />
        <StatCard
          label={t("ptProgressAvgPainLast", "Avg pain last week")}
          hint={painTrend ? t("ptProgressVsPrevWeek", "Compared with the previous week") : undefined}
          value={typeof lastWeek === "number" ? <span className="tabular-nums">{outOfTen(lastWeek)}</span> : null}
        />
      </StatStrip>

      {/* The pain SERIES, not the two averages above it.
          `trends.pain` gives the server's own verdict and `avg_pain_this_week` /
          `avg_pain_last_week` give two numbers; neither says on how many days a
          score was actually taken, and none of them is a trend a patient can
          read. GET /outcomes/my/chart-data?metric=pain has carried the dated
          assessments the whole time with no caller. It fetches itself so a slow
          or failing series never delays or breaks the summary above. */}
      <PatientPainTrend />

      {assessments.length > 0 ? (
        <WbCard aria-labelledby="pt-progress-assessments-title" className="@container">
          <WbHeader
            title={t("ptProgressLatestAssessments", "Latest assessments")}
            titleId="pt-progress-assessments-title"
            meta={copy.assessmentCount(assessments.length)}
            description={t("ptProgressRecordedBy", "Recorded by your care team.")}
          />
          <WbBody flush>
            <WbList>
              {assessments.map(([type, a]) => {
                const max = typeof a.score_max === "number" && a.score_max > 0 ? a.score_max : null;
                const pct = max ? Math.round(((a.score_value as number) / max) * 100) : null;
                const when = formatDate(a.assessed_at, lang);
                const label = t(`ptOutcomeType_${type}`, ASSESSMENT_FALLBACK[type] ?? type);
                return (
                  <li className="px-panel py-4" key={type}>
                    <article
                      aria-label={label}
                      className="grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-6 gap-y-3 @2xl:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_7rem]"
                      data-assessment={type}
                    >
                      <div className="grid min-w-0 gap-1">
                        <h3 className="break-words text-foreground">{label}</h3>
                        <p className="text-paragraph-xs break-words text-muted-foreground tabular-nums">
                          {[a.tool, a.body_region, when].filter(Boolean).join(" · ") || t("ptProgressRecordedBy", "Recorded by your care team.")}
                        </p>
                      </div>
                      <p className="text-right text-label-md text-foreground tabular-nums @2xl:order-last">
                        {a.score_value}
                        {max ? ` / ${max}` : ""}
                        {a.score_unit ? ` ${a.score_unit}` : ""}
                      </p>
                      {pct !== null ? (
                        <ProgressBar className="col-span-full @2xl:col-span-1" label={`${label}: ${t("ptOutcomeColScore", "Score")}`} showValue={false} value={pct} />
                      ) : (
                        <span aria-hidden="true" className="hidden @2xl:block" />
                      )}
                    </article>
                  </li>
                );
              })}
            </WbList>
          </WbBody>
        </WbCard>
      ) : null}
    </div>
  );
}
