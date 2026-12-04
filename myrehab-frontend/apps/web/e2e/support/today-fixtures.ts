import type { Page } from '@playwright/test';
import { API_GLOB, apiPath } from './local-api';

export const SESSION_CONTEXT = {
  role: 'doctor',
  user_id: 1,
  display_name: 'Dr Preview',
  current_clinic_slug: 'qa',
  workspace_read_only: false,
};

export const ROSTER = [
  { patient_id: 42, name: 'Dilshod Karimov', diagnosis: 'Post-stroke gait rehabilitation', assignment_role: 'primary' },
  { patient_id: 43, name: 'Malika Saidova', diagnosis: 'Total knee replacement recovery', assignment_role: 'primary' },
];

const NOW = new Date('2026-09-14T08:00:00.000Z');
const hoursAgo = (h: number) => new Date(NOW.getTime() - h * 3600_000).toISOString();

export const TODAY_POPULATED = {
  generated_at: NOW.toISOString(),
  lookback_hours: 72,
  unacknowledged_critical: 1,
  blocks: {
    needs_action: [
      {
        id: 901,
        source: 'notification',
        patient_id: 42,
        patient_name: 'Dilshod Karimov',
        event_type: 'adverse_event_severe',
        title: 'Severe adverse event',
        reason: 'Reported severe dizziness after the morning session',
        severity: 'critical',
        actionability: 'action_required',
        surface: 'critical',
        occurred_at: hoursAgo(1),
        acknowledged: false,
        escalated: false,
        required_action: 'review_and_act',
        deep_link: '/patients/42',
      },
      // A notification-derived plan-review row (be notification_surfaces.py:
      // plan_requires_review lands in the `critical` surface, which this
      // block also collapses in — doctor_today.py _BLOCK_SURFACES). Live
      // production stages this event with reference_type='plan_job' and NO
      // reference_id (be app/services/generation_notifications.py:35-45), so
      // `build_deep_link` falls back to the patient route — it never emits
      // the `/plans/{id}` shape the previous round's fixture and barrier
      // assumed (ROOT-TRUTH review blocking #5). Until a parallel backend
      // unit gives this event a resolvable RehabPlan reference, the honest,
      // correct behaviour is the patient-chart fallback, not a fabricated
      // plan link this frontend has no real id to build.
      {
        id: 905,
        source: 'notification',
        patient_id: 44,
        patient_name: 'Anvar Yusupov',
        event_type: 'plan_requires_review',
        title: 'Plan requires review',
        reason: 'Reassessment changed the exercise dosage',
        severity: 'high',
        actionability: 'action_required',
        surface: 'critical',
        occurred_at: hoursAgo(3),
        acknowledged: false,
        escalated: false,
        required_action: 'review_and_act',
        deep_link: '/patients/44',
      },
    ],
    review_soon: [
      {
        id: 902,
        source: 'notification',
        patient_id: 43,
        patient_name: 'Malika Saidova',
        event_type: 'follow_up_reminder',
        title: 'Follow-up due',
        reason: 'Six-week reassessment is due',
        severity: 'normal',
        actionability: 'review',
        surface: 'review',
        occurred_at: hoursAgo(5),
        acknowledged: false,
        escalated: false,
        required_action: 'review',
        deep_link: '/patients/43',
      },
    ],
    plan_reviews: [
      // Production reality (ROOT-TRUTH review, live read-only query):
      // `select status, safety_verdict, risk_level, count(*) from
      // rehab_plans group by 1,2,3` returns delivered|NULL|NULL|2 and
      // approved|NULL|NULL|1 — every live plan's safety_verdict is NULL.
      // `reason` here falls back to plan.status, so this is the actual
      // common case, and it must read as "not recorded", never as "no
      // issues" (round-2 blocking #1: the fix must not over-claim safety in
      // EITHER direction).
      {
        id: 77,
        source: 'plan',
        patient_id: 42,
        patient_name: 'Dilshod Karimov',
        event_type: 'plan_pending_approval',
        title: 'Plan awaiting approval',
        reason: 'pending approval',
        severity: 'normal',
        actionability: 'action_required',
        surface: 'needs_action',
        occurred_at: hoursAgo(20),
        acknowledged: false,
        escalated: false,
        context: { waiting_hours: 20 },
        required_action: 'review_and_act',
        deep_link: '/plans/77',
      },
      // The exact shape the ROOT-TRUTH review reproduced: a hard-restricted
      // plan (be app/domain/plan/lifecycle.py SafetyVerdict.HARD_RESTRICT,
      // written into `reason` by doctor_today.py _plan_review_items) whose
      // `risk_level` (-> `severity`) is null. Old code rendered this as
      // "No safety flags raised".
      {
        id: 78,
        source: 'plan',
        patient_id: 43,
        patient_name: 'Malika Saidova',
        event_type: 'plan_pending_approval',
        title: 'Plan awaiting approval',
        reason: 'HARD_RESTRICT',
        severity: null,
        actionability: 'action_required',
        surface: 'needs_action',
        occurred_at: hoursAgo(3),
        acknowledged: false,
        escalated: false,
        context: { waiting_hours: 3 },
        required_action: 'review_and_act',
        deep_link: '/plans/78',
      },
      // A genuinely confirmed-safe plan — the fortress's own explicit "OK"
      // verdict. This is the ONLY reason value that may read as "no safety
      // flags raised"; the round-2 review's exact ask (blocking #1) is a
      // barrier fixture with reason='draft', severity=null asserting the
      // opposite of this row.
      {
        id: 79,
        source: 'plan',
        patient_id: 42,
        patient_name: 'Otabek Nazarov',
        event_type: 'plan_pending_approval',
        title: 'Plan awaiting approval',
        reason: 'OK',
        severity: 'normal',
        actionability: 'action_required',
        surface: 'needs_action',
        occurred_at: hoursAgo(2),
        acknowledged: false,
        escalated: false,
        context: { waiting_hours: 2 },
        required_action: 'review_and_act',
        deep_link: '/plans/79',
      },
      // The ROOT-TRUTH review's exact requested barrier fixture: reason is
      // the plan's lifecycle status while a safety verdict was never
      // recorded at all (draft, pre-safety-gate) — must read as "not
      // recorded" in a warning tone, never as "no safety flags raised".
      {
        id: 80,
        source: 'plan',
        patient_id: 43,
        patient_name: 'Sevara Tosheva',
        event_type: 'plan_pending_approval',
        title: 'Plan awaiting approval',
        reason: 'draft',
        severity: null,
        actionability: 'action_required',
        surface: 'needs_action',
        occurred_at: hoursAgo(1),
        acknowledged: false,
        escalated: false,
        context: { waiting_hours: 1 },
        required_action: 'review_and_act',
        deep_link: '/plans/80',
      },
    ],
    follow_ups: [
      {
        id: 903,
        source: 'notification',
        patient_id: 43,
        patient_name: 'Malika Saidova',
        event_type: 'mdt_meeting_starting',
        title: 'MDT meeting starting soon',
        reason: 'Multidisciplinary review at 15:00',
        severity: 'normal',
        actionability: 'action_required',
        surface: 'mdt',
        occurred_at: hoursAgo(0.5),
        acknowledged: false,
        escalated: false,
        required_action: 'review_and_act',
        deep_link: '/mdt/meetings/5',
      },
    ],
    messages: [
      {
        id: 904,
        source: 'notification',
        patient_id: 42,
        patient_name: 'Dilshod Karimov',
        event_type: 'doctor_message',
        title: 'New message',
        reason: 'Caregiver asked about the exercise schedule change',
        severity: 'normal',
        actionability: 'review',
        surface: 'messages',
        occurred_at: hoursAgo(2),
        acknowledged: false,
        escalated: false,
        required_action: 'review',
        deep_link: '/messages/12',
      },
    ],
    myhub_brief: { count: 2, latest_title: 'New CME deadline this week', items: [] },
  },
  counts: { needs_action: 2, review_soon: 1, plan_reviews: 4, follow_ups: 1, messages: 1, myhub_brief: 2 },
};

export const TODAY_EMPTY = {
  generated_at: NOW.toISOString(),
  lookback_hours: 72,
  unacknowledged_critical: 0,
  blocks: {
    needs_action: [],
    review_soon: [],
    plan_reviews: [],
    follow_ups: [],
    messages: [],
    myhub_brief: { count: 0, latest_title: null, items: [] },
  },
  counts: { needs_action: 0, review_soon: 0, plan_reviews: 0, follow_ups: 0, messages: 0, myhub_brief: 0 },
};

type MockOptions = {
  today?: unknown;
  todayStatus?: number;
  todayDelayMs?: number;
  roster?: unknown;
  rosterStatus?: number;
};

/** Wires GET /doctor/today and GET /doctor-patient/my behind the local API
 *  glob, exactly the mocking strategy composer-stable-layout.spec.ts already
 *  uses — no live traffic, fully deterministic, safe to run unlimited times. */
export async function mockToday(page: Page, options: MockOptions = {}) {
  const { today = TODAY_POPULATED, todayStatus = 200, todayDelayMs = 0, roster = ROSTER, rosterStatus = 200 } = options;
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context') return json(SESSION_CONTEXT);
    if (path === '/doctor/today') {
      if (todayDelayMs) await new Promise((resolve) => setTimeout(resolve, todayDelayMs));
      return json(today, todayStatus);
    }
    if (path === '/doctor-patient/my') return json(roster, rosterStatus);
    return route.fulfill({ status: 404, body: '{}' });
  });
}
