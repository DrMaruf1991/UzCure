import { WorkspaceShell } from "@/components/uz/app-shell";
import { ClinicDoctorsGate } from "@/components/clinic-doctors-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Clinic doctors | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      role="clinic_admin"
      eyebrow="Doctors"
      eyebrowI18nKey="clinicDoctorsTitle"
      title="Doctors"
      titleByLanguage={{ en: "Doctors", uz: "Shifokorlar", ru: "Врачи", "uz-Cyrl": "Шифокорлар" }}
    >
      {/* This route used the generic read-only OperationsRouteGate, which can
          only render a table. A clinic administrator's whole job here is the
          actions beside each row — enrol, set a specialty, verify a licence,
          reissue a password — so the route owns a gate that can perform them. */}
      <ClinicDoctorsGate />
    </WorkspaceShell>
  );
}
