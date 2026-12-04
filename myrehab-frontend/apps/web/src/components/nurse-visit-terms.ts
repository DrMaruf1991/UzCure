/**
 * One reading of a nurse visit row (GET /nurse-visits/) for every nurse surface.
 *
 * Before this module each nurse page owned its own copy:
 *   - /nurse-home-visits asked for `date_filter=new Date().toISOString().slice(0, 10)`,
 *     the UTC day, while /nurse and /nurse-today asked for the local day. Between
 *     00:00 and 05:00 in Tashkent (UTC+5) the Home visits page queried yesterday and
 *     reported "No visits" for a nurse whose Today page listed them.
 *   - visit type rendered as `visit_type.replaceAll("_", " ")` on Home visits (English
 *     in all four languages) but through the corpus on Today and Documentation.
 *   - priority mapped `urgent/high/routine`, while the API's enum is `high/medium/low`
 *     (be nurse_visits.py VisitPriority), so the default `medium` printed raw.
 *
 * The server owns every value; this only names them. Unknown codes degrade through
 * `codeText` (one sentence in the reader's language showing the raw code), never as
 * silently-English words.
 */
import { codeText } from "@/lib/i18n";

type Translate = (key: string, fallback: string) => string;

export type NurseVisitRow = {
  id: number;
  patient_id: number;
  patient_name?: string | null;
  patient_address?: string | null;
  visit_type?: string | null;
  scheduled_date?: string | null;
  scheduled_time?: string | null;
  status?: string | null;
  priority?: string | null;
  outcome?: string | null;
};

/** The calendar day on this device, as the API's `date_filter` expects (YYYY-MM-DD). The
 *  session publishes no clinic time zone, so the device day is the only day available. */
export function localVisitDay(now: Date = new Date()): string {
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000);
  return local.toISOString().slice(0, 10);
}

const VISIT_TYPE: Readonly<Record<string, readonly [string, string]>> = {
  micro_visit: ["nurseVisitTypeMicro", "Micro-visit"],
  patronage: ["nurseVisitTypePatronage", "Patronage"],
  home_rehab: ["nurseVisitTypeHomeRehab", "Home rehab"],
};
const PRIORITY: Readonly<Record<string, readonly [string, string]>> = {
  high: ["nsHigh", "High"],
  medium: ["nurseVisitPriorityMedium", "Medium"],
  low: ["nurseVisitPriorityLow", "Low"],
};

/* A value the server did not send is `null`, never the string "—": a bare dash is
   silence to a screen reader, so each caller renders it through `Absent`. */
export function nurseVisitTerms(t: Translate) {
  const named = (table: Readonly<Record<string, readonly [string, string]>>, prefix: string, value: string | null | undefined) => {
    if (!value) return null;
    const entry = table[value];
    return entry ? t(entry[0], entry[1]) : codeText(t, prefix, value);
  };
  return {
    visitType: (value: string | null | undefined) => named(VISIT_TYPE, "nurseVisitType_", value),
    priority: (value: string | null | undefined) => named(PRIORITY, "nurseVisitPriority_", value),
    status: (value: string | null | undefined) => (value ? codeText(t, "nurseVisitStatus_", value) : null),
  };
}

/** Open = not finished. The server's statuses, not a frontend judgement of the visit. */
export function isOpenVisit(visit: NurseVisitRow): boolean {
  return visit.status !== "completed" && visit.status !== "cancelled";
}

export type VisitTone = "neutral" | "brand" | "success" | "warning" | "danger" | "outline";

/** The badge tone a server status paints with; the status word is always printed beside it. */
export function visitStatusTone(status: string | null | undefined): VisitTone {
  if (status === "completed") return "success";
  if (status === "in_progress") return "brand";
  if (status === "missed") return "warning";
  if (status === "scheduled") return "outline";
  return "neutral";
}

/** Only the server's `high` is coloured; medium and low stay quiet. */
export function visitPriorityTone(priority: string | null | undefined): VisitTone {
  return priority === "high" ? "danger" : "neutral";
}

export function compareVisitSchedule(a: NurseVisitRow, b: NurseVisitRow): number {
  return `${a.scheduled_date ?? "9999-99-99"} ${a.scheduled_time ?? "99:99"}`.localeCompare(`${b.scheduled_date ?? "9999-99-99"} ${b.scheduled_time ?? "99:99"}`);
}
