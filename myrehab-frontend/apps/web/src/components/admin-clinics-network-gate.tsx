"use client";

/**
 * The system administrator's clinic network: every organization, its scoped
 * configuration, and the non-clinical details the administrator maintains.
 *
 * WHY THIS REPLACES THE READ-ONLY TABLE. /dashboard/admin-clinics-network was an
 * OperationsRouteGate preset: a list with no way to open a clinic or change it,
 * although POST /api/admin/clinics, PUT /api/admin/clinics/{id} and
 * GET /api/admin/clinics/{id} have always existed (clinics.py:224, :328, :262)
 * and each mutation writes the governed audit trail (record_admin_action). A new
 * clinic could only be created with database access.
 *
 * DELIBERATELY NOT HERE. Activating or deactivating a clinic (`is_active`),
 * capacity and plan tier change who can work and what is billed; they are left
 * to a separately approved control. Nothing on this screen reads a patient
 * record: the detail endpoint returns the organization and its clinic
 * administrators only.
 *
 * THE "DOCTORS" COLUMN COUNTED CLINIC ADMINISTRATORS. `doctor_count` counted
 * every active membership row (admin.py:541), and clinic administrators hold
 * rows there too: Default Clinic reported 6 while its own statistics reported
 * 5. Backend 209d9eb3 counts active doctor accounts only and adds
 * `clinic_admin_count`, so the two figures are shown side by side.
 *
 * A clinic opens in a side drawer (its detail is read only when it is opened);
 * the search and status filter narrow the list that already arrived.
 */

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { ArrowRight, Building2, ChevronRight, Pencil, Plus } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { fill, useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { adminPagesCopy } from "@/lib/admin-pages-copy";
import { useSession } from "@/components/uz/session";
import { AdminSkeleton, ListFooter, ListToolbar, NoticeRegion, TD_STACK, TH } from "@/components/admin-ui-parts";
import { Avatar, Badge, Button, LinkButton } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, LoadingState, SignedOutState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { Field, Input, SearchInput, Select } from "@/components/uz/ui/field";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { Drawer, Modal } from "@/components/uz/ui/modal";
import { Table, TableFrame, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbFacts, WbHeader, WbList, WbListRow } from "@/components/uz/workbench";

type ClinicRow = {
  clinic_id: number;
  name: string | null;
  city: string | null;
  doctor_count: number | null;
  clinic_admin_count?: number | null;
  patient_count: number | null;
  is_active: boolean | null;
};

type NetworkPayload = {
  summary?: { total_clinics?: number; active_clinics?: number };
  clinics?: ClinicRow[];
};

type ClinicDetail = {
  clinic: {
    id: number;
    name: string | null;
    slug: string | null;
    address: string | null;
    city: string | null;
    country: string | null;
    phone: string | null;
    email: string | null;
    license_number: string | null;
    max_patients: number | null;
    max_doctors: number | null;
    is_active: boolean | null;
    plan_tier: string | null;
    created_at: string | null;
    updated_at: string | null;
  };
  clinic_admins: { id: number; full_name: string | null; phone: string | null; is_active: boolean | null }[];
};

type ViewState = "loading" | "signed-out" | "forbidden" | "ready" | "error";
type StatusFilter = "all" | "active" | "inactive";
const dash = "—";
const EDITABLE = ["name", "city", "address", "phone", "email"] as const;
const EDIT_FORM_ID = "acn-edit-form";
const ADD_FORM_ID = "acn-add-form";

/* Apostrophe forms and case do not decide whether "Qoʻqon" matches "qo'qon". */
const fold = (value: string | null | undefined) => (value ?? "").toLocaleLowerCase().replace(/[ʻʼ'‘’`]/g, "").trim();

export function AdminClinicsNetworkGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const words = adminPagesCopy[lang];
  const [state, setState] = useState<ViewState>("loading");
  const [payload, setPayload] = useState<NetworkPayload | null>(null);
  const [version, setVersion] = useState(0);
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  const [openId, setOpenId] = useState<number | null>(null);
  const [detail, setDetail] = useState<ClinicDetail | null>(null);
  const [detailFailed, setDetailFailed] = useState(false);
  const [editing, setEditing] = useState<ClinicDetail["clinic"] | null>(null);
  const [adding, setAdding] = useState(false);
  const [search, setSearch] = useState("");
  const [status, setStatus] = useState<StatusFilter>("all");

  const reload = useCallback(() => setVersion((value) => value + 1), []);

  useEffect(() => {
    let current = true;
    (async () => {
      if (session.status === "signed-out") { setState("signed-out"); return; }
      if (session.status !== "ready") return;
      const role = String(session.role ?? "");
      if (role !== "admin" && role !== "system_admin") { setState("forbidden"); return; }
      try {
        const response = await apiFetch("/admin/clinics/network?limit=200");
        if (!current) return;
        if (response.status === 401) { setState("signed-out"); return; }
        if (response.status === 403) { setState("forbidden"); return; }
        if (!response.ok) throw new Error(String(response.status));
        const next = (await response.json()) as NetworkPayload;
        if (current) { setPayload(next); setState("ready"); }
      } catch {
        if (current) setState("error");
      }
    })();
    return () => { current = false; };
  }, [session.role, session.status, version]);

  /* One clinic's configuration, read when it is opened — never N requests behind the list. */
  useEffect(() => {
    if (openId === null) return;
    let current = true;
    (async () => {
      try {
        const response = await apiFetch(`/admin/clinics/${openId}`);
        if (!response.ok) throw new Error(String(response.status));
        const next = (await response.json()) as ClinicDetail;
        if (current) { setDetail(next); setDetailFailed(false); }
      } catch {
        if (current) setDetailFailed(true);
      }
    })();
    return () => { current = false; };
  }, [openId, version]);

  const clinics = useMemo(() => (Array.isArray(payload?.clinics) ? payload.clinics : []), [payload]);
  const visible = useMemo(() => {
    const needle = fold(search);
    return clinics.filter((clinic) => {
      if (status === "active" && clinic.is_active !== true) return false;
      if (status === "inactive" && clinic.is_active !== false) return false;
      return !needle || fold(clinic.name).includes(needle) || fold(clinic.city).includes(needle);
    });
  }, [clinics, search, status]);

  function toggle(id: number) {
    setNotice("");
    setDetail(null);
    setDetailFailed(false);
    setOpenId((value) => (value === id ? null : id));
  }

  function closeDrawer() {
    setOpenId(null);
    setDetail(null);
    setDetailFailed(false);
  }

  function closeDialogs() {
    setEditing(null);
    setAdding(false);
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!editing) return;
    const data = new FormData(event.currentTarget);
    /* Only what changed is sent, so an edit cannot silently rewrite a field the
       administrator did not touch (PUT uses exclude_unset, clinics.py:340). */
    const patch: Record<string, string | null> = {};
    for (const field of EDITABLE) {
      const next = String(data.get(field) ?? "").trim();
      const before = (editing[field] ?? "") as string;
      if (next !== before) patch[field] = field === "name" ? next : next || null;
    }
    if (!Object.keys(patch).length) { closeDialogs(); return; }
    if ("name" in patch && !patch.name) { setNotice(t("acnNameRequired", "A clinic needs a name.")); return; }
    setSaving(true);
    setNotice("");
    try {
      const response = await apiFetch(`/admin/clinics/${editing.id}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(patch),
      });
      if (response.status === 404) { setNotice(t("acnGone", "This clinic no longer exists. The list has been refreshed.")); closeDialogs(); reload(); return; }
      if (!response.ok) { setNotice(t("cdErrGeneric", "The action could not be completed.")); return; }
      closeDialogs();
      reload();
      setNotice(t("acnSaved", "The clinic's details were saved. Only this clinic changed."));
    } catch {
      setNotice(t("cdErrGeneric", "The action could not be completed."));
    } finally {
      setSaving(false);
    }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const body: Record<string, string> = {};
    for (const field of ["name", "slug", "city", "address", "phone", "email"]) {
      const value = String(data.get(field) ?? "").trim();
      if (value) body[field] = value;
    }
    setSaving(true);
    setNotice("");
    try {
      const response = await apiFetch("/admin/clinics", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (response.status === 409) { setNotice(t("acnSlugTaken", "Another clinic already uses this web address name. Choose a different one.")); return; }
      if (response.status === 422) { setNotice(t("cdErrValidation", "Check the highlighted field and try again.")); return; }
      if (!response.ok) { setNotice(t("cdErrGeneric", "The action could not be completed.")); return; }
      const created = (await response.json()) as { clinic_id?: number };
      closeDialogs();
      reload();
      if (typeof created.clinic_id === "number") { setDetail(null); setDetailFailed(false); setOpenId(created.clinic_id); }
      setNotice(t("acnCreated", "The clinic was created. It has no administrator yet: add one on the Clinic admins page."));
    } catch {
      setNotice(t("cdErrGeneric", "The action could not be completed."));
    } finally {
      setSaving(false);
    }
  }

  if (state === "loading") return <AdminSkeleton figures={2} label={t("adminClinicsLoading", "Loading clinics…")} />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState heading={t("accessRestrictedNotice", "This page is restricted.")} />;
  if (state === "error" || !payload) return <ErrorState heading={t("adminClinicsError", "We could not load clinic network.")} onRetry={reload} />;

  const figure = (value: unknown) => (typeof value === "number" ? formatNumber(lang, value) : null);
  const cellCount = (value: unknown) => (typeof value === "number" ? formatNumber(lang, value) : dash);
  const openRow = openId === null ? null : clinics.find((clinic) => clinic.clinic_id === openId) ?? null;
  const filtered = Boolean(search.trim()) || status !== "all";
  const addButton = <Button onClick={() => { setNotice(""); setAdding(true); }} size="sm" variant="primary">
    <Plus aria-hidden="true" className="size-4" />
    {t("acnAdd", "Add a clinic")}
  </Button>;
  /* `.admin-user-notice` is the live region the e2e flows read. It follows
     the reader: inside the open clinic's drawer, otherwise above the list;
     a failed save is said in the open dialog instead. */
  const dialogOpen = editing !== null || adding;
  const statusBadge = (value: boolean | null | undefined) => value === true
    ? <Badge dot tone="success">{t("umStatusActive", "Active")}</Badge>
    : value === false ? <Badge dot tone="neutral">{t("adminActiveNo", "Inactive")}</Badge> : null;

  return <div className="flex min-w-0 flex-col gap-section">
    <StatStrip aria-label={t("adminClinicsNetworkTitle", "Clinics")} className="sm:grid-cols-2">
      <StatCard label={t("adminClinicsNetworkTitle", "Clinics")} source="summary.total_clinics" value={figure(payload.summary?.total_clinics)} />
      <StatCard label={t("acnActiveClinics", "Active clinics")} source="summary.active_clinics" value={figure(payload.summary?.active_clinics)} />
    </StatStrip>

    {openId === null ? <NoticeRegion dismissLabel={t("alertDismiss", "Dismiss")} notice={dialogOpen ? "" : notice} onDismiss={() => setNotice("")} /> : null}

    <WbCard aria-labelledby="acn-list-title">
      <WbHeader
        actions={addButton}
        description={t("adminClinicsNetworkDesc", "All clinics on the platform, with their doctors, patients, and status.")}
        meta={clinics.length ? formatNumber(lang, clinics.length) : null}
        title={t("adminClinicsNetworkTitle", "Clinics")}
        titleId="acn-list-title"
      />
      {clinics.length ? <ListToolbar
        filters={<Select
          aria-label={words.statusFilter}
          className="w-44"
          onValueChange={(value) => setStatus(value as StatusFilter)}
          options={[
            { value: "all", label: t("umFilterAllStatuses", "All statuses") },
            { value: "active", label: t("umStatusActive", "Active") },
            { value: "inactive", label: t("adminActiveNo", "Inactive") },
          ]}
          size="sm"
          value={status}
        />}
        role="search"
        search={<SearchInput aria-label={words.clinicSearch} onChange={(event) => setSearch(event.target.value)} placeholder={words.clinicSearch} value={search} />}
      /> : null}

      <WbBody flush>
        {!clinics.length
          ? <EmptyState action={addButton} icon={<Building2 />} size="inline" title={t("adminClinicsEmpty", "No clinics are registered yet.")} />
          : !visible.length
            ? <EmptyState onClearFilters={() => { setSearch(""); setStatus("all"); }} size="inline" variant={filtered ? "no-results" : "empty"} />
            : <TableFrame className="rounded-none border-0 shadow-none" labelledBy="acn-list-title">
              <Table caption={t("adminClinicsNetworkTitle", "Clinics")} stack>
                <thead><tr>
                  <Th className={`${TH} min-w-48`}>{t("adminColName", "Name")}</Th>
                  <Th align="end" className={`${TH} whitespace-normal`}>{t("adminColDoctors", "Doctors")}</Th>
                  <Th align="end" className={`${TH} whitespace-normal`}>{t("adminClinicAdminsTitle", "Clinic admins")}</Th>
                  <Th align="end" className={`${TH} whitespace-normal`}>{t("acnColActivePatients", "Enrolled patients")}</Th>
                  <Th className={TH}>{t("adminColStatus", "Status")}</Th>
                  <Th align="end" className={TH}><span className="sr-only">{t("umColActions", "Actions")}</span></Th>
                </tr></thead>
                <tbody>{visible.map((clinic) => {
                  const open = openId === clinic.clinic_id;
                  return <Tr className={open ? "cursor-pointer bg-weak" : "cursor-pointer"} key={clinic.clinic_id} onClick={() => { if (!open) toggle(clinic.clinic_id); }}>
                    <Td className={TD_STACK} data-lead="">
                      <span className="flex min-w-0 flex-col gap-0.5">
                        <span className="text-label-sm break-words text-foreground">{clinic.name || dash}</span>
                        <span className="text-paragraph-xs text-muted-foreground">{clinic.city || dash}</span>
                      </span>
                    </Td>
                    <Td align="end" className={TD_STACK} data-label={t("adminColDoctors", "Doctors")}><span>{cellCount(clinic.doctor_count)}</span></Td>
                    <Td align="end" className={TD_STACK} data-label={t("adminClinicAdminsTitle", "Clinic admins")}><span>{cellCount(clinic.clinic_admin_count)}</span></Td>
                    <Td align="end" className={TD_STACK} data-label={t("acnColActivePatients", "Enrolled patients")}><span>{cellCount(clinic.patient_count)}</span></Td>
                    <Td className={TD_STACK} data-label={t("adminColStatus", "Status")}><span>{statusBadge(clinic.is_active) ?? dash}</span></Td>
                    <Td align="end" className={TD_STACK} data-label={t("umColActions", "Actions")}>
                      <span>
                        <Button
                          aria-controls={`clinic-${clinic.clinic_id}`}
                          aria-expanded={open}
                          className="-mr-3 text-primary max-md:-ml-3 md:max-xl:w-10 md:max-xl:px-0"
                          onClick={(event) => { event.stopPropagation(); toggle(clinic.clinic_id); }}
                          size="sm"
                          title={t("adAuditDetails", "Details")}
                          variant="ghost"
                        >
                          <span className="md:max-xl:sr-only">{t("adAuditDetails", "Details")}</span>
                          <ChevronRight aria-hidden="true" className="size-4" />
                        </Button>
                      </span>
                    </Td>
                  </Tr>;
                })}</tbody>
              </Table>
            </TableFrame>}
      </WbBody>
      {clinics.length ? <ListFooter>
        <p className="text-paragraph-sm text-muted-foreground tabular-nums">{fill(words.shownOf, { shown: formatNumber(lang, visible.length), total: formatNumber(lang, clinics.length) })}</p>
      </ListFooter> : null}
    </WbCard>

    <Drawer
      description={<span className="flex flex-wrap items-center gap-2">
        {(detail?.clinic.id === openId ? detail?.clinic.city : openRow?.city) || dash}
        {statusBadge(openRow?.is_active)}
      </span>}
      onClose={closeDrawer}
      open={openId !== null}
      title={(detail?.clinic.id === openId ? detail?.clinic.name : openRow?.name) || t("adAuditDetails", "Details")}
    >
      {openId !== null ? <div className="flex flex-col gap-section" id={`clinic-${openId}`}>
        <NoticeRegion dismissLabel={t("alertDismiss", "Dismiss")} notice={dialogOpen ? "" : notice} onDismiss={() => setNotice("")} />
        {detailFailed ? <Alert role="alert" size="xsmall" status="error">{t("acnDetailFailed", "This clinic's details could not be loaded. Nothing was changed.")}</Alert>
          : !detail || detail.clinic.id !== openId ? <LoadingState inline label={t("adminClinicsLoading", "Loading clinics…")} localized rows={3} />
            : <ClinicDetailView detail={detail} lang={lang} onEdit={() => { setNotice(""); setEditing(detail.clinic); }} t={t} />}
      </div> : null}
    </Drawer>

    {/* The scrim does not dismiss a form that may already hold typed input. */}
    <Modal
      description={editing?.name}
      dismissOnBackdrop={false}
      footer={<>
        <Button disabled={saving} onClick={closeDialogs} variant="secondary">{t("umCancel", "Cancel")}</Button>
        <Button disabled={saving || !editing} form={EDIT_FORM_ID} type="submit" variant="primary">{saving ? t("umSaving", "Saving…") : t("acnSave", "Save details")}</Button>
      </>}
      onClose={() => setEditing(null)}
      open={editing !== null}
      size="md"
      title={t("acnEditTitle", "Edit clinic details")}
      titleId="acn-edit-title"
    >
      {editing ? <form className="grid gap-4 sm:grid-cols-2" id={EDIT_FORM_ID} key={editing.id} onSubmit={save}>
        <Field className="sm:col-span-2" label={t("adminColName", "Name")} required>{(p) => <Input defaultValue={editing.name ?? ""} maxLength={200} name="name" type="text" {...p} />}</Field>
        <Field label={t("adminColCity", "City")}>{(p) => <Input defaultValue={editing.city ?? ""} maxLength={100} name="city" type="text" {...p} />}</Field>
        <Field label={t("adminColPhone", "Phone")}>{(p) => <Input defaultValue={editing.phone ?? ""} inputMode="tel" maxLength={20} name="phone" type="tel" {...p} />}</Field>
        <Field className="sm:col-span-2" label={t("acnAddress", "Address")}>{(p) => <Input defaultValue={editing.address ?? ""} maxLength={300} name="address" type="text" {...p} />}</Field>
        <Field className="sm:col-span-2" label={t("acnEmail", "Email")}>{(p) => <Input defaultValue={editing.email ?? ""} maxLength={200} name="email" type="email" {...p} />}</Field>
        <p className="text-paragraph-sm text-muted-foreground sm:col-span-2">{t("acnEditNote", "Only this clinic changes. Patients, plans and staff are not affected, and the change is recorded in the administrative audit trail.")}</p>
        {notice ? <Alert className="sm:col-span-2" role="alert" size="xsmall" status="error">{notice}</Alert> : null}
      </form> : null}
    </Modal>

    <Modal
      dismissOnBackdrop={false}
      footer={<>
        <Button disabled={saving} onClick={closeDialogs} variant="secondary">{t("umCancel", "Cancel")}</Button>
        <Button disabled={saving} form={ADD_FORM_ID} type="submit" variant="primary">{saving ? t("umSaving", "Saving…") : t("acnCreate", "Create clinic")}</Button>
      </>}
      onClose={() => setAdding(false)}
      open={adding}
      size="md"
      title={t("acnAddTitle", "Add a clinic")}
      titleId="acn-add-title"
    >
      <form className="grid gap-4 sm:grid-cols-2" id={ADD_FORM_ID} onSubmit={create}>
        <Field className="sm:col-span-2" label={t("adminColName", "Name")} required>{(p) => <Input maxLength={200} name="name" type="text" {...p} />}</Field>
        <Field className="sm:col-span-2" hint={t("acnSlugHint", "Lowercase Latin letters, digits and hyphens, for example tashkent-city-3")} label={t("acnSlug", "Web address name")} required>
          {(p) => <Input maxLength={60} name="slug" pattern="[a-z0-9]+(-[a-z0-9]+)*" title={t("acnSlugHint", "Lowercase Latin letters, digits and hyphens, for example tashkent-city-3")} type="text" {...p} />}
        </Field>
        <Field label={t("adminColCity", "City")}>{(p) => <Input maxLength={100} name="city" type="text" {...p} />}</Field>
        <Field label={t("adminColPhone", "Phone")}>{(p) => <Input inputMode="tel" maxLength={20} name="phone" type="tel" {...p} />}</Field>
        <Field className="sm:col-span-2" label={t("acnAddress", "Address")}>{(p) => <Input maxLength={300} name="address" type="text" {...p} />}</Field>
        <Field className="sm:col-span-2" label={t("acnEmail", "Email")}>{(p) => <Input maxLength={200} name="email" type="email" {...p} />}</Field>
        {notice ? <Alert className="sm:col-span-2" role="alert" size="xsmall" status="error">{notice}</Alert> : null}
      </form>
    </Modal>
  </div>;
}

function ClinicDetailView({ detail, lang, onEdit, t }: { detail: ClinicDetail; lang: LanguageCode; onEdit: () => void; t: (key: string, fallback: string) => string }) {
  const words = adminPagesCopy[lang];
  const c = detail.clinic;
  const value = (v: unknown) => (v === null || v === undefined || v === "" ? dash : String(v));
  const at = (v: string | null) => (v ? formatDateTime(lang, v, { day: "numeric", month: "short", year: "numeric" }) || dash : dash);
  /* Two groups, 24px apart: the organisation's own details (with the one
     action that changes them) and who administers it. */
  return <div className="grid gap-6">
    <section aria-labelledby="acn-detail-contact" className="grid gap-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 className="text-label-sm text-foreground" id="acn-detail-contact">{words.contact}</h3>
        <Button onClick={onEdit} size="sm" variant="secondary">
          <Pencil aria-hidden="true" className="size-4" />
          {t("acnEdit", "Edit details")}
        </Button>
      </div>
      <WbFacts
        columns={2}
        items={[
          { key: "slug", label: t("acnSlug", "Web address name"), value: <code className="font-mono text-paragraph-sm">{value(c.slug)}</code> },
          { key: "phone", label: t("adminColPhone", "Phone"), value: <span className="tabular-nums">{value(c.phone)}</span> },
          { key: "address", label: t("acnAddress", "Address"), value: value(c.address) },
          { key: "email", label: t("acnEmail", "Email"), value: value(c.email) },
          { key: "licence", label: t("acnLicence", "Clinic licence"), value: value(c.license_number) },
          { key: "capacity", label: t("acnCapacity", "Capacity (patients / doctors)"), value: <span className="tabular-nums">{`${value(c.max_patients)} / ${value(c.max_doctors)}`}</span> },
          { key: "created", label: t("acnCreatedAt", "Created"), value: at(c.created_at) },
          { key: "updated", label: t("acnUpdatedAt", "Last changed"), value: at(c.updated_at) },
        ]}
      />
    </section>
    <section aria-labelledby="acn-detail-admins" className="grid gap-3 border-t border-line pt-6">
      <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <h3 className="text-label-sm text-foreground" id="acn-detail-admins">{t("adminClinicAdminsTitle", "Clinic admins")}</h3>
        {detail.clinic_admins.length ? <span className="text-paragraph-xs text-muted-foreground tabular-nums">{detail.clinic_admins.length}</span> : null}
      </div>
      {detail.clinic_admins.length
        ? <WbList className="overflow-hidden rounded-lg border border-line">{detail.clinic_admins.map((admin) => <WbListRow className="px-4" key={admin.id}>
          <Avatar className="size-8" name={admin.full_name || String(admin.id)} />
          <span className="grid min-w-0 flex-1 gap-0.5">
            <span className="text-label-sm text-foreground">{admin.full_name || dash}</span>
            <span className="text-paragraph-xs text-muted-foreground tabular-nums">{admin.phone || dash}</span>
          </span>
          {admin.is_active === false ? <Badge dot tone="neutral">{t("adminActiveNo", "Inactive")}</Badge> : null}
        </WbListRow>)}</WbList>
        : <Alert
          action={<LinkButton className="-ml-3 text-primary" href="/dashboard/admin-clinic-admins" size="sm" variant="ghost">
            {t("adminClinicAdminsTitle", "Clinic admins")}
            <ArrowRight aria-hidden="true" className="size-4" />
          </LinkButton>}
          size="large"
          status="information"
        >{t("acnNoAdmin", "No clinic administrator yet. Add one on the Clinic admins page.")}</Alert>}
    </section>
  </div>;
}
