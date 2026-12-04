import { WorkspaceShell } from '@/components/uz/app-shell';
import { DoctorNewsGate } from '@/components/doctor-news-gate';
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "MyHub | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      role="doctor"
      eyebrow="Professional learning"
      eyebrowByLanguage={{
        en: 'Professional learning',
        uz: 'Kasbiy rivojlanish',
        ru: 'Профессиональное развитие',
        'uz-Cyrl': 'Касбий ривожланиш'
      }}
      title="MyHub"
    >
      <DoctorNewsGate />
    </WorkspaceShell>
  );
}
