import { WorkspaceShell } from "@/components/uz/app-shell";
import { NurseHomeVisitsGate } from "@/components/nurse-home-visits-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Nursing home visits | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      role="nurse"
      eyebrow="Home visits"
      eyebrowByLanguage={{ en: "Home visits", uz: "Uyga tashriflar", ru: "Посещения на дому", "uz-Cyrl": "Уйга ташрифлар" }}
      title="Home visits"
      titleByLanguage={{ en: "Home visits", uz: "Uyga tashriflar", ru: "Посещения на дому", "uz-Cyrl": "Уйга ташрифлар" }}
    >
      <NurseHomeVisitsGate />
    </WorkspaceShell>
  );
}
