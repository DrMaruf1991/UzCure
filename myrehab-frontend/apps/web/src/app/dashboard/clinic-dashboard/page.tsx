import { WorkspaceShell } from "@/components/uz/app-shell";
import { OperationsRouteGate, type Role } from "@/components/operations-route-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Clinic dashboard | UzCure" };

const allowedRoles: Role[] = ["clinic_admin"];

export default function Page() {
  return (
    <WorkspaceShell
      role="clinic_admin"
      eyebrow="Clinic management"
      eyebrowI18nKey="clinicStatsLabel"
      title="Dashboard"
      titleByLanguage={{ en: "Dashboard", uz: "Boshqaruv paneli", ru: "Панель", "uz-Cyrl": "Бошқарув панели" }}
    >
      <OperationsRouteGate
          eyebrow="Clinic management"
          eyebrowKey="clinicStatsLabel"
          loadingTitle="Loading clinic dashboard."
          loadingTitleKey="clinicLoading"
          signedOutTitle="Clinic dashboard stays protected."
          signedOutTitleKey="sharedStateSignedOutTitle"
          forbiddenTitle="This page is restricted."
          forbiddenTitleKey="accessRestrictedNotice"
          errorTitle="We could not load clinic dashboard."
          errorTitleKey="roleModuleErrorTitle"
          emptyTitle="No records are available for clinic dashboard."
          emptyTitleKey="clinicNoPatients"
          readyDescription="Your clinic&apos;s patients, doctors, and pending requests. Scoped to your clinic only."
          readyDescriptionKey="clinicDashDesc"
          allowedRoles={allowedRoles}
          preset="clinic-dashboard"
          quickLinks={[
            { href: "/dashboard/clinic-patients", label: "Patients", labelKey: "clinicStatPatients" },
            { href: "/dashboard/clinic-doctors", label: "Doctors", labelKey: "clinicStatDoctors" },
            { href: "/dashboard/clinic-requests", label: "Pending requests", labelKey: "clinicStatPending" },
          ]}
        />
    </WorkspaceShell>
  );
}
