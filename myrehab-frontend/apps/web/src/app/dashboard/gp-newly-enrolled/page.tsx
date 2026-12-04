import { WorkspaceShell } from "@/components/uz/app-shell";
import { GpPanel } from "@/components/uz/gp-panel";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "New assignments awaiting acknowledgement | UzCure" };

export default function GpNewlyEnrolledPage() {
  return (
    <WorkspaceShell
      role="gp"
      eyebrow="Territorial continuity"
      eyebrowI18nKey="navGpWorkflow"
      title="New assignments awaiting acknowledgement"
      titleByLanguage={{
        en: "New assignments awaiting acknowledgement",
        uz: "Tasdiqlashni kutayotgan yangi biriktiruvlar",
        ru: "Новые назначения, ожидающие подтверждения",
        "uz-Cyrl": "Тасдиқлашни кутаётган янги бириктирувлар"
      }}
    >
      <GpPanel page="gp-newly-enrolled" />
    </WorkspaceShell>
  );
}
