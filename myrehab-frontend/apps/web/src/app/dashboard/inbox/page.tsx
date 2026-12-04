import { WorkspaceShell } from "@/components/uz/app-shell";
import { DoctorInboxViews } from "@/components/doctor-inbox-views";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Doctor clinical inbox | UzCure" };

const inboxTitle: Record<LanguageCode, string> = {
  en: "Clinical inbox",
  uz: "Klinik xabarlar",
  ru: "Клинические сообщения",
  "uz-Cyrl": "Клиник хабарлар",
};

export default function Page() {
  return (
    <WorkspaceShell
      role="doctor"
      contentWidth="full"
      eyebrowI18nKey="ebClinicalAlerts"
      eyebrow="Clinical alerts and notifications"
      title="Doctor clinical inbox"
      titleByLanguage={inboxTitle}
    >
      {/* Human messages and system notices are separate categories (PAGE-031):
          the messenger and the clinical feed are two views of this route. */}
      <DoctorInboxViews />
    </WorkspaceShell>
  );
}
