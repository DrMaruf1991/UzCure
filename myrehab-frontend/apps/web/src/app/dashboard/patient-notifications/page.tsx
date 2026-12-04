import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientNotificationsGate } from "@/components/patient-notifications-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Patient notifications | UzCure" };

const patientNotificationsTitle: Record<LanguageCode, string> = {
  en: "Patient notifications",
  uz: "Bildirishnomalar",
  ru: "Уведомления",
  "uz-Cyrl": "Билдиришномалар",
};

export default function PatientNotificationsPage() {
  return (
    <WorkspaceShell
      role="patient"
      eyebrowI18nKey="ebPrivateInbox"
      eyebrow="Private inbox"
      title="Patient notifications"
      titleByLanguage={patientNotificationsTitle}
    >
      <PatientNotificationsGate />
    </WorkspaceShell>
  );
}
