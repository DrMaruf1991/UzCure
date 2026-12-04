import { WorkspaceShell } from "@/components/uz/app-shell";
import { AdminAuditGate } from "@/components/admin-audit-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "System audit trail | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      role="admin"
      eyebrow="Audit log"
      eyebrowI18nKey="adAuditTitle"
      title="Audit log"
      titleByLanguage={{ en: "Audit log", uz: "Audit jurnali", ru: "Журнал", "uz-Cyrl": "Аудит журнали" }}
    >
      {/* This route used the generic OperationsRouteGate, which could neither
          filter nor page nor say which audit trail it was reading. */}
      <AdminAuditGate />
    </WorkspaceShell>
  );
}
