import { WorkspaceShell } from "@/components/uz/app-shell";
import { ClinicRequestsGate } from "@/components/clinic-requests-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Clinic join requests | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      role="clinic_admin"
      eyebrow="Join requests"
      eyebrowI18nKey="clinicRequestsTitle"
      title="Join requests"
      titleByLanguage={{ en: "Join requests", uz: "Qoʻshilish soʻrovlari", ru: "Заявки на вступление", "uz-Cyrl": "Қўшилиш сўровлари" }}
    >
      {/* This route used the generic read-only OperationsRouteGate, which can
          only draw rows. Approving or declining a doctor's request to join is
          the decision the page exists for, and the backend has always accepted
          it, so the route owns a gate that can make it. */}
      <ClinicRequestsGate />
    </WorkspaceShell>
  );
}
