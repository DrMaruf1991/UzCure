import { Suspense } from "react";
import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientMessagesGate } from "@/components/patient-messages-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Secure patient messages | UzCure" };

const patientMessagesTitle: Record<LanguageCode, string> = {
  en: "Secure patient messages",
  uz: "Xavfsiz bemor xabarlari",
  ru: "Защищённые сообщения пациента",
  "uz-Cyrl": "Хавфсиз бемор хабарлари",
};

export default function PatientMessagesPage() {
  return (
    <WorkspaceShell
      role="patient"
      eyebrowI18nKey="ebSecureMessages"
      eyebrow="Secure messages"
      title="Secure patient messages"
      titleByLanguage={patientMessagesTitle}
    >
      {/* The selected conversation is read from ?doctor_id= (useSearchParams). */}
      <Suspense fallback={<div className="uz-surface uz-shimmer h-40 bg-weak" role="status" aria-busy="true" />}>
        <PatientMessagesGate />
      </Suspense>
    </WorkspaceShell>
  );
}
