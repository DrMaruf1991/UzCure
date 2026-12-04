import { WorkspaceShell } from "@/components/uz/app-shell";
import { AdminDashboardGate } from "@/components/admin-dashboard-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Overview | UzCure" };

export default function AdminPage() {
  return (
    <WorkspaceShell
      role="admin"
      eyebrow="System admin"
      eyebrowByLanguage={{ en: "System admin", uz: "Tizim administratori", ru: "Системный администратор", "uz-Cyrl": "Тизим администратори" }}
      title="Overview"
      titleByLanguage={{ en: "Overview", uz: "Umumiy", ru: "Обзор", "uz-Cyrl": "Умумий" }}
    >
      <AdminDashboardGate />
    </WorkspaceShell>
  );
}
