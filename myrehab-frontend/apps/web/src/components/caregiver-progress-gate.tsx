"use client";

/**
 * Progress for the people a caregiver is linked to.
 *
 * Two defects were measured here in Chrome and both are truth defects, not
 * layout ones:
 *
 *   1. `countFrom(row.current_streak)` defaults to 0, so a patient whose
 *      streak and points the server never sent was shown "Streak: 0 days |
 *      Points: 0". Two figures, in the same shape as real ones, that no
 *      response contained. They now read through `optionalCount`, and a null
 *      renders as `Absent` — an em dash to the eye, "No streak recorded" to a
 *      screen reader.
 *   2. The completion figure lived in a rounded status chip beside a sentence.
 *      A lozenge is a shape that means one short state; in uz-Cyrl it held
 *      "Ҳали режалаштирилган вазифа йўқ — бажарилиш ўлчанмайди" across three
 *      lines. The sentence is now a sentence and the figure is a figure.
 *
 * Caregiver density is deliberately simpler than clinician density (mandate
 * §11): one card per person, three figures on one strip, the denominator in
 * words, and no unrestricted clinical detail. Every card is the same height
 * (`auto-rows-fr`), so a person with a measurement and one without read as
 * peers.
 */
import { ArrowRight } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { countFrom, expectObject, expectOptionalArray, optionalCount, readObject } from "@/lib/payload";
import { communityCareCopy } from "@/lib/community-care-copy";
import { caregiverUiCopy } from "@/lib/caregiver-ui-copy";
import { caregiverRelationshipLabel } from "@/components/caregiver-relationship";
import { CaregiverSkeleton, useCaregiverLoad, type CaregiverLink, type CaregiverOutcome } from "@/components/caregiver-today-gate";
import { ErrorState, ForbiddenState, SignedOutState, EmptyState } from "@/components/uz/states";
import { Absent, Avatar, LinkButton } from "@/components/uz/primitives";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { WbBody, WbCard, WbFooter, WbHeader } from "@/components/uz/workbench";

/* Every figure is nullable because the backend may omit any of them, and a
   figure the server omitted is not a figure whose value is zero. */
type Progress = {
  patient_id: number;
  current_streak: number | null;
  total_points: number | null;
  level: number | null;
  recent_compliance: { completed: number | null; total: number | null; rate: number | null };
};
type Row = CaregiverLink & { patient_name: string; progress?: Progress };

/* No scheduled task is no completion measurement. GET /caregivers/patient/{id}/progress
   answers rate=0 when total=0 (be caregivers.py:357) — the absent-vs-zero defect PR #94
   removed from /outcomes/my/summary — and this page printed "0% recent completion" for
   a patient with nothing scheduled. The denominator arrives in the same payload, so a
   rate is shown only when it has one; a null rate (the corrected contract) is equally
   "not measured", never 0. */
function measuredRate(compliance: Record<string, unknown>): number | null {
  const total = countFrom(compliance.total);
  const rate = compliance.rate;
  return total > 0 && typeof rate === "number" && Number.isFinite(rate) ? rate : null;
}

async function loadProgress(signal: AbortSignal): Promise<CaregiverOutcome<Row[]>> {
  const dashboard = await apiFetch("/caregivers/dashboard", { signal });
  if (dashboard.status === 401) return { state: "signed-out" };
  if (dashboard.status === 403) return { state: "forbidden" };
  if (!dashboard.ok) throw new Error("caregiver-dashboard");
  const dashboardBody = await readObject<Record<string, unknown>>(dashboard, "caregiver dashboard");
  const linked = expectOptionalArray<Row>(dashboardBody.patients, "caregiver dashboard patients");
  const visible = linked.filter((patient) => patient.permissions?.can_view_progress);
  const progress = await Promise.all(
    visible.map(async (patient) => {
      const response = await apiFetch(`/caregivers/patient/${patient.patient_id}/progress`, { signal });
      if (!response.ok) throw new Error("caregiver-progress");
      const row = await readObject<Record<string, unknown>>(response, "caregiver patient progress");
      const compliance = expectObject<Record<string, unknown>>(row.recent_compliance ?? {}, "caregiver recent_compliance");
      const value: Progress = {
        patient_id: countFrom(row.patient_id, patient.patient_id),
        current_streak: optionalCount(row.current_streak),
        total_points: optionalCount(row.total_points),
        level: optionalCount(row.level),
        recent_compliance: { completed: optionalCount(compliance.completed), total: optionalCount(compliance.total), rate: measuredRate(compliance) },
      };
      return [patient.patient_id, value] as const;
    }),
  );
  const byId = new Map(progress);
  return { state: "ready", value: visible.map((patient) => ({ ...patient, progress: byId.get(patient.patient_id) })) };
}

export function CaregiverProgressGate() {
  const { lang } = useLanguage();
  const text = communityCareCopy[lang].progress;
  const { state, value: rows, retry } = useCaregiverLoad("caregivers/progress", loadProgress);

  if (state === "loading") return <CaregiverSkeleton label={text.loading} figures={0} rows={2} />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState />;
  if (state === "error" || !rows) return <ErrorState onRetry={retry} />;

  return (
    <section aria-labelledby="caregiver-progress-title" className="grid min-w-0 gap-4">
      <div className="grid gap-1">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <h2 className="text-foreground" id="caregiver-progress-title">
            {text.title}
          </h2>
          <span className="text-paragraph-xs text-muted-foreground tabular-nums">{rows.length}</span>
        </div>
        <p className="m-0 text-paragraph-sm text-muted-foreground">{text.body}</p>
      </div>
      {rows.length ? (
        <div className="grid auto-rows-fr grid-cols-[repeat(auto-fit,minmax(min(100%,24rem),1fr))] gap-section">
          {rows.map((row) => (
            <ProgressCard key={row.patient_id} row={row} />
          ))}
        </div>
      ) : (
        <WbCard>
          <WbBody flush>
            <EmptyState size="inline" title={text.empty} />
          </WbBody>
        </WbCard>
      )}
    </section>
  );
}

function ProgressCard({ row }: { row: Row }) {
  const { lang, t } = useLanguage();
  const text = communityCareCopy[lang].progress;
  const ui = caregiverUiCopy[lang];
  const compliance = row.progress?.recent_compliance;
  const rate = compliance?.rate ?? null;
  const measured = rate !== null && compliance?.total != null && compliance?.completed != null;
  const titleId = `caregiver-progress-${row.patient_id}`;
  const figure = (value: number | null, absent: string, unit = "") => (value === null ? <Absent label={absent} /> : `${value}${unit}`);
  return (
    /* `[data-caregiver-progress]` and `[data-relationship]` are the hooks
       caregiver-progress-relationship-truth.spec.ts reads a card and its
       relationship line by. */
    <WbCard aria-labelledby={titleId} as="article" data-caregiver-progress={row.patient_id}>
      <WbHeader
        leading={<Avatar className="size-10" name={row.patient_name} />}
        title={<span translate="no">{row.patient_name}</span>}
        titleId={titleId}
        description={<span data-relationship="">{caregiverRelationshipLabel(row.relationship, t) ?? text.connection}</span>}
      />
      <WbBody className="grid content-start gap-4">
        <StatStrip className="grid-cols-3">
          <StatCard label={text.streak} value={figure(row.progress?.current_streak ?? null, text.noStreak, ` ${text.days}`)} source="current_streak" />
          <StatCard label={text.points} value={figure(row.progress?.total_points ?? null, text.noPoints)} source="total_points" />
          <StatCard label={text.completion} value={figure(rate === null ? null : Math.round(rate), text.noCompletion, "%")} source="recent_compliance.rate" />
        </StatStrip>
        {/* The denominator, in words, because a rate without one is a number a
            caregiver cannot act on. Where there is no denominator the sentence
            says the measurement does not exist; it does not print a zero. */}
        <div className="grid gap-2">
          {measured ? (
            <span aria-hidden="true" className="block h-2 overflow-hidden rounded-full bg-weak">
              <span className={cn("block h-full rounded-full", rate < 50 ? "bg-danger" : rate < 80 ? "bg-warning" : "bg-success")} style={{ width: `${Math.max(0, Math.min(100, rate))}%` }} />
            </span>
          ) : null}
          <p className="m-0 text-paragraph-sm text-muted-foreground">
            {measured ? text.completedOf(compliance.total ?? 0, { completed: compliance.completed ?? 0 }) : text.notMeasured}
          </p>
        </div>
      </WbBody>
      {row.permissions?.can_view_exercises ? (
        <WbFooter>
          <LinkButton className="w-full sm:w-auto" href={`/dashboard/caregiver-plan?patient=${row.patient_id}`} size="sm" variant="secondary">
            {ui.todaysExercises}
            <ArrowRight aria-hidden="true" className="size-4" />
          </LinkButton>
        </WbFooter>
      ) : null}
    </WbCard>
  );
}
