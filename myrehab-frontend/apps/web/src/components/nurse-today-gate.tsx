"use client";

/**
 * The nurse's shift: today's visits from GET /nurse-visits/?date_filter=<device day>.
 *
 *   figures        counts of the SAME list the schedule renders, each naming its field
 *   schedule       every visit today in time order; ?visit=<id> scrolls to and rings one
 *   shift progress completed of total, and the day's visits counted by server status
 *
 * Built on the workbench card grammar (uz/workbench): one StatStrip, then the
 * work grid — the schedule card | a 22.5rem side column whose card grows, so
 * both columns end on one line.
 *
 * The section label "Today's home visit schedule" stays on screen in every state
 * (loading, empty, failed): e2e/role-hub-state-primitives.spec.ts holds it there.
 */
import { useEffect, useMemo, useState } from "react";
import { ArrowRight, CalendarCheck, MapPin } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import { useLanguage } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { communityCareCopy } from "@/lib/community-care-copy";
import { nurseUiCopy } from "@/lib/nurse-ui-copy";
import { EmptyState, ErrorState, ForbiddenState, LoadingState, SignedOutState } from "@/components/uz/states";
import { Absent, Badge, LinkButton } from "@/components/uz/primitives";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { WbBody, WbCard, WbFooter, WbHeader, WbList, WbListRow, WbStepMark, type WbStepState } from "@/components/uz/workbench";
import {
  isOpenVisit,
  localVisitDay,
  nurseVisitTerms,
  visitStatusTone,
  type NurseVisitRow,
} from "@/components/nurse-visit-terms";

type GateState = "loading" | "signed-out" | "forbidden" | "ready" | "empty" | "error";
type Terms = ReturnType<typeof nurseVisitTerms>;

function compareVisits(a: NurseVisitRow, b: NurseVisitRow) {
  return String(a.scheduled_time ?? "99:99").localeCompare(String(b.scheduled_time ?? "99:99"));
}

/* The statuses a day can hold, in the order a shift moves through them. */
const STATUS_ORDER = ["in_progress", "scheduled", "missed", "completed", "cancelled"];

/* One step mark per server status — the mark says where the visit stands; the
   status word is always printed beside it. */
function markOf(status: string | null | undefined): WbStepState {
  if (status === "completed") return "done";
  if (status === "in_progress") return "current";
  if (status === "missed") return "blocked";
  if (status === "cancelled") return "optional";
  return "todo";
}

export function NurseTodayGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const copy = communityCareCopy[lang];
  const ui = nurseUiCopy[lang];
  const [state, setState] = useState<GateState>("loading");
  const [visits, setVisits] = useState<NurseVisitRow[]>([]);
  const [reloadKey, setReloadKey] = useState(0);
  // The overview's "Open visit" names a visit (?visit=id); the schedule scrolls to it and marks it.
  const [focusVisit] = useState<number | null>(() => {
    if (typeof window === "undefined") return null;
    const id = Number(new URLSearchParams(window.location.search).get("visit"));
    return Number.isInteger(id) && id > 0 ? id : null;
  });
  useEffect(() => {
    if (focusVisit === null || state !== "ready") return;
    document.getElementById(`visit-${focusVisit}`)?.scrollIntoView({ block: "center" });
  }, [focusVisit, state]);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        if (session.role !== "nurse") {
          if (active) setState("forbidden");
          return;
        }

        const today = localVisitDay();
        const response = await apiFetch(`/nurse-visits/?date_filter=${encodeURIComponent(today)}`);
        if (response.status === 401) {
          if (active) setState("signed-out");
          return;
        }
        if (response.status === 403) {
          if (active) setState("forbidden");
          return;
        }
        if (!response.ok) throw new Error("nurse-visits-today");
        const payload = await response.json();
        const items = Array.isArray(payload) ? (payload as NurseVisitRow[]).slice().sort(compareVisits) : [];
        if (active) {
          setVisits(items);
          setState(items.length ? "ready" : "empty");
        }
      } catch {
        if (active) setState("error");
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [session.role, reloadKey]);

  const summary = useMemo(() => {
    const open = visits.filter(isOpenVisit);
    const byStatus = new Map<string, number>();
    for (const visit of visits) {
      const key = visit.status ?? "";
      byStatus.set(key, (byStatus.get(key) ?? 0) + 1);
    }
    return {
      total: visits.length,
      open: open.length,
      completed: visits.filter((visit) => visit.status === "completed").length,
      next: open[0] ?? null,
      byStatus: [...byStatus.entries()].sort((a, b) => rank(a[0]) - rank(b[0])),
    };
  }, [visits]);

  const terms = nurseVisitTerms(t);
  const scheduleLabel = t("nsSchedule", "Today's home visit schedule");
  const scheduleTitleId = "nurse-today-schedule-title";
  const figureLabels = [t("nsVisits", "Home visits"), t("nsActive", "Open visits"), t("nurseStatusCompleted", "Completed")];
  const strip = "sm:grid-cols-3";

  if (state === "signed-out") {
    return <SignedOutState description={t("nurseTodaySignedOut", "Sign in securely to view visits assigned to your nursing caseload.")} />;
  }
  if (state === "forbidden") {
    return <ForbiddenState description={t("nurseTodayForbidden", "Your current role cannot open today's nurse visit schedule.")} />;
  }
  if (state === "loading" || state === "error" || state === "empty") {
    return (
      <div className="grid gap-section">
        {state === "loading" ? (
          <StatStrip className={strip}>
            {figureLabels.map((label) => (
              <StatCard key={label} label={label} value={null} loading />
            ))}
          </StatStrip>
        ) : null}
        <WbCard aria-labelledby={scheduleTitleId}>
          {/* An empty day's card is headed by its empty state ("No visits
              today", the one h2 the shared state-card barrier reads), so the
              section label stays on screen as the header's caption rather than
              as a second h2. Same 56px row as WbHeader. */}
          {state === "empty" ? (
            <div data-wb-header="" className="flex min-h-14 shrink-0 items-center border-b border-line px-panel py-3">
              <p id={scheduleTitleId} className="text-label-md text-foreground">
                {scheduleLabel}
              </p>
            </div>
          ) : (
            <WbHeader titleId={scheduleTitleId} title={scheduleLabel} />
          )}
          <WbBody flush className={state === "loading" ? "py-3" : undefined}>
            {state === "loading" ? (
              <LoadingState label={t("nurseLoading", "Loading…")} rows={4} localized inline />
            ) : state === "error" ? (
              <ErrorState
                inline
                heading={t("nurseLoadError", "Could not load")}
                body={t("roleModuleErrorBody", "The service could not be reached. Check your connection and try again.")}
                onRetry={() => setReloadKey((key) => key + 1)}
              />
            ) : (
              <EmptyState
                size="inline"
                icon={<CalendarCheck />}
                title={t("nurseTodayEmptyTitle", "No visits today")}
                description={t("nurseTodayEmptyBody", "When visits are scheduled for you today, they appear here.")}
                action={
                  <LinkButton variant="primary" href="/dashboard/nurse-home-visits">
                    {t("nsVisits", "Home visits")}
                  </LinkButton>
                }
              />
            )}
          </WbBody>
        </WbCard>
      </div>
    );
  }

  const percent = summary.total ? Math.round((summary.completed / summary.total) * 100) : 0;

  return (
    <div className="grid gap-section">
      {/* Three counts of the SAME list the schedule renders, each naming the field it counted. */}
      <StatStrip aria-label={scheduleLabel} className={strip}>
        <StatCard label={figureLabels[0]} value={summary.total} source="nurse-visits.length" />
        <StatCard label={figureLabels[1]} value={summary.open} source="nurse-visits[].status" />
        <StatCard label={figureLabels[2]} value={summary.completed} source="nurse-visits[].status" />
      </StatStrip>

      <div className="grid gap-section xl:grid-cols-[minmax(0,1fr)_22.5rem]">
        <WbCard aria-labelledby={scheduleTitleId}>
          <WbHeader
            titleId={scheduleTitleId}
            title={scheduleLabel}
            meta={summary.total}
            description={
              summary.next ? (
                /* A node, not a template string: an absent time is stated to a
                   screen reader in words, not left as a bare dash. */
                <span>
                  {t("nurseNextVisit", "Next visit")}: <span translate="no">{summary.next.patient_name}</span>
                  {" · "}
                  {summary.next.scheduled_time ?? <Absent label={t("nurseTimeNotRecorded", "No time recorded")} />}
                  {summary.next.priority ? ` · ${terms.priority(summary.next.priority)}` : null}
                </span>
              ) : (
                t("nurseTodayDoneBody", "No open visits remaining today.")
              )
            }
          />
          <WbBody flush>
            <ol className="m-0 grid list-none divide-y divide-line p-0">
              {visits.map((visit) => (
                <VisitStop key={visit.id} visit={visit} focused={focusVisit === visit.id} next={summary.next?.id === visit.id} terms={terms} />
              ))}
            </ol>
          </WbBody>
          <WbFooter className="justify-between">
            <p className="min-w-0 flex-1 basis-64 text-paragraph-xs text-muted-foreground">{ui.scheduleFootnote}</p>
            <LinkButton variant="ghost" size="sm" className="-mr-3 text-primary" href="/dashboard/nurse-home-visits">
              {t("nsVisits", "Home visits")}
              <ArrowRight aria-hidden="true" className="size-4" />
            </LinkButton>
          </WbFooter>
        </WbCard>

        {/* The side column fills the row: its card takes whatever height the
            schedule leaves, so the two columns end on one line. */}
        <div className="grid gap-section">
          <WbCard aria-labelledby="nurse-today-progress-title">
            <WbHeader
              titleId="nurse-today-progress-title"
              title={copy.shiftProgress}
              meta={<span data-uz-source="nurse-visits[].status">{percent}%</span>}
            />
            <div className="grid shrink-0 gap-2 border-b border-line px-panel py-4">
              <p className="text-paragraph-sm text-muted-foreground">{copy.completedOfTotal(summary.total, { done: summary.completed })}</p>
              <span className="block h-1.5 overflow-hidden rounded-full bg-weak" aria-hidden="true">
                <span className="block h-full rounded-full bg-success" style={{ width: `${percent}%` }} />
              </span>
            </div>
            <WbBody flush>
              <h3 className="flex min-h-10 items-center bg-surface-2 px-panel text-label-sm text-foreground">{ui.byStatus}</h3>
              <WbList className="border-t border-line">
                {summary.byStatus.map(([status, count]) => (
                  <WbListRow key={status || "none"} className="justify-between">
                    {status ? (
                      <Badge tone={visitStatusTone(status)} dot>
                        {terms.status(status)}
                      </Badge>
                    ) : (
                      <Absent label={t("nurseVitalNotRecorded", "Not recorded")} />
                    )}
                    <span className="text-label-sm text-foreground tabular-nums" data-uz-source="nurse-visits[].status">
                      {count}
                    </span>
                  </WbListRow>
                ))}
              </WbList>
            </WbBody>
          </WbCard>
        </div>
      </div>
    </div>
  );
}

function rank(status: string) {
  const index = STATUS_ORDER.indexOf(status);
  return index === -1 ? STATUS_ORDER.length : index;
}

/** One visit of the shift: time, its step mark, then who, what and where. */
function VisitStop({ visit, focused, next, terms }: { visit: NurseVisitRow; focused: boolean; next: boolean; terms: Terms }) {
  const { lang, t } = useLanguage();
  const ui = nurseUiCopy[lang];
  const closed = !isOpenVisit(visit);
  const cancelled = visit.status === "cancelled";
  return (
    <li
      id={`visit-${visit.id}`}
      data-visit-focus={focused ? "true" : undefined}
      className="grid min-h-16 scroll-mt-24 grid-cols-[3rem_1.25rem_minmax(0,1fr)] items-start gap-x-3 px-panel py-3 transition-shadow duration-200 data-[visit-focus=true]:ring-2 data-[visit-focus=true]:ring-primary data-[visit-focus=true]:ring-inset sm:grid-cols-[3.5rem_1.25rem_minmax(0,1fr)_auto]"
    >
      <span className={cn("text-label-sm leading-5 whitespace-nowrap tabular-nums", cancelled ? "text-soft-foreground line-through" : "text-foreground")}>
        {visit.scheduled_time ?? <Absent label={t("nurseTimeNotRecorded", "No time recorded")} />}
      </span>
      <WbStepMark state={markOf(visit.status)} />
      <div className="grid min-w-0 gap-1">
        <p className={cn("text-label-sm", closed ? "text-muted-foreground" : "text-foreground")} translate="no">
          {visit.patient_name}
        </p>
        {/* Inline text, not a flex row: a long line wraps between words and a
            separator never ends up alone on a line. */}
        <p className="text-paragraph-xs text-muted-foreground">
          {next ? (
            <>
              <span className="text-label-xs text-primary">{t("nurseNextVisit", "Next visit")}</span>
              <span aria-hidden="true"> · </span>
            </>
          ) : null}
          <span>{terms.visitType(visit.visit_type) ?? <Absent label={t("nurseVitalNotRecorded", "Not recorded")} />}</span>
          {visit.priority === "high" ? (
            <>
              <span aria-hidden="true"> · </span>
              <span className="text-danger">{ui.highPriority}</span>
            </>
          ) : null}
        </p>
        <p className="flex min-w-0 items-start gap-1 text-paragraph-xs text-muted-foreground">
          <MapPin aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
          <span className="sr-only">{t("adminRegAddress", "Address")}:</span>
          {visit.patient_address || <Absent label={t("nurseAddressNotRecorded", "No address recorded")} />}
        </p>
        {/* On a phone the status sits under the record instead of beside it. */}
        {visit.status ? (
          <span className="mt-1 sm:hidden">
            <Badge tone={visitStatusTone(visit.status)} dot>
              {terms.status(visit.status)}
            </Badge>
          </span>
        ) : null}
      </div>
      {visit.status ? (
        <span className="hidden sm:block">
          <Badge tone={visitStatusTone(visit.status)} dot>
            {terms.status(visit.status)}
          </Badge>
        </span>
      ) : null}
    </li>
  );
}
