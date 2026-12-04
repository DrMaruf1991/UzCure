import { WorkspaceShell } from "@/components/uz/app-shell";
import { ClinicAdminDashboardGate } from "@/components/clinic-admin-dashboard-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Overview | UzCure" };

export default function ClinicAdminPage() {
  return (
    <WorkspaceShell
      role="clinic_admin"
      eyebrow="Clinic administration"
      eyebrowByLanguage={{ en: "Clinic administration", uz: "Klinika boshqaruvi", ru: "Управление клиникой", "uz-Cyrl": "Клиника бошқаруви" }}
      title="Overview"
      titleByLanguage={{ en: "Overview", uz: "Umumiy", ru: "Обзор", "uz-Cyrl": "Умумий" }}
    >
      <ClinicAdminDashboardGate />
    </WorkspaceShell>
  );
}
