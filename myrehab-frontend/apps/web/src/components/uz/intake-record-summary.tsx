"use client";

/**
 * What the patient record already says, on the screen that used to ask for it
 * again.
 *
 * Context, not the task: a heading, the facts as badges, and one action. Every
 * fact is a count or a dated value read straight from
 * `GET /doctor-patient/patient/{id}/chart`; none of them is derived, inferred
 * or thresholded here. The one action copies the same record into the
 * case-history field, where the doctor reads and edits it before generating.
 *
 * The facts are text, not controls: a doctor scanning them is reading, not
 * choosing, and every interactive target in the authenticated workspace has to
 * clear 40x40px (e2e/authenticated-target-size.spec.ts).
 *
 * The failure states are separate on purpose. A record that cannot be READ is
 * not a record that is EMPTY, and neither is a patient whose chart this doctor
 * may not open; saying "nothing recorded" for a 500 would be the intake screen
 * telling a clinician the patient has no medications because a request failed.
 */
import type { ReactNode } from "react";

import { formatDateTime } from "@/lib/i18n/datetime";
import { fill, useLanguage } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { contextValueText, summariseRecord, type RecordState } from "@/components/uz/intake-patient-record";
import { Button, LinkButton } from "./primitives";
import { RiIcon, StatusBadge, Tag } from "./align";

type ContextEntry = { field: string; value: Parameters<typeof contextValueText>[0] };

/* A fact read from the record: a badge that wraps rather than cutting a
   medication list short, with an icon that says which kind of fact it is. */
function Fact({ icon, tone = "neutral", children }: { icon?: string; tone?: "neutral" | "danger"; children: ReactNode }) {
  return tone === "danger" ? (
    <StatusBadge className="min-h-7 whitespace-normal" icon={icon ?? "error-warning-fill"} status="danger">
      <span className="min-w-0">{children}</span>
    </StatusBadge>
  ) : (
    <Tag className="min-h-7 whitespace-normal" icon={icon}>
      <span className="min-w-0">{children}</span>
    </Tag>
  );
}

/* The chart's own context entries: a disclosure under the facts. */
function ContextFacts({ label, entries }: { label: string; entries: ReadonlyArray<ContextEntry> }) {
  const { t } = useLanguage();
  return (
    <details className="group/ctx basis-full">
      <summary className="inline-flex min-h-10 cursor-pointer list-none items-center gap-1.5 rounded-md pr-2 text-label-xs text-muted-foreground hover:text-foreground [&::-webkit-details-marker]:hidden">
        <RiIcon className="text-lg transition-transform duration-200 group-open/ctx:rotate-90" name="arrow-right-s-line" />
        {label}
      </summary>
      <dl className="m-0 grid gap-x-6 gap-y-3 rounded-[10px] bg-surface-1 p-3 ring-1 ring-line ring-inset sm:grid-cols-2">
        {entries.map((entry, index) => (
          <div key={`${entry.field}:${index}`} className="grid min-w-0 content-start gap-0.5">
            <dt className="text-paragraph-xs text-muted-foreground">{t(`intakeCtx_${entry.field}`, "") || t("planFieldOther", "Other detail")}</dt>
            <dd className="m-0 text-paragraph-sm break-words text-foreground">{contextValueText(entry.value)}</dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

export function IntakeRecordSummary({
  state,
  chartHref,
  chartLabel,
  onCopy,
  onRetry,
  copied,
  disabled,
}: {
  state: RecordState;
  /** The full record this row summarises; null while no patient is bound. */
  chartHref: string | null;
  chartLabel: string;
  onCopy: () => void;
  onRetry: () => void;
  copied: boolean;
  disabled?: boolean;
}) {
  const { lang, t } = useLanguage();
  const title = t("intakeRecordTitle", "From the patient record");

  /* The way through to the whole record belongs beside the summary of it, and
     it is offered in every state — a chart that could not be READ here is
     still a chart the doctor can open. */
  const chart = chartHref ? (
    <LinkButton href={chartHref} size="sm" variant="ghost">
      {chartLabel}
    </LinkButton>
  ) : null;

  /* One frame for every state: the heading and its actions on one line, the
     state's content under it. */
  const frame = (body: ReactNode, actions?: ReactNode, busy = false) => (
    <section aria-label={title} aria-busy={busy || undefined} className="grid min-w-0 gap-2">
      <div className="flex min-h-10 flex-wrap items-center justify-between gap-x-2 gap-y-1">
        <h4 className="flex items-center gap-1.5 text-label-sm text-foreground"><RiIcon className="text-base text-soft-foreground" name="profile-line" />{title}</h4>
        {actions || chart ? (
          <div className="flex flex-wrap items-center gap-1">
            {actions}
            {chart}
          </div>
        ) : null}
      </div>
      {body}
    </section>
  );
  const note = (text: string) => (
    <p className="m-0 text-paragraph-sm text-muted-foreground" role="status">
      {text}
    </p>
  );

  if (state.status === "idle") return null;

  if (state.status === "loading")
    return frame(
      <div role="status" className="flex flex-wrap gap-2">
        <span className="sr-only">{t("intakeRecordLoading", "Reading the patient record…")}</span>
        {["w-40", "w-28", "w-36"].map((width) => (
          <span key={width} aria-hidden="true" className={cn("h-7 animate-pulse rounded-sm bg-weak motion-reduce:animate-none", width)} />
        ))}
      </div>,
      null,
      true,
    );

  if (state.status === "forbidden")
    return frame(note(t("intakeRecordForbidden", "This patient's record is not open to you, so nothing from it can be reused here.")));

  if (state.status === "error")
    return frame(
      note(
        t(
          "intakeRecordUnavailable",
          "The patient record could not be read, so nothing was reused from it. The case history below is unaffected.",
        ),
      ),
      <Button onClick={onRetry} size="sm" variant="secondary">
        {t("intakeRecordRetry", "Read the patient record again")}
      </Button>,
    );

  const summary = summariseRecord(state.record);
  /* Names, not a count: "Medications 3" told the doctor nothing they could
     check against the case (board review round 2). */
  const medicationNames = state.record.medications
    .filter((item) => item.is_active !== false)
    .map((item) => (item.drug_name ?? "").trim())
    .filter(Boolean);
  const painSite = (state.record.lastSymptom?.pain_location ?? "").trim();
  const painDate = formatDateTime(lang, summary.lastSymptom?.log_date ?? null, {
    day: "numeric",
    month: "short",
  });

  return frame(
    <>
      <div className="flex flex-wrap items-start gap-2">
        {summary.empty ? <Fact>{t("intakeRecordEmpty", "No medications, symptom logs or alerts recorded")}</Fact> : null}
        {medicationNames.length ? (
          <Fact icon="capsule-line">
            {fill(t("intakeChipMedsNamed", "Medications: {names}"), {
              names:
                medicationNames.slice(0, 3).join(", ") +
                (medicationNames.length > 3 ? ` +${medicationNames.length - 3}` : ""),
            })}
          </Fact>
        ) : summary.activeMedications > 0 ? (
          <Fact icon="capsule-line">{fill(t("intakeChipMeds", "Medications {count}"), { count: summary.activeMedications })}</Fact>
        ) : null}
        {summary.lastSymptom ? (
          <Fact icon="pulse-line">
            {typeof summary.lastSymptom.pain_score === "number"
              ? painSite
                ? fill(t("intakeChipPainSite", "Pain {score}/10 · {site} · {date}"), {
                    score: summary.lastSymptom.pain_score,
                    site: painSite,
                    date: painDate,
                  })
                : fill(t("intakeChipPain", "Pain {score}/10 · {date}"), {
                    score: summary.lastSymptom.pain_score,
                    date: painDate,
                  })
              : fill(t("intakeChipSymptom", "Symptom log · {date}"), { date: painDate })}
          </Fact>
        ) : null}
        {summary.alerts > 0 ? (
          <Fact icon="alarm-warning-line" tone={summary.acuteAlerts > 0 ? "danger" : "neutral"}>
            {fill(t("intakeChipAlerts", "Alerts {count}"), { count: summary.alerts })}
          </Fact>
        ) : null}
        {summary.redFlags > 0 ? (
          <Fact icon="shield-cross-line" tone="danger">
            {fill(t("intakeChipFlags", "Safety flags {count}"), { count: summary.redFlags })}
          </Fact>
        ) : null}
        {state.record.clinicalContext.length ? (
          <ContextFacts
            label={fill(t("intakeChipClinicalContext", "Known clinical context {count}"), { count: state.record.clinicalContext.length })}
            entries={state.record.clinicalContext}
          />
        ) : null}
        {state.record.rehabilitationContext.length ? (
          <ContextFacts
            label={fill(t("intakeChipRehabContext", "Rehabilitation context {count}"), { count: state.record.rehabilitationContext.length })}
            entries={state.record.rehabilitationContext}
          />
        ) : null}
      </div>
      {copied ? (
        <p className="m-0 text-paragraph-xs text-success" role="status">
          {t("intakeRecordCopied", "Copied below. Read and edit it before generating.")}
        </p>
      ) : null}
    </>,
    summary.empty ? null : (
      <Button disabled={disabled} onClick={onCopy} size="sm" variant="secondary">
        <RiIcon className="text-base" name="file-copy-line" />
        {t("intakeRecordCopy", "Copy into case history")}
      </Button>
    ),
  );
}
