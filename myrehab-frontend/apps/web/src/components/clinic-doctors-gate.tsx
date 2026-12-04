"use client";

/**
 * What a clinic administrator actually does with their doctors.
 *
 * WHY THIS REPLACES A TABLE. /dashboard/clinic-doctors listed doctors and
 * offered no action at all, so every task the role exists for — enrol a doctor,
 * hand them their sign-in details, set their specialty, check their licence,
 * reissue a lost password — had to happen somewhere outside this product. The
 * backend note of 11 September 2026 defines all five as endpoints of this
 * clinic's own scope; this is the screen that reaches them.
 *
 * THE ORDER MATTERS AND THE SCREEN TEACHES IT. A doctor created here starts
 * UNVERIFIED, and an unverified doctor cannot take patients (422
 * CANNOT_ASSIGN_UNVERIFIED). Verification is a separate decision from joining,
 * and it records a licence number. So "Verify" stands in the row of every
 * unverified doctor rather than being buried, and the figures say who is still
 * waiting. The quieter actions (specialty, password, removal) sit in the row's
 * menu.
 *
 * CREDENTIALS ARE SHOWN ONCE. The backend stores only a hash and cannot show a
 * temporary password again. The dialog that reveals one therefore says so, has
 * to be dismissed deliberately, and offers a copy button — the realistic
 * alternative is an administrator reading a 14-character password off a screen
 * onto paper.
 *
 * EVERY REFUSAL IS A SENTENCE, NOT A STATUS. §3.4 refuses five different ways,
 * each with its own remedy: accept the invitation, approve the join request,
 * ask the system administrator. Branching on error.code turns each into the
 * instruction that resolves it.
 *
 * Layout (the workspace list grammar): the figures strip, then one card —
 * header with the count and "Add a doctor", a search and filter strip, the
 * table, the range and pager. Search, filter and paging work on the roster the
 * page already read; nothing new is requested.
 */

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { KeyRound, MoreHorizontal, Stethoscope, UserMinus, UserPlus } from "lucide-react";

import { apiErrorCode, apiFetch } from "@/lib/api";
import { clinicAdminErrorMessage } from "@/lib/clinic-admin-errors";
import { clinicUiCopy } from "@/lib/clinic-ui-copy";
import { fill, useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { useSpecialtyNames } from "@/lib/specialties";
import { cn } from "@/lib/utils";
import { IssuedCredentialsDialog, type IssuedCredentials } from "@/components/issued-credentials-dialog";
import { Avatar, Badge, Button } from "@/components/uz/primitives";
import { useSession } from "@/components/uz/session";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { SegmentedControl } from "@/components/uz/ui/choice";
import { DatePicker, Field, Input, SearchInput, Select, Textarea } from "@/components/uz/ui/field";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { DropdownItem, DropdownMenu, DropdownSeparator } from "@/components/uz/ui/menu";
import { Modal } from "@/components/uz/ui/modal";
import { WbBody, WbCard, WbFacts, WbHeader } from "@/components/uz/workbench";
import { CTBL, ClinicListSkeleton, ListFooter, ListToolbar, NoticeRegion, usePaged } from "@/components/clinic-admin-parts";

type Doctor = {
  id: number;
  user_id: number;
  full_name: string | null;
  phone: string | null;
  specialty: string | null;
  has_pending_specialty_change: boolean | null;
  is_verified: boolean;
  patient_count: number | null;
  active_plans_count: number | null;
};

/**
 * What GET /clinic/doctors/{user_id} adds over the list.
 *
 * `specialty_status` and `pending_specialty_change` are NOT in the roster
 * payload — the backend note puts them on the detail endpoint — so a "Specialty
 * status" column on the list could only ever have rendered a dash. It is read
 * here instead, on the one doctor the administrator is deciding about, which is
 * also the only way the review dialog can say WHICH specialty was asked for.
 * Approving a change you cannot see is not a decision.
 */
type DoctorDetail = {
  specialty_status?: string | null;
  pending_specialty_change?: { specialty?: string | null; requested_at?: string | null } | null;
  license_number?: string | null;
  license_expires_at?: string | null;
};

type ViewState = "loading" | "signed-out" | "forbidden" | "ready" | "error";
type Task = "specialty" | "verify" | "reset" | "remove";
type Filter = "all" | "unverified" | "change";

const dash = "—";
const PAGE_SIZE = 25;

export function ClinicDoctorsGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const copy = clinicUiCopy[lang];
  const [state, setState] = useState<ViewState>("loading");
  const [doctors, setDoctors] = useState<Doctor[]>([]);
  const [version, setVersion] = useState(0);
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");

  /* Specialty names come from the backend vocabulary (lib/specialties). A
     clinic administrator reads a doctor's specialty and its status; since
     ADD-SPEC-010 (backend ddbc5f85) only the system administrator sets or
     reviews it, and the clinic endpoints answer 403. */
  const vocabulary = useSpecialtyNames();

  const [adding, setAdding] = useState(false);
  const [task, setTask] = useState<{ kind: Task; doctor: Doctor } | null>(null);
  const [detail, setDetail] = useState<DoctorDetail | null>(null);
  const [credentials, setCredentials] = useState<IssuedCredentials | null>(null);

  const reload = useCallback(() => setVersion((value) => value + 1), []);

  /* Section 7 refuses nine different ways and each has its own remedy. The
     mapping is shared with the patient screen, which provokes the same codes
     — see lib/clinic-admin-errors. */
  const messageForCode = useCallback((code: string | null) => clinicAdminErrorMessage(code, t), [t]);

  useEffect(() => {
    let current = true;
    async function load() {
      if (session.status === "signed-out") { setState("signed-out"); return; }
      if (session.status !== "ready") return;
      if (session.role !== "clinic_admin") { setState("forbidden"); return; }
      try {
        const response = await apiFetch("/clinic/doctors");
        if (!current) return;
        if (response.status === 401) { setState("signed-out"); return; }
        if (response.status === 403) { setState("forbidden"); return; }
        if (!response.ok) throw new Error("clinic doctors");
        const payload = (await response.json()) as { doctors?: Doctor[] };
        if (!current) return;
        setDoctors(Array.isArray(payload.doctors) ? payload.doctors : []);
        setState("ready");
      } catch {
        if (current) setState("error");
      }
    }
    void load();
    return () => { current = false; };
  }, [session.role, session.status, version]);

  /* Read on demand, for one doctor, rather than N+1 requests behind a roster. */
  useEffect(() => {
    if (!task) return;
    let current = true;
    (async () => {
      try {
        const response = await apiFetch(`/clinic/doctors/${task.doctor.user_id}`);
        if (!current || !response.ok) return;
        setDetail((await response.json()) as DoctorDetail);
      } catch {
        /* The dialog still works without it; nothing here is load-bearing. */
      }
    })();
    return () => { current = false; };
  }, [task]);

  const visible = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return doctors.filter((doctor) => {
      if (filter === "unverified" && doctor.is_verified) return false;
      if (filter === "change" && !doctor.has_pending_specialty_change) return false;
      if (!needle) return true;
      return `${doctor.full_name ?? ""} ${doctor.phone ?? ""}`.toLocaleLowerCase().includes(needle);
    });
  }, [doctors, filter, query]);
  const paged = usePaged(visible, PAGE_SIZE);

  /* The add and task dialogs are kit Modals driven by `adding` / `task`;
     IssuedCredentialsDialog opens itself from `credentials`. */

  /* One place that opens a row task, so the previous doctor's detail can never
     be left on screen under the next doctor's name. */
  function openTask(kind: Task, doctor: Doctor) {
    setNotice("");
    setDetail(null);
    setTask({ kind, doctor });
  }

  function closeAll() {
    setAdding(false);
    setTask(null);
    setDetail(null);
  }

  /** Reveal issued credentials, and only then refresh the roster behind them. */
  function reveal(next: IssuedCredentials) {
    setCredentials(next);
    closeAll();
    reload();
  }

  async function send(path: string, body: unknown, method = "POST"): Promise<Response | null> {
    setSaving(true);
    setNotice("");
    try {
      return await apiFetch(path, {
        method,
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
    } catch {
      setNotice(t("cdErrGeneric", "The action could not be completed."));
      return null;
    } finally {
      setSaving(false);
    }
  }

  async function refuse(response: Response) {
    setNotice(messageForCode(await apiErrorCode(response)));
  }

  async function createDoctor(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const specialty = String(data.get("specialty") ?? "");
    const response = await send("/clinic/doctors", {
      full_name: String(data.get("full_name") ?? "").trim(),
      phone: String(data.get("phone") ?? "").trim(),
      ...(specialty ? { specialty } : {}),
    });
    if (!response) return;
    if (!response.ok) { await refuse(response); return; }
    const created = (await response.json()) as IssuedCredentials & { action?: string };
    /* A doctor who already had an account is only INVITED: no password is
       issued, and saying "here are their sign-in details" would be a lie. */
    if (created.temporary_password) reveal(created);
    else {
      closeAll();
      reload();
      setNotice(t("cdInvited", "This doctor already had an account, so they were invited to your clinic instead. They keep their existing password."));
    }
  }

  async function decideVerification(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!task) return;
    /* The decision is the submit button that was pressed. `new FormData(form)`
       does not include the submitter, so without it "Approve" was read as a
       refusal and answered "A note is required when refusing verification." */
    const data = new FormData(event.currentTarget, (event.nativeEvent as SubmitEvent).submitter);
    const approve = data.get("decision") === "approve";
    const licence = String(data.get("license_number") ?? "").trim();
    const expiry = String(data.get("license_expires_at") ?? "");
    const note = String(data.get("note") ?? "").trim();
    /* §6.2 and §6.3: approving with no licence, or rejecting with no note, is a
       422. Saying so here costs the administrator one round trip less. */
    if (approve && !licence) { setNotice(t("cdLicenceRequired", "A licence number is required to verify a doctor.")); return; }
    if (!approve && !note) { setNotice(t("cdNoteRequired", "A note is required when refusing verification.")); return; }
    const response = await send(`/clinic/doctors/${task.doctor.user_id}/verify`, approve
      ? { approve: true, license_number: licence, ...(expiry ? { license_expires_at: expiry } : {}) }
      : { approve: false, note });
    if (!response) return;
    if (!response.ok) { await refuse(response); return; }
    closeAll();
    reload();
    setNotice(approve
      ? t("cdVerified", "The doctor is verified and can now take patients.")
      : t("cdVerifyRefused", "Verification was refused. The doctor stays unverified."));
  }

  async function resetPassword() {
    if (!task) return;
    const response = await send(`/clinic/doctors/${task.doctor.user_id}/reset-password`, {});
    if (!response) return;
    if (!response.ok) { await refuse(response); return; }
    const issued = (await response.json()) as IssuedCredentials;
    reveal({ ...issued, full_name: issued.full_name ?? task.doctor.full_name });
  }

  /* Ending a membership is the revocation half of the administrator's
     authority (DELETE /clinic/doctors/{id}, clinic_admin.py:1260). It closes the
     doctor's active patient assignments in this clinic, so the dialog names how
     many before the click, and the notice reports how many the server closed. */
  async function removeDoctor() {
    if (!task) return;
    setSaving(true);
    setNotice("");
    try {
      const response = await apiFetch(`/clinic/doctors/${task.doctor.user_id}`, { method: "DELETE" });
      if (!response.ok) { await refuse(response); return; }
      const result = (await response.json()) as { closed_assignments?: number };
      closeAll();
      reload();
      setNotice(t("cdRemoved", "The doctor was removed from this clinic. Patient assignments closed: {count}.")
        .replace("{count}", String(typeof result.closed_assignments === "number" ? result.closed_assignments : 0)));
    } catch {
      setNotice(t("cdErrGeneric", "The action could not be completed."));
    } finally {
      setSaving(false);
    }
  }

  const specialtyOf = (doctor: Doctor) => vocabulary.status === "loading" ? "…" : vocabulary.label(doctor.specialty) ?? dash;
  const statusOf = (value: string | null | undefined) => {
    switch (value) {
      case "verified": return t("specialtyStatusVerified", "Confirmed");
      case "pending": return t("specialtyStatusPending", "Awaiting review");
      case "unconfirmed": return t("specialtyStatusUnconfirmed", "Not declared");
      default: return dash;
    }
  };

  if (state === "loading") return <ClinicListSkeleton label={t("clinicLoading", "Loading…")} />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState heading={t("accessRestrictedNotice", "This page is restricted.")} />;
  if (state === "error") return <ErrorState heading={t("roleModuleErrorTitle", "We could not load this page.")} onRetry={reload} />;

  const unverified = doctors.filter((doctor) => !doctor.is_verified).length;
  const awaitingReview = doctors.filter((doctor) => doctor.has_pending_specialty_change).length;

  const taskTitle = task?.kind === "specialty" ? t("clinicColSpecialty", "Specialty")
    : task?.kind === "verify" ? t("cdVerifyTitle", "Verify this doctor")
      : task?.kind === "remove" ? t("cdRemoveTitle", "Remove this doctor from the clinic?")
        : t("cdResetTitle", "Reset this doctor's password?");

  /* The verify decision is the submit button that was pressed, so its two
     submit buttons stay associated with the form through `form=`. */
  const taskFooter = task?.kind === "specialty" ? (
    <Button variant="primary" onClick={closeAll}>{t("confirmGoBack", "Go back")}</Button>
  ) : task?.kind === "verify" ? (
    <>
      <Button variant="secondary" disabled={saving} onClick={closeAll}>{t("umCancel", "Cancel")}</Button>
      <Button variant="danger-outline" disabled={saving} form="cd-verify-form" name="decision" type="submit" value="refuse">{t("cdRefuse", "Refuse")}</Button>
      <Button variant="primary" disabled={saving} form="cd-verify-form" name="decision" type="submit" value="approve">{saving ? t("umSaving", "Saving…") : t("cdApprove", "Approve")}</Button>
    </>
  ) : task?.kind === "reset" ? (
    <>
      <Button variant="secondary" disabled={saving} onClick={closeAll}>{t("umCancel", "Cancel")}</Button>
      <Button variant="primary" disabled={saving} onClick={() => void resetPassword()}>{saving ? t("umSaving", "Saving…") : t("cdActionReset", "Reset password")}</Button>
    </>
  ) : task?.kind === "remove" ? (
    <>
      <Button variant="secondary" disabled={saving} onClick={closeAll}>{t("umCancel", "Cancel")}</Button>
      <Button variant="danger" disabled={saving} onClick={() => void removeDoctor()}>{saving ? t("umSaving", "Saving…") : t("cdActionRemove", "Remove from clinic")}</Button>
    </>
  ) : null;

  const dialogError = notice ? <Alert status="error" size="xsmall" role="alert">{notice}</Alert> : null;
  /* One row of actions: the decision the page teaches (Verify) in the row,
     the rest in its menu. Drawn as the last table column, or at the end of
     the name line while the table is stacked — never both at once. */
  const rowActions = (doctor: Doctor, name: string) => (
    <div className="flex flex-nowrap items-center justify-end gap-2">
      {doctor.is_verified ? null : (
        <Button variant="outline" size="sm" disabled={saving} onClick={() => openTask("verify", doctor)}>{t("cdActionVerify", "Verify")}</Button>
      )}
      <DropdownMenu
        trigger={
          <Button aria-label={fill(copy.rowActions, { name })} className="size-10" disabled={saving} size="icon" variant="ghost">
            <MoreHorizontal aria-hidden="true" className="size-5" />
          </Button>
        }
      >
        <DropdownItem icon={<Stethoscope />} onClick={() => openTask("specialty", doctor)}>{t("clinicColSpecialty", "Specialty")}</DropdownItem>
        <DropdownItem icon={<KeyRound />} onClick={() => openTask("reset", doctor)}>{t("cdActionReset", "Reset password")}</DropdownItem>
        <DropdownSeparator />
        <DropdownItem icon={<UserMinus />} onClick={() => openTask("remove", doctor)} tone="danger">{t("cdActionRemove", "Remove from clinic")}</DropdownItem>
      </DropdownMenu>
    </div>
  );
  const col = {
    doctor: t("docColName", "Doctor"),
    specialty: t("clinicColSpecialty", "Specialty"),
    change: t("clinicColSpecialtyReview", "Change requested"),
    verified: t("clinicColVerified", "Verified"),
    patients: t("clinicColPatients", "Patients"),
    actions: t("umColActions", "Actions"),
  };

  return (
    <div className="grid min-w-0 gap-section">
      <StatStrip aria-label={t("clinicStatsLabel", "Clinic statistics")} className="sm:grid-cols-3">
        <StatCard label={t("clinicStatDoctors", "Doctors")} source="clinic/doctors.length" value={doctors.length} />
        <StatCard label={t("clinicStatUnverified", "Unverified doctors")} source="clinic/doctors[].is_verified" value={unverified} />
        <StatCard label={t("clinicColSpecialtyReview", "Change requested")} source="clinic/doctors[].has_pending_specialty_change" value={awaitingReview} />
      </StatStrip>

      <WbCard aria-labelledby="cd-list-title">
        <WbHeader
          /* The title block keeps 18rem (or the row) so "Add a doctor" wraps
             under the description on a phone instead of squeezing it. */
          className="[&>div:first-child]:min-w-[min(100%,18rem)]"
          title={t("clinicDoctorsTitle", "Doctors")}
          titleId="cd-list-title"
          meta={<span className="tabular-nums">{doctors.length}</span>}
          description={t("cdDesc", "Every doctor in this clinic. A doctor you add here starts unverified and cannot take patients until you verify their licence.")}
          actions={
            <Button variant="primary" onClick={() => { setNotice(""); setAdding(true); }}>
              <UserPlus aria-hidden="true" className="size-5" />
              {t("cdAddDoctor", "Add a doctor")}
            </Button>
          }
        />
        <ListToolbar
          search={<SearchInput aria-label={copy.doctorSearch} onChange={(event) => setQuery(event.target.value)} placeholder={copy.doctorSearch} value={query} />}
          filters={
            <SegmentedControl<Filter>
              label={copy.filterLabel}
              onChange={setFilter}
              options={[
                { value: "all", label: copy.filterAll },
                { value: "unverified", label: copy.filterUnverified },
                { value: "change", label: t("clinicColSpecialtyReview", "Change requested") },
              ]}
              value={filter}
            />
          }
        />
        {/* `.admin-user-notice` is the live region the clinic e2e specs read
            (admin-operations-truth, clinic-membership-lifecycle). */}
        <NoticeRegion className="border-b border-line px-panel py-3" notice={notice} />
        <WbBody className={CTBL.wrap} flush>
          {paged.pageRows.length ? (
            <table className={CTBL.table} role="table">
              <caption className="sr-only">{t("clinicDoctorsTitle", "Doctors")}</caption>
              <thead className={CTBL.head} role="rowgroup">
                <tr role="row">
                  <th className={CTBL.th} role="columnheader" scope="col">{col.doctor}</th>
                  <th className={CTBL.th} role="columnheader" scope="col">{col.specialty}</th>
                  <th className={CTBL.th} role="columnheader" scope="col">{col.change}</th>
                  <th className={CTBL.th} role="columnheader" scope="col">{col.verified}</th>
                  <th className={cn(CTBL.th, "text-right")} role="columnheader" scope="col">{col.patients}</th>
                  <th className={cn(CTBL.th, "text-right")} role="columnheader" scope="col">{col.actions}</th>
                </tr>
              </thead>
              <tbody className={CTBL.body} role="rowgroup">
                {paged.pageRows.map((doctor) => {
                  const name = doctor.full_name || t("commonNotProvided", "Not provided");
                  return (
                    <tr className={CTBL.row} key={doctor.user_id} role="row">
                      <td className={cn(CTBL.td, CTBL.lead)} role="cell">
                        <div className="flex min-w-0 items-center gap-3">
                          <Avatar className="size-8" name={doctor.full_name || "?"} />
                          <div className="grid min-w-0 flex-1 gap-0.5">
                            <span className="text-label-sm text-foreground" translate="no">{name}</span>
                            <span className="text-paragraph-xs whitespace-nowrap text-muted-foreground tabular-nums" translate="no">{doctor.phone || t("commonNotProvided", "Not provided")}</span>
                          </div>
                          <div className={CTBL.actionsStacked}>{rowActions(doctor, name)}</div>
                        </div>
                      </td>
                      <td className={CTBL.td} data-label={col.specialty} role="cell">{specialtyOf(doctor)}</td>
                      <td className={CTBL.td} data-label={col.change} role="cell">
                        {doctor.has_pending_specialty_change ? <Badge dot tone="violet">{t("clinicColSpecialtyReview", "Change requested")}</Badge> : <span className="text-muted-foreground">{dash}</span>}
                      </td>
                      <td className={CTBL.td} data-label={col.verified} role="cell">
                        {doctor.is_verified
                          ? <Badge dot tone="success">{t("commonYes", "Yes")}</Badge>
                          : <Badge dot tone="warning">{t("commonNo", "No")}</Badge>}
                      </td>
                      <td className={cn(CTBL.td, CTBL.end)} data-label={col.patients} role="cell">{typeof doctor.patient_count === "number" ? doctor.patient_count : dash}</td>
                      <td className={cn(CTBL.td, CTBL.actionsTable)} role="cell">{rowActions(doctor, name)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          ) : doctors.length ? (
            <EmptyState onClearFilters={() => { setQuery(""); setFilter("all"); }} size="inline" variant="no-results" />
          ) : (
            <EmptyState
              description={t("clinicNoRecordsDesc", "The live service is connected. Records will appear after they are added through the clinic workflow.")}
              size="inline"
              title={t("clinicNoDoctors", "No doctors yet")}
            />
          )}
        </WbBody>
        {paged.total ? (
          <ListFooter from={paged.from} label={copy.doctorPages} onPageChange={paged.setPage} page={paged.page} to={paged.to} total={paged.total} totalPages={paged.totalPages} />
        ) : null}
      </WbCard>

      {/* ---------------------------------------------------------- add --- */}
      <Modal
        open={adding}
        onClose={() => setAdding(false)}
        title={t("cdAddTitle", "Add a doctor to this clinic")}
        titleId="cd-add-title"
        dismissOnBackdrop={false}
        size="md"
        footer={
          <>
            <Button variant="secondary" disabled={saving} onClick={closeAll}>{t("umCancel", "Cancel")}</Button>
            <Button variant="primary" disabled={saving} form="cd-add-form" type="submit">{saving ? t("umSaving", "Saving…") : t("cdCreate", "Create doctor")}</Button>
          </>
        }
      >
        <form className="grid gap-4" id="cd-add-form" onSubmit={createDoctor}>
          <Field label={t("composerRegFullName", "Full name")} required>
            {(field) => <Input maxLength={100} minLength={2} name="full_name" type="text" {...field} />}
          </Field>
          <Field label={t("adminColPhone", "Phone")} required>
            {(field) => <Input inputMode="tel" maxLength={20} minLength={9} name="phone" placeholder="+998 90 123 45 67" type="tel" {...field} />}
          </Field>
          <Field label={t("cdSpecialtyOptional", "Specialty (optional)")}>
            {(field) => (
              <Select defaultValue="" name="specialty" searchable {...field}>
                <option value="">{t("cdSpecialtyLater", "Set it later")}</option>
                {vocabulary.keys.map((key) => <option key={key} value={key}>{vocabulary.label(key)}</option>)}
              </Select>
            )}
          </Field>
          <p className="text-paragraph-xs text-muted-foreground">{t("cdAddNote", "A sign-in password is issued once, on this screen. An SMS setup link is sent as well.")}</p>
          {dialogError}
        </form>
      </Modal>

      {/* --------------------------------------------------- row tasks --- */}
      <Modal
        open={task !== null}
        onClose={() => { setTask(null); setDetail(null); }}
        title={taskTitle}
        titleId="cd-task-title"
        description={task?.doctor.full_name || task?.doctor.phone}
        dismissOnBackdrop={task?.kind !== "verify"}
        size={task?.kind === "verify" ? "md" : "sm"}
        footer={taskFooter}
      >
        <div className="grid gap-4">
          {task && task.kind === "specialty" ? (
            <WbFacts
              columns={1}
              items={[
                { key: "current", label: t("clinicColSpecialty", "Specialty"), value: specialtyOf(task.doctor) },
                { key: "status", label: t("clinicColSpecialtyStatus", "Specialty status"), value: statusOf(detail?.specialty_status) },
                detail?.pending_specialty_change ? { key: "requested", label: t("mdtRequestedSpecialtyLabel", "Requested specialty"), value: vocabulary.label(detail.pending_specialty_change.specialty) ?? dash } : null,
                detail?.pending_specialty_change ? { key: "registered", label: t("docColRegistered", "Registered"), value: requestedAt(detail.pending_specialty_change.requested_at, lang) } : null,
              ]}
            />
          ) : null}

          {task?.kind === "verify" ? (
            <form className="grid gap-4" id="cd-verify-form" onSubmit={decideVerification}>
              <p className="text-paragraph-sm text-muted-foreground">{t("cdVerifyNote", "Verification records the licence you checked. Until it is done, no patient can be assigned to this doctor.")}</p>
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label={t("docColLicence", "Licence")}>
                  {(field) => <Input key={`lic-${task?.doctor.user_id}-${detail?.license_number ?? ""}`} defaultValue={detail?.license_number ?? ""} maxLength={64} name="license_number" type="text" {...field} />}
                </Field>
                <Field label={t("cdLicenceExpiry", "Licence expires")}>
                  {(field) => <DatePicker name="license_expires_at" {...field} />}
                </Field>
              </div>
              <Field label={t("cdNote", "Note")}>
                {(field) => <Textarea maxLength={1000} name="note" rows={3} {...field} />}
              </Field>
              {dialogError}
            </form>
          ) : null}

          {task?.kind === "specialty" ? (
            <Alert status="information">{t("cdSpecialtyBySystemAdmin", "Specialties are set and confirmed by the system administrator. A change the doctor requested is reviewed there too; this clinic sees the result.")}</Alert>
          ) : null}

          {task?.kind === "reset" ? (
            <>
              <p className="text-paragraph-sm text-foreground">{t("cdResetBody", "Every session this doctor has open is signed out at once. No SMS is sent — you hand the new password over yourself.")}</p>
              {dialogError}
            </>
          ) : null}
          {task?.kind === "remove" ? (
            <>
              <p className="text-paragraph-sm text-foreground">
                {t("cdRemoveBody", "They leave this clinic at once. Their active patient assignments here are closed ({count}), and those patients need another doctor. Their account is not deleted and your clinic can invite them again.")
                  .replace("{count}", String(typeof task.doctor.patient_count === "number" ? task.doctor.patient_count : 0))}
              </p>
              {dialogError}
            </>
          ) : null}
        </div>
      </Modal>

      <IssuedCredentialsDialog
        credentials={credentials}
        onDismiss={() => setCredentials(null)}
        title={t("cdCredsTitle", "Sign-in details for this doctor")}
      />
    </div>
  );
}

function requestedAt(value: unknown, lang: LanguageCode): string {
  if (typeof value !== "string") return dash;
  return formatDateTime(lang, value, { day: "numeric", month: "short", year: "numeric" }) || dash;
}
