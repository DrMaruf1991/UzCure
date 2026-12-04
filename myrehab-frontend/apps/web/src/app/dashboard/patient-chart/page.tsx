import { Suspense } from "react";
import { WorkspaceShell } from "@/components/uz/app-shell";
import { PatientChartGate } from "@/components/patient-chart-gate";
import type { LanguageCode } from "@/lib/i18n";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Patient 360 chart | UzCure" };

const patientChartTitle: Record<LanguageCode, string> = {
  en: "Patient 360 chart",
  uz: "Bemorning toʻliq kartasi",
  ru: "Полная карта пациента",
  "uz-Cyrl": "Беморнинг тўлиқ картаси",
};

export default function PatientChartPage() {
  return (
    <WorkspaceShell
      role="doctor"
      eyebrow="Patient chart"
      eyebrowI18nKey="patientChart"
      title="Patient 360 chart"
      titleByLanguage={patientChartTitle}
    >
      <Suspense fallback={<div className="uz-surface uz-shimmer h-40 bg-weak" role="status" aria-busy="true" />}>
        <PatientChartGate />
      </Suspense>
    </WorkspaceShell>
  );
}
