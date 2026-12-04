import { WorkspaceShell } from "@/components/uz/app-shell";
import { AdminClinicAdminsGate } from "@/components/admin-clinic-admins-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Clinic administrators | UzCure" };


export default function Page() {
  return (
    <WorkspaceShell
      role="admin"
      eyebrow="Clinic admins"
      eyebrowI18nKey="adminClinicAdminsTitle"
      title="Clinic admins"
      titleByLanguage={{ en: "Clinic admins", uz: "Klinika adminlari", ru: "Админы клиник", "uz-Cyrl": "Клиника админлари" }}
    >
      {/* This route used the generic read-only OperationsRouteGate. Creating a
          clinic administrator is the first link in system admin -> clinic admin
          -> doctor: without it a new clinic has nobody who can enrol its
          doctors, so the route owns a gate that can perform it. */}
      <AdminClinicAdminsGate />
    </WorkspaceShell>
  );
}
