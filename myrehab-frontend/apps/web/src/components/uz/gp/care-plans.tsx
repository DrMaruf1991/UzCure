"use client";

/**
 * Approved continuity plans (GET /territory/care-plans): the specialist-
 * approved plans this practice is continuing. `?plan=<id>` opens one plan in
 * place above the list (GET /territory/care-plans/{id}); the URL keeps it, so
 * a reload or a shared link opens the same plan.
 *
 * List page with a detail (APP-SPEC archetypes B + C): the open plan reads as
 * a detail — the patient bar, the plan in numbers, then one card per phase
 * (criteria as facts, the exercise table) — and the list card follows.
 */
import { useEffect, useState } from "react";
import { FileHeart } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { fill, useLanguage, type LanguageCode } from "@/lib/i18n";
import { counted } from "@/lib/i18n/counted";
import { formatDateTime } from "@/lib/i18n/datetime";
import { gpCopy } from "@/lib/gp-clinic-copy";
import { readObject } from "@/lib/payload";
import { Absent, Avatar, Badge, Button } from "../primitives";
import { EmptyState } from "../states";
import { Alert } from "../ui/alert";
import { StatCard, StatStrip } from "../ui/layout";
import { Table, Td, Tr } from "../ui/table";
import { WbBody, WbCard, WbFacts, WbHeader, WbIdentity, WbStepMark } from "../workbench";
import { PAGE_SIZE, patientName, usePaged, useTerritory, type BadgeTone, type CarePlanDetail, type CarePlanItem, type CarePlanPhase, type Translate } from "./model";
import { AccessState, BackLink, GpTh, ListFooter, ReadError, RowsSkeleton, ToolbarSearch, ToolbarStrip } from "./parts";

const PLAN_TONE: Readonly<Record<string, BadgeTone>> = {
  active: "success",
  delivered: "brand",
  approved: "brand",
  validated: "brand",
  paused: "warning",
  blocked: "danger",
  rejected: "danger",
  expired: "neutral",
  completed: "neutral",
  draft: "neutral",
};

/* The corpus holds these statuses in lower case (they read inside sentences); a
   badge states one on its own, so it leads with a capital. */
const planStatus = (t: Translate, lang: LanguageCode, status: string) => {
  const label = t(`gpPlanStatus_${status}`, status.replaceAll("_", " "));
  return label.charAt(0).toLocaleUpperCase(lang) + label.slice(1);
};

type OpenPlan = { id: number; state: "loading" | "ready" | "missing" | "error"; data: CarePlanDetail | null };

export function GpCarePlans() {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const read = useTerritory<CarePlanItem>("/territory/care-plans", "GP gp-care-plans");
  const items = read.items;

  /* ?plan=<id>: read after mount — the server has no URL search to render from. */
  const [openPlanId, setOpenPlanId] = useState<number | null>(() => {
    if (typeof window === "undefined") return null;
    const n = Number(new URLSearchParams(window.location.search).get("plan"));
    return Number.isInteger(n) && n > 0 ? n : null;
  });
  const [detail, setDetail] = useState<OpenPlan | null>(null);
  useEffect(() => {
    if (openPlanId === null) return;
    const controller = new AbortController();
    (async () => {
      const response = await apiFetch(`/territory/care-plans/${openPlanId}`, { signal: controller.signal });
      if (response.status === 404) return setDetail({ id: openPlanId, state: "missing", data: null });
      if (!response.ok) throw new Error(`care-plan ${response.status}`);
      const data = await readObject<CarePlanDetail>(response, "GP care plan");
      setDetail({ id: openPlanId, state: "ready", data });
    })().catch(() => {
      if (controller.signal.aborted) return;
      setDetail({ id: openPlanId, state: "error", data: null });
    });
    return () => controller.abort();
  }, [openPlanId]);
  const openPlan: OpenPlan | null = openPlanId === null ? null : detail?.id === openPlanId ? detail : { id: openPlanId, state: "loading", data: null };

  const selectPlan = (id: number | null) => {
    setOpenPlanId(id);
    const url = new URL(window.location.href);
    if (id) url.searchParams.set("plan", String(id));
    else url.searchParams.delete("plan");
    window.history.replaceState(window.history.state, "", url);
    // The plan opens above the list; bring it into view from a row far below.
    if (id) window.requestAnimationFrame(() => document.getElementById("gp-open-plan")?.scrollIntoView({ block: "start", behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" }));
  };

  const [query, setQuery] = useState("");
  const needle = query.trim().toLocaleLowerCase();
  const rows = needle ? items.filter((item) => patientName(t, item).toLocaleLowerCase().includes(needle)) : items;
  const paged = usePaged(rows, PAGE_SIZE, needle);
  const showSource = items.some((item) => item.source_clinic_name);
  const showApproved = items.some((item) => item.approved_at);
  const titleId = "gp-plans-title";

  if (read.state === "signed-out" || read.state === "forbidden") return <AccessState state={read.state} />;

  return (
    <div className="@container grid gap-section">
      {openPlan ? <PlanDetail plan={openPlan} onClose={() => selectPlan(null)} /> : null}

      <WbCard aria-labelledby={titleId}>
        <WbHeader
          titleId={titleId}
          title={copy.plansTotal}
          meta={
            read.state === "ready" || read.state === "empty" ? (
              <span data-uz-source="summary.total">{read.total ?? <Absent label={t("gpTotalNotStated", "The service did not state a total")} />}</span>
            ) : undefined
          }
          description={t("gpPurposeCarePlans", "Specialist-approved plans this practice is continuing, and what changed at the last review.")}
          actions={<BackLink />}
        />
        {read.state === "ready" ? (
          <ToolbarStrip>
            <ToolbarSearch value={query} onChange={setQuery} placeholder={copy.searchPlans} />
          </ToolbarStrip>
        ) : null}
        <WbBody flush>
          {read.state === "loading" ? <RowsSkeleton rows={6} /> : null}
          {read.state === "error" ? <ReadError onRetry={read.retry} /> : null}
          {read.state === "empty" ? (
            <EmptyState
              size="inline"
              icon={<FileHeart />}
              title={t("gpCarePlansEmptyTitle", "No approved continuity plans")}
              description={t("gpCarePlansEmptyDescription", "No current clinician-approved plan is available for this territorial caseload. Draft and undelivered plans remain hidden.")}
            />
          ) : null}
          {read.state === "ready" && rows.length ? (
            <Table caption={t("gpCarePlansTitle", "Approved continuity plans")} stack>
              <thead>
                <tr>
                  <GpTh>{copy.patient}</GpTh>
                  <GpTh>{copy.status}</GpTh>
                  <GpTh align="end">{t("gpPlanVersion", "Version")}</GpTh>
                  <GpTh>{copy.currentPhase}</GpTh>
                  {showSource ? <GpTh>{copy.sentBy}</GpTh> : null}
                  {showApproved ? <GpTh>{copy.approved}</GpTh> : null}
                  <GpTh>
                    <span className="sr-only">{copy.actions}</span>
                  </GpTh>
                </tr>
              </thead>
              <tbody>
                {paged.rows.map((item) => {
                  const name = patientName(t, item);
                  const open = openPlanId === item.plan_id;
                  return (
                    <Tr key={item.plan_id} data-plan-id={item.plan_id} className={open ? "bg-weak" : undefined}>
                      <Td data-lead="">
                        <span className="flex min-w-0 items-center gap-3 md:min-w-48">
                          <Avatar name={name} className="size-10" />
                          <span className="min-w-0 text-label-sm text-foreground" translate="no">
                            {name}
                          </span>
                        </span>
                      </Td>
                      <Td data-label={copy.status}>
                        <span>
                          <Badge tone={PLAN_TONE[item.status] ?? "neutral"} dot>
                            {planStatus(t, lang, item.status)}
                          </Badge>
                        </span>
                      </Td>
                      <Td data-label={t("gpPlanVersion", "Version")} align="end">
                        <span>{item.version_number}</span>
                      </Td>
                      <Td data-label={copy.currentPhase}>
                        <PhaseProgress current={item.current_phase_number} total={item.total_phases} />
                      </Td>
                      {showSource ? (
                        <Td data-label={copy.sentBy}>
                          <span className="block text-paragraph-sm text-muted-foreground">{item.source_clinic_name || <Absent label={t("gpNotRecorded", "not recorded")} />}</span>
                        </Td>
                      ) : null}
                      {showApproved ? (
                        <Td data-label={copy.approved}>
                          <span className="whitespace-nowrap text-paragraph-sm text-muted-foreground tabular-nums">
                            {(item.approved_at && formatDateTime(lang, item.approved_at)) || <Absent label={t("gpNotRecorded", "not recorded")} />}
                          </span>
                        </Td>
                      ) : null}
                      <Td align="end">
                        <Button aria-expanded={open} onClick={() => selectPlan(open ? null : item.plan_id)} size="sm" variant={open ? "lighter" : "secondary"}>
                          {open ? t("gpPlanClose", "Close plan") : t("gpPlanOpen", "Open plan")}
                        </Button>
                      </Td>
                    </Tr>
                  );
                })}
              </tbody>
            </Table>
          ) : null}
          {read.state === "ready" && !rows.length ? <EmptyState size="inline" variant="no-results" onClearFilters={() => setQuery("")} /> : null}
        </WbBody>
        {read.state === "ready" && rows.length ? <ListFooter paged={paged} /> : null}
      </WbCard>
    </div>
  );
}

/** "2 of 3" on a thin track; the current phase alone when the total is not stated. */
function PhaseProgress({ current, total }: { current: number | null; total: number | null }) {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  if (current === null) return <Absent label={t("gpNotRecorded", "not recorded")} />;
  if (total === null || total <= 0) return <span className="text-paragraph-sm tabular-nums">{current}</span>;
  return (
    <span className="flex items-center gap-3">
      <span aria-hidden="true" className="block h-1.5 w-16 shrink-0 overflow-hidden rounded-full bg-weak">
        <span className="block h-full rounded-full bg-primary" style={{ width: `${Math.max(0, Math.min(100, (current / total) * 100))}%` }} />
      </span>
      <span className="text-paragraph-sm whitespace-nowrap text-foreground tabular-nums">{fill(copy.phaseOf, { current, total })}</span>
    </span>
  );
}

/* ------------------------------------------------------------ the detail -- */

function PlanDetail({ plan, onClose }: { plan: OpenPlan; onClose: () => void }) {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const data = plan.data;
  const closeButton = (
    <Button variant="secondary" size="sm" onClick={onClose}>
      {t("gpPlanClose", "Close plan")}
    </Button>
  );

  if (plan.state !== "ready" || !data) {
    return (
      <section id="gp-open-plan" className="scroll-mt-24">
        <WbCard>
          {plan.state === "loading" ? <RowsSkeleton rows={2} /> : null}
          {plan.state === "missing" ? (
            <WbBody>
              <Alert status="information" role="status">
                {t("gpPlanMissing", "This plan is not in your territorial caseload.")}
              </Alert>
            </WbBody>
          ) : null}
          {plan.state === "error" ? (
            <WbBody>
              <Alert status="error" role="alert">
                {t("gpPlanError", "The plan could not be opened. Try again.")}
              </Alert>
            </WbBody>
          ) : null}
        </WbCard>
      </section>
    );
  }

  const name = patientName(t, data);
  const exercises = data.phases.reduce((sum, phase) => sum + phase.exercises.length, 0);
  const meta = [
    `${t("gpPlanVersion", "Version")} ${data.version_number}`,
    data.diagnosis || null,
    data.duration_weeks ? counted(t, lang, "gpPlanWeeksCount", data.duration_weeks) : null,
  ].filter(Boolean);

  return (
    <section id="gp-open-plan" aria-labelledby="gp-open-plan-title" className="grid scroll-mt-24 gap-section">
      <WbIdentity
        name={name}
        titleId="gp-open-plan-title"
        meta={<span title={data.diagnosis || undefined}>{meta.join(" · ")}</span>}
        badges={
          <Badge tone={PLAN_TONE[data.status] ?? "neutral"} dot>
            {planStatus(t, lang, data.status)}
          </Badge>
        }
        actions={closeButton}
      />
      <StatStrip className="sm:grid-cols-2 xl:grid-cols-4" aria-label={t("planNumbersLabel", "Plan in numbers")}>
        <StatCard label={t("planTilePhases", "Phases")} value={data.phases.length} source="phases.length" />
        <StatCard label={copy.currentPhase} value={data.current_phase_number ?? null} source="current_phase_number" />
        <StatCard label={t("planTileWeeks", "Weeks")} value={data.duration_weeks ?? null} source="duration_weeks" />
        <StatCard label={t("planTileExercises", "Exercises")} value={exercises} source="phases[].exercises.length" />
      </StatStrip>
      {data.phases.map((phase) => (
        <PhaseCard key={phase.phase_number} phase={phase} />
      ))}
    </section>
  );
}

function PhaseCard({ phase }: { phase: CarePlanPhase }) {
  const { lang, t } = useLanguage();
  const title = `${t("gpPlanPhase", "Phase")} ${phase.phase_number}${phase.phase_name ? ` · ${phase.phase_name}` : ""}`;
  const headingId = `gp-phase-${phase.phase_number}`;
  const criteria = [
    { key: "goals", label: t("gpPlanGoals", "Goals"), value: phase.clinical_goals },
    { key: "entry", label: t("gpPlanEntry", "Start when"), value: phase.entry_criteria },
    { key: "exit", label: t("gpPlanExit", "Advance when"), value: phase.exit_criteria },
    { key: "regress", label: t("gpPlanRegress", "Step back when"), value: phase.regression_criteria },
  ].filter((entry) => entry.value);
  const notPrescribed = (label: string) => <Absent label={label} />;
  return (
    <WbCard aria-labelledby={headingId} data-phase={phase.phase_number}>
      <WbHeader
        level={3}
        titleId={headingId}
        leading={<WbStepMark state={phase.is_current ? "current" : "todo"} index={phase.phase_number} />}
        title={`${title}${phase.is_current ? ` · ${t("gpPlanCurrentPhase", "current")}` : ""}`}
        meta={phase.expected_duration_days ? counted(t, lang, "planUnitDays", phase.expected_duration_days) : undefined}
      />
      {criteria.length ? (
        /* Not a growing WbBody: the exercise table below is the card's one body. The
           community-care barrier refuses any licence to break a clinical word in
           half, so each value wraps between words. */
        <div className="shrink-0 border-b border-line p-panel">
          <WbFacts columns={4} className="[&_dd]:break-normal!" items={criteria.map((entry) => ({ key: entry.key, label: entry.label, value: entry.value }))} />
        </div>
      ) : null}
      <WbBody flush>
        {phase.exercises.length ? (
          /* Fixed column widths, so the exercise tables of every phase line up down the plan. */
          <Table stack aria-label={title} className="md:table-fixed">
            <thead>
              <tr>
                <GpTh className="w-[30%]">{t("p360Exercise", "Exercise")}</GpTh>
                <GpTh className="w-[13%]">{t("planColDosage", "Dosage")}</GpTh>
                <GpTh className="w-[19%]">{t("p360Frequency", "Frequency")}</GpTh>
                <GpTh align="end" className="w-[12%] whitespace-normal">
                  {t("planExStopPain", "Stop if pain exceeds")}
                </GpTh>
                <GpTh className="w-[26%]">{t("planChipPrecaution", "Precautions")}</GpTh>
              </tr>
            </thead>
            <tbody>
              {phase.exercises.map((ex, index) => (
                <Tr key={`${ex.name}-${index}`}>
                  <Td data-lead="">
                    <span className="grid min-w-0 gap-0.5">
                      <span className="text-label-sm text-foreground">{ex.name}</span>
                      {ex.instructions ? <span className="text-paragraph-xs text-muted-foreground">{ex.instructions}</span> : null}
                    </span>
                  </Td>
                  {/* An unprescribed dosage is stated for a screen reader too
                      (Absent), never a bare dash only a sighted reader can parse. */}
                  <Td className="tabular-nums" data-label={t("planColDosage", "Dosage")}>
                    <span className="md:whitespace-nowrap">
                      {[
                        ex.sets != null && ex.reps != null ? `${ex.sets} × ${ex.reps}` : ex.sets != null ? counted(t, lang, "ptDoseSetsCount", ex.sets) : ex.reps != null ? counted(t, lang, "ptDoseRepsCount", ex.reps) : null,
                        ex.hold_seconds ? `${ex.hold_seconds} s` : null,
                        ex.duration_minutes ? counted(t, lang, "planDoseMinutes", ex.duration_minutes) : null,
                      ]
                        .filter(Boolean)
                        .join(" · ") || notPrescribed(t("gpDosageNotPrescribed", "No dosage prescribed"))}
                    </span>
                  </Td>
                  <Td data-label={t("p360Frequency", "Frequency")}>
                    <span>
                      {[ex.frequency, ex.days_per_week ? counted(t, lang, "ptDoseDaysAWeekCount", ex.days_per_week) : null].filter(Boolean).join(" · ") ||
                        notPrescribed(t("gpFrequencyNotPrescribed", "No frequency prescribed"))}
                    </span>
                  </Td>
                  <Td align="end" data-label={t("planExStopPain", "Stop if pain exceeds")}>
                    <span>{ex.stop_if_pain_exceeds != null ? `${ex.stop_if_pain_exceeds}/10` : notPrescribed(t("gpPainLimitNotSet", "No pain limit set"))}</span>
                  </Td>
                  <Td data-label={t("planChipPrecaution", "Precautions")}>
                    <span className="text-paragraph-sm">
                      {[ex.precautions, ex.contraindications ? `${t("planChipContra", "Do not do if")}: ${ex.contraindications}` : null].filter(Boolean).join(" · ") ||
                        notPrescribed(t("gpNoPrecautionRecorded", "No precaution recorded"))}
                    </span>
                  </Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        ) : (
          <p className="m-0 px-panel py-4 text-paragraph-sm text-muted-foreground">{t("gpPlanNoExercises", "No exercises are recorded for this phase.")}</p>
        )}
      </WbBody>
    </WbCard>
  );
}
