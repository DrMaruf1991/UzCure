"use client";

/**
 * The family-doctor workspace's data: the served territorial reads, their row
 * shapes, the vocabulary the backend sends as raw enum values, and the list
 * helpers (filters, client-side paging) every GP page shares.
 *
 * Every page reads one served, read-only territorial endpoint (be
 * app/api/endpoints/territory.py, mounted at /api/territory), filtered by the
 * server's territorial grant. There is no territorial WRITE contract — no
 * acknowledge, first-contact, follow-up or transfer endpoint — so no page
 * offers those actions. The only write a GP makes is acknowledging a received
 * handover packet (components/gp-handover-inbox.tsx).
 *
 * Where the data cannot support a number it is not printed: no invented count,
 * due date or trend. The one total each response states (`summary.total`) is
 * shown as the server's figure; per-queue figures count the rows that response
 * carried, grouped by the row's own persisted `queue`.
 */
import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";
import { expectOptionalArray, optionalCount, readObject } from "@/lib/payload";

export type Translate = (key: string, fallback: string) => string;

export type TerritorialItem = {
  assignment_id: number;
  patient_id: number;
  patient_name: string | null;
  handover_state: string;
  queue: string;
  /* The two timestamps the acknowledgement and first-contact queues exist
     because of. Stated as facts, never as deadlines. */
  acknowledged_at?: string | null;
  first_contact_at?: string | null;
  territory: { name: string } | null;
  organization: { id?: number; name: string } | null;
};

export type CarePlanItem = {
  plan_id: number;
  patient_id: number;
  patient_name: string | null;
  status: string;
  version_number: number;
  current_phase_number: number | null;
  total_phases: number | null;
  /* Optional on the list row: shown only when the service sends them. */
  source_clinic_name?: string | null;
  approved_at?: string | null;
};

export type CarePlanExercise = {
  name: string;
  instructions?: string | null;
  sets?: number | null;
  reps?: number | null;
  hold_seconds?: number | null;
  duration_minutes?: number | null;
  frequency?: string | null;
  days_per_week?: number | null;
  stop_if_pain_exceeds?: number | null;
  precautions?: string | null;
  contraindications?: string | null;
};

export type CarePlanPhase = {
  phase_number: number;
  phase_name?: string | null;
  clinical_goals?: string | null;
  entry_criteria?: string | null;
  exit_criteria?: string | null;
  regression_criteria?: string | null;
  expected_duration_days?: number | null;
  is_current: boolean;
  exercises: CarePlanExercise[];
};

export type CarePlanDetail = CarePlanItem & {
  diagnosis?: string | null;
  duration_weeks?: number | null;
  phases: CarePlanPhase[];
};

export type AlertItem = {
  alert_id: number;
  patient_id: number;
  patient_name: string | null;
  alert_type: string;
  severity: string;
  message: string;
  acknowledged_at: string | null;
  created_at: string | null;
};

export type LoadState = "loading" | "signed-out" | "forbidden" | "ready" | "empty" | "error";

/* --------------------------------------------------------------- the read -- */

export type TerritoryRead<T> = { state: LoadState; items: T[]; total: number | null; retry: () => void };

/**
 * One territorial read. 401 and 403 are stated answers, not failures; any
 * other non-2xx, a malformed body or apiFetch's own timeout is a failure the
 * page states. Only this effect's cleanup (a retry, leaving the page) is silent.
 */
export function useTerritory<T>(endpoint: string, what: string): TerritoryRead<T> {
  const [nonce, setNonce] = useState(0);
  const request = `${endpoint}:${nonce}`;
  const [loaded, setLoaded] = useState<{ request: string; state: LoadState; items: T[]; total: number | null } | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      const response = await apiFetch(endpoint, { signal: controller.signal });
      if (response.status === 401) return setLoaded({ request, state: "signed-out", items: [], total: null });
      if (response.status === 403) return setLoaded({ request, state: "forbidden", items: [], total: null });
      if (!response.ok) throw new Error(`territory ${response.status}`);
      const payload = await readObject<Record<string, unknown>>(response, what);
      const items = expectOptionalArray<T>(payload.items, `${what} items`);
      const summary = payload.summary && typeof payload.summary === "object" && !Array.isArray(payload.summary) ? (payload.summary as Record<string, unknown>) : {};
      setLoaded({ request, state: items.length ? "ready" : "empty", items, total: optionalCount(summary.total) });
    })().catch(() => {
      if (controller.signal.aborted) return;
      setLoaded({ request, state: "error", items: [], total: null });
    });
    return () => controller.abort();
  }, [endpoint, what, request]);

  const current = loaded && loaded.request === request ? loaded : null;
  return {
    state: current ? current.state : "loading",
    items: current?.items ?? [],
    total: current?.total ?? null,
    retry: () => setNonce((n) => n + 1),
  };
}

/* ------------------------------------------------------------ vocabulary -- */

/**
 * Territorial vocabulary the backend sends as raw enum values (territory.py
 * `_queue_for` and the handover state machine on TerritorialAssignment). An
 * unlisted value still renders humanised, so a state added to the backend
 * later degrades rather than breaking.
 */
const TERRITORY_TERM_KEYS: Readonly<Record<string, [string, string]>> = Object.freeze({
  // queues
  handover: ["gpQueueHandover", "Hospital to home"],
  acknowledgement: ["gpQueueAcknowledgement", "Needs acknowledgement"],
  first_contact: ["gpQueueFirstContact", "Needs first contact"],
  follow_up: ["gpQueueFollowUp", "Follow-up"],
  // handover states
  treatment_center: ["gpStateTreatmentCentre", "In treatment centre"],
  preparing_discharge: ["gpStatePreparingDischarge", "Preparing discharge"],
  handover_pending: ["gpStateHandoverPending", "Handover pending"],
  local_team_assigned: ["gpStateLocalTeamAssigned", "Local team assigned"],
  home: ["gpStateHome", "At home"],
  closed: ["gpStateClosed", "Closed"],
});

export const termFor = (t: Translate) => (value: string) => {
  const entry = TERRITORY_TERM_KEYS[value];
  return entry ? t(entry[0], entry[1]) : value.replaceAll("_", " ");
};

/** The four persisted queues, in the server's own order (territory.py `_queue_for`). */
export const QUEUES = ["handover", "acknowledgement", "first_contact", "follow_up"] as const;
export type Queue = (typeof QUEUES)[number];
export const isQueue = (value: string): value is Queue => (QUEUES as readonly string[]).includes(value);

/** The handover states in the order a patient moves through them. */
export const STATE_ORDER = ["treatment_center", "preparing_discharge", "handover_pending", "local_team_assigned", "home", "closed"] as const;

/** The route that lists each queue. first_contact has no route of its own; it is
 *  listed inside Territorial patients. */
export const QUEUE_HREF: Record<Queue, string> = {
  handover: "/dashboard/gp-returning-home",
  acknowledgement: "/dashboard/gp-newly-enrolled",
  first_contact: "/dashboard/gp-population",
  follow_up: "/dashboard/gp-follow-ups",
};

export const QUEUE_SOURCE: Record<Queue, string> = {
  handover: "territory/queues/handover",
  acknowledgement: "territory/queues/acknowledgement",
  first_contact: "territory/queues/first_contact",
  follow_up: "territory/queues/follow_up",
};

export type BadgeTone = "brand" | "neutral" | "warning" | "danger" | "violet" | "success";

export const QUEUE_TONE: Record<Queue, BadgeTone> = {
  handover: "violet",
  acknowledgement: "warning",
  first_contact: "brand",
  follow_up: "success",
};

export const STATE_TONE: Readonly<Record<string, BadgeTone>> = {
  treatment_center: "neutral",
  preparing_discharge: "warning",
  handover_pending: "warning",
  local_team_assigned: "brand",
  home: "success",
  closed: "neutral",
};

export const patientName = (t: Translate, row: { patient_name: string | null; patient_id: number }) =>
  row.patient_name ?? `${t("gpPatient", "Patient")} #${row.patient_id}`;

export const countByQueue = (rows: readonly TerritorialItem[]) =>
  QUEUES.reduce((acc, queue) => ({ ...acc, [queue]: rows.filter((row) => row.queue === queue).length }), {} as Record<Queue, number>);

export const unique = (values: ReadonlyArray<string | null | undefined>) => [...new Set(values.filter((value): value is string => Boolean(value)))];

/* ---------------------------------------------------------------- lists -- */

export const PAGE_SIZE = 10;

/** One page of a client-side list; the page resets whenever `resetKey` (the filters) changes. */
export function usePaged<T>(rows: readonly T[], size: number, resetKey: string) {
  const [state, setState] = useState({ key: resetKey, page: 1 });
  const totalPages = Math.max(1, Math.ceil(rows.length / size));
  const page = Math.min(state.key === resetKey ? state.page : 1, totalPages);
  const start = (page - 1) * size;
  return {
    page,
    totalPages,
    rows: rows.slice(start, start + size),
    from: rows.length ? start + 1 : 0,
    to: Math.min(start + size, rows.length),
    total: rows.length,
    setPage: (next: number) => setState({ key: resetKey, page: next }),
  };
}

export type Paged<T> = ReturnType<typeof usePaged<T>>;

export type Filters = { query: string; queue: string; territory: string; state: string };
export const NO_FILTERS: Filters = { query: "", queue: "", territory: "", state: "" };
export const filterKey = (filters: Filters) => `${filters.query}\u0000${filters.queue}\u0000${filters.territory}\u0000${filters.state}`;
export const filtersActive = (filters: Filters) => filterKey(filters) !== filterKey(NO_FILTERS);

export function filterAssignments(rows: readonly TerritorialItem[], filters: Filters) {
  const needle = filters.query.trim().toLocaleLowerCase();
  return rows.filter((row) => {
    if (filters.queue && row.queue !== filters.queue) return false;
    if (filters.territory && (row.territory?.name ?? "") !== filters.territory) return false;
    if (filters.state && row.handover_state !== filters.state) return false;
    if (!needle) return true;
    return (
      (row.patient_name ?? "").toLocaleLowerCase().includes(needle) ||
      (row.territory?.name ?? "").toLocaleLowerCase().includes(needle) ||
      String(row.patient_id) === needle.replace(/^#/, "")
    );
  });
}
