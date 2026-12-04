import { Suspense } from "react";
import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientPlan } from "@/components/uz/patient-plan";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "My plan | UzCure" };

const patientPlanTitle: Record<LanguageCode, string> = {
  en: "My plan",
  uz: "Mening rejam",
  ru: "Мой план",
  "uz-Cyrl": "Менинг режам",
};

export default function PatientPlanPage() {
  return (
    <WorkspaceShell
      role="patient"
      eyebrowI18nKey="ebMyRecovery"
      eyebrow="My recovery"
      title="My plan"
      titleByLanguage={patientPlanTitle}
    >
      <Suspense fallback={null}><PatientPlan /></Suspense>
    </WorkspaceShell>
  );
}
