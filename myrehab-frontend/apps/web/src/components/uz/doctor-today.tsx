"use client";

/**
 * Doctor "Today" — the §1/§2/§4-§6/§28 clinical command center.
 *
 * Rebuilt from a static KPI page (four tiles, a disabled period switcher and
 * one roster table — none of it consuming the workday the backend already
 * composes) into the actual §28 composition, backed by `GET /doctor/today`
 * (`app.services.doctor_today.build_doctor_today`). That endpoint decides
 * which surface an item belongs to and in what order; this page never
 * re-sorts, re-groups or re-labels an item's clinical priority — doing so
 * client-side is exactly what §1 forbids ("no frontend component should
 * independently decide that a clinical event is urgent").
 *
 * §28 order: Needs Attention Now, Review Today, Plans Awaiting Approval,
 * Priority Messages, Today's Schedule, Monitoring Summary, Assigned
 * Patients, MyHub Brief, Earnings Snapshot.
 *
 * Earnings Snapshot is not rendered: neither `GET /doctor/today` nor any
 * other doctor-facing endpoint currently returns an earnings field (only
 * `admin_rewards.py` exists, and that is an admin surface). §5.4 forbids
 * computing money in the browser, so the honest choice on a missing field is
 * to omit the section, not to invent one.
 */
import { AlertTriangle } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { doctorDashboardCopy } from "@/lib/doctor-dashboard-copy";
import { useSession } from "./session";
import { ErrorState, Notice } from "./states";
import { cn } from "@/lib/utils";
import { todayCopy } from "@/components/today/copy";
import { EMPTY_TODAY, items, type TodayResponse } from "@/components/today/contract";
import { QueueSectionSkeleton, TableSectionSkeleton, MyHubBriefSkeleton, TodayLoadingStatus } from "@/components/today/skeleton";
import { QueueSection } from "@/components/today/queue-section";
import { PlanReviewsSection } from "@/components/today/plan-reviews";
import { MyHubBriefSection } from "@/components/today/myhub-brief";
import { AssignedPatientsSection, DirectoryLink, type RosterRow } from "@/components/today/assigned-patients";

/** GET /doctor-patient/my returns either a bare array or an { items } envelope. */
function normaliseRoster(payload: unknown): RosterRow[] {
  if (Array.isArray(payload)) return payload as RosterRow[];
  if (payload && typeof payload === "object" && Array.isArray((payload as { items?: unknown[] }).items)) {
    return (payload as { items: RosterRow[] }).items;
  }
  return [];
}

type Loaded = {
  nonce: number;
  today: TodayResponse | null;
  todayFailed: boolean;
  roster: RosterRow[];
  rosterFailed: boolean;
};

async function fetchToday(): Promise<Loaded> {
  const [todayRes, rosterRes] = await Promise.all([
    apiFetch("/doctor/today").catch(() => null),
    apiFetch("/doctor-patient/my").catch(() => null),
  ]);

  let today: TodayResponse | null = null;
  let todayFailed = false;
  if (todayRes && todayRes.ok) {
    try {
      today = (await todayRes.json()) as TodayResponse;
    } catch {
      todayFailed = true;
    }
  } else {
    todayFailed = true;
  }

  let roster: RosterRow[] = [];
  let rosterFailed = false;
  if (rosterRes && rosterRes.ok) {
    try {
      roster = normaliseRoster(await rosterRes.json());
    } catch {
      rosterFailed = true;
    }
  } else {
    rosterFailed = true;
  }

  return { nonce: -1, today, todayFailed, roster, rosterFailed };
}

// A triage queue that only ever loads once and then goes stale is a doctor
// working from an out-of-date "Needs Attention Now" without knowing it. This
// mirrors the read-only polling pattern already used for the inbox/notif
// badges, tuned so a doctor who leaves the tab open for their shift keeps
// seeing new critical items without a manual reload.
const REFRESH_INTERVAL_MS = 60_000;

// Per-viewer, non-clinical hint only (row counts, nothing else) so a
// returning doctor's very first skeleton on this device can be sized close
// to their actual queue instead of a fixed guess — the CLS the ROOT-TRUTH
// review measured (Plans Awaiting Approval 766->686, Today's Schedule
// 1195->1118, Assigned Patients 1409->1285) is the skeleton's row count
// disagreeing with the real one. It can never be exact on a doctor's very
// first-ever load of this page, and this hint deliberately never blocks or
// delays rendering — it only adjusts placeholder row counts.
const SKELETON_HINT_KEY = "uz-today-skeleton-hint-v1";
type SkeletonHint = Partial<Record<"needs_action" | "review_soon" | "plan_reviews" | "messages" | "schedule" | "assigned_patients" | "myhub_brief", number>>;

function readSkeletonHint(): SkeletonHint {
  try {
    const raw = window.sessionStorage.getItem(SKELETON_HINT_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    return parsed && typeof parsed === "object" ? (parsed as SkeletonHint) : {};
  } catch {
    return {};
  }
}

function writeSkeletonHint(hint: SkeletonHint) {
  try {
    window.sessionStorage.setItem(SKELETON_HINT_KEY, JSON.stringify(hint));
  } catch {
    /* private browsing / storage disabled — the hint is a pure enhancement */
  }
}

/** Clamp to a sane, always-fitting placeholder row count: never 0 (a
 *  skeleton needs at least one row to read as "loading this kind of list"),
 *  never absurdly tall from a stale or corrupted hint. */
function hintedRows(hint: number | undefined, fallback: number): number {
  if (typeof hint !== "number" || !Number.isFinite(hint)) return fallback;
  return Math.min(Math.max(Math.round(hint), 1), 6);
}

/** The route head's subtitle: time-of-day greeting, the doctor's name, today's date. */
export function DoctorTodayGreeting() {
  const session = useSession();
  const { lang } = useLanguage();
  if (!session.displayName) return null;
  const now = new Date();
  const hour = now.getHours();
  const greetings = doctorDashboardCopy[lang].greeting;
  const greeting = hour < 12 ? greetings.morning : hour < 18 ? greetings.afternoon : greetings.evening;
  return (
    <p className="flex flex-wrap items-center gap-x-2">
      <span>
        {greeting}, <span className="font-medium text-foreground">{session.displayName}</span>
      </span>
      <span aria-hidden="true" className="text-disabled">
        ·
      </span>
      <time dateTime={now.toISOString().slice(0, 10)} className="first-letter:uppercase">
        {formatDateTime(lang, now, { weekday: "long", day: "numeric", month: "long" })}
      </time>
    </p>
  );
}

export function DoctorToday() {
  const { lang } = useLanguage();
  const copy = todayCopy[lang];
  const [nonce, setNonce] = useState(0);
  const [result, setResult] = useState<Loaded>({ nonce: -1, today: null, todayFailed: false, roster: [], rosterFailed: false });
  // Lazy initializer (not an effect) so the very first render already has
  // whatever hint sessionStorage holds — reading it in an effect would
  // render once with the fallback guesses, then set state and re-render,
  // which is the exact "cascading render from a synchronous setState in an
  // effect" pattern lint forbids.
  const [skeletonHint, setSkeletonHint] = useState<SkeletonHint>(() =>
    typeof window === "undefined" ? {} : readSkeletonHint(),
  );
  const retry = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    let active = true;
    const request = nonce;
    fetchToday().then((loaded) => {
      if (!active) return;
      setResult({ ...loaded, nonce: request });
      if (!loaded.todayFailed && loaded.today) {
        const hint: SkeletonHint = {
          needs_action: loaded.today.counts?.needs_action ?? loaded.today.blocks?.needs_action?.length,
          review_soon: loaded.today.counts?.review_soon ?? loaded.today.blocks?.review_soon?.length,
          plan_reviews: loaded.today.counts?.plan_reviews ?? loaded.today.blocks?.plan_reviews?.length,
          messages: loaded.today.counts?.messages ?? loaded.today.blocks?.messages?.length,
          schedule: loaded.today.blocks?.schedule?.length ?? loaded.today.counts?.follow_ups ?? loaded.today.blocks?.follow_ups?.length,
          myhub_brief: loaded.today.blocks?.myhub_brief?.count ?? undefined,
        };
        if (!loaded.rosterFailed) hint.assigned_patients = loaded.roster.length;
        setSkeletonHint(hint);
        writeSkeletonHint(hint);
      }
    });
    return () => {
      active = false;
    };
  }, [nonce]);

  // Background refresh: re-fetches silently and only swaps in the new data on
  // success, so a doctor mid-review of the current queue never sees it
  // replaced by a loading skeleton every minute. A poll that FAILS (a rate
  // limit, a dropped connection) must never clear the visible triage queue —
  // the ROOT-TRUTH review reproduced exactly that: a single 429 swapped the
  // whole page to the error screen mid-review. `today`/`roster` are updated
  // independently, so one endpoint failing on a given poll never discards
  // data the OTHER endpoint just refreshed successfully.
  useEffect(() => {
    const interval = window.setInterval(() => {
      if (document.visibilityState !== "visible") return;
      fetchToday().then((loaded) => {
        setResult((prev) => {
          if (prev.nonce !== nonce) return prev;
          const next: Loaded = { ...prev, nonce };
          if (!loaded.todayFailed) {
            next.today = loaded.today;
            next.todayFailed = false;
          }
          if (!loaded.rosterFailed) {
            next.roster = loaded.roster;
            next.rosterFailed = false;
          }
          return next;
        });
      });
    }, REFRESH_INTERVAL_MS);
    return () => window.clearInterval(interval);
  }, [nonce]);

  const settled = result.nonce === nonce;
  const state: "loading" | "ready" | "error" = !settled ? "loading" : result.todayFailed ? "error" : "ready";

  // Skeleton sections mirror every ready-state panel's title, description AND
  // ROW SHAPE, in the same §28 order, so the loading -> ready swap changes
  // only each panel's row CONTENT — never the page's own scaffolding (the
  // period control, panel chrome, header height) and never a section's row
  // geometry either. Matching only the row COUNT (via the hint below) is not
  // enough on its own: the ROOT-TRUTH review measured a 122px drift on
  // Assigned Patients and 255px on MyHub Brief with the count already right,
  // because a table row and a card are not the same shape as a generic list
  // row. `kind` picks the skeleton whose markup is the section's own real
  // markup (queue `<li>`, `uz-table` rows with a real header, or the MyHub
  // card), not a shared placeholder.
  const needsActionRows = hintedRows(skeletonHint.needs_action, 3);
  const reviewSoonRows = hintedRows(skeletonHint.review_soon, 2);
  const planReviewRows = hintedRows(skeletonHint.plan_reviews, 2);
  const messagesRows = hintedRows(skeletonHint.messages, 2);
  const scheduleRows = hintedRows(skeletonHint.schedule, 2);
  const assignedPatientsRows = hintedRows(skeletonHint.assigned_patients, 2);

  const today = state === "ready" ? (result.today ?? EMPTY_TODAY) : EMPTY_TODAY;
  const blocks = today.blocks ?? {};
  const criticalCount = typeof today.unacknowledged_critical === "number" ? today.unacknowledged_critical : 0;
  const monitoringItems = blocks.monitoring_summary;
  const scheduleItems = blocks.schedule ?? blocks.follow_ups;
  // The server's own clock, threaded into every relative-time render on this
  // page so a doctor's machine running fast/slow can never show a past
  // clinical event as if it were in the future.
  const parsedGeneratedAt = typeof today.generated_at === "string" ? new Date(today.generated_at).getTime() : NaN;
  const nowMs = Number.isFinite(parsedGeneratedAt) ? parsedGeneratedAt : undefined;

  return (
    <div className="@container grid min-w-0 gap-section">
      {/* §6 — a secondary temporal filter that never hides the action queue
          below it, and is deliberately compact: only "Today" has
          server-backed data, so this is one always-mounted control rather
          than a full-width tab strip plus its own permanent caption line —
          the caption now surfaces only via aria-describedby on the disabled
          options, for the doctor who tries one, not as standing copy every
          visit has to read past to reach Needs Attention Now. Mounted
          identically in every state (loading/error/ready) so it can never be
          the thing that shifts when data arrives. */}
      {/*
        §6 period filter AND the unacknowledged-critical count share one row.
        A PREVIOUS round reserved a permanently-mounted min-h-[52px] slot
        below this row for the critical banner, which the ROOT-TRUTH review
        measured as ~92px of dead space above Needs Attention Now on every
        quiet day and in the error state (DD-22 "no giant unused top space").
        The period row has its own fixed height regardless (set by the
        tablist buttons) and ~730px of unused width next to them, so the
        critical count now lives there as a compact badge that adds ZERO
        height whether it is present or not — there is no longer any slot to
        reserve, and therefore nothing to jump.
      */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div role="tablist" aria-label={copy.filterLabel} className="inline-flex gap-1 rounded-[10px] bg-weak p-1">
          {copy.periods.map((tab) => {
            const selected = tab.key === "today";
            return (
              <button
                key={tab.key}
                type="button"
                role="tab"
                aria-selected={selected}
                disabled={!selected}
                aria-describedby={selected ? undefined : "uz-today-period-unavailable"}
                className={cn(
                  "min-h-10 rounded-md px-3 text-sm font-medium whitespace-nowrap",
                  selected ? "bg-surface-1 text-foreground shadow-xs ring-1 ring-line" : "cursor-not-allowed text-soft-foreground",
                )}
              >
                {tab.label}
              </button>
            );
          })}
        </div>
        {state === "ready" && criticalCount > 0 ? (
          <span
            role="status"
            className="inline-flex items-center gap-1.5 rounded-full border border-danger/25 bg-danger-soft px-3 py-1 text-xs font-semibold text-danger-soft-foreground"
          >
            <AlertTriangle aria-hidden="true" className="size-3.5 shrink-0" />
            <span aria-hidden="true">{copy.criticalBadge(criticalCount)}</span>
            <span className="sr-only">{copy.criticalBanner(criticalCount)}</span>
          </span>
        ) : null}
        <span id="uz-today-period-unavailable" className="sr-only">
          {copy.periodUnavailable}
        </span>
      </div>

      {state === "loading" ? (
        <TodayLoadingStatus label={copy.loading}>
          <QueueSectionSkeleton title={copy.needsAttention.title} description={copy.needsAttention.description} rows={needsActionRows} />
          <QueueSectionSkeleton title={copy.reviewToday.title} description={copy.reviewToday.description} rows={reviewSoonRows} />
          <TableSectionSkeleton
            title={copy.planReviews.title}
            description={copy.planReviews.description}
            columns={[copy.patient, copy.planReviews.reason, copy.planReviews.generated, copy.planReviews.issues, <span key="action" className="sr-only">{copy.planReviews.action}</span>]}
            rows={planReviewRows}
          />
          <QueueSectionSkeleton title={copy.messages.title} description={copy.messages.description} rows={messagesRows} />
          <QueueSectionSkeleton title={copy.schedule.title} description={copy.schedule.description} rows={scheduleRows} />
          <TableSectionSkeleton
            title={copy.assignedPatients.title}
            description={copy.assignedPatients.description}
            action={<DirectoryLink label={copy.assignedPatients.directory} />}
            columns={[copy.patient, copy.assignedPatients.condition, copy.assignedPatients.assignment, <span key="open" className="sr-only">{copy.assignedPatients.open}</span>]}
            rows={assignedPatientsRows}
            leadSubline
            footerNotes={[copy.assignedPatients.sortNote, copy.assignedPatients.columnsNote]}
          />
          <MyHubBriefSkeleton title={copy.myHub.title} viewAllLabel={copy.myHub.viewAll} />
        </TodayLoadingStatus>
      ) : null}
      {state === "error" ? (
        <ErrorState onRetry={retry} title={copy.errorTitle} description={copy.errorDescription} />
      ) : null}

      {state === "ready" ? (
        <>
      <QueueSection
        lang={lang}
        copy={copy}
        title={copy.needsAttention.title}
        description={copy.needsAttention.description}
        items={items(blocks.needs_action)}
        emptyTitle={copy.needsAttention.empty}
        emptyHint={copy.needsAttention.emptyHint}
        showSeverity
        linkFallbackLabel={copy.openChart}
        nowMs={nowMs}
      />

      <QueueSection
        lang={lang}
        copy={copy}
        title={copy.reviewToday.title}
        description={copy.reviewToday.description}
        items={items(blocks.review_soon)}
        emptyTitle={copy.reviewToday.empty}
        emptyHint={copy.reviewToday.emptyHint}
        linkFallbackLabel={copy.openChart}
        nowMs={nowMs}
      />

      <PlanReviewsSection lang={lang} copy={copy} items={items(blocks.plan_reviews)} nowMs={nowMs} />

      <QueueSection
        lang={lang}
        copy={copy}
        title={copy.messages.title}
        description={copy.messages.description}
        items={items(blocks.messages)}
        emptyTitle={copy.messages.empty}
        emptyHint={copy.messages.emptyHint}
        linkFallbackLabel={copy.messages.action}
        nowMs={nowMs}
      />

      <QueueSection
        lang={lang}
        copy={copy}
        title={copy.schedule.title}
        description={copy.schedule.description}
        items={items(scheduleItems)}
        emptyTitle={copy.schedule.empty}
        emptyHint={copy.schedule.emptyHint}
        linkFallbackLabel={copy.openMdt}
        nowMs={nowMs}
      />

      {/* §5.1 Monitoring Summary. `GET /doctor/today` does not yet emit a
          `monitoring_summary` block (see contract.ts), and inferring one from
          other blocks client-side would mean deciding, in the browser, which
          items are "clinically meaningful monitoring signals" — the exact
          judgement §1 reserves to the server. The section renders only once
          the backend actually publishes the field; until then it stays off
          the page rather than showing an empty state that would misreport
          "no signals" as fact. */}
      {monitoringItems !== undefined && monitoringItems !== null ? (
        <QueueSection
          lang={lang}
          copy={copy}
          title={copy.monitoring.title}
          description={copy.monitoring.description}
          items={items(monitoringItems)}
          emptyTitle={copy.monitoring.empty}
          emptyHint={copy.monitoring.emptyHint}
          linkFallbackLabel={copy.openChart}
          nowMs={nowMs}
        />
      ) : null}

      {result.rosterFailed ? (
        <Notice tone="warning">{copy.rosterErrorDescription}</Notice>
      ) : (
        <AssignedPatientsSection copy={copy} rows={result.roster} />
      )}

      <MyHubBriefSection copy={copy} brief={blocks.myhub_brief} />
        </>
      ) : null}
    </div>
  );
}
