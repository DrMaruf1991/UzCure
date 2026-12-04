/**
 * Record-table definitions for the read-only operations routes.
 *
 * clinic-doctors is no longer among them. That route needs actions beside each
 * row — enrol a doctor, set a specialty, verify a licence, reissue a password
 * — which this registry cannot express, so it owns components/clinic-doctors-gate.
 *
 * These twelve routes each fetched a real payload and rendered only its size,
 * so a clinic administrator with 72 patients saw the page "Patients 72" above
 * nothing, and a system administrator saw "Pending verification 2" with no way
 * to see who. The records were always in the response; the gate read the length
 * and dropped the rest.
 *
 * The definitions live here rather than in each page because the pages are
 * server components: a `cell` or `rows` function passed through props would
 * cross the server/client boundary, which Next refuses. The gate is a client
 * component and imports this registry directly, so no function travels.
 *
 * Every `labelKey` already exists, translated, in the audited corpus
 * (src/locales/*.json) in all four languages — verified before this was
 * written. No key here is invented and nothing is machine-translated. Enum
 * values resolve through the corpus too, so these tables do not reintroduce the
 * raw-backend-vocabulary problem (`specialist`, `active`, `doctor`) in a new
 * place.
 */
import type { Endpoint } from "@/components/operations-route-gate";
import { formatDateTime } from "@/lib/i18n/datetime";
import type { LanguageCode } from "@/lib/i18n";

const dash = "—";
const text = (v: unknown): string => (v === null || v === undefined || v === "" ? dash : String(v));
const count = (v: unknown): string => (typeof v === "number" ? String(v) : dash);

/* A figure the service returned, or null — rendered "—", never a substituted 0. */
const n = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);
const active = (v: unknown, t: (k: string, f: string) => string): string =>
  v === true ? t("umStatusActive", "Active") : v === false ? t("adminActiveNo", "Inactive") : dash;
/** Backend role strings, resolved through the audited corpus. */
const roleLabel = (v: unknown, t: (k: string, f: string) => string): string => {
  const map: Record<string, [string, string]> = {
    doctor: ["roleDoctor", "Doctor"],
    patient: ["rolePatient", "Patient"],
    admin: ["roleAdmin", "System admin"],
    clinic_admin: ["roleClinicAdmin", "Clinic admin"],
    nurse: ["roleNurse", "Patronage nurse"],
    caregiver: ["roleCaregiver", "Caregiver"],
    gp: ["umRoleGp", "Family doctor"],
  };
  const hit = typeof v === "string" ? map[v] : undefined;
  return hit ? t(hit[0], hit[1]) : text(v);
};

const list = (key: string) => (p: unknown): Record<string, unknown>[] => {
  const value = (p as Record<string, unknown> | null)?.[key];
  return Array.isArray(value) ? (value as Record<string, unknown>[]) : [];
};

/**
 * The timeseries endpoints return parallel arrays rather than records, so they
 * are zipped into rows here. The design system defines chart tokens but ships no
 * chart component; a table is the honest rendering of twelve data points, and
 * assistive technology can read it, which a canvas could not.
 */
const weeklyRows = (p: unknown, seriesKey: string): Record<string, unknown>[] => {
  const payload = (p ?? {}) as Record<string, unknown>;
  const weeks = Array.isArray(payload.weeks) ? (payload.weeks as unknown[]) : [];
  const starts = resolveWeekStarts(payload);
  const series = Array.isArray(payload[seriesKey]) ? (payload[seriesKey] as unknown[]) : [];
  const plans = Array.isArray(payload.plans_generated) ? (payload.plans_generated as unknown[]) : [];
  return weeks.map((week, i) => ({ week, week_start: starts[i], series: series[i], plans: plans[i] }));
};

/**
 * The date each weekly bucket starts on, as the backend states it.
 *
 * Both timeseries endpoints now return `week_starts` (ISO dates of each
 * bucket's Monday in the clinic calendar) and `time_zone` (backend 5b77dcf7).
 * Before that the week column printed English strftime labels in every
 * language, and an interim reader rebuilt the dates from `generated_at` under a
 * UTC-Monday assumption the backend has since corrected to Asia/Tashkent. No
 * date is computed here: a response without `week_starts` keeps the backend's
 * own label rather than a guess.
 */
export function resolveWeekStarts(payload: Record<string, unknown>): string[] {
  return Array.isArray(payload.week_starts)
    ? (payload.week_starts as unknown[]).map((v) => (typeof v === "string" ? v : ""))
    : [];
}

/** Definition, week boundary and freshness for both weekly timeseries tables. */
const weeklyNote = (definitionKey: string, definition: string) =>
  (p: unknown, t: (k: string, f: string) => string, lang: LanguageCode): string | null => {
    const payload = (p ?? {}) as { generated_at?: unknown; time_zone?: unknown };
    const at = typeof payload.generated_at === "string"
      ? formatDateTime(lang, payload.generated_at, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC" })
      : "";
    const counted = at ? t("opsCountedAt", "Counted at {time} UTC.").replace("{time}", at) : "";
    const weeks = typeof payload.time_zone === "string" && payload.time_zone
      ? t("opsWeekDefinitionZone", "Each week starts on Monday at 00:00, {zone} time; the last row is the current, unfinished week.").replace("{zone}", payload.time_zone)
      : "";
    return [t(definitionKey, definition), weeks, counted].filter(Boolean).join(" ");
  };

const localizedWeek = (row: Record<string, unknown>, lang: LanguageCode): string => {
  const start = row.week_start;
  return typeof start === "string" && /^\d{4}-\d{2}-\d{2}$/.test(start)
    ? formatDateTime(lang, `${start}T12:00:00Z`, { day: "numeric", month: "short", timeZone: "UTC" })
    : text(row.week);
};

export const OPERATIONS_ENDPOINTS: Record<string, Endpoint[]> = {
  "clinic-dashboard": [
    {
      path: "/clinic/stats",
      label: "Clinic statistics",
      labelKey: "clinicStatsLabel",
      overviewTitle: "clinicOverviewTitle",
      // Eleven named figures. The gate surfaced whichever it matched first, so
      // this page read "Clinic statistics 72" and said nothing about the 71
      // unassigned patients sitting in the same response.
      stats: (p: unknown) => {
        const s = (p ?? {}) as Record<string, unknown>;
        return [
          { labelKey: "clinicStatPatients", label: "Patients", value: n(s.total_patients), tone: "brand", href: "/dashboard/clinic-patients", source: "total_patients" },
          { labelKey: "clinicStatDoctors", label: "Doctors", value: n(s.total_doctors), tone: "neutral", href: "/dashboard/clinic-doctors", source: "total_doctors" },
          { labelKey: "clinicStatActivePlans", label: "Active plans", value: n(s.active_plans), tone: "success", source: "active_plans" },
          { labelKey: "clinicUnassigned", label: "Unassigned", value: n(s.unassigned_patients), tone: "warning", href: "/dashboard/clinic-patients", source: "unassigned_patients" },
          { labelKey: "clinicStatPending", label: "Pending requests", value: n(s.pending_join_requests), tone: "violet", href: "/dashboard/clinic-requests", source: "pending_join_requests" },
          { labelKey: "clinicStatUnverified", label: "Unverified doctors", value: n(s.unverified_doctors), tone: "danger", href: "/dashboard/clinic-doctors", source: "unverified_doctors" },
        ];
      },
      /* The same figures, each against the whole it belongs to. Nothing is
         computed but the length of a bar. */
      breakdowns: (p: unknown) => {
        const s = (p ?? {}) as Record<string, unknown>;
        return [
          {
            id: "assignment",
            titleCopy: "assignmentTitle",
            descriptionCopy: "assignmentDescription",
            total: { labelKey: "clinicStatPatients", label: "Patients", value: n(s.total_patients) },
            parts: [{ labelKey: "clinicUnassigned", label: "Unassigned", value: n(s.unassigned_patients), tone: "warning" }],
            link: { href: "/dashboard/clinic-patients", copy: "openPatients" },
          },
          {
            id: "verification",
            titleCopy: "verificationTitle",
            descriptionCopy: "clinicVerificationDescription",
            total: { labelKey: "clinicStatDoctors", label: "Doctors", value: n(s.total_doctors) },
            parts: [{ labelKey: "clinicStatUnverified", label: "Unverified doctors", value: n(s.unverified_doctors), tone: "danger" }],
            link: { href: "/dashboard/clinic-doctors", copy: "openDoctors" },
          },
        ];
      },
    },
  ],

  "clinic-reports": [
    {
      path: "/clinic/analytics/timeseries?weeks=12",
      label: "Clinic reports",
      labelKey: "clinicReportsTitle",
      rows: (p) => weeklyRows(p, "new_patients"),
      note: weeklyNote("clinicRepDefinition", "New patients: patients enrolled in this clinic that week. Plans: plan generations for this clinic that completed successfully that week."),
      stats: (p) => [{ labelKey: "opsWeeksShown", label: "Weeks shown", value: Array.isArray((p as { weeks?: unknown })?.weeks) ? (p as { weeks: unknown[] }).weeks.length : 0 }],
      columns: [
        { labelKey: "patViewWeek", label: "Week", cell: (r, _t, lang) => localizedWeek(r, lang) },
        { labelKey: "clinicRepNewPatientsShort", label: "New patients", cell: (r) => count(r.series) },
        { labelKey: "clinicRepPlansShort", label: "Plans", cell: (r) => count(r.plans) },
      ],
      chart: {
        series: [
          { field: "series", labelKey: "clinicRepPatientsChart", label: "New patients / week", tone: "brand" },
          { field: "plans", labelKey: "clinicRepPlansChart", label: "Plans generated / week", tone: "violet" },
        ],
      },
    },
  ],

  "admin-dashboard": [
    {
      path: "/admin/dashboard",
      label: "System overview",
      labelKey: "adminDashTitle",
      stats: (p: unknown) => {
        const s = (((p ?? {}) as Record<string, unknown>).stats ?? {}) as Record<string, unknown>;
        return [
          { labelKey: "adminTotalUsers", label: "Total users", value: n(s.total_users), tone: "brand", href: "/dashboard/admin-users-mgmt", source: "stats.total_users" },
          { labelKey: "menuAdminPatients", label: "Patients", value: n(s.total_patients), tone: "neutral", source: "stats.total_patients" },
          { labelKey: "adminColDoctors", label: "Doctors", value: n(s.total_doctors), tone: "violet", href: "/dashboard/admin-doctors", source: "stats.total_doctors" },
          { labelKey: "docVerifiedTitle", label: "Verified doctors", value: n(s.verified_doctors), tone: "success", href: "/dashboard/admin-doctors", source: "stats.verified_doctors" },
          { labelKey: "docPendingTitle", label: "Pending verification", value: n(s.pending_doctors), tone: "warning", href: "/dashboard/admin-doctors", source: "stats.pending_doctors" },
          { labelKey: "roleAdmin", label: "System admin", value: n(s.total_admins), tone: "neutral", href: "/dashboard/admin-users-mgmt", source: "stats.total_admins" },
        ];
      },
      breakdowns: (p: unknown) => {
        const s = (((p ?? {}) as Record<string, unknown>).stats ?? {}) as Record<string, unknown>;
        return [
          {
            id: "verification",
            titleCopy: "verificationTitle",
            descriptionCopy: "verificationDescription",
            total: { labelKey: "adminColDoctors", label: "Doctors", value: n(s.total_doctors) },
            parts: [
              { labelKey: "docVerifiedTitle", label: "Verified doctors", value: n(s.verified_doctors), tone: "success" },
              { labelKey: "docPendingTitle", label: "Pending verification", value: n(s.pending_doctors), tone: "warning" },
            ],
            link: { href: "/dashboard/admin-doctors", copy: "reviewPending" },
          },
          {
            id: "roles",
            titleCopy: "rolesTitle",
            descriptionCopy: "rolesDescription",
            total: { labelKey: "adminTotalUsers", label: "Total users", value: n(s.total_users) },
            parts: [
              { labelKey: "menuAdminPatients", label: "Patients", value: n(s.total_patients), tone: "brand" },
              { labelKey: "adminColDoctors", label: "Doctors", value: n(s.total_doctors), tone: "violet" },
              { labelKey: "roleAdmin", label: "System admin", value: n(s.total_admins), tone: "neutral" },
            ],
            link: { href: "/dashboard/admin-users-mgmt", copy: "manageAccounts" },
          },
        ];
      },
    },
  ],

  "admin-users-mgmt": [
    {
      path: "/admin/users/management?limit=100",
      label: "Users",
      labelKey: "adminUsersMgmt",
      rows: list("users"),
      columns: [
        { labelKey: "umColId", label: "ID", cell: (r) => text(r.id) },
        { labelKey: "umColName", label: "Name", cell: (r) => text(r.full_name) },
        { labelKey: "umColPhone", label: "Phone", cell: (r) => text(r.phone) },
        { labelKey: "umColRole", label: "Role", cell: (r, t) => roleLabel(r.role, t) },
        { labelKey: "umColStatus", label: "Status", cell: (r, t) => active(r.is_active, t) },
      ],
    },
    { path: "/admin/stats", label: "Total users", labelKey: "adminTotalUsers" },
  ],

  "admin-analytics": [
    {
      path: "/admin/analytics/timeseries?weeks=12",
      label: "Platform analytics",
      labelKey: "adminAnalyticsTitle",
      rows: (p) => weeklyRows(p, "new_users"),
      note: weeklyNote("adminAnDefinition", "New users: accounts created on the platform that week, all roles. Plans: plan generations that completed successfully that week."),
      stats: (p) => [{ labelKey: "opsWeeksShown", label: "Weeks shown", value: Array.isArray((p as { weeks?: unknown })?.weeks) ? (p as { weeks: unknown[] }).weeks.length : 0 }],
      columns: [
        { labelKey: "patViewWeek", label: "Week", cell: (r, _t, lang) => localizedWeek(r, lang) },
        // The series is new_users: accounts created that week (admin.py:1009),
        // not the number of users. "Users" read as a platform total.
        { labelKey: "adminAnNewUsersShort", label: "New users", cell: (r) => count(r.series) },
        { labelKey: "adminAnPlansShort", label: "Plans", cell: (r) => count(r.plans) },
      ],
      chart: {
        series: [
          { field: "series", labelKey: "adminAnUsersChart", label: "New users / week", tone: "brand" },
          { field: "plans", labelKey: "adminAnPlansChart", label: "Plans generated / week", tone: "violet" },
        ],
      },
    },
  ],
};
