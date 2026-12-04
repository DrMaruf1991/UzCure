"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";

import { auditCopy } from "@/lib/audit-copy";
import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { kitCopy } from "@/lib/kit-copy";
import { cn } from "@/lib/utils";
import { AuditNotReady, useAuditData } from "./doctor-audit-shared";
import { enumLabel } from "./doctor-earnings-section";
import { Divider, RiIcon, StatusBadge } from "./uz/align";
import { useAuditState, usePeriod } from "./uz/audit/audit-state";
import { ALIGN_TABLE, ExportIconButton, IconAction, StatStrip, StateWidget, Widget, WidgetFoot, WidgetHead } from "./uz/audit/widgets";
import { DataTable } from "./uz/table/data-table";
import { dateSortValue, type ColumnSpec } from "./uz/table/column-spec";
import { Avatar, Button, LinkButton } from "./uz/primitives";
import { SegmentedControl } from "./uz/ui/choice";
import { Input } from "./uz/ui/field";
import { Pagination } from "./uz/ui/pagination";

type ActivityItem = {
  at: string;
  event: string;
  status: string | null;
  patient: { id: number; name: string | null } | null;
  source: { table: string; id: string };
};
type Activity = {
  range: { from: string; to: string; timezone: string };
  summary: {
    patients_seen: number;
    currently_assigned: number;
    plans_generated: { total: number; succeeded: number; needs_clinician_input: number; failed: number; cancelled: number; in_progress: number; other: number };
    plans_approved: number;
    teleconsultations_completed: number;
  };
  items: ActivityItem[];
  total: number;
  page: number;
  limit: number;
  total_pages: number;
};

const dash = "—";
const DAY = { day: "numeric", month: "short", year: "numeric" } as const;

/** Where a row's record already lives: a generation on its composer screen, the rest on the patient chart. */
function inspectHref(item: ActivityItem): string | null {
  if (item.source.table === "plan_generation_jobs") return `/dashboard/composer?job_id=${encodeURIComponent(item.source.id)}`;
  return item.patient ? `/dashboard/patient-chart?patient_id=${item.patient.id}` : null;
}

/* What kind of work an action was, for the filter above the table. The server
   names the event; this only groups the names it already sends. */
type Kind = "all" | "plans" | "decisions" | "assignments" | "consults";
function kindOf(event: string): Exclude<Kind, "all"> | null {
  if (event === "teleconsultation") return "consults";
  if (event === "patient_assigned" || event.startsWith("assignment_")) return "assignments";
  if (["plan_continue", "plan_modify", "plan_pause", "plan_resume", "plan_escalate", "plan_discharge"].includes(event)) return "decisions";
  if (event.startsWith("plan_")) return "plans";
  return null;
}
const KIND_ICON: Record<Exclude<Kind, "all">, string> = {
  plans: "file-list-3-line",
  decisions: "git-branch-line",
  assignments: "user-add-line",
  consults: "video-chat-line",
};

/* The badge a status wears. Tone only; the word is always the corpus label. */
const SUCCESS = new Set(["succeeded", "approved", "completed", "delivered", "active", "validated", "continue", "resume"]);
const WARNING = new Set(["needs_clinician_input", "pending", "paused", "pause", "no_show", "escalate"]);
const DANGER = new Set(["failed", "cancelled", "rejected", "expired", "blocked"]);
const BRAND = new Set(["queued", "running", "approving", "scheduled", "in_progress", "draft"]);
function statusBadge(status: string | null): { status: "neutral" | "success" | "warning" | "danger" | "information"; icon?: string } {
  if (!status) return { status: "neutral" };
  if (SUCCESS.has(status)) return { status: "success", icon: "checkbox-circle-fill" };
  if (WARNING.has(status)) return { status: "warning", icon: "error-warning-fill" };
  if (DANGER.has(status)) return { status: "danger", icon: "close-circle-fill" };
  if (BRAND.has(status)) return { status: "information", icon: "time-fill" };
  return { status: "neutral" };
}

/**
 * The clinical half of the doctor's Audit: the period's figures as one stat
 * strip, then a 12-column grid — the activity table (filterable by kind and
 * searchable on the loaded page) with a rail beside it holding how the
 * period's plan generations ended and the patients this page names.
 */
export function DoctorAuditClinical({ range }: { range: string }) {
  const { t, lang } = useLanguage();
  const copy = auditCopy[lang];
  const { setRange } = useAuditState();
  const { preset, choose } = usePeriod();
  const [paging, setPaging] = useState({ range, page: 1 });
  const page = paging.range === range ? paging.page : 1; // a new range starts on its first page
  const [kind, setKind] = useState<Kind>("all");
  const [query, setQuery] = useState("");
  const params = new URLSearchParams(range);
  params.set("page", String(page));
  const load = useAuditData<Activity>(`/doctor/audit/activity?${params.toString()}`);

  const answered = load.state === "ready" ? load.data.range : null;
  useEffect(() => {
    if (answered) setRange(answered);
  }, [answered, setRange]);

  const columns = useMemo<ColumnSpec<ActivityItem>[]>(() => [
    {
      id: "at", labelKey: "adtColWhen", labelFallback: "When", sourceField: "doctor/audit/activity → items[].at",
      type: "date", sortValue: (i) => dateSortValue(i.at),
      format: (i, ctx) => (
        <span className="grid whitespace-nowrap">
          <span className="tabular text-paragraph-sm text-foreground">{formatDateTime(ctx.lang, i.at, DAY) || dash}</span>
          <span className="tabular text-paragraph-xs text-soft-foreground">{formatDateTime(ctx.lang, i.at, { hour: "2-digit", minute: "2-digit" })}</span>
        </span>
      ),
      unit: null, align: "start", width: "7.5rem", priority: 1, hideable: false, importance: "identifying",
    },
    {
      id: "event", labelKey: "adtColEvent", labelFallback: "Action", sourceField: "doctor/audit/activity → items[].event",
      type: "enum", sortValue: (i) => i.event,
      format: (i, ctx) => {
        const k = kindOf(i.event);
        return (
          <span className="flex min-w-0 items-center gap-2">
            <RiIcon className="text-lg text-soft-foreground" name={k ? KIND_ICON[k] : "history-line"} />
            <span className="text-label-sm text-foreground">{enumLabel(ctx.t, "adtEvent_", i.event)}</span>
          </span>
        );
      },
      unit: null, align: "start", width: "10.5rem", priority: 1, hideable: false, importance: "clinical",
    },
    {
      id: "patient", labelKey: "adtColPatient", labelFallback: "Patient", sourceField: "doctor/audit/activity → items[].patient",
      type: "text", sortValue: (i) => i.patient?.name ?? null,
      format: (i) => {
        const name = i.patient?.name || (i.patient ? `#${i.patient.id}` : null);
        if (!name) return <span className="text-soft-foreground">{dash}</span>;
        return (
          <span className="flex min-w-0 items-center gap-2.5">
            <Avatar className="size-8 text-[0.6875rem]" name={name} />
            <span className="min-w-0 truncate text-paragraph-sm text-foreground" translate="no">{name}</span>
          </span>
        );
      },
      unit: null, align: "start", width: "10.5rem", priority: 1, hideable: false, importance: "identifying",
    },
    {
      id: "status", labelKey: "adtColStatus", labelFallback: "Status", sourceField: "doctor/audit/activity → items[].status",
      type: "enum", sortValue: (i) => i.status,
      format: (i, ctx) => {
        if (!i.status) return <span className="text-soft-foreground">{dash}</span>;
        const badge = statusBadge(i.status);
        return <StatusBadge className="whitespace-nowrap" icon={badge.icon} status={badge.status}>{enumLabel(ctx.t, "adtStatus_", i.status)}</StatusBadge>;
      },
      unit: null, align: "start", width: "9.5rem", priority: 2, hideable: true, importance: "operational",
    },
    {
      id: "record", labelKey: "adtColRecord", labelFallback: "Record", sourceField: "doctor/audit/activity → items[].source",
      type: "text", sortValue: () => null,
      format: (i, ctx) => {
        const href = inspectHref(i);
        if (!href) return <span className="text-soft-foreground">{dash}</span>;
        const label = ctx.t("adtInspect", "Open");
        return (
          <IconAction label={label}>
            <LinkButton aria-label={label} className="-my-1 w-10 px-0" href={href} size="sm" variant="ghost">
              <RiIcon className="text-lg" name="arrow-right-up-line" />
            </LinkButton>
          </IconAction>
        );
      },
      unit: null, align: "start", width: "4.5rem", priority: 2, hideable: true, importance: "contextual",
    },
  ], []);

  const frame = (body: ReactNode) => (
    <section aria-label={t("adtClinicalTitle", "What you did")} className="grid min-w-0 gap-section" data-testid="doctor-audit-clinical">
      {body}
    </section>
  );

  if (load.state !== "ready") return frame(<AuditNotReady kind="clinical" load={load} />);

  const { data } = load;
  const s = data.summary;
  const g = s.plans_generated;
  const count = (value: number) => formatNumber(lang, value);

  const kinds: Exclude<Kind, "all">[] = ["plans", "decisions", "assignments", "consults"];
  const kindCount = (k: Kind) => (k === "all" ? data.items.length : data.items.filter((item) => kindOf(item.event) === k).length);
  const kindLabel: Record<Kind, string> = { all: copy.filterAll, plans: copy.filterPlans, decisions: copy.filterDecisions, assignments: copy.filterAssignments, consults: copy.filterConsults };
  const needle = query.trim().toLocaleLowerCase();
  const rows = data.items.filter((item) => {
    if (kind !== "all" && kindOf(item.event) !== kind) return false;
    if (!needle) return true;
    const haystack = [item.patient?.name ?? "", enumLabel(t, "adtEvent_", item.event), item.status ? enumLabel(t, "adtStatus_", item.status) : ""].join(" ").toLocaleLowerCase();
    return haystack.includes(needle);
  });
  const clear = () => {
    setKind("all");
    setQuery("");
  };

  const empty = data.items.length ? (
    <div className="col-span-full">
      <StateWidget
        action={
          <Button onClick={clear} size="sm" variant="secondary">
            <RiIcon className="text-lg" name="close-line" />
            {kitCopy[lang].clearFilters}
          </Button>
        }
        bare
        icon="search-2-line"
        state="no-results"
        title={needle ? fill(copy.searchNone, { query: query.trim() }) : copy.filterNone}
      />
    </div>
  ) : (
    <div className="col-span-full">
      <StateWidget
        action={
          preset !== "90" ? (
            <Button onClick={() => choose("90")} size="sm" variant="secondary">
              <RiIcon className="text-lg" name="calendar-line" />
              {copy.widenPeriod}
            </Button>
          ) : null
        }
        bare
        className="py-16"
        description={copy.emptyActivityBody}
        icon="history-line"
        state="empty"
        title={t("adtNoActivity", "Nothing was recorded for you in this period.")}
      />
    </div>
  );

  return frame(
    <div className="grid min-w-0 grid-cols-12 gap-section">
      <StatStrip
        className="col-span-12"
        items={[
          { key: "seen", icon: "user-heart-line", label: t("adtPatientsSeen", "Patients seen"), value: count(s.patients_seen), caption: copy.capPeriod },
          { key: "assigned", icon: "group-line", label: t("adtCurrentlyAssigned", "Currently assigned"), value: count(s.currently_assigned), caption: copy.capNow },
          {
            key: "generated",
            icon: "file-add-line",
            label: t("adtPlansGenerated", "Plans generated"),
            value: count(g.total),
            caption: t("adtGeneratedBreakdown", "{succeeded} finished · {held} held for review · {failed} failed")
              .replace("{succeeded}", count(g.succeeded))
              .replace("{held}", count(g.needs_clinician_input))
              .replace("{failed}", count(g.failed)),
          },
          { key: "approved", icon: "checkbox-circle-line", tone: "success", label: t("adtPlansApproved", "Plans approved"), value: count(s.plans_approved), caption: copy.capPeriod },
          { key: "tele", icon: "video-chat-line", label: t("adtTeleconsultations", "Teleconsultations"), value: count(s.teleconsultations_completed), caption: copy.capCompleted },
        ]}
        label={t("adtSummary", "Summary")}
        layout="five"
      />

      <Widget aria-labelledby="doctor-audit-activity-title" className="col-span-12 grid grid-cols-[minmax(0,1fr)_auto] content-start min-[90rem]:col-span-8">
        <WidgetHead
          actions={<ExportIconButton filename="doctor-activity.csv" path={`/doctor/audit/activity/export.csv?${range}`} />}
          className="col-start-1 row-start-1 border-b-0"
          count={data.total ? count(data.total) : undefined}
          icon="history-line"
          title={t("adtActivityCaption", "Activity history")}
          titleId="doctor-audit-activity-title"
        />
        <Divider className="col-span-full row-start-2" />
        {data.items.length ? (
          <div className="col-span-full grid gap-2 px-4 pt-4 sm:px-5">
            <div className="flex min-w-0 flex-wrap items-center justify-between gap-3">
              <SegmentedControl
                className="w-fit max-w-full"
                label={copy.filterLabel}
                onChange={setKind}
                options={(["all", ...kinds] as Kind[]).map((k) => ({
                  value: k,
                  label: (
                    <>
                      {kindLabel[k]}
                      <span className="tabular text-xs text-soft-foreground">{count(kindCount(k))}</span>
                    </>
                  ),
                }))}
                value={kind}
              />
              <Input
                aria-label={copy.searchLabel}
                autoComplete="off"
                icon={<RiIcon className="text-xl" name="search-2-line" />}
                onChange={(event) => setQuery(event.target.value)}
                placeholder={copy.searchPlaceholder}
                type="search"
                value={query}
                wrapperClassName="w-full sm:w-72"
              />
            </div>
            {data.total_pages > 1 ? (
              <p className="m-0 flex items-center gap-1.5 text-paragraph-xs text-muted-foreground">
                <RiIcon className="text-base text-soft-foreground" name="information-line" />
                {copy.filterScope(data.items.length, { total: count(data.total) })}
              </p>
            ) : null}
          </div>
        ) : null}
        <DataTable
          caption={t("adtActivityCaption", "Activity history")}
          className={ALIGN_TABLE}
          columns={columns}
          empty={empty}
          rowKey={(i) => `${i.source.table}:${i.source.id}:${i.event}`}
          rows={rows}
          tableId="doctor-audit-activity"
        />
        {data.total_pages > 1 ? (
          <WidgetFoot className="col-span-full">
            <Pagination className="w-full" label={t("adtPages", "Pages")} onPageChange={(next) => setPaging({ range, page: next })} page={page} totalPages={data.total_pages} />
          </WidgetFoot>
        ) : null}
      </Widget>

      <div className="col-span-12 grid min-w-0 content-start gap-section md:grid-cols-2 min-[90rem]:col-span-4 min-[90rem]:grid-cols-1">
        <GenerationOutcomes generated={g} />
        <PagePatients items={data.items} />
      </div>
    </div>,
  );
}

/* The colour each outcome wears in the ring and beside its row. */
const OUTCOME_TONE = {
  succeeded: { dot: "bg-success-solid", stroke: "stroke-success-solid" },
  held: { dot: "bg-warning-solid", stroke: "stroke-warning-solid" },
  failed: { dot: "bg-danger-solid", stroke: "stroke-danger-solid" },
  cancelled: { dot: "bg-soft-foreground", stroke: "stroke-soft-foreground" },
  "in-progress": { dot: "bg-primary", stroke: "stroke-primary" },
  other: { dot: "bg-line-strong", stroke: "stroke-line-strong" },
} as const;

/** How the period's plan generations ended: a segmented ring and the server's counts. */
function GenerationOutcomes({ generated: g }: { generated: Activity["summary"]["plans_generated"] }) {
  const { lang } = useLanguage();
  const copy = auditCopy[lang];
  const parts = [
    { key: "succeeded", label: copy.outcomeSucceeded, value: g.succeeded },
    { key: "held", label: copy.outcomeHeld, value: g.needs_clinician_input },
    { key: "failed", label: copy.outcomeFailed, value: g.failed },
    { key: "cancelled", label: copy.outcomeCancelled, value: g.cancelled },
    { key: "in-progress", label: copy.outcomeInProgress, value: g.in_progress },
    { key: "other", label: copy.outcomeOther, value: g.other },
  ] as const;
  /* The arcs are presentation only; every count printed is the server's. */
  const sum = parts.reduce((total, part) => total + part.value, 0);
  const size = 112;
  const stroke = 10;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const shown = parts.filter((part) => part.value > 0);
  const gap = shown.length > 1 ? 6 : 0;
  let offset = 0;

  return (
    <Widget aria-labelledby="doctor-audit-outcomes-title" className="@container">
      <WidgetHead count={formatNumber(lang, g.total)} icon="donut-chart-line" title={copy.outcomesTitle} titleId="doctor-audit-outcomes-title" />
      {g.total ? (
        <div className="grid items-center gap-5 p-4 sm:p-5 @[20rem]:grid-cols-[auto_minmax(0,1fr)]">
          <div className="relative mx-auto grid size-[112px] place-content-center">
            <svg aria-hidden="true" className="absolute inset-0 -rotate-90" height={size} viewBox={`0 0 ${size} ${size}`} width={size}>
              <circle className="stroke-weak" cx={size / 2} cy={size / 2} fill="none" r={radius} strokeWidth={stroke} />
              {sum
                ? shown.map((part) => {
                    const length = (part.value / sum) * circumference;
                    const dash = Math.max(length - gap, 1.5);
                    const node = (
                      <circle
                        className={OUTCOME_TONE[part.key].stroke}
                        cx={size / 2}
                        cy={size / 2}
                        fill="none"
                        key={part.key}
                        r={radius}
                        strokeDasharray={`${dash} ${circumference - dash}`}
                        strokeDashoffset={-offset}
                        strokeLinecap="round"
                        strokeWidth={stroke}
                      />
                    );
                    offset += length;
                    return node;
                  })
                : null}
            </svg>
            <span className="relative grid justify-items-center">
              <span className="tabular text-title-h5 text-foreground">{formatNumber(lang, g.total)}</span>
              <span className="text-paragraph-xs text-soft-foreground">{copy.outcomesCentre}</span>
            </span>
          </div>
          <ul className="m-0 grid list-none p-0">
            {parts.map((part) => (
              <li className={cn("flex min-h-8 items-center justify-between gap-3 text-paragraph-sm", part.value ? "text-foreground" : "text-soft-foreground")} key={part.key}>
                <span className="flex min-w-0 items-center gap-2">
                  <span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", part.value ? OUTCOME_TONE[part.key].dot : "bg-line")} />
                  {part.label}
                </span>
                <span className="tabular text-label-sm">{formatNumber(lang, part.value)}</span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <StateWidget bare className="py-8" icon="donut-chart-line" state="empty" title={copy.outcomesNone} />
      )}
    </Widget>
  );
}

/** The patients the loaded page names, most actions first, each a way to their chart. */
function PagePatients({ items }: { items: ActivityItem[] }) {
  const { lang } = useLanguage();
  const copy = auditCopy[lang];
  const byPatient = new Map<number, { id: number; name: string; count: number; last: string }>();
  for (const item of items) {
    if (!item.patient) continue;
    const seen = byPatient.get(item.patient.id);
    if (seen) seen.count += 1;
    else byPatient.set(item.patient.id, { id: item.patient.id, name: item.patient.name || `#${item.patient.id}`, count: 1, last: item.at });
  }
  const patients = [...byPatient.values()].sort((a, b) => b.count - a.count || (dateSortValue(b.last) ?? 0) - (dateSortValue(a.last) ?? 0));
  return (
    <Widget aria-labelledby="doctor-audit-patients-title" className="@container">
      <WidgetHead
        actions={
          <LinkButton aria-label={copy.allPatients} className="-mr-2 text-primary hover:text-primary @max-[26rem]:w-10 @max-[26rem]:px-0" href="/dashboard/patients" size="sm" title={copy.allPatients} variant="ghost">
            <span className="hidden @[26rem]:inline">{copy.allPatients}</span>
            <RiIcon className="text-lg" name="arrow-right-s-line" />
          </LinkButton>
        }
        count={patients.length ? formatNumber(lang, patients.length) : undefined}
        icon="user-heart-line"
        title={copy.patientsTitle}
        titleId="doctor-audit-patients-title"
      />
      {patients.length ? (
        <ul className="m-0 grid list-none px-4 py-1.5 sm:px-5">
          {patients.slice(0, 6).map((patient) => (
            <li className="flex min-h-14 items-center gap-3 border-b border-line py-2 last:border-b-0" key={patient.id}>
              <Avatar className="size-10" name={patient.name} />
              <div className="grid min-w-0 flex-1 gap-0.5">
                <span className="truncate text-label-sm text-foreground" translate="no">{patient.name}</span>
                <span className="truncate text-paragraph-xs text-soft-foreground">
                  {fill(copy.patientActions, { count: formatNumber(lang, patient.count), date: formatDateTime(lang, patient.last, { day: "numeric", month: "short" }) })}
                </span>
              </div>
              <IconAction label={copy.openChart}>
                <LinkButton aria-label={`${copy.openChart}: ${patient.name}`} className="w-10 px-0" href={`/dashboard/patient-chart?patient_id=${patient.id}`} size="sm" variant="ghost">
                  <RiIcon className="text-lg" name="arrow-right-up-line" />
                </LinkButton>
              </IconAction>
            </li>
          ))}
        </ul>
      ) : (
        <StateWidget bare className="py-8" icon="user-search-line" state="empty" title={copy.patientsNone} />
      )}
    </Widget>
  );
}
