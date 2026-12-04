import { WorkspaceShell } from "@/components/uz/app-shell";
import { AdminDoctorsGate } from "@/components/admin-doctors-gate";
/* Every dashboard route shipped the root layout's title, so browser tabs,
   history entries and the Next route announcer said "UzCure | Medical
   rehabilitation platform" on every screen change. The route already
   declares its own name below; this is that name, where the framework
   reads it. */
export const metadata = { title: "Doctor verification | UzCure" };

export default function Page() {
  return (
    <WorkspaceShell
      role="admin"
      eyebrow="Doctors"
      eyebrowI18nKey="docTitle"
      title="Doctors"
      titleByLanguage={{ en: "Doctors", uz: "Shifokorlar", ru: "Врачи", "uz-Cyrl": "Шифокорлар" }}
    >
      {/* This route used the generic read-only OperationsRouteGate. Verifying a
          doctor and, since ADD-SPEC-010, setting their specialty are the system
          administrator's decisions, so the route owns a gate that makes them. */}
      <AdminDoctorsGate />
    </WorkspaceShell>
  );
}
