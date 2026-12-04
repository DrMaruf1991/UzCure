import { WorkspaceShell } from "@/components/uz/app-shell";
import { NurseDocumentationGate } from "@/components/nurse-documentation-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Nursing documentation | UzCure" };

export default function NurseDocumentationPage() {
  return (
    <WorkspaceShell
      role="nurse"
      eyebrow="Documentation"
      eyebrowByLanguage={{ en: "Documentation", uz: "Hujjatlashtirish", ru: "Документация", "uz-Cyrl": "Ҳужжатлаштириш" }}
      title="Documentation"
      titleByLanguage={{ en: "Documentation", uz: "Hujjatlashtirish", ru: "Документация", "uz-Cyrl": "Ҳужжатлаштириш" }}
    >
      <NurseDocumentationGate />
    </WorkspaceShell>
  );
}
