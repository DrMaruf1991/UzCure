import { WorkspaceShell } from "@/components/uz/app-shell";
import { OperationsRouteGate, type Role } from "@/components/operations-route-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "System dashboard | UzCure" };

const allowedRoles: Role[] = ["system_admin", "admin"];

export default function Page() {
  return (
    <WorkspaceShell
      role="admin"
      eyebrow="System administration"
      eyebrowI18nKey="menuAdminDashboard"
      title="Dashboard"
      titleByLanguage={{ en: "Dashboard", uz: "Boshqaruv paneli", ru: "Панель", "uz-Cyrl": "Бошқарув панели" }}
    >
      <OperationsRouteGate
          eyebrow="System administration"
          eyebrowKey="menuAdminDashboard"
          loadingTitle="Loading system dashboard."
          loadingTitleKey="clinicLoading"
          signedOutTitle="System dashboard stays protected."
          signedOutTitleKey="sharedStateSignedOutTitle"
          forbiddenTitle="This page is restricted."
          forbiddenTitleKey="accessRestrictedNotice"
          errorTitle="We could not load system dashboard."
          errorTitleKey="roleModuleErrorTitle"
          emptyTitle="No records are available for system dashboard."
          emptyTitleKey="clinicNoPatients"
          readyTitle="System overview"
          readyTitleKey="adminDashTitle"
          readyDescription="Platform health, user activity, and institutional metrics."
          readyDescriptionKey="adminDashDesc"
          allowedRoles={allowedRoles}
          preset="admin-dashboard"
        />
    </WorkspaceShell>
  );
}
