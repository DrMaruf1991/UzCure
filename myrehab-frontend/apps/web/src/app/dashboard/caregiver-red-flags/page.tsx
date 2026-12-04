import { WorkspaceShell } from "@/components/uz/app-shell";
import { CaregiverRedFlagsGate } from "@/components/caregiver-red-flags-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Caregiver safety alerts | UzCure" };

const caregiverSafetyTitle: Record<LanguageCode, string> = {
  en: "Caregiver safety alerts",
  uz: "Parvarish xavfsizlik ogohlantirishlari",
  ru: "Оповещения безопасности для помощника",
  "uz-Cyrl": "Парвариш хавфсизлик огоҳлантиришлари",
};

export default function Page() {
  return (
    <WorkspaceShell
      role="caregiver"
      eyebrowI18nKey="ebSafetyAlerts"
      eyebrow="Safety alerts"
      title="Caregiver safety alerts"
      titleByLanguage={caregiverSafetyTitle}
    >
      <CaregiverRedFlagsGate />
    </WorkspaceShell>
  );
}
