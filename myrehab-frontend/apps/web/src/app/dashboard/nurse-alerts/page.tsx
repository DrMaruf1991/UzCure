import { WorkspaceShell } from "@/components/uz/app-shell";
import { NurseAlertsGate } from "@/components/nurse-alerts-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Nursing clinical alerts | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      role="nurse"
      eyebrow="Alerts"
      eyebrowByLanguage={{ en: "Alerts", uz: "Ogohlantirishlar", ru: "Оповещения", "uz-Cyrl": "Огоҳлантиришлар" }}
      title="Alerts"
      titleByLanguage={{ en: "Alerts", uz: "Ogohlantirishlar", ru: "Оповещения", "uz-Cyrl": "Огоҳлантиришлар" }}
    >
      <NurseAlertsGate />
    </WorkspaceShell>
  );
}
