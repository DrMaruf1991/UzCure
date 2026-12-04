"use client";

/**
 * Who is responsible for each patient in this clinic.
 *
 * WHY THIS REPLACES A TABLE. /dashboard/clinic-patients listed patients and the
 * doctor beside each name, including the ones with no doctor at all, and gave
 * the administrator no way to change that. Assigning a patient is the clinic
 * administrator's central act; the roster could only report the absence of it.
 *
 * ONLY VERIFIED DOCTORS ARE OFFERED. The backend refuses an unverified doctor
 * outright (422 CANNOT_ASSIGN_UNVERIFIED, backend note 2026-09-11 §5). Listing
 * them and then failing would teach the administrator that the product is
 * unreliable; leaving them out silently would teach them a colleague does not
 * exist. So the picker carries verified doctors and the screen says, once, why
 * the others are missing and where to fix it. The 422 is still handled: a
 * doctor's verification can be withdrawn between this page loading and the
 * button being pressed.
 *
 * UNASSIGNING IS CONFIRMED, NOT INSTANT. It takes a doctor's access to a
 * clinical record away on their next request. That is not something to do on a
 * mis-click in a table row, so it lives in the row's menu behind a dialog.
 *
 * Layout (the workspace list grammar): the figures strip, then one card —
 * header with the count, a search and filter strip, the verified-doctor rule
 * as one callout, the table, the range and pager. Search, filter and paging
 * work on the rows the page already read; nothing new is requested.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { MoreHorizontal, Stethoscope, UserMinus } from "lucide-react";

import { apiErrorCode, apiFetch } from "@/lib/api";
import { clinicAdminErrorMessage } from "@/lib/clinic-admin-errors";
import { clinicUiCopy } from "@/lib/clinic-ui-copy";
import { fill, useLanguage } from "@/lib/i18n";
import { useSpecialtyNames } from "@/lib/specialties";
import { cn } from "@/lib/utils";
import { Badge, Button } from "@/components/uz/primitives";
import { useSession } from "@/components/uz/session";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { SegmentedControl } from "@/components/uz/ui/choice";
import { SearchInput, Select } from "@/components/uz/ui/field";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { DropdownItem, DropdownMenu } from "@/components/uz/ui/menu";
import { Modal } from "@/components/uz/ui/modal";
import { WbBody, WbCard, WbHeader } from "@/components/uz/workbench";
import { CTBL, ClinicListSkeleton, ListFooter, ListToolbar, NoticeRegion, usePaged } from "@/components/clinic-admin-parts";

type Patient = {
  id: number;
  full_name: string | null;
  diagnosis: string | null;
  assigned_doctor_id: number | null;
  assigned_doctor_name: string | null;
  has_active_plan: boolean | null;
};

type Doctor = {
  user_id: number;
  full_name: string | null;
  specialty: string | null;
  is_verified: boolean;
};

type ViewState = "loading" | "signed-out" | "forbidden" | "ready" | "error";
type Filter = "all" | "unassigned" | "assigned";

const dash = "—";
const PAGE_SIZE = 25;

export function ClinicPatientsGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const copy = clinicUiCopy[lang];
  const specialties = useSpecialtyNames();
  const [state, setState] = useState<ViewState>("loading");
  const [patients, setPatients] = useState<Patient[]>([]);
  const [doctors, setDoctors] = useState<Doctor[]>([]);
  const [version, setVersion] = useState(0);
  const [notice, setNotice] = useState("");
  const [noticeFailed, setNoticeFailed] = useState(false);
  const [saving, setSaving] = useState(false);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  /** The doctor each row's picker is currently showing, before it is applied. */
  const [choice, setChoice] = useState<Record<number, string>>({});
  const [unassigning, setUnassigning] = useState<Patient | null>(null);

  const reload = useCallback(() => setVersion((value) => value + 1), []);

  useEffect(() => {
    let current = true;
    async function load() {
      if (session.status === "signed-out") { setState("signed-out"); return; }
      if (session.status !== "ready") return;
      if (session.role !== "clinic_admin") { setState("forbidden"); return; }
      try {
        const [patientsResponse, doctorsResponse] = await Promise.all([
          apiFetch("/clinic/patients?per_page=100"),
          apiFetch("/clinic/doctors"),
        ]);
        if (!current) return;
        if ([patientsResponse, doctorsResponse].some((r) => r.status === 401)) { setState("signed-out"); return; }
        if ([patientsResponse, doctorsResponse].some((r) => r.status === 403)) { setState("forbidden"); return; }
        if ([patientsResponse, doctorsResponse].some((r) => !r.ok)) throw new Error("clinic patients");
        const patientsBody = (await patientsResponse.json()) as { patients?: Patient[] };
        const doctorsBody = (await doctorsResponse.json()) as { doctors?: Doctor[] };
        if (!current) return;
        setPatients(Array.isArray(patientsBody.patients) ? patientsBody.patients : []);
        setDoctors(Array.isArray(doctorsBody.doctors) ? doctorsBody.doctors : []);
        setState("ready");
      } catch {
        if (current) setState("error");
      }
    }
    void load();
    return () => { current = false; };
  }, [session.role, session.status, version]);

  const visible = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return patients.filter((patient) => {
      if (filter === "unassigned" && patient.assigned_doctor_id != null) return false;
      if (filter === "assigned" && patient.assigned_doctor_id == null) return false;
      if (!needle) return true;
      return `${patient.full_name ?? ""} ${patient.diagnosis ?? ""}`.toLocaleLowerCase().includes(needle);
    });
  }, [filter, patients, query]);
  const paged = usePaged(visible, PAGE_SIZE);

  async function mutate(path: string, body: unknown, success: string) {
    setSaving(true);
    setNotice("");
    try {
      const response = await apiFetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!response.ok) {
        setNoticeFailed(true);
        setNotice(clinicAdminErrorMessage(await apiErrorCode(response), t));
        return false;
      }
      setNoticeFailed(false);
      setNotice(success);
      reload();
      return true;
    } catch {
      setNoticeFailed(true);
      setNotice(t("cdErrGeneric", "The action could not be completed."));
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function assign(patient: Patient) {
    const selected = choice[patient.id];
    if (!selected) return;
    /* The archived clinic-admin application sent the doctor's USER id under the
       name `doctor_id`, and the patient's `assigned_doctor_id` is that same
       value — which is why the picker below is keyed on user_id. */
    await mutate(
      `/clinic/patients/${patient.id}/assign`,
      { doctor_id: Number(selected) },
      t("cpAssigned", "The patient was assigned."),
    );
  }

  async function unassign() {
    if (!unassigning) return;
    const done = await mutate(
      `/clinic/patients/${unassigning.id}/unassign`,
      { reason: "unassigned_by_clinic_admin" },
      t("cpUnassigned", "The patient was unassigned. The doctor loses access to the record on their next request."),
    );
    if (done) setUnassigning(null);
  }

  if (state === "loading") return <ClinicListSkeleton label={t("clinicLoading", "Loading…")} />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState heading={t("accessRestrictedNotice", "This page is restricted.")} />;
  if (state === "error") return <ErrorState heading={t("roleModuleErrorTitle", "We could not load this page.")} onRetry={reload} />;

  const assignable = doctors.filter((doctor) => doctor.is_verified);
  const unassigned = patients.filter((patient) => patient.assigned_doctor_id == null).length;

  const doctorOptions = assignable.map((doctor) => ({
    value: String(doctor.user_id),
    label: doctor.full_name || `#${doctor.user_id}`,
    description: specialties.label(doctor.specialty) ?? undefined,
    text: doctor.full_name || `#${doctor.user_id}`,
  }));
  const col = {
    patient: t("cgSelectPatient", "Patient"),
    doctor: t("clinicColDoctor", "Assigned doctor"),
    plan: copy.colPlan,
    assignment: copy.colAssignment,
  };

  return (
    <div className="grid min-w-0 gap-section">
      <StatStrip aria-label={t("clinicStatsLabel", "Clinic statistics")} className="sm:grid-cols-3">
        <StatCard label={t("clinicStatPatients", "Patients")} source="clinic/patients.length" value={patients.length} />
        <StatCard hint={copy.unassignedHint} label={t("clinicUnassigned", "Unassigned")} source="clinic/patients[].assigned_doctor_id" value={unassigned} />
        <StatCard hint={copy.verifiedDoctorsHint} label={t("clinicStatDoctors", "Doctors")} source="clinic/doctors[].is_verified" value={assignable.length} />
      </StatStrip>

      <WbCard aria-labelledby="cp-list-title">
        <WbHeader
          title={t("clinicPatientsTitle", "Patients")}
          titleId="cp-list-title"
          meta={<span className="tabular-nums">{patients.length}</span>}
          description={t("cpDesc", "Every patient in this clinic and the doctor responsible for them. Only a verified doctor can be given a patient.")}
        />
        <ListToolbar
          search={<SearchInput aria-label={copy.patientSearch} onChange={(event) => setQuery(event.target.value)} placeholder={copy.patientSearch} value={query} />}
          filters={
            <SegmentedControl<Filter>
              label={copy.filterLabel}
              onChange={setFilter}
              options={[
                { value: "all", label: copy.filterAll },
                { value: "unassigned", label: t("clinicUnassigned", "Unassigned") },
                { value: "assigned", label: copy.filterAssigned },
              ]}
              value={filter}
            />
          }
        />
        {/* Said once, where it explains an empty picker, rather than per row. */}
        <div className="border-b border-line px-panel py-3">
          {assignable.length
            ? <Alert status="information" role="status">{t("cpOnlyVerified", "Only verified doctors appear in the list. Verify a doctor on the Doctors page to make them available here.")}</Alert>
            : <Alert status="warning" role="alert">{t("cpNoVerifiedDoctors", "No doctor in this clinic is verified yet, so no patient can be assigned. Verify a doctor on the Doctors page first.")}</Alert>}
        </div>
        <NoticeRegion className="border-b border-line px-panel py-3" notice={unassigning ? "" : notice} status={noticeFailed ? "error" : "success"} />
        <WbBody className={CTBL.wrap} flush>
          {paged.pageRows.length ? (
            <table className={CTBL.table} role="table">
              <caption className="sr-only">{t("clinicPatientsTitle", "Patients")}</caption>
              <thead className={CTBL.head} role="rowgroup">
                <tr role="row">
                  <th className={CTBL.th} role="columnheader" scope="col">{col.patient}</th>
                  <th className={CTBL.th} role="columnheader" scope="col">{col.doctor}</th>
                  <th className={CTBL.th} role="columnheader" scope="col">{col.plan}</th>
                  <th className={CTBL.th} role="columnheader" scope="col">{col.assignment}</th>
                </tr>
              </thead>
              <tbody className={CTBL.body} role="rowgroup">
                {paged.pageRows.map((patient) => {
                  const assigned = patient.assigned_doctor_id != null;
                  const selectId = `cp-doctor-${patient.id}`;
                  const name = patient.full_name || `#${patient.id}`;
                  const picked = choice[patient.id] ?? (assigned ? String(patient.assigned_doctor_id) : "");
                  return (
                    <tr className={CTBL.row} key={patient.id} role="row">
                      <td className={cn(CTBL.td, CTBL.lead, "@4xl/tbl:max-w-80")} role="cell">
                        <div className="grid min-w-0 gap-0.5">
                          <span className="text-label-sm text-foreground" translate="no">{name}</span>
                          <span className="truncate text-paragraph-xs text-muted-foreground" title={patient.diagnosis || undefined}>{patient.diagnosis || dash}</span>
                        </div>
                      </td>
                      <td className={CTBL.td} data-label={col.doctor} role="cell">
                        {patient.assigned_doctor_name ? (
                          <span className="flex min-w-0 items-center gap-2">
                            <Stethoscope aria-hidden="true" className="size-4 shrink-0 text-soft-foreground" />
                            <span translate="no">{patient.assigned_doctor_name}</span>
                          </span>
                        ) : (
                          <Badge dot tone="warning">{t("clinicUnassigned", "Unassigned")}</Badge>
                        )}
                      </td>
                      <td className={CTBL.td} data-label={col.plan} role="cell">
                        {patient.has_active_plan == null ? (
                          <span className="text-muted-foreground">{dash}</span>
                        ) : (
                          <Badge dot tone={patient.has_active_plan ? "success" : "neutral"}>
                            {patient.has_active_plan ? t("clinicPlanActive", "Plan active") : t("clinicNoActivePlan", "No active plan")}
                          </Badge>
                        )}
                      </td>
                      <td className={cn(CTBL.td, "col-span-full @lg/tbl:col-span-2 @4xl/tbl:col-auto @4xl/tbl:w-px")} data-label={col.assignment} role="cell">
                        <div className="flex min-w-0 items-center gap-2">
                          {/* The label names the patient: a bare "Choose doctor" repeated
                              down a column tells a screen-reader user nothing about which
                              row they are in. */}
                          <label className="sr-only" htmlFor={selectId}>{`${t("clinicChooseDoctor", "Choose doctor")}: ${name}`}</label>
                          <div className="min-w-0 flex-1 @4xl/tbl:w-56 @4xl/tbl:flex-none">
                            <Select
                              disabled={saving || !assignable.length}
                              id={selectId}
                              onValueChange={(value) => setChoice((current) => ({ ...current, [patient.id]: value }))}
                              options={doctorOptions}
                              placeholder={t("clinicChooseDoctor", "Choose doctor")}
                              searchable={doctorOptions.length > 8}
                              value={picked}
                            />
                          </div>
                          <Button
                            className="min-w-28"
                            variant="secondary"
                            size="sm"
                            disabled={saving || !assignable.length || !choice[patient.id] || choice[patient.id] === String(patient.assigned_doctor_id ?? "")}
                            onClick={() => void assign(patient)}
                          >{assigned ? t("clinicReassign", "Change") : t("clinicAssign", "Assign")}</Button>
                          {/* Unassigning is confirmed in a dialog, so it waits in the row's menu. */}
                          {assigned ? (
                            <DropdownMenu
                              trigger={
                                <Button aria-label={fill(copy.rowActions, { name })} className="size-10" disabled={saving} size="icon" variant="ghost">
                                  <MoreHorizontal aria-hidden="true" className="size-5" />
                                </Button>
                              }
                            >
                              <DropdownItem icon={<UserMinus />} onClick={() => { setNotice(""); setUnassigning(patient); }} tone="danger">{t("clinicUnassign", "Unassign")}</DropdownItem>
                            </DropdownMenu>
                          ) : (
                            <span aria-hidden="true" className="size-10 shrink-0" />
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : patients.length ? (
            <EmptyState onClearFilters={() => { setQuery(""); setFilter("all"); }} size="inline" variant="no-results" />
          ) : (
            <EmptyState
              description={t("clinicNoRecordsDesc", "The live service is connected. Records will appear after they are added through the clinic workflow.")}
              size="inline"
              title={t("clinicNoPatients", "No patients yet")}
            />
          )}
        </WbBody>
        {paged.total ? (
          <ListFooter from={paged.from} label={copy.patientPages} onPageChange={paged.setPage} page={paged.page} to={paged.to} total={paged.total} totalPages={paged.totalPages} />
        ) : null}
      </WbCard>

      <Modal
        open={unassigning !== null}
        onClose={() => setUnassigning(null)}
        title={t("cpUnassignTitle", "Unassign this patient?")}
        titleId="cp-unassign-title"
        description={unassigning?.full_name || (unassigning ? `#${unassigning.id}` : "")}
        footer={
          <>
            <Button variant="secondary" disabled={saving} onClick={() => setUnassigning(null)}>{t("umCancel", "Cancel")}</Button>
            <Button data-autofocus="" variant="danger" disabled={saving} onClick={() => void unassign()}>{saving ? t("umSaving", "Saving…") : t("clinicUnassign", "Unassign")}</Button>
          </>
        }
      >
        <div className="grid gap-4">
          <p className="text-paragraph-sm text-foreground">{t("cpUnassignBody", "The doctor loses access to this patient's record on their next request. The patient stays in the clinic and can be assigned to someone else.")}</p>
          {notice ? <Alert status="error" size="xsmall" role="alert">{notice}</Alert> : null}
        </div>
      </Modal>
    </div>
  );
}
