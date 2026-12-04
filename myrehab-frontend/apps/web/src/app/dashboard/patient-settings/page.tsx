import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientSettingsGate } from "@/components/patient-settings-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Settings | UzCure" };

const patientSettingsTitle: Record<LanguageCode, string> = {
  en: "Settings",
  uz: "Sozlamalar",
  ru: "Настройки",
  "uz-Cyrl": "Созламалар",
};

export default function PatientSettingsPage() {
  return (
    <WorkspaceShell
      role="patient"
      eyebrowI18nKey="ebMyRecovery"
      eyebrow="My recovery"
      title="Settings"
      titleByLanguage={patientSettingsTitle}
    >
      {/* The same tabbed Settings the shared /dashboard/settings route shows a patient. */}
      <PatientSettingsGate />
    </WorkspaceShell>
  );
}
