import { WorkspaceShell } from "@/components/uz/app-shell";
import { GpPanel } from "@/components/uz/gp-panel";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Today | UzCure" };

export default function GpTodayPage() {
  return (
    <WorkspaceShell
      role="gp"
      eyebrow="Family practice"
      eyebrowByLanguage={{ en: "Family practice", uz: "Oilaviy shifokor amaliyoti", ru: "Семейная практика", "uz-Cyrl": "Оилавий шифокор амалиёти" }}
      title="Today"
      titleByLanguage={{ en: "Today", uz: "Bugun", ru: "Сегодня", "uz-Cyrl": "Бугун" }}
    >
      <GpPanel page="gp-today" />
    </WorkspaceShell>
  );
}
