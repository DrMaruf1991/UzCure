import { WorkspaceShell } from "@/components/uz/app-shell";
import { AdminClinicsNetworkGate } from "@/components/admin-clinics-network-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Clinic network | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      role="admin"
      eyebrow="Clinics"
      eyebrowI18nKey="adminClinicsNetworkTitle"
      title="Clinics"
      titleByLanguage={{ en: "Clinics", uz: "Klinikalar", ru: "Клиники", "uz-Cyrl": "Клиникалар" }}
    >
      {/* This route used the generic read-only OperationsRouteGate, which could
          not open a clinic, create one, or change its details. */}
      <AdminClinicsNetworkGate />
    </WorkspaceShell>
  );
}
