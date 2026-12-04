import { WorkspaceShell } from "@/components/uz/app-shell";
import { CaregiverPlanGate } from "@/components/caregiver-plan-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Caregiver daily plan | UzCure" };

const caregiverPlanTitle: Record<LanguageCode, string> = {
  en: "Caregiver daily plan",
  uz: "Parvarish qiluvchi kundalik rejasi",
  ru: "Ежедневный план помощника",
  "uz-Cyrl": "Парвариш қилувчи кундалик режаси",
};

export default function Page() {
  return (
    <WorkspaceShell
      role="caregiver"
      eyebrowI18nKey="ebCaregiverTasks"
      eyebrow="Caregiver tasks"
      title="Caregiver daily plan"
      titleByLanguage={caregiverPlanTitle}
    >
      <CaregiverPlanGate />
    </WorkspaceShell>
  );
}
