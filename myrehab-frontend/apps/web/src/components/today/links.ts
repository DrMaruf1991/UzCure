import { patientChartHref } from "@/lib/links";
import type { TodayItem } from "./contract";

/**
 * Resolve a Today row to a route inside THIS frontend.
 *
 * The backend's own `deep_link` (notification_surfaces.build_deep_link) is an
 * abstract reference path (`/plans/{id}`, `/messages/{id}`, `/mdt/notes/{id}`,
 * …) written for a router this workspace does not have yet — none of those
 * segments exist under src/app/dashboard. Using it verbatim would 404 the one
 * control every §2 row promises ("deep link"). Until the backend contract or
 * this workspace's router carries a shared route table, resolution is done
 * here from the fields the item already carries — the same source-of-truth
 * fields the backend used to build its own link — so the two can never
 * disagree about WHICH patient or WHICH plan, only about the URL shape.
 *
 * Every branch below still lands on a real, existing route; the deepest one
 * available always wins over the patient-chart fallback.
 */
// Notification-derived rows whose event IS a plan waiting on the doctor
// (be app/services/notification_surfaces.py: plan_pending_approval lands in
// the needs_action surface, plan_requires_review in critical). A generation
// job reference opens that job's review in the composer. A RehabPlan reference
// (`/plans/{id}`) opens the patient's chart below: the composer's ?plan_id=
// screen was the readiness review, removed with the clearance section
// (owner decision 2026-10-01), and the composer no longer reads plan_id.
const PLAN_NOTIFICATION_EVENTS = new Set(["plan_pending_approval", "plan_requires_review"]);

export function resolveTodayLink(item: TodayItem): string | null {
  const patientId = typeof item.patient_id === "number" ? item.patient_id : null;

  if (item.source === "plan_job") {
    return `/dashboard/composer?job_id=${encodeURIComponent(String(item.id))}`;
  }

  if (item.source === "plan") {
    // Plan Reviews rows are RehabPlan ids (doctor_today._plan_review_items);
    // the plan lives in its patient's chart.
    return patientId !== null ? patientChartHref(patientId) : null;
  }

  if (item.event_type && PLAN_NOTIFICATION_EVENTS.has(item.event_type)) {
    const jobId = item.deep_link?.match(/^\/plans\/jobs\/([^/?#]+)$/)?.[1];
    if (jobId) return `/dashboard/composer?job_id=${encodeURIComponent(jobId)}`;
  }

  switch (item.surface) {
    case "mdt": {
      const session = typeof item.deep_link === "string" ? item.deep_link.match(/^\/mdt\/sessions\/(\d+)$/) : null;
      return session ? `/dashboard/mdt?session=${session[1]}` : "/dashboard/mdt";
    }
    case "messages":
      return "/dashboard/inbox";
    case "myhub":
      return "/dashboard/news";
    default:
      break;
  }

  if (patientId !== null) return patientChartHref(patientId);
  return null;
}
