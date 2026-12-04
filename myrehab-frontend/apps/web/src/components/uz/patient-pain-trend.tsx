"use client";

/**
 * The patient's pain score over the last 30 days.
 *
 * WHO IS LOOKING: the patient, on /dashboard/patient-progress.
 * WHAT THEY ARE ASKING: "is my pain actually going down, or does it just feel
 * that way today?"
 * WHAT FOLLOWS FROM THE ANSWER: whether they keep going as prescribed, or raise
 * it with their care team at the next contact. It is deliberately not a
 * diagnosis, and no copy here infers one from the shape of the line.
 * WHY A CHART AND NOT THE TABLE OR A SENTENCE: the question is about DIRECTION
 * over a month. The screen already shows the two numbers a sentence can carry —
 * this week's and last week's average — and a patient cannot get direction out
 * of a column of dates without doing the differencing themselves. It is also the
 * one place where the gaps matter as much as the values: seeing that four
 * readings were taken in thirty days is itself the answer to "why does my care
 * team keep asking me to record this".
 *
 * WHAT EXACT DATA SUPPORTS IT — GET /api/outcomes/my/chart-data?metric=pain&days=30
 * (app/api/endpoints/outcomes.py:289-334), which returns
 *     { metric: "pain", unit: string|null,
 *       data: [{ date: "YYYY-MM-DD", value: number, max: number|null }] }
 * straight out of the patient's own OutcomeAssessment rows, ordered oldest
 * first. Days on which nothing was assessed are simply ABSENT from the array —
 * the handler zero-fills nothing — and `max` is the assessment's own
 * `score_max`, which is where the y-axis ceiling comes from rather than from a
 * number chosen here.
 *
 * WHY THIS ENDPOINT AND NOT THE ONE THE SCREEN ALREADY CALLS. /outcomes/my/summary
 * carries no dated array at all: five latest-value objects and two week
 * averages. The series has existed on the server the whole time and no screen
 * read it, so the patient was shown "avg pain this week 4" and "last week 5" and
 * nothing else. Charting the summary would have meant drawing a two-point line
 * between two browser-side averages, which is precisely the invented data this
 * product refuses.
 *
 * The chart is FIRST-PARTY ONLY in its own layer: everything about states,
 * gaps, axis, accessibility and the table equivalent lives in components/uz/charts.
 */
import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { ObservationTrend, parseSeries, type ParsedSeries } from "./charts";
import { counted } from "@/lib/i18n/counted";

const WINDOW_DAYS = 30;
const EMPTY: ParsedSeries = { metric: null, unit: null, observations: [], rejected: 0 };

export function PatientPainTrend() {
  const { t, lang } = useLanguage();
  const [nonce, setNonce] = useState(0);
  const [result, setResult] = useState<{ nonce: number; series: ParsedSeries; failed: boolean; readAt: string | null }>({
    nonce: -1,
    series: EMPTY,
    failed: false,
    readAt: null,
  });
  const retry = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    let active = true;
    const request = nonce;
    (async () => {
      try {
        const response = await apiFetch(`/outcomes/my/chart-data?metric=pain&days=${WINDOW_DAYS}`);
        if (!response.ok) throw new Error(`outcomes/my/chart-data ${response.status}`);
        const payload: unknown = await response.json();
        /* The handler answers `{"error": "Invalid metric"}` with HTTP 200 for a
           metric it does not know, and FastAPI then strips it to an all-null
           object. A 200 that carries no `data` array has not met the contract,
           so it is a failure, not an empty period — the difference matters: one
           says "nothing was recorded", the other says "we do not know". */
        const hasData = Array.isArray((payload as { data?: unknown } | null)?.data);
        if (!active) return;
        if (!hasData) {
          setResult({ nonce: request, series: EMPTY, failed: true, readAt: null });
          return;
        }
        setResult({ nonce: request, series: parseSeries(payload), failed: false, readAt: new Date().toISOString() });
      } catch {
        if (active) setResult({ nonce: request, series: EMPTY, failed: true, readAt: null });
      }
    })();
    return () => {
      active = false;
    };
  }, [nonce]);

  const settled = result.nonce === nonce;

  return (
    <ObservationTrend
      chartId="patient-pain-trend"
      emptyBody={t(
        "ptPainTrendEmptyBody",
        "No pain score was recorded in this period. That is not a score of zero — it means no assessment was taken.",
      )}
      emptyTitle={t("ptPainTrendEmptyTitle", "No pain score recorded in the last 30 days.")}
      failed={settled && result.failed}
      loading={!settled}
      onRetry={retry}
      question={t("ptPainTrendQuestion", "Is my pain going down over the last month, and on how many days was it actually measured?")}
      readAt={result.readAt}
      series={result.series}
      source={t("ptPainTrendSource", "Assessments recorded by your care team")}
      timeframe={counted(t, lang, "ptPainTrendTimeframe", WINDOW_DAYS)}
      title={t("ptPainTrendTitle", "Pain score over time")}
    />
  );
}
