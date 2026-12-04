import { WorkspaceShell } from "@/components/uz/app-shell";
import { ClinicPatientsGate } from "@/components/clinic-patients-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Clinic patients | UzCure" };


export default function Page() {
  return (
    <WorkspaceShell
      role="clinic_admin"
      eyebrow="Patients"
      eyebrowI18nKey="clinicPatientsTitle"
      title="Patients"
      titleByLanguage={{ en: "Patients", uz: "Bemorlar", ru: "Пациенты", "uz-Cyrl": "Беморлар" }}
    >
      {/* This route used the generic read-only OperationsRouteGate, whose own
          description said it read patients "without exposing assignment writes".
          Assigning a patient to a doctor is the clinic administrator's central
          act, so the route owns a gate that can perform it. */}
      <ClinicPatientsGate />
    </WorkspaceShell>
  );
}
