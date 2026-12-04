import { WorkspaceShell } from "@/components/uz/app-shell";
import { DoctorMdtGate } from "@/components/doctor-mdt-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Doctor MDT case conference | UzCure" };

const mdtTitle: Record<LanguageCode, string> = {
  en: "MDT case conference",
  uz: "MDT klinik kengash",
  ru: "МДК клинический консилиум",
  "uz-Cyrl": "MDT клиник кенгаш",
};

export default function Page() {
  return (
    <WorkspaceShell
      role="doctor"
      eyebrowI18nKey="ebCaseConferenceCenter"
      eyebrow="Case conference center"
      title="Doctor MDT case conference"
      titleByLanguage={mdtTitle}
    >
      <DoctorMdtGate />
    </WorkspaceShell>
  );
}
