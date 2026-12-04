import { WorkspaceShell } from "@/components/uz/app-shell";
import { OperationsRouteGate, type Role } from "@/components/operations-route-gate";
import { AdminRewardsSection } from "@/components/admin-rewards-section";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Platform analytics | UzCure" };

const allowedRoles: Role[] = ["admin", "system_admin"];

export default function Page() {
  return (
    <WorkspaceShell
      role="admin"
      eyebrow="Platform analytics"
      eyebrowI18nKey="adminAnalyticsTitle"
      title="Analytics"
      titleByLanguage={{ en: "Analytics", uz: "Analitika", ru: "Аналитика", "uz-Cyrl": "Аналитика" }}
    >
      <OperationsRouteGate
          eyebrow="Operational analytics"
          eyebrowKey="adminAnalyticsTitle"
          loadingTitle="Loading platform analytics."
          loadingTitleKey="adminAnLoading"
          signedOutTitle="Platform analytics stays protected."
          signedOutTitleKey="sharedStateSignedOutTitle"
          forbiddenTitle="This page is restricted."
          forbiddenTitleKey="accessRestrictedNotice"
          errorTitle="We could not load platform analytics."
          errorTitleKey="roleModuleErrorTitle"
          emptyTitle="No records are available for platform analytics."
          emptyTitleKey="adminNoData"
          readyDescription="Weekly platform trends are loaded from the protected analytics endpoint."
          readyDescriptionKey="adminAnalyticsDesc"
          allowedRoles={allowedRoles}
          preset="admin-analytics"
        />
      {/* ADD-EARN-001: commission rule and rewards ledger for the system administrator. */}
      <AdminRewardsSection />
    </WorkspaceShell>
  );
}
