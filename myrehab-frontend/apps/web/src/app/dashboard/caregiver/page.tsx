import { WorkspaceShell } from "@/components/uz/app-shell";
import { CaregiverDashboardGate } from "@/components/caregiver-dashboard-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Overview | UzCure" };

export default function CaregiverPage() {
  return (
    <WorkspaceShell
      role="caregiver"
      eyebrow="Care coordination"
      eyebrowByLanguage={{
        en: "Care coordination",
        uz: "Parvarishni muvofiqlashtirish",
        ru: "Координация ухода",
        "uz-Cyrl": "Парваришни мувофиқлаштириш",
      }}
      title="Overview"
      titleByLanguage={{ en: "Overview", uz: "Umumiy", ru: "Обзор", "uz-Cyrl": "Умумий" }}
    >
      <CaregiverDashboardGate />
    </WorkspaceShell>
  );
}
