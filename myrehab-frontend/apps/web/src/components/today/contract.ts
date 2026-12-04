/**
 * GET /doctor/today — the §2/§19 contract, read tolerantly.
 *
 * `app.services.doctor_today.build_doctor_today` (be/app/services/doctor_today.py)
 * is authoritative for shape and ordering. A parallel backend unit is adding
 * fields to this same response additively (truthful `review_soon`/`follow_ups`
 * content, and possibly new blocks such as `schedule` or `monitoring_summary`
 * in future). Every read here is defensive on purpose: a field this page does
 * not yet know about must never throw, and a field the backend has not shipped
 * yet must never be invented client-side.
 */

export type TodaySeverity = "critical" | "high" | "normal" | "low" | string;

/** The §2 row contract: patient -> reason -> severity/actionability -> time
 *  -> context/trend -> required action -> deep link. Every Today block that is
 *  notification- or plan-derived shares this shape. */
export type TodayItem = {
  id: number | string;
  source?: string | null;
  patient_id?: number | null;
  patient_name?: string | null;
  event_type?: string | null;
  title?: string | null;
  reason?: string | null;
  severity?: TodaySeverity | null;
  actionability?: "action_required" | "review" | "read" | string | null;
  surface?: string | null;
  occurred_at?: string | null;
  acknowledged?: boolean | null;
  escalated?: boolean | null;
  required_action?: string | null;
  deep_link?: string | null;
  context?: { waiting_hours?: number | null } & Record<string, unknown>;
};

export type MyHubBrief = {
  count?: number | null;
  latest_title?: string | null;
  items?: TodayItem[] | null;
};

export type TodayBlocks = {
  needs_action?: TodayItem[] | null;
  review_soon?: TodayItem[] | null;
  plan_reviews?: TodayItem[] | null;
  follow_ups?: TodayItem[] | null;
  messages?: TodayItem[] | null;
  myhub_brief?: MyHubBrief | null;
  // Not yet emitted by the backend as of this build; read defensively so the
  // page lights the section up the day the contract grows it, with no code
  // change required here.
  schedule?: TodayItem[] | null;
  monitoring_summary?: TodayItem[] | null;
};

export type TodayCounts = Partial<Record<keyof TodayBlocks, number>>;

export type TodayResponse = {
  generated_at?: string | null;
  lookback_hours?: number | null;
  blocks?: TodayBlocks | null;
  counts?: TodayCounts | null;
  unacknowledged_critical?: number | null;
};

/** Always an array, never undefined — every renderer below can map/length
 *  without a null check of its own. */
export function items(list: TodayItem[] | null | undefined): TodayItem[] {
  return Array.isArray(list) ? list : [];
}

export const EMPTY_TODAY: TodayResponse = { blocks: {}, counts: {} };
