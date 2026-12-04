import { WorkspaceShell } from "@/components/uz/app-shell";
import { NurseDashboardGate } from "@/components/nurse-dashboard-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Overview | UzCure" };

export default function NursePage() {
  return (
    <WorkspaceShell
      role="nurse"
      eyebrow="Shifts & visits"
      eyebrowByLanguage={{
        en: "Shifts & visits",
        uz: "Smenalar va tashriflar",
        ru: "Смены и визиты",
        "uz-Cyrl": "Сменалар ва ташрифлар",
      }}
      title="Overview"
      titleByLanguage={{ en: "Overview", uz: "Umumiy", ru: "Обзор", "uz-Cyrl": "Умумий" }}
    >
      <NurseDashboardGate />
    </WorkspaceShell>
  );
}
