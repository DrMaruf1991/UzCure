"use client";

/**
 * The clinic administrator's home (/dashboard/clinic): the clinic's figures,
 * then the two lists the role works from — the newest patients and the
 * doctors — side by side.
 *
 *   Clinic overview   one card: the figures GET /clinic/stats returns, each
 *                     linking to the page where it is acted on
 *   Patients          the eight rows GET /clinic/patients?per_page=8 returns:
 *                     who, what is treated, the responsible doctor, the plan
 *   Doctors           the roster GET /clinic/doctors returns, the doctors
 *                     who still need the administrator (not verified, a
 *                     specialty change asked for) first; eight rows, the
 *                     rest one link away — so both lists share a height
 *
 * One load, as before: the three reads answer together, a 401 or 403 on any
 * of them is the page's state, and a failed one is the page's error.
 */
import { useEffect, useState } from "react";
import { ArrowRight, BadgeCheck, Stethoscope } from "lucide-react";

import { apiUrl, apiHeaders } from "@/lib/api";
import { fill, useLanguage } from "@/lib/i18n";
import { counted } from "@/lib/i18n/counted";
import { clinicUiCopy } from "@/lib/clinic-ui-copy";
import { countFrom, expectOptionalArray, readObject } from "@/lib/payload";
import { useSession } from "@/components/uz/session";
import { useSpecialtyNames } from "@/lib/specialties";
import { cn } from "@/lib/utils";
import { Badge, LinkButton } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { WbBody, WbCard, WbFooter, WbHeader, WbList } from "@/components/uz/workbench";

type State = "loading" | "signed-out" | "forbidden" | "ready" | "error";
type Stats = { total_patients: number; total_doctors: number; active_plans: number; unassigned_patients: number; pending_join_requests: number };
type Patient = { id: number; full_name?: string | null; diagnosis?: string | null; assigned_doctor_name?: string | null; has_active_plan: boolean };
type Doctor = { user_id: number; full_name?: string | null; specialty?: string | null; specialty_status?: string | null; has_pending_specialty_change?: boolean | null; patient_count: number; is_verified: boolean };

/** Rows each overview list shows; the patients read asks for exactly this many. */
const OVERVIEW_ROWS = 8;

export function ClinicAdminDashboardGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const copy = clinicUiCopy[lang];
  const vocabulary = useSpecialtyNames();
  const [state, setState] = useState<State>("loading");
  const [stats, setStats] = useState<Stats | null>(null);
  const [patients, setPatients] = useState<Patient[]>([]);
  const [doctors, setDoctors] = useState<Doctor[]>([]);

  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      const options = { credentials: "include" as const, headers: apiHeaders(), signal: controller.signal };
      if (session.role !== "clinic_admin") { setState("forbidden"); return; }
      const [statsResponse, patientsResponse, doctorsResponse] = await Promise.all([
        fetch(apiUrl("/clinic/stats"), options),
        fetch(apiUrl(`/clinic/patients?per_page=${OVERVIEW_ROWS}`), options),
        fetch(apiUrl("/clinic/doctors"), options),
      ]);
      if ([statsResponse, patientsResponse, doctorsResponse].some(response => response.status === 401)) { setState("signed-out"); return; }
      if ([statsResponse, patientsResponse, doctorsResponse].some(response => response.status === 403)) { setState("forbidden"); return; }
      if ([statsResponse, patientsResponse, doctorsResponse].some(response => !response.ok)) throw new Error("clinic");
      const statsBody = await readObject<Record<string, unknown>>(statsResponse, "clinic statistics");
      const patientBody = await readObject<Record<string, unknown>>(patientsResponse, "clinic patients");
      const doctorBody = await readObject<Record<string, unknown>>(doctorsResponse, "clinic doctors");
      setStats({
        total_patients: countFrom(statsBody.total_patients),
        total_doctors: countFrom(statsBody.total_doctors),
        active_plans: countFrom(statsBody.active_plans),
        unassigned_patients: countFrom(statsBody.unassigned_patients),
        pending_join_requests: countFrom(statsBody.pending_join_requests),
      });
      setPatients(expectOptionalArray<Patient>(patientBody.patients, "clinic patients list"));
      setDoctors(expectOptionalArray<Doctor>(doctorBody.doctors, "clinic doctors list"));
      setState("ready");
    })().catch(() => {
      if (controller.signal.aborted) return;
      setState("error");
    });
    return () => controller.abort();
  }, [session.role]);

  if (state === "loading") return <OverviewSkeleton label={t("clinicLoading", "Loading…")} />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState />;
  if (state === "error" || !stats) return <ErrorState onRetry={() => window.location.reload()} />;

  /* The doctors who still need the administrator lead the list: an
     unverified doctor cannot take patients, a specialty change waits on a
     decision. The rest keep the order the roster came in. */
  const attention = (doctor: Doctor) => (!doctor.is_verified ? 0 : doctor.has_pending_specialty_change ? 1 : 2);
  const shownDoctors = [...doctors].sort((a, b) => attention(a) - attention(b)).slice(0, OVERVIEW_ROWS);
  const patientsOf = (count: number) => counted(t, lang, "patientRosterCount", count);
  const row = "flex min-h-16 min-w-0 items-center gap-3 px-panel py-3";
  const metaOf = (doctor: Doctor) =>
    `${vocabulary.status === "loading" ? "…" : vocabulary.label(doctor.specialty) ?? t("clinicSpecialtyNotRecorded", "Specialty not recorded")} · ${patientsOf(doctor.patient_count)}`;

  return (
    <div className="grid min-w-0 gap-section">
      {/* "Clinic overview" is the h2 the localization contracts read. */}
      <WbCard aria-labelledby="clinic-overview-title" className="overflow-hidden">
        <WbHeader title={t("clinicDashTitle", "Clinic overview")} titleId="clinic-overview-title" description={t("clinicDashDesc", "Your clinic's patients, doctors, and pending requests. Scoped to your clinic only.")} />
        <div aria-label={t("clinicStatsLabel", "Clinic statistics")} role="group">
          <StatStrip className="rounded-none shadow-none ring-0 sm:grid-cols-2 xl:grid-cols-5">
            <StatCard href="/dashboard/clinic-patients" label={t("clinicStatPatients", "Patients")} source="clinic/stats.total_patients" value={stats.total_patients} />
            <StatCard href="/dashboard/clinic-doctors" label={t("clinicStatDoctors", "Doctors")} source="clinic/stats.total_doctors" value={stats.total_doctors} />
            <StatCard label={t("clinicStatActivePlans", "Active plans")} source="clinic/stats.active_plans" value={stats.active_plans} />
            <StatCard href="/dashboard/clinic-patients" hint={copy.unassignedHint} label={t("clinicUnassigned", "Unassigned")} source="clinic/stats.unassigned_patients" value={stats.unassigned_patients} />
            <StatCard className="sm:max-xl:col-span-2" href="/dashboard/clinic-requests" hint={t("crqAwaiting", "Awaiting your decision")} label={t("clinicRequestsTitle", "Join requests")} source="clinic/stats.pending_join_requests" value={stats.pending_join_requests} />
          </StatStrip>
        </div>
      </WbCard>

      {/* The work grid splits by its own width, not the viewport's: beside an
          open sidebar the patients list would otherwise get too little. */}
      <div className="@container min-w-0">
        <div className="grid min-w-0 gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem]">
          <WbCard aria-labelledby="clinic-patients-title" className="@container/list">
            <WbHeader title={t("clinicPatientsTitle", "Patients")} titleId="clinic-patients-title" meta={<span className="tabular-nums">{stats.total_patients}</span>} />
            <WbBody flush>
              {patients.length ? (
                <WbList>
                  {patients.map((patient) => (
                    <li className={cn(row, "grid @lg/list:grid-cols-[minmax(0,1.2fr)_minmax(0,1fr)_10rem] @lg/list:gap-4")} key={patient.id}>
                      <div className="grid min-w-0 gap-1">
                        <p className="truncate text-label-sm text-foreground" translate="no">
                          {patient.full_name || `${t("cgSelectPatient", "Patient")} #${patient.id}`}
                        </p>
                        <p className="truncate text-paragraph-xs text-muted-foreground" title={patient.diagnosis || undefined}>
                          {patient.diagnosis || t("clinicDiagnosisNotRecorded", "Diagnosis not recorded")}
                        </p>
                      </div>
                      <div className="flex min-w-0 flex-wrap items-center gap-2">
                        {patient.assigned_doctor_name ? (
                          <p className="flex min-w-0 items-center gap-2 text-paragraph-sm text-foreground">
                            <Stethoscope aria-hidden="true" className="size-4 shrink-0 text-soft-foreground" />
                            <span className="sr-only">{t("clinicColDoctor", "Assigned doctor")}: </span>
                            <span className="truncate" translate="no">{patient.assigned_doctor_name}</span>
                          </p>
                        ) : (
                          <Badge dot tone="warning">{t("clinicUnassigned", "Unassigned")}</Badge>
                        )}
                        <Badge className="@lg/list:hidden" dot tone={patient.has_active_plan ? "success" : "neutral"}>
                          {patient.has_active_plan ? t("clinicPlanActive", "Plan active") : t("clinicNoActivePlan", "No active plan")}
                        </Badge>
                      </div>
                      <Badge className="hidden justify-self-end @lg/list:inline-flex" dot tone={patient.has_active_plan ? "success" : "neutral"}>
                        {patient.has_active_plan ? t("clinicPlanActive", "Plan active") : t("clinicNoActivePlan", "No active plan")}
                      </Badge>
                    </li>
                  ))}
                </WbList>
              ) : (
                <EmptyState description={t("clinicNoRecordsDesc", "The live service is connected. Records will appear after they are added through the clinic workflow.")} size="inline" title={t("clinicNoPatients", "No patients yet")} />
              )}
            </WbBody>
            <WbFooter className="justify-between">
              <p className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(copy.shownOf, { shown: patients.length, total: stats.total_patients })}</p>
              <LinkButton href="/dashboard/clinic-patients" size="sm" variant="ghost">
                {copy.allPatients}
                <ArrowRight aria-hidden="true" className="size-4" />
              </LinkButton>
            </WbFooter>
          </WbCard>

          <WbCard aria-labelledby="clinic-doctors-title">
            <WbHeader title={t("clinicDoctorsTitle", "Doctors")} titleId="clinic-doctors-title" meta={<span className="tabular-nums">{doctors.length}</span>} />
            <WbBody flush>
              {shownDoctors.length ? (
                <WbList>
                  {shownDoctors.map((doctor) => (
                    <li className={row} key={doctor.user_id}>
                      <div className="grid min-w-0 flex-1 gap-1">
                        <p className="flex min-w-0 items-center gap-2 text-label-sm text-foreground">
                          <span className="truncate" translate="no">{doctor.full_name || `${t("clinicColDoctor", "Doctor")} #${doctor.user_id}`}</span>
                          {doctor.is_verified ? (
                            <span className="grid shrink-0 text-success" title={t("clinicColVerified", "Verified")}>
                              <BadgeCheck aria-hidden="true" className="size-4" />
                              <span className="sr-only">{t("clinicColVerified", "Verified")}</span>
                            </span>
                          ) : null}
                        </p>
                        {/* One line, so both lists keep one row height; the whole line is its title. */}
                        <p className="truncate text-paragraph-xs text-muted-foreground" title={metaOf(doctor)}>
                          {metaOf(doctor)}
                        </p>
                      </div>
                      {!doctor.is_verified || doctor.has_pending_specialty_change ? (
                        <div className="flex shrink-0 flex-col items-end gap-1">
                          {!doctor.is_verified ? <Badge dot tone="warning">{t("clinicVerificationPending", "Verification pending")}</Badge> : null}
                          {doctor.has_pending_specialty_change ? <Badge dot tone="violet">{t("clinicColSpecialtyReview", "Change requested")}</Badge> : null}
                        </div>
                      ) : null}
                    </li>
                  ))}
                </WbList>
              ) : (
                <EmptyState description={t("clinicNoRecordsDesc", "The live service is connected. Records will appear after they are added through the clinic workflow.")} size="inline" title={t("clinicNoDoctors", "No doctors yet")} />
              )}
            </WbBody>
            <WbFooter className="justify-between">
              <p className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(copy.shownOf, { shown: shownDoctors.length, total: doctors.length })}</p>
              <LinkButton href="/dashboard/clinic-doctors" size="sm" variant="ghost">
                {copy.allDoctors}
                <ArrowRight aria-hidden="true" className="size-4" />
              </LinkButton>
            </WbFooter>
          </WbCard>
        </div>
      </div>
    </div>
  );
}

/** Loading, in the geometry of the page: the overview card, then the two lists. */
function OverviewSkeleton({ label }: { label: string }) {
  const bone = "uz-shimmer rounded-sm bg-weak";
  const list = (key: string) => (
    <WbCard as="div" key={key}>
      <div className="flex min-h-14 items-center gap-2 border-b border-line px-panel py-3">
        <span className={cn(bone, "h-4 w-28")} />
        <span className={cn(bone, "h-3 w-6")} />
      </div>
      {Array.from({ length: OVERVIEW_ROWS }, (_, index) => (
        <div className="flex min-h-16 items-center gap-3 border-b border-line px-panel py-3 last:border-b-0" key={index}>
          <span className="grid flex-1 gap-2">
            <span className={cn(bone, "h-3 w-40 max-w-full")} />
            <span className={cn(bone, "h-3 w-56 max-w-full")} />
          </span>
          <span className={cn(bone, "hidden h-6 w-20 sm:block")} />
        </div>
      ))}
      <div className="flex min-h-14 items-center border-t border-line px-panel py-3">
        <span className={cn(bone, "h-3 w-16")} />
      </div>
    </WbCard>
  );
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      <WbCard as="div" className="overflow-hidden">
        <div className="grid min-h-14 content-center gap-2 border-b border-line px-panel py-3">
          <span className={cn(bone, "h-4 w-36")} />
          <span className={cn(bone, "h-3 w-80 max-w-full")} />
        </div>
        <div className="grid gap-px bg-line sm:grid-cols-2 xl:grid-cols-5">
          {[0, 1, 2, 3, 4].map((cell) => (
            <div className={cn("grid gap-4 bg-surface-1 p-panel", cell === 4 && "sm:max-xl:col-span-2")} key={cell}>
              <span className={cn(bone, "h-4 w-24")} />
              <span className={cn(bone, "h-7 w-12")} />
            </div>
          ))}
        </div>
      </WbCard>
      <div className="@container min-w-0">
        <div className="grid min-w-0 gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem]">{[list("patients"), list("doctors")]}</div>
      </div>
    </div>
  );
}
