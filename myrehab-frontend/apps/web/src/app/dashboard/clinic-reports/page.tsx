import { WorkspaceShell } from "@/components/uz/app-shell";
import { OperationsRouteGate, type Role } from "@/components/operations-route-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Clinic reports | UzCure" };

const allowedRoles: Role[] = ["clinic_admin"];

export default function Page() {
  return (
    <WorkspaceShell
      role="clinic_admin"
      eyebrow="Clinic reports"
      eyebrowI18nKey="clinicReportsTitle"
      title="Reports"
      titleByLanguage={{ en: "Reports", uz: "Hisobotlar", ru: "Отчеты", "uz-Cyrl": "Ҳисоботлар" }}
    >
      <OperationsRouteGate
          eyebrow="Clinic analytics"
          eyebrowKey="clinicReportsTitle"
          loadingTitle="Loading clinic reports."
          loadingTitleKey="clinicLoading"
          signedOutTitle="Clinic reports stays protected."
          signedOutTitleKey="sharedStateSignedOutTitle"
          forbiddenTitle="This page is restricted."
          forbiddenTitleKey="accessRestrictedNotice"
          errorTitle="We could not load clinic reports."
          errorTitleKey="roleModuleErrorTitle"
          emptyTitle="No records are available for clinic reports."
          emptyTitleKey="clinicNoRecords"
          readyDescription="Weekly clinic trends are loaded from the protected clinic analytics endpoint."
          readyDescriptionKey="clinicReportsDesc"
          allowedRoles={allowedRoles}
          preset="clinic-reports"
        />
    </WorkspaceShell>
  );
}
