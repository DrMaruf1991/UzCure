"use client";

/**
 * The Monitoring page's population band and its reading marks.
 *
 *   Meter          one 7-day reading on its own scale (pain 0–10, adherence
 *                  0–100%). A reading the server did not send is drawn as an
 *                  empty dashed track and says "Not reported" — never as a
 *                  zero, never as normal.
 *   Readings       a patient's two 7-day readings, stacked
 *   PopulationBand three peer cards: the population by monitoring state, the
 *                  7-day reporting coverage and the open signals. Every line
 *                  in them filters the list below.
 */
import type { ReactNode } from "react";
import { AlertTriangle, Bell, FlaskConical, ShieldAlert } from "lucide-react";

import { cn } from "@/lib/utils";
import type { LanguageCode, Translate } from "@/lib/i18n";
import { formatNumber } from "@/lib/i18n/datetime";
import type { MonitoringCopy } from "@/lib/monitoring-copy";
import { Button } from "../primitives";
import { WbBody, WbCard, WbFooter, WbHeader } from "../workbench";
import {
  adherenceReading,
  painReading,
  patientObserved,
  STATE_ORDER,
  STATE_SWATCH,
  stateKeyOf,
  stateLabel,
  type Filter,
  type PatientRiskScore,
  type StateKey,
  type View,
} from "./model";

/* ─── readings ─── */

export function Meter({
  label,
  value,
  max,
  display,
  notReported,
  size = "sm",
}: {
  label: string;
  value: number | null;
  max: number;
  display: string;
  notReported: string;
  size?: "sm" | "md";
}) {
  const pct = value === null ? 0 : Math.max(0, Math.min(100, (value / max) * 100));
  return (
    <div className="grid min-w-0 gap-1" data-reported={value === null ? "false" : "true"}>
      <div className={cn("flex min-w-0 items-baseline justify-between gap-2", size === "md" ? "text-paragraph-sm" : "text-paragraph-xs")}>
        <span className="min-w-0 truncate text-muted-foreground">{label}</span>
        {value === null ? (
          <span className="shrink-0 text-soft-foreground">{notReported}</span>
        ) : (
          <span className="shrink-0 font-medium text-foreground tabular-nums">{display}</span>
        )}
      </div>
      <span
        aria-hidden="true"
        className={cn(
          "block overflow-hidden rounded-full",
          size === "md" ? "h-2" : "h-1.5",
          value === null ? "border border-dashed border-line-strong" : "bg-weak",
        )}
      >
        {value === null ? null : <span className="block h-full rounded-full bg-primary" style={{ width: `${pct}%` }} />}
      </span>
    </div>
  );
}

export function Readings({ patient, copy, lang, size = "sm" }: { patient: PatientRiskScore; copy: MonitoringCopy; lang: LanguageCode; size?: "sm" | "md" }) {
  const pain = painReading(patient);
  const adherence = adherenceReading(patient);
  return (
    <div className={cn("grid min-w-0", size === "md" ? "gap-4" : "gap-2 @xl:@max-4xl:grid-cols-2 @xl:@max-4xl:gap-x-6")}>
      <span className="sr-only">{copy.readings.average}</span>
      <Meter
        display={pain === null ? "" : `${formatNumber(lang, pain, { maximumFractionDigits: 1 })}/10`}
        label={copy.readings.pain}
        max={10}
        notReported={copy.readings.notReported}
        size={size}
        value={pain}
      />
      <Meter
        display={adherence === null ? "" : `${formatNumber(lang, Math.round(adherence))}%`}
        label={copy.readings.adherence}
        max={100}
        notReported={copy.readings.notReported}
        size={size}
        value={adherence}
      />
    </div>
  );
}

/* ─── the population band ─── */

function FilterLine({
  pressed,
  onClick,
  lead,
  label,
  value,
  extra,
  muted,
}: {
  pressed: boolean;
  onClick: () => void;
  lead: ReactNode;
  label: string;
  value: string;
  extra?: string;
  muted?: boolean;
}) {
  return (
    <li>
      <button
        aria-pressed={pressed}
        className={cn(
          "flex min-h-10 w-full items-center gap-3 rounded-md px-2 text-left transition-colors duration-200 hover:bg-weak aria-pressed:bg-primary-soft",
          "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring",
        )}
        onClick={onClick}
        type="button"
      >
        {lead}
        <span className="min-w-0 flex-1 text-paragraph-sm text-foreground">{label}</span>
        <span className={cn("text-label-sm tabular-nums", muted ? "text-soft-foreground" : "text-foreground")}>{value}</span>
        {extra !== undefined ? <span className="w-10 text-right text-paragraph-xs text-muted-foreground tabular-nums">{extra}</span> : null}
      </button>
    </li>
  );
}

export function PopulationBand({
  patients,
  total,
  copy,
  lang,
  t,
  filter,
  onFilter,
  onView,
}: {
  patients: PatientRiskScore[];
  total: number;
  copy: MonitoringCopy;
  lang: LanguageCode;
  t: Translate;
  filter: Filter;
  onFilter: (filter: Filter) => void;
  onView: (view: View) => void;
}) {
  const num = (value: number) => formatNumber(lang, value);
  const counts = new Map<StateKey, number>();
  for (const patient of patients) {
    const key = stateKeyOf(patient);
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  const groups = STATE_ORDER.filter((key) => (counts.get(key) ?? 0) > 0);
  const listed = patients.length || 1;

  const reported = patients.filter(patientObserved).length;
  const pain = patients.filter((p) => painReading(p) !== null).length;
  const tasks = patients.filter((p) => adherenceReading(p) !== null).length;
  const plans = patients.filter((p) => p.active_plan).length;

  const urgent = patients.filter((p) => p.risk_level === "critical" || p.risk_level === "high").length;
  const flags = patients.reduce((sum, p) => sum + Math.max(p.unreviewed_task_safety_flags ?? 0, p.task_safety_flags?.length ?? 0), 0);
  const alerts = patients.reduce((sum, p) => sum + p.unresolved_alerts, 0);
  const labs = patients.reduce((sum, p) => sum + p.abnormal_labs, 0);

  const toggle = (next: Filter) => onFilter(filter === next ? "all" : next);
  const signalIcon = "size-4 shrink-0 text-soft-foreground";

  return (
    <section aria-label={copy.pageLabel} className="grid min-w-0 gap-section md:grid-cols-2 xl:grid-cols-3">
      <WbCard aria-labelledby="mon-population-title">
        <WbHeader meta={copy.population.assigned(total)} title={copy.population.title} titleId="mon-population-title" />
        <WbBody className="grid content-start gap-3">
          {/* The bar is the legend's picture; the legend carries the words. */}
          <div aria-hidden="true" className="flex h-2.5 w-full gap-0.5 overflow-hidden rounded-full bg-weak">
            {groups.map((key) => (
              <span className={cn("h-full min-w-1", STATE_SWATCH[key])} key={key} style={{ flexGrow: counts.get(key) ?? 0, flexBasis: 0 }} />
            ))}
          </div>
          <ul aria-label={copy.population.description} className="m-0 -mx-2 grid list-none gap-0.5 p-0">
            {groups.map((key) => {
              const count = counts.get(key) ?? 0;
              return (
                <FilterLine
                  extra={copy.population.share(num(Math.round((count / listed) * 100)))}
                  key={key}
                  label={stateLabel(key, copy, t)}
                  lead={
                    <span
                      aria-hidden="true"
                      className={cn("size-2.5 shrink-0 rounded-full", STATE_SWATCH[key], key === "unconfirmed" && "bg-transparent ring-1 ring-line-strong ring-inset")}
                    />
                  }
                  onClick={() => toggle(key)}
                  pressed={filter === key}
                  value={num(count)}
                />
              );
            })}
          </ul>
        </WbBody>
      </WbCard>

      <WbCard aria-labelledby="mon-reporting-title">
        <WbHeader title={copy.reporting.title} titleId="mon-reporting-title" />
        <WbBody className="grid content-start gap-4">
          <div className="grid gap-2">
            <p className="m-0 flex items-baseline gap-1 text-foreground tabular-nums">
              <span className="text-title-h4">{num(reported)}</span>
              <span className="text-paragraph-sm text-muted-foreground">/ {num(patients.length)}</span>
            </p>
            <p className="m-0 text-paragraph-xs text-muted-foreground">{copy.reporting.reported(num(reported), num(patients.length))}</p>
            <span aria-hidden="true" className="block h-2 overflow-hidden rounded-full bg-weak">
              <span className="block h-full rounded-full bg-primary" style={{ width: `${(reported / listed) * 100}%` }} />
            </span>
          </div>
          <div className="grid gap-3">
            {[
              { key: "pain", label: copy.reporting.pain, value: pain },
              { key: "tasks", label: copy.reporting.tasks, value: tasks },
              { key: "plan", label: copy.reporting.plan, value: plans },
            ].map((item) => (
              <Meter
                display={`${num(item.value)} / ${num(patients.length)}`}
                key={item.key}
                label={item.label}
                max={listed}
                notReported=""
                value={item.value}
              />
            ))}
          </div>
        </WbBody>
        {reported < patients.length || plans < patients.length ? (
          <WbFooter>
            <Button onClick={() => onView("missing")} size="sm" variant="secondary">
              {copy.reporting.showMissing}
            </Button>
          </WbFooter>
        ) : null}
      </WbCard>

      <WbCard aria-labelledby="mon-signals-title" className="md:col-span-2 xl:col-span-1">
        <WbHeader description={copy.signals.description} title={copy.signals.title} titleId="mon-signals-title" />
        <WbBody className="grid content-start">
          <ul className="m-0 -mx-2 grid list-none gap-x-6 gap-y-0.5 p-0 md:max-xl:grid-cols-2">
            <FilterLine label={copy.summary.urgent} lead={<AlertTriangle aria-hidden="true" className={signalIcon} />} muted={!urgent} onClick={() => toggle("urgent")} pressed={filter === "urgent"} value={num(urgent)} />
            <FilterLine label={copy.summary.flags} lead={<ShieldAlert aria-hidden="true" className={signalIcon} />} muted={!flags} onClick={() => toggle("flagged")} pressed={filter === "flagged"} value={num(flags)} />
            <FilterLine label={copy.summary.alerts} lead={<Bell aria-hidden="true" className={signalIcon} />} muted={!alerts} onClick={() => toggle("alerts")} pressed={filter === "alerts"} value={num(alerts)} />
            <FilterLine label={copy.summary.labs} lead={<FlaskConical aria-hidden="true" className={signalIcon} />} muted={!labs} onClick={() => toggle("labs")} pressed={filter === "labs"} value={num(labs)} />
          </ul>
        </WbBody>
      </WbCard>
    </section>
  );
}
