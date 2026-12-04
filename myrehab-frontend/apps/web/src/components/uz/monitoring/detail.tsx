"use client";

/**
 * One patient's monitoring panel: the kit Drawer (a sheet from the right, a
 * bottom sheet on a phone) opened from a list row. It reads only what the
 * page already fetched — the workload record and, once loaded, the open
 * alerts — and offers the same two actions the row does: continue the plan
 * after a safety flag (through the page's one confirmation) and open the
 * chart. Its content renders only while it is open.
 */
import type { ReactNode } from "react";
import { ArrowUpRight } from "lucide-react";

import type { LanguageCode, Translate } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { severityLabel } from "@/lib/i18n/enum";
import type { MonitoringCopy } from "@/lib/monitoring-copy";
import { patientChartHref } from "@/lib/links";
import { Badge, Button, LinkButton } from "../primitives";
import { Alert } from "../ui/alert";
import { Drawer } from "../ui/modal";
import { WbFacts } from "../workbench";
import { Readings } from "./overview";
import { concernText, patientObserved, severityTone, STATE_TONE, stateKeyOf, stateLabel, type AlertItem, type FetchState, type PatientRiskScore } from "./model";

function Section({ title, id, children }: { title: string; id: string; children: ReactNode }) {
  return (
    <section aria-labelledby={id} className="grid gap-3 border-t border-line pt-5 first:border-t-0 first:pt-0">
      <h3 className="text-label-sm text-foreground" id={id}>
        {title}
      </h3>
      {children}
    </section>
  );
}

export function PatientMonitoringDrawer({
  patient,
  onClose,
  copy,
  lang,
  t,
  lastActivity,
  alerts,
  onRetryAlerts,
  reviewingTask,
  onReview,
}: {
  patient: PatientRiskScore | null;
  onClose: () => void;
  copy: MonitoringCopy;
  lang: LanguageCode;
  t: Translate;
  lastActivity: (patient: PatientRiskScore) => string;
  alerts: FetchState<AlertItem[]>;
  onRetryAlerts: () => void;
  reviewingTask: number | null;
  onReview: (patient: PatientRiskScore, flag: { taskId: number; exercise: string }) => void;
}) {
  const key = patient ? stateKeyOf(patient) : null;
  const d = copy.detail;
  const patientAlerts = patient ? (alerts.data ?? []).filter((alert) => alert.patient_id === patient.patient_id) : [];
  const flags = patient?.task_safety_flags ?? [];

  return (
    <Drawer
      description={patient ? `${copy.patientId(patient.patient_id)} · ${concernText(patient, copy)}` : undefined}
      footer={
        patient ? (
          <>
            <Button data-autofocus="" onClick={onClose} size="sm" variant="secondary">
              {d.close}
            </Button>
            <LinkButton href={patientChartHref(patient.patient_id)} size="sm" variant="primary">
              {copy.openChart}
              <ArrowUpRight aria-hidden="true" className="size-4" />
            </LinkButton>
          </>
        ) : null
      }
      onClose={onClose}
      open={patient !== null}
      title={patient ? <span translate="no">{patient.patient_name}</span> : ""}
    >
      {patient && key ? (
        <div className="grid gap-5" data-monitoring-detail={patient.patient_id}>
          <div className="flex flex-wrap items-center gap-2">
            <Badge className="h-auto min-h-6 py-1 whitespace-normal" dot tone={STATE_TONE[key]}>
              {stateLabel(key, copy, t)}
            </Badge>
          </div>

          <Section id="mon-detail-readings" title={d.readings}>
            {patientObserved(patient) ? null : (
              <Alert size="small" status="warning" title={d.notObservedTitle} variant="lighter">
                {d.notObservedBody}
              </Alert>
            )}
            <Readings copy={copy} lang={lang} patient={patient} size="md" />
          </Section>

          <Section id="mon-detail-record" title={d.record}>
            <WbFacts
              items={[
                { key: "activity", label: d.lastActivity, value: lastActivity(patient) },
                { key: "plan", label: d.plan, value: patient.active_plan ? d.planOnFile : copy.noActivePlan },
                { key: "alerts", label: copy.summary.alerts, value: formatNumber(lang, patient.unresolved_alerts) },
                { key: "labs", label: copy.summary.labs, value: formatNumber(lang, patient.abnormal_labs) },
              ]}
            />
          </Section>

          <Section id="mon-detail-flags" title={d.flagsTitle}>
            {flags.length ? (
              <ul className="m-0 grid list-none gap-3 p-0">
                {flags.map((flag) => {
                  const busy = reviewingTask === flag.task_id;
                  return (
                    <li className="grid gap-2 rounded-lg p-3 ring-1 ring-line ring-inset" key={flag.task_id}>
                      <div className="flex flex-wrap items-baseline justify-between gap-2">
                        <span className="text-label-sm text-foreground">{flag.exercise_name}</span>
                        <span className="text-paragraph-xs text-muted-foreground tabular-nums">
                          {d.scheduled}: {formatDateTime(lang, flag.scheduled_date)}
                        </span>
                      </div>
                      {flag.reason ? <p className="m-0 text-paragraph-sm text-foreground">{flag.reason}</p> : null}
                      <p className="m-0 text-paragraph-xs text-muted-foreground">
                        {flag.patient_acknowledged ? copy.concern.patientAcknowledged : copy.concern.patientNotAcknowledged}
                      </p>
                      <Button
                        className="h-auto min-h-10 justify-self-start py-2 text-left whitespace-normal"
                        disabled={busy}
                        onClick={() => onReview(patient, { taskId: flag.task_id, exercise: flag.exercise_name })}
                        size="sm"
                        variant="secondary"
                      >
                        {busy ? copy.concern.reviewing : copy.concern.review}
                      </Button>
                    </li>
                  );
                })}
              </ul>
            ) : (
              <p className="m-0 text-paragraph-sm text-muted-foreground">{d.noFlags}</p>
            )}
          </Section>

          <Section id="mon-detail-alerts" title={d.alertsTitle}>
            {alerts.status === "error" ? (
              <div className="grid gap-2">
                <p className="m-0 text-paragraph-sm text-muted-foreground" role="status">
                  {d.alertsError}
                </p>
                <Button className="justify-self-start" onClick={onRetryAlerts} size="sm" variant="secondary">
                  {d.retry}
                </Button>
              </div>
            ) : alerts.status !== "ready" ? (
              <p aria-busy="true" className="m-0 text-paragraph-sm text-muted-foreground" role="status">
                {d.alertsLoading}
              </p>
            ) : patientAlerts.length ? (
              <ul className="m-0 grid list-none divide-y divide-line p-0">
                {patientAlerts.map((alert) => (
                  <li className="grid gap-1.5 py-3 first:pt-0 last:pb-0" key={alert.id}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <Badge tone={severityTone(alert.severity)}>{severityLabel(alert.severity, t)}</Badge>
                      {alert.created_at ? (
                        <time className="text-paragraph-xs text-muted-foreground tabular-nums" dateTime={alert.created_at}>
                          {formatDateTime(lang, alert.created_at)}
                        </time>
                      ) : null}
                    </div>
                    <p className="m-0 text-paragraph-sm text-foreground">{alert.message}</p>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="m-0 text-paragraph-sm text-muted-foreground">{d.noAlerts}</p>
            )}
          </Section>
        </div>
      ) : null}
    </Drawer>
  );
}
