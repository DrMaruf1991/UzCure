/**
 * Workspace navigation — mirrors the information architecture of the legacy app.
 *
 * The legacy `src/js/app/route-manifest.js` is the canonical statement of which
 * pages each role may reach; this file carries the same page sets, in the same
 * order, with the labels the legacy sidebar used. Any page in the manifest must
 * appear here, or it becomes unreachable in the React workspace.
 */
import {
  Activity,
  Bell,
  BookOpen,
  CalendarCheck,
  ClipboardList,
  FileText,
  Film,
  HeartPulse,
  Home,
  Inbox,
  LayoutDashboard,
  LineChart,
  MessageSquare,
  Settings,
  ShieldCheck,
  Stethoscope,
  Users,
  UsersRound,
  Video,
} from "lucide-react";
import type { ComponentType } from "react";

import type { WorkspaceRole } from "@/lib/role-route";

/* Role resolution lives in lib/role-route.ts — one resolver for the shell,
   sign-in and shared routes. Re-exported so existing imports keep working. */
export { workspaceForSessionRole, type WorkspaceRole } from "@/lib/role-route";

export type NavGroup = "main" | "clinical" | "other";

export type NavItem = {
  /** Page key, matching the legacy route manifest. */
  page: string;
  href: string;
  label: string;
  icon: ComponentType<{ className?: string }>;
  /** Key in the audited locale corpus. Absent means English-only for now. */
  i18nKey?: string;
  /** Shown in the mobile bottom bar (max 4 per role, plus "More"). */
  primary?: boolean;
  /** Sidebar section the item is listed under. Roles without groups render
   *  one flat list under their workspace label. */
  group?: NavGroup;
  /** A live count the shell shows beside the label (see shell/inbox-unread.tsx). */
  badge?: "inbox-unread";
  /** Extra pathnames that should also mark this item "active" (aria-current
   *  + the active styling) even though they are not its own href. Used for a
   *  destination reached only via a deep link — never a menu item of its
   *  own — whose content is conceptually part of this item (DD-3: Patient
   *  360 highlights "Patients"). */
  activePathnames?: string[];
};

const doctorNav: NavItem[] = [
  { page: "today", href: "/dashboard/today", label: "Today", i18nKey: "menuNurseToday", icon: LayoutDashboard, primary: true, group: "main" },
  {
    page: "patients",
    href: "/dashboard/patients",
    label: "Patients",
    i18nKey: "menuAdminPatients",
    icon: Users,
    primary: true,
    group: "main",
    activePathnames: ["/dashboard/patient-chart"],
  },
  { page: "inbox", href: "/dashboard/inbox", label: "Inbox", i18nKey: "inboxTitle", icon: Inbox, primary: true, group: "main", badge: "inbox-unread" },
  { page: "monitoring", href: "/dashboard/monitoring", label: "Monitoring", i18nKey: "monitoring", icon: Activity, group: "main" },
  { page: "composer", href: "/dashboard/composer", label: "New plan", i18nKey: "mobComposer", icon: ClipboardList, primary: true, group: "clinical" },
  { page: "mdt", href: "/dashboard/mdt", label: "MDT", i18nKey: "inboxTabMdt", icon: UsersRound, group: "clinical" },
  { page: "news", href: "/dashboard/news", label: "MyHub", i18nKey: "newsTitle", icon: BookOpen, group: "clinical" },
  /* Registry video content review: a verified Doctor attests that a registry
     video demonstrates its exercise, which is what lets plans bind it
     (backend app/services/registry_video_review.py). */
  { page: "video-review", href: "/dashboard/video-review", label: "Video review", i18nKey: "navVideoReview", icon: Film, group: "clinical" },
  { page: "audit", href: "/dashboard/audit", label: "Audit", i18nKey: "audit", icon: ShieldCheck, group: "other" },
  { page: "settings", href: "/dashboard/settings", label: "Settings", i18nKey: "ptSettingsNav", icon: Settings, group: "other" },
];

/* DD-3: Patient 360 (patient-chart) is deliberately NOT a global sidebar
   destination. It is a per-patient record, reached from Patients (which
   links each row to /dashboard/patient-chart?patient_id=...) or a direct
   deep link — never a menu item with no patient in view. It is still a real
   route (route-manifest.ts, check-route-semantics.mjs) and stays reachable;
   the "Patients" item's `activePathnames` above is what makes the rail
   highlight "Patients" while a doctor is actually on Patient 360. */

const patientNav: NavItem[] = [
  { page: "patient-today", href: "/dashboard/patient-today", label: "Today", i18nKey: "menuNurseToday", icon: Home, primary: true },
  { page: "patient-plan", href: "/dashboard/patient-plan", label: "My plan", i18nKey: "menuMyPlan", icon: ClipboardList, primary: true },
  { page: "patient-progress", href: "/dashboard/patient-progress", label: "Progress", i18nKey: "menuProgress", icon: LineChart, primary: true },
  { page: "patient-mydisease", href: "/dashboard/patient-mydisease", label: "My disease", i18nKey: "navPtMyDisease", icon: HeartPulse },
  { page: "patient-messages", href: "/dashboard/patient-messages", label: "Messages", i18nKey: "messages", icon: MessageSquare, primary: true },
  { page: "patient-teleconsult", href: "/dashboard/patient-teleconsult", label: "Telemedicine", i18nKey: "navPtTele", icon: Video },
  { page: "patient-documents", href: "/dashboard/patient-documents", label: "Documents", i18nKey: "menuDocuments", icon: FileText },
  { page: "patient-family", href: "/dashboard/patient-family", label: "Family access", i18nKey: "menuFamilyAccess", icon: UsersRound },
  { page: "patient-notifications", href: "/dashboard/patient-notifications", label: "Notifications", i18nKey: "ptNotifNav", icon: Bell },
  { page: "patient-settings", href: "/dashboard/patient-settings", label: "Settings", i18nKey: "ptSettingsNav", icon: Settings },
];


/* The four operational roles land on a role hub after sign-in
   (/dashboard/nurse, /caregiver, /clinic, /admin — see e2e/workspace-auth.spec.ts).
   Those hubs are real routes, so they lead each menu; without them a nurse
   arrives at a page that no navigation item points to. */
const nurseNav: NavItem[] = [
  { page: "nurse", href: "/dashboard/nurse", label: "Overview", i18nKey: "p360TabOverview", icon: LayoutDashboard, primary: true },
  { page: "nurse-today", href: "/dashboard/nurse-today", label: "Today", i18nKey: "menuNurseToday", icon: Home, primary: true },
  { page: "nurse-patients", href: "/dashboard/nurse-patients", label: "Assigned patients", i18nKey: "menuAssignedPatients", icon: Users, primary: true },
  { page: "nurse-home-visits", href: "/dashboard/nurse-home-visits", label: "Home visits", i18nKey: "menuHomeVisits", icon: CalendarCheck, primary: true },
  { page: "nurse-alerts", href: "/dashboard/nurse-alerts", label: "Alerts", i18nKey: "menuNurseAlerts", icon: Bell, primary: true },
  { page: "nurse-documentation", href: "/dashboard/nurse-documentation", label: "Documentation", i18nKey: "menuDocumentation", icon: FileText },
  { page: "settings", href: "/dashboard/settings", label: "Settings", i18nKey: "ptSettingsNav", icon: Settings },
];

const caregiverNav: NavItem[] = [
  { page: "caregiver", href: "/dashboard/caregiver", label: "Overview", i18nKey: "p360TabOverview", icon: LayoutDashboard, primary: true },
  { page: "caregiver-today", href: "/dashboard/caregiver-today", label: "Today's care", i18nKey: "menuCaregiverToday", icon: Home, primary: true },
  { page: "caregiver-plan", href: "/dashboard/caregiver-plan", label: "Patient plan", i18nKey: "menuPatientPlan", icon: ClipboardList, primary: true },
  { page: "caregiver-reminders", href: "/dashboard/caregiver-reminders", label: "Reminders", i18nKey: "menuReminders", icon: Bell, primary: true },
  { page: "caregiver-progress", href: "/dashboard/caregiver-progress", label: "Progress", i18nKey: "menuProgress", icon: LineChart, primary: true },
  { page: "caregiver-red-flags", href: "/dashboard/caregiver-red-flags", label: "Red flags", i18nKey: "menuRedFlags", icon: ShieldCheck },
  { page: "settings", href: "/dashboard/settings", label: "Settings", i18nKey: "ptSettingsNav", icon: Settings },
];

const clinicAdminNav: NavItem[] = [
  { page: "clinic", href: "/dashboard/clinic", label: "Overview", i18nKey: "p360TabOverview", icon: LayoutDashboard, primary: true },
  { page: "clinic-dashboard", href: "/dashboard/clinic-dashboard", label: "Dashboard", i18nKey: "menuAdminDashboard", icon: Home, primary: true },
  { page: "clinic-patients", href: "/dashboard/clinic-patients", label: "Patients", i18nKey: "menuAdminPatients", icon: Users, primary: true },
  { page: "clinic-doctors", href: "/dashboard/clinic-doctors", label: "Doctors", i18nKey: "menuClinicDoctors", icon: Stethoscope, primary: true },
  { page: "clinic-requests", href: "/dashboard/clinic-requests", label: "Join requests", i18nKey: "menuClinicRequests", icon: Inbox, primary: true },
  { page: "clinic-reports", href: "/dashboard/clinic-reports", label: "Reports", i18nKey: "reports", icon: LineChart },
  { page: "settings", href: "/dashboard/settings", label: "Settings", i18nKey: "ptSettingsNav", icon: Settings },
];

const adminNav: NavItem[] = [
  { page: "admin", href: "/dashboard/admin", label: "Overview", i18nKey: "p360TabOverview", icon: LayoutDashboard, primary: true },
  { page: "admin-dashboard", href: "/dashboard/admin-dashboard", label: "Dashboard", i18nKey: "menuAdminDashboard", icon: Home, primary: true },
  { page: "admin-clinics-network", href: "/dashboard/admin-clinics-network", label: "Clinics", i18nKey: "mobNavClinics", icon: Activity, primary: true },
  { page: "admin-users-mgmt", href: "/dashboard/admin-users-mgmt", label: "Users", i18nKey: "adminUsersMgmt", icon: Users, primary: true },
  { page: "admin-doctors", href: "/dashboard/admin-doctors", label: "Doctors", i18nKey: "menuClinicDoctors", icon: Stethoscope, primary: true },
  { page: "admin-clinic-admins", href: "/dashboard/admin-clinic-admins", label: "Clinic admins", i18nKey: "adminClinicAdmins", icon: UsersRound },
  { page: "admin-analytics", href: "/dashboard/admin-analytics", label: "Analytics", i18nKey: "adminAnalytics", icon: LineChart },
  { page: "admin-audit", href: "/dashboard/admin-audit", label: "Audit log", i18nKey: "adAuditNav", icon: ShieldCheck },
  { page: "settings", href: "/dashboard/settings", label: "Settings", i18nKey: "ptSettingsNav", icon: Settings },
];

/* Family doctor. Fourteen destinations is more than a sidebar should carry, so
   the menu holds the eight that are entered directly and the rest are reached as
   tabs inside the workspace they belong to: Newly enrolled, Returning home and
   Follow-ups are states of My population, and Medications, Rehabilitation and
   Care plans are sections of a patient's record rather than separate lists.
   Every page in the manifest stays reachable; the sidebar just stops being a
   flat dump of it. */
const gpNav: NavItem[] = [
  { page: "gp-today", href: "/dashboard/gp-today", label: "Today", icon: Home, i18nKey: "menuNurseToday", primary: true },
  { page: "gp-population", href: "/dashboard/gp-population", label: "Territorial patients", i18nKey: "navGpPopulation", icon: UsersRound, primary: true },
  { page: "gp-patients", href: "/dashboard/gp-patients", label: "Patients", icon: Users, i18nKey: "menuAdminPatients", primary: true },
  { page: "gp-alerts", href: "/dashboard/gp-alerts", label: "Clinical alerts", icon: Bell, i18nKey: "menuNurseAlerts", primary: true },
  { page: "settings", href: "/dashboard/settings", label: "Settings", icon: Settings, i18nKey: "ptSettingsNav" },
];

export const workspaceNav: Record<WorkspaceRole, NavItem[]> = {
  doctor: doctorNav,
  patient: patientNav,
  nurse: nurseNav,
  caregiver: caregiverNav,
  clinic_admin: clinicAdminNav,
  admin: adminNav,
  gp: gpNav,
};

/** Every workspace label resolves through the audited locale corpus (and the
 *  bundled chrome dictionary, so it is translated from first paint). `label`
 *  is the corpus's own English value, kept identical so the fallback never
 *  says something the rendered English does not (check-role-route-contract).
 *  The caregiver label had no key and rendered English "Care circle" in all
 *  four languages (FINAL ledger F07); `roleSetCaregiverWorkspace` is the
 *  audited four-language phrase the shared Settings page already used. */
export const workspaceLabel: Record<WorkspaceRole, { label: string; i18nKey: string }> = {
  doctor: { label: "Clinical workspace", i18nKey: "navDoctorWorkflow" },
  patient: { label: "My recovery", i18nKey: "navPatientWorkflow" },
  nurse: { label: "Shifts & visits", i18nKey: "navNurseWorkflow" },
  caregiver: { label: "Care circle", i18nKey: "roleSetCaregiverWorkspace" },
  clinic_admin: { label: "Clinic management", i18nKey: "navClinicAdminWorkflow" },
  admin: { label: "System administration", i18nKey: "navAdminWorkflow" },
  gp: { label: "Family practice", i18nKey: "navGpWorkflow" },
};

/** Every page reachable in a role's workspace, for gate + parity checks. */
export function navPages(role: WorkspaceRole): string[] {
  return workspaceNav[role].map((item) => item.page);
}

const pageToRole = new Map<string, WorkspaceRole>();
for (const role of ["doctor", "patient", "nurse", "caregiver", "clinic_admin", "admin", "gp"] as const) {
  for (const item of workspaceNav[role]) {
    if (!pageToRole.has(item.page)) pageToRole.set(item.page, role);
  }
}

/** Resolve which workspace a dashboard page belongs to. `settings` is shared,
 *  so it resolves to doctor here and is overridden by the caller's session. */
export function roleForPage(page: string): WorkspaceRole | null {
  return pageToRole.get(page) ?? null;
}

export const iconByPage = new Map<string, ComponentType<{ className?: string }>>(
  Object.values(workspaceNav).flat().map((i) => [i.page, i.icon]),
);
