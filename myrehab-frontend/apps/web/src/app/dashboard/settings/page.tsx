import { WorkspaceShell } from "@/components/uz/app-shell";
import { RoleSettingsGate } from "@/components/role-settings-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Settings | UzCure" };

const settingsTitle: Record<LanguageCode, string> = {
  en: "Settings",
  uz: "Sozlamalar",
  ru: "Настройки",
  "uz-Cyrl": "Созламалар",
};

export default function Page() {
  return (
    <WorkspaceShell
      role="auto"
      eyebrow="Account preferences"
      eyebrowByLanguage={{ en: "Account preferences", uz: "Hisob sozlamalari", ru: "Настройки учётной записи", "uz-Cyrl": "Ҳисоб созламалари" }}
      title="Settings"
      titleByLanguage={settingsTitle}
    >
      <RoleSettingsGate />
    </WorkspaceShell>
  );
}
