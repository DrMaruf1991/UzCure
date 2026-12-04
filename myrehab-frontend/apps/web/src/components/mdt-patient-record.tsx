"use client";

import { useEffect, useState, type ReactNode } from "react";
import { AlertCircle, Lock } from "lucide-react";

import { ClinicalRecord } from "@/components/uz/patient360/clinical-record";
import {
  readContextEntry,
  type ContextEntry,
} from "@/components/uz/patient360/field-state";
import { Absent, Avatar, Badge, Button } from "@/components/uz/primitives";
import { Alert } from "@/components/uz/ui/alert";
import { Table, Td, Th, Tr } from "@/components/uz/ui/table";
import { TabPanel, Tabs } from "@/components/uz/ui/tabs";
import { WbBody, WbCard, WbHeader, WbList, WbListRow } from "@/components/uz/workbench";
import { apiFetch } from "@/lib/api";
import { codeText, fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { mdtCopy } from "@/lib/mdt-copy";

type Medication = { drug_name?: string | null; dose?: string | null; frequency?: string | null; indication?: string | null; is_active?: boolean };
type Symptom = { log_date?: string | null; pain_score?: number | null; pain_location?: string | null; notes?: string | null };
type SafetyAlert = { id: number; title: string; body?: string | null; priority: string; created_at?: string | null };
type Execution = { task_id: number; exercise_name: string; scheduled_date?: string | null; status: string; completed_sets?: number | null; prescribed_sets?: number | null };
type Exercise = { id: number; name: string; phase_number?: number | null; sets?: number | null; reps?: number | null; duration_minutes?: number | null; frequency?: string | null };
type Lab = { id: number; test_name: string; value: number; unit: string; reference_min?: number | null; reference_max?: number | null; is_abnormal: boolean; collected_at?: string | null };
type Vital = { id: number; systolic_bp?: number | null; diastolic_bp?: number | null; heart_rate?: number | null; spo2?: number | null; temperature?: number | null; recorded_at?: string | null };
type ClinicalDocument = { id: number; kind: string; filename: string; created_at?: string | null; text: string };
type PatientRecord = {
  patient: { id: number; name: string | null; date_of_birth: string | null };
  chart: { medications: Medication[]; recent_symptoms: Symptom[]; alerts: SafetyAlert[]; recent_task_executions: Execution[]; clinical_context: unknown[]; rehabilitation_context: unknown[] };
  plan: { status: string | null; current_phase_number: number | null; total_phases: number | null; exercises: Exercise[] } | null;
  labs: Lab[];
  vitals: Vital[];
  documents: ClinicalDocument[];
};
type Load = { state: "loading" } | { state: "error" } | { state: "withheld"; reason: string } | { state: "ready"; record: PatientRecord };

const TABS = ["overview", "medications", "plan", "labs", "vitals", "documents"] as const;
type Tab = (typeof TABS)[number];

/** The same field list Patient 360 shows: what the server sent, then every field it did not, as unknown. */
/* The chart builder states every vocabulary field since 2026-10-18 (engine chart_vocabulary);
   nothing is padded on the client. */
const entries = (raw: unknown[]): ContextEntry[] =>
  raw.map(readContextEntry).filter((e): e is ContextEntry => e !== null);

/** Why the server withheld the record, in the reader's language (spec §1 reason codes). */
function withheldText(reason: string, t: (key: string, fallback: string) => string): string {
  switch (reason) {
    case "outside_access_limited":
      return t("mdtRecordWithheld_outside_access_limited", "Your approved access to this patient is limited, so the full record is not shared.");
    case "case_limited":
      return t("mdtRecordWithheld_case_limited", "This case conference shares only a limited packet, not the full record.");
    case "case_closed":
      return t("mdtRecordWithheld_case_closed", "The case conference is closed, so its record is no longer shared.");
    case "access_expired":
      return t("mdtRecordWithheld_access_expired", "Record access ended 14 days after the meeting.");
    default:
      return t("mdtRecordWithheld_outside_access_not_approved", "Your clinic has no approved access request for this patient, so the record is not shared with you.");
  }
}

const EXEC_TONE: Record<string, "success" | "danger" | "warning" | "neutral"> = { completed: "success", flagged: "danger", skipped: "warning", missed: "warning" };

/** The patient's record as an MDT participant reads it; the server decides whether they may. */
export function MdtPatientRecord({ sessionId }: { sessionId: number }) {
  const { lang, t } = useLanguage();
  const copy = mdtCopy[lang];
  const [load, setLoad] = useState<Load>({ state: "loading" });
  const [tab, setTab] = useState<Tab>("overview");
  const [openDocument, setOpenDocument] = useState<number | null>(null);

  // One mount per case (the gate keys this component by session), so a new case starts at "loading".
  useEffect(() => {
    let active = true;
    apiFetch(`/mdt/sessions/${sessionId}/patient-record?lang=${encodeURIComponent(lang)}`)
      .then(async (response) => {
        if (!response.ok) throw new Error(`record ${response.status}`);
        const body = (await response.json()) as { available?: boolean; reason?: string } & Partial<PatientRecord>;
        if (!active) return;
        if (body.available === true) setLoad({ state: "ready", record: body as PatientRecord });
        else setLoad({ state: "withheld", reason: body.reason ?? "outside_access_not_approved" });
      })
      .catch(() => {
        if (active) setLoad({ state: "error" });
      });
    return () => {
      active = false;
    };
  }, [sessionId, lang]);

  const when = (value?: string | null) => formatDateTime(lang, value) || "—";
  const noneLabel = t("mdtRecordNone", "Nothing recorded.");
  const none = <p className="m-0 py-2 text-paragraph-sm text-muted-foreground">{noneLabel}</p>;
  const dash = <Absent label={noneLabel} />;
  const title = t("mdtRecordTitle", "Patient record");

  /* One frame for every state, so the card never changes its heading while it loads. */
  const frame = (body: ReactNode, description?: ReactNode, leading?: ReactNode) => (
    <WbCard aria-labelledby="mdt-record-title" data-testid="mdt-patient-record">
      <WbHeader description={description} leading={leading} title={title} titleId="mdt-record-title" />
      {body}
    </WbCard>
  );

  if (load.state === "loading")
    return frame(
      <WbBody aria-busy="true" className="grid gap-3" role="status">
        <span className="sr-only">{t("mdtRecordLoading", "Loading the patient record…")}</span>
        {["w-3/5", "w-4/5", "w-2/5"].map((width) => (
          <span aria-hidden="true" className={`h-4 animate-pulse rounded-sm bg-weak motion-reduce:animate-none ${width}`} key={width} />
        ))}
      </WbBody>,
    );
  if (load.state === "error")
    return frame(
      <WbBody>
        <Alert role="alert" status="error">{t("mdtRecordError", "The patient record could not be loaded.")}</Alert>
      </WbBody>,
    );
  if (load.state === "withheld")
    return frame(
      <WbBody>
        <Alert icon={<Lock className="size-5" />} size="large" status="information" title={copy.recordWithheldTitle}>
          {withheldText(load.reason, t)}
        </Alert>
      </WbBody>,
    );

  const { record } = load;
  const name = record.patient.name ?? `#${record.patient.id}`;
  const labels: Record<Tab, string> = {
    overview: t("mdtRecordTabOverview", "Overview"),
    medications: t("mdtRecordTabMedications", "Medications"),
    plan: t("mdtRecordTabPlan", "Rehab plan"),
    labs: t("mdtRecordTabLabs", "Lab results"),
    vitals: t("mdtRecordTabVitals", "Vital signs"),
    documents: t("mdtRecordTabDocuments", "Documents"),
  };
  const counts: Partial<Record<Tab, number>> = {
    medications: record.chart.medications.length,
    labs: record.labs.length,
    vitals: record.vitals.length,
    documents: record.documents.length,
  };

  const panels: Record<Tab, ReactNode> = {
    overview: (
      <div className="grid gap-4">
        <div className="grid gap-4 @2xl:grid-cols-2">
          <section aria-labelledby="mdt-record-alerts" className="grid content-start gap-1">
            <h3 className="text-label-sm text-foreground" id="mdt-record-alerts">{t("p360Alerts", "Safety alerts")}</h3>
            {record.chart.alerts.length ? (
              <WbList className="-mx-panel">
                {record.chart.alerts.map((alert) => (
                  <WbListRow className="items-start" key={alert.id}>
                    <AlertCircle aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-danger" />
                    <div className="grid min-w-0 flex-1 gap-0.5">
                      <p className="m-0 text-paragraph-sm text-foreground">{alert.title}</p>
                      <p className="m-0 text-paragraph-xs text-muted-foreground">
                        {codeText(t, "p360Priority_", String(alert.priority).toLowerCase())} · {when(alert.created_at)}
                      </p>
                    </div>
                  </WbListRow>
                ))}
              </WbList>
            ) : none}
          </section>
          <section aria-labelledby="mdt-record-symptoms" className="grid content-start gap-1">
            <h3 className="text-label-sm text-foreground" id="mdt-record-symptoms">{t("p360Symptoms", "Symptoms")}</h3>
            {record.chart.recent_symptoms.length ? (
              <WbList className="-mx-panel">
                {record.chart.recent_symptoms.map((symptom, index) => (
                  <WbListRow className="justify-between" key={`${symptom.log_date ?? "day"}-${index}`}>
                    <span className="min-w-0 text-paragraph-sm text-foreground">
                      {symptom.pain_score == null ? "—" : fill(t("mdtRecordPain", "Pain {score}/10"), { score: symptom.pain_score })}
                      {symptom.pain_location ? <span className="text-muted-foreground">{` · ${symptom.pain_location}`}</span> : null}
                    </span>
                    <span className="shrink-0 text-paragraph-xs text-muted-foreground tabular-nums">{when(symptom.log_date)}</span>
                  </WbListRow>
                ))}
              </WbList>
            ) : none}
          </section>
        </div>
        {/* Every field this record accounts for, as Patient 360 shows it; the two
            long ledgers scroll inside the card so the case below stays near. */}
        <section aria-label={copy.clinicalFields} className="relative grid max-h-[30rem] gap-3 overflow-y-auto overscroll-contain rounded-lg" tabIndex={0}>
          <ClinicalRecord
            description={t("p360ClinicalRecordDesc", "Every clinical field this record accounts for, including the ones nothing has been recorded against. An empty field is shown as an explicit state, never as a blank.")}
            emptyLabel={t("p360ClinicalRecordEmpty", "The clinical record did not load.")}
            entries={entries(record.chart.clinical_context)}
            id="mdt-clinical-record"
            title={t("p360ClinicalRecord", "Clinical record")}
          />
          <ClinicalRecord
            description={t("p360RehabRecordDesc", "The rehabilitation baseline this patient was assessed against, field by field, with what was measured and what was not.")}
            emptyLabel={t("p360RehabRecordEmpty", "The rehabilitation baseline did not load.")}
            entries={entries(record.chart.rehabilitation_context)}
            id="mdt-rehab-record"
            title={t("p360RehabRecord", "Rehabilitation baseline")}
          />
        </section>
      </div>
    ),
    medications: record.chart.medications.length ? (
      <Table caption={labels.medications} stack>
        <thead>
          <tr>
            <Th>{copy.medication}</Th>
            <Th>{copy.dose}</Th>
            <Th>{copy.frequency}</Th>
            <Th>{copy.indication}</Th>
          </tr>
        </thead>
        <tbody>
          {record.chart.medications.map((med, index) => (
            <Tr key={`${med.drug_name ?? "medication"}-${index}`}>
              <Td className="font-medium" data-lead="true">{med.drug_name ?? "—"}</Td>
              <Td data-label={copy.dose}>{med.dose || dash}</Td>
              <Td data-label={copy.frequency}>{med.frequency || dash}</Td>
              <Td data-label={copy.indication}>{med.indication || dash}</Td>
            </Tr>
          ))}
        </tbody>
      </Table>
    ) : none,
    plan: record.plan ? (
      <div className="grid gap-4">
        <div className="flex flex-wrap items-center gap-2 px-panel">
          <span className="text-paragraph-sm text-muted-foreground">{copy.planStatus}</span>
          <Badge dot tone="brand">{codeText(t, "gpPlanStatus_", record.plan.status)}</Badge>
          {record.plan.current_phase_number ? (
            <Badge tone="outline">
              {fill(t("mdtRecordPhase", "Phase {n}"), { n: record.plan.current_phase_number })}
              {record.plan.total_phases ? ` / ${record.plan.total_phases}` : ""}
            </Badge>
          ) : null}
        </div>
        <Table caption={labels.plan} stack>
          <thead>
            <tr>
              <Th>{copy.exercise}</Th>
              <Th>{copy.phase}</Th>
              <Th>{copy.load}</Th>
              <Th>{copy.frequency}</Th>
            </tr>
          </thead>
          <tbody>
            {record.plan.exercises.map((exercise) => (
              <Tr key={exercise.id}>
                <Td className="font-medium" data-lead="true">{exercise.name}</Td>
                <Td className="tabular-nums" data-label={copy.phase}>{exercise.phase_number ?? 1}</Td>
                <Td className="tabular-nums" data-label={copy.load}>{`${exercise.sets ?? "—"} × ${exercise.reps ?? "—"}`}</Td>
                <Td data-label={copy.frequency}>{exercise.frequency || dash}</Td>
              </Tr>
            ))}
          </tbody>
        </Table>
        <section aria-labelledby="mdt-record-adherence" className="grid gap-1 px-panel">
          <h3 className="text-label-sm text-foreground" id="mdt-record-adherence">{t("mdtRecordAdherence", "Recent exercise sessions")}</h3>
          {record.chart.recent_task_executions.length ? (
            <WbList className="-mx-panel">
              {record.chart.recent_task_executions.map((execution) => (
                <WbListRow className="flex-wrap justify-between" key={execution.task_id}>
                  <span className="grid min-w-0 gap-0.5">
                    <span className="text-paragraph-sm text-foreground">{execution.exercise_name}</span>
                    <span className="text-paragraph-xs text-muted-foreground tabular-nums">{when(execution.scheduled_date)}</span>
                  </span>
                  <Badge dot tone={EXEC_TONE[execution.status] ?? "neutral"}>{codeText(t, "mdtExecStatus_", execution.status)}</Badge>
                </WbListRow>
              ))}
            </WbList>
          ) : none}
        </section>
      </div>
    ) : (
      <p className="m-0 py-2 text-paragraph-sm text-muted-foreground">{t("mdtRecordNoPlan", "No current rehab plan.")}</p>
    ),
    labs: record.labs.length ? (
      <Table caption={labels.labs} stack>
        <thead>
          <tr>
            <Th>{copy.test}</Th>
            <Th align="end">{copy.result}</Th>
            <Th>{copy.range}</Th>
            <Th>{copy.collected}</Th>
          </tr>
        </thead>
        <tbody>
          {record.labs.map((lab) => (
            <Tr key={lab.id}>
              <Td className="font-medium" data-lead="true">{lab.test_name}</Td>
              <Td align="end" data-label={copy.result}>
                <span className="inline-flex flex-wrap items-center justify-end gap-2">
                  {lab.is_abnormal ? <Badge tone="danger">{t("mdtRecordAbnormal", "Abnormal")}</Badge> : null}
                  <span>{lab.value} {lab.unit}</span>
                </span>
              </Td>
              <Td className="tabular-nums" data-label={copy.range}>
                {lab.reference_min != null && lab.reference_max != null ? `${lab.reference_min}–${lab.reference_max}` : dash}
              </Td>
              <Td className="whitespace-nowrap" data-label={copy.collected}>{when(lab.collected_at)}</Td>
            </Tr>
          ))}
        </tbody>
      </Table>
    ) : none,
    vitals: record.vitals.length ? (
      <Table caption={labels.vitals} stack>
        <thead>
          <tr>
            <Th>{copy.recorded}</Th>
            <Th align="end">{t("mdtRecordVitalBp", "Blood pressure")}</Th>
            <Th align="end">{t("mdtRecordVitalHr", "Heart rate")}</Th>
            <Th align="end">{copy.spo2}</Th>
            <Th align="end">{t("mdtRecordVitalTemp", "Temperature")}</Th>
          </tr>
        </thead>
        <tbody>
          {record.vitals.map((vital) => (
            <Tr key={vital.id}>
              <Td className="whitespace-nowrap" data-lead="true">{when(vital.recorded_at)}</Td>
              <Td align="end" data-label={t("mdtRecordVitalBp", "Blood pressure")}>
                {vital.systolic_bp != null && vital.diastolic_bp != null ? `${vital.systolic_bp}/${vital.diastolic_bp}` : dash}
              </Td>
              <Td align="end" data-label={t("mdtRecordVitalHr", "Heart rate")}>{vital.heart_rate ?? dash}</Td>
              <Td align="end" data-label={copy.spo2}>{vital.spo2 != null ? `${vital.spo2}%` : dash}</Td>
              <Td align="end" data-label={t("mdtRecordVitalTemp", "Temperature")}>{vital.temperature ?? dash}</Td>
            </Tr>
          ))}
        </tbody>
      </Table>
    ) : none,
    documents: record.documents.length ? (
      <WbList className="-mx-panel">
        {record.documents.map((document) => (
          <WbListRow className="grid gap-2" key={document.id}>
            <div className="flex min-w-0 flex-wrap items-center justify-between gap-3">
              <div className="grid min-w-0 gap-0.5">
                <p className="m-0 truncate text-label-sm text-foreground">{document.filename}</p>
                <p className="m-0 text-paragraph-xs text-muted-foreground">
                  {codeText(t, "mdtDocKind_", document.kind)} · {when(document.created_at)}
                </p>
              </div>
              <Button aria-expanded={openDocument === document.id} onClick={() => setOpenDocument(openDocument === document.id ? null : document.id)} size="sm" variant="secondary">
                {t("mdtRecordDocOpen", "Show text")}
              </Button>
            </div>
            {openDocument === document.id ? (
              <pre className="m-0 max-h-72 overflow-auto rounded-md bg-surface-2 p-3 font-sans text-paragraph-sm whitespace-pre-wrap text-foreground">{document.text}</pre>
            ) : null}
          </WbListRow>
        ))}
      </WbList>
    ) : none,
  };

  /* Tables run edge to edge; prose panels keep the card's padding. */
  const flush = tab === "medications" || tab === "labs" || tab === "vitals" || (tab === "plan" && Boolean(record.plan));

  return frame(
    <div className="@container">
      <Tabs
        className="[&_[role=tablist]]:px-panel"
        items={TABS.map((key) => ({ value: key, label: labels[key], count: counts[key] || undefined }))}
        label={title}
        onValueChange={setTab}
        value={tab}
      >
        <TabPanel className={flush ? "pt-0 pb-2" : "p-panel"} value={tab}>
          <div className="contents" data-mdt-record-panel={tab}>{panels[tab]}</div>
        </TabPanel>
      </Tabs>
    </div>,
    <>
      <span className="font-medium text-foreground" translate="no">{name}</span>
      {record.patient.date_of_birth ? ` · ${fill(t("mdtRecordBorn", "Born {date}"), { date: formatDateTime(lang, record.patient.date_of_birth) })}` : ""}
    </>,
    <Avatar className="size-8 text-xs" name={name} />,
  );
}
