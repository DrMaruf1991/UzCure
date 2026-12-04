import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientProgress } from "@/components/uz/patient-progress";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Progress | UzCure" };

const patientProgressTitle: Record<LanguageCode, string> = {
  en: "Progress",
  uz: "Rivojlanish",
  ru: "Прогресс",
  "uz-Cyrl": "Ривожланиш",
};

export default function PatientProgressPage() {
  return (
    <WorkspaceShell
      role="patient"
      eyebrowI18nKey="ebMyRecovery"
      eyebrow="My recovery"
      title="Progress"
      titleByLanguage={patientProgressTitle}
    >
      <PatientProgress />
    </WorkspaceShell>
  );
}
