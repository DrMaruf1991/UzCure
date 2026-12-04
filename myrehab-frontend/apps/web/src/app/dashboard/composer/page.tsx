import { Suspense } from 'react';
import { WorkspaceShell } from '@/components/uz/app-shell';
import { DoctorPlanWorkspaceGate } from '@/components/doctor-plan-review-gate';
import { RehabWorkflowSurface } from '@/components/uz/rehab-workflow-surface';
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Clinical plan composer | UzCure" };

export default function DoctorComposerPage() {
  return (
    <WorkspaceShell
      role="doctor"
      contentWidth="wide"
      fill
      eyebrowI18nKey="composerEyebrow"
      eyebrow="Clinical plan review"
      title="Clinical plan composer"
      titleByLanguage={{
        en: 'Clinical plan composer',
        uz: 'Klinik reja yaratuvchisi',
        ru: 'Конструктор клинического плана',
        'uz-Cyrl': 'Клиник режа яратувчиси'
      }}
    >
      <RehabWorkflowSurface>
      <Suspense fallback={null}>
        <DoctorPlanWorkspaceGate />
      </Suspense>
      </RehabWorkflowSurface>
    </WorkspaceShell>
  );
}
