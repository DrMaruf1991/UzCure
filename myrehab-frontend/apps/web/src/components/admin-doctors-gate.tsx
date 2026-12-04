"use client";

/**
 * The system administrator's doctors: licence verification and specialty
 * authority (USER-ADDENDUM 2026-09-17 ADD-SPEC-010, backend ddbc5f85).
 *
 * WHY THIS REPLACES THE READ-ONLY TABLE. /dashboard/admin-doctors was an
 * OperationsRouteGate preset listing pending and verified doctors with no action,
 * although POST /api/admin/doctors/verify has always existed (admin.py:1877). The
 * specialty decision moved from clinic administrators to the system
 * administrator: clinic endpoints now answer 403
 * SPECIALTY_CONFIRMED_BY_SYSTEM_ADMIN and PUT /api/admin/doctors/{id}/specialty
 * lands a confirmed specialty. This screen is where both decisions are made.
 *
 * SPECIALTY CHANGE REVIEW. A verified doctor who changes a confirmed specialty
 * waits for this administrator. The queue (GET /admin/doctors/specialty-reviews,
 * backend 5216c606) says who asked and for what, and the decision is
 * POST /admin/doctors/{id}/specialty/review; a refusal needs a reason. Until
 * that queue existed no review control was offered: approving a change you
 * cannot see is not a decision.
 *
 * LAYOUT (list page). The three figures; the review queue, a card of its own
 * because every row in it waits for a decision; then every doctor in one list
 * card — those waiting for verification first — narrowed by name or phone and
 * by verification, over the rows that already arrived. Every row stays on
 * screen: nothing is paged away.
 */

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { Pencil } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { fill, useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { adminPagesCopy } from "@/lib/admin-pages-copy";
import { useSpecialtyNames } from "@/lib/specialties";
import { useSession } from "@/components/uz/session";
import { AdminSkeleton, ListFooter, ListToolbar, NoticeRegion, TD_STACK, TH } from "@/components/admin-ui-parts";
import { Badge, Button } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { DatePicker, Field, Input, SearchInput, Select, Textarea } from "@/components/uz/ui/field";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { Modal } from "@/components/uz/ui/modal";
import { Table, TableFrame, Td, Th, Tr } from "@/components/uz/ui/table";
import { Tooltip } from "@/components/uz/ui/tooltip";
import { WbBody, WbCard, WbFacts, WbHeader } from "@/components/uz/workbench";

type AdminDoctor = {
  doctor_user_id: number;
  full_name: string | null;
  phone: string | null;
  is_verified: boolean;
  created_at: string | null;
  active_patients: number | null;
  specialty: string | null;
  subspecialties?: string[];
  specialty_status?: string | null;
  pending_specialty_change?: { specialty?: string | null; subspecialties?: string[] | null; requested_at?: string | null } | null;
};

type Lists = { pending: AdminDoctor[]; verified: AdminDoctor[]; reviews: AdminDoctor[]; pendingTotal: number; verifiedTotal: number; reviewsTotal: number };
type ViewState = "loading" | "signed-out" | "forbidden" | "ready" | "error";
type Task = { kind: "verify" | "specialty" | "review"; doctor: AdminDoctor };
type Verification = "all" | "pending" | "verified";
const dash = "—";
/* The decision buttons live in the modal footer and reach their form through
   the `form` attribute, so the pressed submitter still reaches the handler. */
const TASK_FORM_ID = "ad-doc-task-form";

/* Apostrophe forms and case do not decide whether "Xoʻjayev" matches "xo'jayev". */
const fold = (value: string | null | undefined) => (value ?? "").toLocaleLowerCase().replace(/[ʻʼ'‘’`]/g, "").trim();
const digits = (value: string | null | undefined) => (value ?? "").replace(/\D/g, "");

export function AdminDoctorsGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const words = adminPagesCopy[lang];
  const vocabulary = useSpecialtyNames();
  const [state, setState] = useState<ViewState>("loading");
  const [lists, setLists] = useState<Lists | null>(null);
  const [version, setVersion] = useState(0);
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  const [task, setTask] = useState<Task | null>(null);
  const [search, setSearch] = useState("");
  const [verification, setVerification] = useState<Verification>("all");
  const reload = useCallback(() => setVersion((value) => value + 1), []);

  useEffect(() => {
    let current = true;
    (async () => {
      if (session.status === "signed-out") { setState("signed-out"); return; }
      if (session.status !== "ready") return;
      const role = String(session.role ?? "");
      if (role !== "admin" && role !== "system_admin") { setState("forbidden"); return; }
      try {
        const [pending, verified, reviews] = await Promise.all([
          apiFetch("/admin/doctors/pending?limit=100"),
          apiFetch("/admin/doctors/verified?limit=100"),
          apiFetch("/admin/doctors/specialty-reviews?limit=100"),
        ]);
        if (!current) return;
        const all = [pending, verified, reviews];
        if (all.some((r) => r.status === 401)) { setState("signed-out"); return; }
        if (all.some((r) => r.status === 403)) { setState("forbidden"); return; }
        if (all.some((r) => !r.ok)) throw new Error("admin doctors");
        const [p, v, q] = (await Promise.all(all.map((r) => r.json()))) as { doctors?: AdminDoctor[]; total?: number }[];
        if (!current) return;
        const rows = (x: { doctors?: AdminDoctor[] }) => (Array.isArray(x.doctors) ? x.doctors : []);
        const total = (x: { total?: number }) => (typeof x.total === "number" ? x.total : 0);
        setLists({ pending: rows(p), verified: rows(v), reviews: rows(q), pendingTotal: total(p), verifiedTotal: total(v), reviewsTotal: total(q) });
        setState("ready");
      } catch {
        if (current) setState("error");
      }
    })();
    return () => { current = false; };
  }, [session.role, session.status, version]);

  /* Waiting for verification first: those rows carry the decision. */
  const doctors = useMemo(() => (lists ? [...lists.pending, ...lists.verified] : []), [lists]);
  const visible = useMemo(() => {
    const needle = fold(search);
    const phone = digits(search);
    return doctors.filter((doctor) => {
      if (verification === "pending" && doctor.is_verified) return false;
      if (verification === "verified" && !doctor.is_verified) return false;
      if (!needle) return true;
      return fold(doctor.full_name).includes(needle) || (phone.length >= 3 && digits(doctor.phone).includes(phone));
    });
  }, [doctors, search, verification]);

  function open(kind: Task["kind"], doctor: AdminDoctor) { setNotice(""); setTask({ kind, doctor }); }
  function close() { setTask(null); }

  async function post(path: string, body: unknown, method = "POST") {
    setSaving(true);
    setNotice("");
    try {
      return await apiFetch(path, { method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    } catch {
      setNotice(t("cdErrGeneric", "The action could not be completed."));
      return null;
    } finally {
      setSaving(false);
    }
  }

  async function verify(event: FormEvent<HTMLFormElement>) {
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
    if (approve && !licence) { setNotice(t("cdLicenceRequired", "A licence number is required to verify a doctor.")); return; }
    if (!approve && !note) { setNotice(t("cdNoteRequired", "A note is required when refusing verification.")); return; }
    const response = await post("/admin/doctors/verify", approve
      ? { doctor_user_id: task.doctor.doctor_user_id, approve: true, license_number: licence, ...(expiry ? { license_expires_at: expiry } : {}) }
      : { doctor_user_id: task.doctor.doctor_user_id, approve: false, note });
    if (!response) return;
    if (response.status === 422) { setNotice(t("cdErrValidation", "Check the highlighted field and try again.")); return; }
    if (!response.ok) { setNotice(t("cdErrGeneric", "The action could not be completed.")); return; }
    close();
    reload();
    setNotice(approve
      ? t("adDocVerified", "The doctor is verified. A specialty they declared is confirmed once their clinic membership and clinic are active.")
      : t("cdVerifyRefused", "Verification was refused. The doctor stays unverified."));
  }

  async function assign(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!task) return;
    const specialty = String(new FormData(event.currentTarget).get("specialty") ?? "");
    if (!specialty) return;
    const response = await post(`/admin/doctors/${task.doctor.doctor_user_id}/specialty`, { specialty }, "PUT");
    if (!response) return;
    if (response.status === 422) { setNotice(t("cdErrUnknownSpecialty", "The platform does not accept that specialty. Choose one from the list.")); return; }
    if (!response.ok) { setNotice(t("cdErrGeneric", "The action could not be completed.")); return; }
    const result = (await response.json()) as { specialty?: string | null; specialty_status?: string };
    close();
    reload();
    setNotice(t("adDocSpecialtySaved", "{name}: specialty set to {specialty} ({status}).")
      .replace("{name}", task.doctor.full_name || dash)
      .replace("{specialty}", vocabulary.label(result.specialty) ?? dash)
      .replace("{status}", statusText(result.specialty_status, t)));
  }

  async function review(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!task) return;
    const data = new FormData(event.currentTarget, (event.nativeEvent as SubmitEvent).submitter);
    const approve = data.get("decision") === "approve";
    const reason = String(data.get("reason") ?? "").trim();
    if (!approve && !reason) { setNotice(t("cdReasonRequired", "A reason is required when refusing a specialty change.")); return; }
    const response = await post(`/admin/doctors/${task.doctor.doctor_user_id}/specialty/review`, approve ? { approve: true } : { approve: false, reason });
    if (!response) return;
    if (response.status === 404) { close(); reload(); setNotice(t("cdErrReviewNotFound", "Nothing is waiting for review on this doctor. Reload the list.")); return; }
    if (!response.ok) { setNotice(t("cdErrGeneric", "The action could not be completed.")); return; }
    close();
    reload();
    setNotice(approve ? t("cdReviewApproved", "The specialty change was approved.") : t("cdReviewRefused", "The specialty change was refused."));
  }

  if (state === "loading") return <AdminSkeleton figures={3} label={t("docLoading", "Loading…")} />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState heading={t("accessRestrictedNotice", "This page is restricted.")} />;
  if (state === "error" || !lists) return <ErrorState heading={t("docError", "We could not load doctor verification.")} onRetry={reload} />;

  const specialtyCell = (doctor: AdminDoctor) =>
    vocabulary.status === "loading" ? "…" : vocabulary.label(doctor.specialty) ?? t("myhubSpecialtyNotRecorded", "Not recorded");

  const requested = (doctor: AdminDoctor) => {
    const change = doctor.pending_specialty_change;
    if (!change) return dash;
    if (vocabulary.status === "loading") return "…";
    const main = vocabulary.label(change.specialty) ?? dash;
    const subs = (change.subspecialties ?? []).map((key) => vocabulary.label(key)).filter(Boolean);
    return subs.length ? `${main} (${subs.join(", ")})` : main;
  };

  const filtered = Boolean(search.trim()) || verification !== "all";
  const capped = lists.pendingTotal > lists.pending.length || lists.verifiedTotal > lists.verified.length;
  const decisionButtons = <>
    <Button disabled={saving} onClick={close} variant="secondary">{t("umCancel", "Cancel")}</Button>
    <Button disabled={saving} form={TASK_FORM_ID} name="decision" type="submit" value="refuse" variant="secondary">{t("cdRefuse", "Refuse")}</Button>
    <Button disabled={saving} form={TASK_FORM_ID} name="decision" type="submit" value="approve" variant="primary">{saving ? t("umSaving", "Saving…") : t("cdApprove", "Approve")}</Button>
  </>;

  return <div className="flex min-w-0 flex-col gap-section">
    <StatStrip aria-label={t("docTitle", "Doctors")} className="sm:grid-cols-3">
      <StatCard label={t("docPendingTitle", "Pending verification")} value={formatNumber(lang, lists.pendingTotal)} />
      <StatCard label={t("docVerifiedTitle", "Verified doctors")} value={formatNumber(lang, lists.verifiedTotal)} />
      <StatCard label={t("adDocReviewsTitle", "Specialty changes to review")} value={formatNumber(lang, lists.reviewsTotal)} />
    </StatStrip>

    {/* `.admin-user-notice` is the live region the e2e flows read. */}
    <NoticeRegion dismissLabel={t("alertDismiss", "Dismiss")} notice={task ? "" : notice} onDismiss={() => setNotice("")} />

    <WbCard aria-labelledby="ad-doc-reviews">
      <WbHeader meta={lists.reviews.length ? formatNumber(lang, lists.reviewsTotal) : null} title={t("adDocReviewsTitle", "Specialty changes to review")} titleId="ad-doc-reviews" />
      <WbBody flush>
        {lists.reviews.length ? <TableFrame className="rounded-none border-0 shadow-none" label={t("adDocReviewsTitle", "Specialty changes to review")}>
          <Table stack>
            <thead><tr>
              <Th className={TH}>{t("docColName", "Doctor")}</Th>
              <Th className={TH}>{t("adDocCurrentSpecialty", "Current specialty")}</Th>
              <Th className={TH}>{t("mdtRequestedSpecialtyLabel", "Requested specialty")}</Th>
              <Th className={TH}>{t("adDocRequestedAt", "Requested")}</Th>
              <Th align="end" className={TH}><span className="sr-only">{t("umColActions", "Actions")}</span></Th>
            </tr></thead>
            <tbody>{lists.reviews.map((doctor) => <Tr key={doctor.doctor_user_id}>
              <Td className={TD_STACK} data-lead=""><span className="text-label-sm text-foreground">{doctor.full_name || dash}</span></Td>
              <Td className={TD_STACK} data-label={t("adDocCurrentSpecialty", "Current specialty")}><span>{specialtyCell(doctor)}</span></Td>
              <Td className={TD_STACK} data-label={t("mdtRequestedSpecialtyLabel", "Requested specialty")}><span className="text-foreground">{requested(doctor)}</span></Td>
              <Td className={`${TD_STACK} whitespace-nowrap tabular-nums`} data-label={t("adDocRequestedAt", "Requested")}><span>{day(doctor.pending_specialty_change?.requested_at, lang)}</span></Td>
              <Td align="end" className={TD_STACK} data-label={t("umColActions", "Actions")}><span><Button disabled={saving} onClick={() => open("review", doctor)} size="sm" variant="lighter">{t("cdActionReview", "Review change")}</Button></span></Td>
            </Tr>)}</tbody>
          </Table>
        </TableFrame> : <EmptyState size="inline" title={t("adDocNoReviews", "No doctor is waiting for a specialty change decision.")} />}
      </WbBody>
    </WbCard>

    <WbCard aria-labelledby="ad-doc-list">
      <WbHeader meta={doctors.length ? formatNumber(lang, doctors.length) : null} title={t("docTitle", "Doctors")} titleId="ad-doc-list" />
      {doctors.length ? <ListToolbar
        filters={<Select
          aria-label={words.verificationFilter}
          className="w-52"
          onValueChange={(value) => setVerification(value as Verification)}
          options={[
            { value: "all", label: words.allDoctors },
            { value: "pending", label: t("docPendingTitle", "Pending verification") },
            { value: "verified", label: t("docVerifiedTitle", "Verified doctors") },
          ]}
          size="sm"
          value={verification}
        />}
        role="search"
        search={<SearchInput aria-label={words.doctorSearch} onChange={(event) => setSearch(event.target.value)} placeholder={words.doctorSearch} value={search} />}
      /> : null}
      <WbBody flush>
        {!doctors.length
          ? <EmptyState description={t("adDocNoVerified", "No verified doctors yet.")} size="inline" title={t("docNoPending", "No doctors are waiting for verification.")} />
          : !visible.length
            ? filtered
              ? <EmptyState onClearFilters={() => { setSearch(""); setVerification("all"); }} size="inline" variant="no-results" />
              : <EmptyState size="inline" />
            : <TableFrame className="rounded-none border-0 shadow-none" labelledBy="ad-doc-list">
              <Table caption={t("docTitle", "Doctors")} stack>
                <thead><tr>
                  <Th className={TH}>{t("docColName", "Doctor")}</Th>
                  <Th className={TH}>{t("docColSpecialty", "Specialty")}</Th>
                  <Th align="end" className={TH}>{t("docColPatients", "Patients")}</Th>
                  <Th className={TH}>{t("docColRegistered", "Registered")}</Th>
                  <Th className={TH}>{t("adminColStatus", "Status")}</Th>
                  <Th align="end" className={TH}><span className="sr-only">{t("umColActions", "Actions")}</span></Th>
                </tr></thead>
                <tbody>{visible.map((doctor) => <Tr data-verified={doctor.is_verified ? "true" : "false"} key={doctor.doctor_user_id}>
                  {/* The phone sits under the name: the row keeps its two
                      decisions on one line at 1440px instead of wrapping them. */}
                  <Td className={TD_STACK} data-lead="">
                    <span className="flex min-w-0 flex-col gap-0.5">
                      <span className="text-label-sm text-foreground">{doctor.full_name || dash}</span>
                      <span className="text-paragraph-xs whitespace-nowrap text-muted-foreground tabular-nums">{doctor.phone || dash}</span>
                    </span>
                  </Td>
                  <Td className={TD_STACK} data-label={t("docColSpecialty", "Specialty")}><span>{specialtyCell(doctor)}</span></Td>
                  <Td align="end" className={TD_STACK} data-label={t("docColPatients", "Patients")}><span>{typeof doctor.active_patients === "number" ? formatNumber(lang, doctor.active_patients) : dash}</span></Td>
                  <Td className={`${TD_STACK} whitespace-nowrap tabular-nums`} data-label={t("docColRegistered", "Registered")}><span>{day(doctor.created_at, lang)}</span></Td>
                  <Td className={TD_STACK} data-label={t("adminColStatus", "Status")}><span>{doctor.is_verified
                    ? <Badge dot tone="success">{t("adminStatusVerified", "Verified")}</Badge>
                    : <Badge dot tone="warning">{t("adminStatusPending", "Pending")}</Badge>}</span></Td>
                  <Td align="end" className={TD_STACK} data-label={t("umColActions", "Actions")}>
                    <span className="flex justify-end gap-2 whitespace-nowrap max-md:flex-wrap max-md:justify-start">
                      {doctor.is_verified ? null : <Button disabled={saving} onClick={() => open("verify", doctor)} size="sm" variant="lighter">{t("cdActionVerify", "Verify")}</Button>}
                      {/* Below 1536px the specialty action is its pencil (the words stay
                          its accessible name and its tooltip), so the verification
                          decision and the row keep one line. */}
                      <Tooltip content={t("adDocSetSpecialty", "Set specialty")}>
                        <Button className="max-2xl:w-10 max-2xl:px-0" disabled={saving} onClick={() => open("specialty", doctor)} size="sm" variant="secondary">
                          <Pencil aria-hidden="true" className="size-4" />
                          <span className="max-2xl:sr-only">{t("adDocSetSpecialty", "Set specialty")}</span>
                        </Button>
                      </Tooltip>
                    </span>
                  </Td>
                </Tr>)}</tbody>
              </Table>
            </TableFrame>}
      </WbBody>
      {doctors.length ? <ListFooter note={capped ? t("opsShowingFirst", "Showing the first 100 records. Narrow the view or contact the administrator for the complete list.") : null}>
        <p className="text-paragraph-sm text-muted-foreground tabular-nums">{fill(words.shownOf, { shown: formatNumber(lang, visible.length), total: formatNumber(lang, doctors.length) })}</p>
      </ListFooter> : null}
    </WbCard>

    {/* One dialog, three decisions. The scrim does not dismiss it: each form
        can already hold a licence number, a note or a reason. */}
    <Modal
      description={task?.doctor.full_name || task?.doctor.phone}
      dismissOnBackdrop={false}
      footer={task?.kind === "specialty" ? <>
        <Button disabled={saving} onClick={close} variant="secondary">{t("umCancel", "Cancel")}</Button>
        <Button disabled={saving || vocabulary.status !== "ready"} form={TASK_FORM_ID} type="submit" variant="primary">{saving ? t("umSaving", "Saving…") : t("cdSpecialtySave", "Save specialty")}</Button>
      </> : task ? decisionButtons : null}
      onClose={() => setTask(null)}
      open={task !== null}
      size="md"
      title={task?.kind === "verify" ? t("cdVerifyTitle", "Verify this doctor") : task?.kind === "review" ? t("cdReviewTitle", "A specialty change is waiting") : t("adDocSpecialtyTitle", "Set this doctor's specialty")}
      titleId="ad-doc-task"
    >
      {task?.kind === "verify" ? <form className="grid gap-4" id={TASK_FORM_ID} key={`v-${task.doctor.doctor_user_id}`} onSubmit={verify}>
        <p className="text-paragraph-sm text-muted-foreground">{t("cdVerifyNote", "Verification records the licence you checked. Until it is done, no patient can be assigned to this doctor.")}</p>
        <div className="grid gap-4 sm:grid-cols-2">
          <Field label={t("docColLicence", "Licence")}>{(p) => <Input maxLength={64} name="license_number" type="text" {...p} />}</Field>
          <Field label={t("cdLicenceExpiry", "Licence expires")}>{(p) => <DatePicker name="license_expires_at" {...p} />}</Field>
        </div>
        <Field label={t("cdNote", "Note")}>{(p) => <Textarea maxLength={1000} name="note" rows={3} {...p} />}</Field>
        {notice ? <Alert role="alert" size="xsmall" status="error">{notice}</Alert> : null}
      </form> : null}
      {task?.kind === "review" ? <form className="grid gap-4" id={TASK_FORM_ID} key={`r-${task.doctor.doctor_user_id}`} onSubmit={review}>
        <WbFacts
          columns={2}
          items={[
            { key: "current", label: t("adDocCurrentSpecialty", "Current specialty"), value: specialtyCell(task.doctor) },
            { key: "requested", label: t("mdtRequestedSpecialtyLabel", "Requested specialty"), value: requested(task.doctor) },
          ]}
        />
        <p className="text-paragraph-sm text-muted-foreground">{t("cdReviewNote", "This doctor asked to change their own specialty. The decision applies at every clinic they work in.")}</p>
        <Field label={t("cdReason", "Reason")}>{(p) => <Textarea maxLength={200} name="reason" rows={3} {...p} />}</Field>
        {notice ? <Alert role="alert" size="xsmall" status="error">{notice}</Alert> : null}
      </form> : null}
      {task?.kind === "specialty" ? <form className="grid gap-4" id={TASK_FORM_ID} key={`s-${task.doctor.doctor_user_id}`} onSubmit={assign}>
        <WbFacts columns={1} items={[{ key: "current", label: t("adDocCurrentSpecialty", "Current specialty"), value: specialtyCell(task.doctor) }]} />
        <Field label={t("docColSpecialty", "Specialty")}>
          {(p) => (
            <Select defaultValue={task.doctor.specialty ?? ""} name="specialty" required {...p}>
              <option disabled value="">{t("cdSpecialtyChoose", "Choose a specialty")}</option>
              {vocabulary.keys.map((key) => <option key={key} value={key}>{vocabulary.label(key)}</option>)}
            </Select>
          )}
        </Field>
        <p className="text-paragraph-sm text-muted-foreground">{t("adDocSpecialtyNote", "The specialty you set is confirmed at once. The doctor's MyHub follows it from their next page load.")}</p>
        {vocabulary.status === "failed" ? <Alert role="alert" size="xsmall" status="warning">{t("adDocVocabularyFailed", "The list of specialties could not be loaded, so no specialty can be set right now.")}</Alert> : null}
        {notice ? <Alert role="alert" size="xsmall" status="error">{notice}</Alert> : null}
      </form> : null}
    </Modal>
  </div>;
}

function statusText(value: string | undefined, t: (key: string, fallback: string) => string): string {
  switch (value) {
    case "verified": return t("specialtyStatusVerified", "Confirmed");
    case "pending": return t("specialtyStatusPending", "Awaiting review");
    default: return t("specialtyStatusUnconfirmed", "Not declared");
  }
}

function day(value: unknown, lang: LanguageCode): string {
  if (typeof value !== "string") return dash;
  return formatDateTime(lang, value, { day: "numeric", month: "short", year: "numeric" }) || dash;
}
