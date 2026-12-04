import { WorkspaceShell } from "@/components/uz/app-shell";
import { CaregiverProgressGate } from "@/components/caregiver-progress-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Shared patient progress | UzCure" };

const caregiverProgressTitle: Record<LanguageCode, string> = {
  en: "Shared patient progress",
  uz: "Bemor natijalari",
  ru: "Прогресс пациента",
  "uz-Cyrl": "Бемор натижалари",
};

export default function Page() {
  return (
    <WorkspaceShell
      role="caregiver"
      eyebrowI18nKey="ebRecoveryProgress"
      eyebrow="Recovery progress"
      title="Shared patient progress"
      titleByLanguage={caregiverProgressTitle}
    >
      <CaregiverProgressGate />
    </WorkspaceShell>
  );
}
