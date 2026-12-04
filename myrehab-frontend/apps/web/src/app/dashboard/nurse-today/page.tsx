import { WorkspaceShell } from "@/components/uz/app-shell";
import { NurseTodayGate } from "@/components/nurse-today-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Today's nursing visits | UzCure" };

export default function NurseTodayPage() {
  return (
    <WorkspaceShell
      role="nurse"
      title="Today"
      titleByLanguage={{ en: "Today", uz: "Bugun", ru: "Сегодня", "uz-Cyrl": "Бугун" }}
    >
      <NurseTodayGate />
    </WorkspaceShell>
  );
}
