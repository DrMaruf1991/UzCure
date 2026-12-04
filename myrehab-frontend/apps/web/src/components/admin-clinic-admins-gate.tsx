"use client";

/**
 * The top of the hierarchy: the system administrator creating clinic
 * administrators.
 *
 * The backend note of 11 September 2026 is built on system admin → clinic
 * admin → doctor, and this is the first link. Without it the chain cannot
 * start from inside the product at all: a new clinic has nobody who can enrol
 * its doctors, so every doctor account in it has to be made by someone with
 * database access. The route previously listed the administrators that already
 * existed and offered no way to add one.
 *
 * POST /api/admin/clinic-admins ALWAYS issues a temporary password (§3.1),
 * unlike the doctor endpoint which only does so for a genuinely new account.
 * So every creation here ends in the credentials dialog, and the same dialog
 * serves the reset in §3.3 — the remedy when that one-time password is lost.
 *
 * LAYOUT (list page). Two figures, then one list card: header with the add
 * action, a search over the administrators that arrived, the table with a
 * reset per row, and how many are shown in the footer.
 */

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import { KeyRound, Plus } from "lucide-react";

import { apiErrorCode, apiFetch } from "@/lib/api";
import { fill, useLanguage } from "@/lib/i18n";
import { formatNumber } from "@/lib/i18n/datetime";
import { adminPagesCopy } from "@/lib/admin-pages-copy";
import { IssuedCredentialsDialog, type IssuedCredentials } from "@/components/issued-credentials-dialog";
import { useSession } from "@/components/uz/session";
import { AdminSkeleton, ListFooter, ListToolbar, NoticeRegion, TD_STACK, TH } from "@/components/admin-ui-parts";
import { Avatar, Badge, Button } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { Field, Input, SearchInput, Select } from "@/components/uz/ui/field";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { Modal } from "@/components/uz/ui/modal";
import { Table, TableFrame, Td, Th, Tr } from "@/components/uz/ui/table";
import { Tooltip } from "@/components/uz/ui/tooltip";
import { WbBody, WbCard, WbHeader } from "@/components/uz/workbench";

type ClinicAdmin = {
  /** The reset endpoint is keyed on the USER id; older payloads name it `id`. */
  user_id?: number | null;
  id?: number | null;
  full_name: string | null;
  phone: string | null;
  clinic_name: string | null;
  is_active: boolean | null;
};

type Clinic = { id: number; name: string | null };
type ViewState = "loading" | "signed-out" | "forbidden" | "ready" | "error";

const dash = "—";
const ADD_FORM_ID = "aca-add-form";
const idOf = (admin: ClinicAdmin): number | null =>
  typeof admin.user_id === "number" ? admin.user_id : typeof admin.id === "number" ? admin.id : null;
/* Apostrophe forms and case do not decide whether "Qoʻqon" matches "qo'qon". */
const fold = (value: string | null | undefined) => (value ?? "").toLocaleLowerCase().replace(/[ʻʼ'‘’`]/g, "").trim();
const digits = (value: string | null | undefined) => (value ?? "").replace(/\D/g, "");

export function AdminClinicAdminsGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const words = adminPagesCopy[lang];
  const [state, setState] = useState<ViewState>("loading");
  const [admins, setAdmins] = useState<ClinicAdmin[]>([]);
  const [clinics, setClinics] = useState<Clinic[]>([]);
  const [version, setVersion] = useState(0);
  const [notice, setNotice] = useState("");
  const [saving, setSaving] = useState(false);
  const [adding, setAdding] = useState(false);
  const [resetting, setResetting] = useState<ClinicAdmin | null>(null);
  const [credentials, setCredentials] = useState<IssuedCredentials | null>(null);
  const [search, setSearch] = useState("");

  const reload = useCallback(() => setVersion((value) => value + 1), []);

  useEffect(() => {
    let current = true;
    async function load() {
      if (session.status === "signed-out") { setState("signed-out"); return; }
      if (session.status !== "ready") return;
      if (session.role !== "admin" && session.role !== "system_admin") { setState("forbidden"); return; }
      try {
        const [adminsResponse, clinicsResponse] = await Promise.all([
          apiFetch("/admin/clinic-admins"),
          apiFetch("/admin/clinics"),
        ]);
        if (!current) return;
        if (adminsResponse.status === 401) { setState("signed-out"); return; }
        if (adminsResponse.status === 403) { setState("forbidden"); return; }
        if (!adminsResponse.ok) throw new Error("clinic admins");
        const adminsBody = (await adminsResponse.json()) as { clinic_admins?: ClinicAdmin[] };
        /* The clinic list only fills a picker. A clinic a system administrator
           cannot list is a smaller problem than a page that refuses to render. */
        const clinicsBody = clinicsResponse.ok
          ? ((await clinicsResponse.json()) as { clinics?: Clinic[] })
          : { clinics: [] };
        if (!current) return;
        setAdmins(Array.isArray(adminsBody.clinic_admins) ? adminsBody.clinic_admins : []);
        setClinics(Array.isArray(clinicsBody.clinics) ? clinicsBody.clinics : []);
        setState("ready");
      } catch {
        if (current) setState("error");
      }
    }
    void load();
    return () => { current = false; };
  }, [session.role, session.status, version]);

  const visible = useMemo(() => {
    const needle = fold(search);
    const phone = digits(search);
    if (!needle) return admins;
    return admins.filter((admin) => fold(admin.full_name).includes(needle) || fold(admin.clinic_name).includes(needle) || (phone.length >= 3 && digits(admin.phone).includes(phone)));
  }, [admins, search]);

  function closeAll() {
    setAdding(false);
    setResetting(null);
  }

  async function issue(path: string, body: unknown) {
    setSaving(true);
    setNotice("");
    try {
      const response = await apiFetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      if (!response.ok) {
        setNotice((await apiErrorCode(response)) === "VALIDATION_ERROR"
          ? t("cdErrValidation", "Check the highlighted field and try again.")
          : t("cdErrGeneric", "The action could not be completed."));
        return;
      }
      const issued = (await response.json()) as IssuedCredentials;
      closeAll();
      reload();
      setCredentials(issued);
    } catch {
      setNotice(t("cdErrGeneric", "The action could not be completed."));
    } finally {
      setSaving(false);
    }
  }

  async function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const clinic = String(data.get("clinic_id") ?? "");
    if (!clinic) { setNotice(t("adminCANeedClinic", "Please select a clinic.")); return; }
    await issue("/admin/clinic-admins", {
      full_name: String(data.get("full_name") ?? "").trim(),
      phone: String(data.get("phone") ?? "").trim(),
      clinic_id: Number(clinic),
    });
  }

  async function reset() {
    const userId = resetting ? idOf(resetting) : null;
    if (userId == null) return;
    await issue(`/admin/clinic-admins/${userId}/reset-password`, {});
  }

  if (state === "loading") return <AdminSkeleton figures={2} label={t("adminClinicAdminsLoading", "Loading clinic administrators.")} />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState heading={t("accessRestrictedNotice", "This page is restricted.")} />;
  if (state === "error") return <ErrorState heading={t("adminClinicAdminsError", "We could not load clinic administrators.")} onRetry={reload} />;

  const dialogOpen = adding || resetting !== null;

  return <div className="flex min-w-0 flex-col gap-section">
    <StatStrip aria-label={t("adminClinicAdminsTitle", "Clinic admins")} className="sm:grid-cols-2">
      <StatCard label={t("adminClinicAdminsTitle", "Clinic admins")} value={formatNumber(lang, admins.length)} />
      <StatCard href="/dashboard/admin-clinics-network" label={t("adminClinicsNetworkTitle", "Clinics")} value={formatNumber(lang, clinics.length)} />
    </StatStrip>

    {/* A failed issue is said in the open dialog; with none open, here. */}
    <NoticeRegion notice={dialogOpen ? "" : notice} />

    <WbCard aria-labelledby="aca-list-title">
      <WbHeader
        actions={<Button disabled={!clinics.length} onClick={() => { setNotice(""); setAdding(true); }} size="sm" variant="primary">
          <Plus aria-hidden="true" className="size-4" />
          {t("acaAdd", "Add a clinic administrator")}
        </Button>}
        description={t("acaDesc", "Each clinic needs an administrator before its doctors can be enrolled. Creating one here issues their sign-in details straight away.")}
        meta={admins.length ? formatNumber(lang, admins.length) : null}
        title={t("adminClinicAdminsTitle", "Clinic admins")}
        titleId="aca-list-title"
      />
      {clinics.length ? null : <div className="border-b border-line px-panel py-3"><Alert role="alert" status="warning">{t("acaNoClinics", "No clinic is available to attach an administrator to. Create a clinic first.")}</Alert></div>}
      {admins.length ? <ListToolbar
        role="search"
        search={<SearchInput aria-label={words.adminSearch} onChange={(event) => setSearch(event.target.value)} placeholder={words.adminSearch} value={search} />}
      /> : null}
      <WbBody flush>
        {!admins.length
          ? <EmptyState size="inline" title={t("adminClinicAdminsEmpty", "No clinic admins yet.")} />
          : !visible.length
            ? <EmptyState onClearFilters={() => setSearch("")} size="inline" variant="no-results" />
            : <TableFrame className="rounded-none border-0 shadow-none" labelledBy="aca-list-title">
              <Table caption={t("adminClinicAdminsTitle", "Clinic admins")} stack>
                <thead><tr>
                  <Th className={TH}>{t("adminColName", "Name")}</Th>
                  <Th className={`${TH} md:max-xl:hidden`}>{t("adminColPhone", "Phone")}</Th>
                  <Th className={TH}>{t("adminColClinic", "Clinic")}</Th>
                  <Th className={TH}>{t("adminColStatus", "Status")}</Th>
                  <Th align="end" className={TH}><span className="sr-only">{t("umColActions", "Actions")}</span></Th>
                </tr></thead>
                <tbody>{visible.map((admin, index) => {
                  const userId = idOf(admin);
                  return <Tr key={userId ?? index}>
                    <Td className={TD_STACK} data-lead="">
                      <span className="flex min-w-0 items-center gap-3">
                        <Avatar className="size-8" name={admin.full_name || String(userId ?? "?")} />
                        <span className="flex min-w-0 flex-col gap-0.5">
                          <span className="text-label-sm text-foreground">{admin.full_name || t("commonNotProvided", "Not provided")}</span>
                          {/* Between 768 and 1280px the phone column gives its width to the clinic name. */}
                          <span className="hidden text-paragraph-xs text-muted-foreground tabular-nums md:max-xl:block">{admin.phone || t("commonNotProvided", "Not provided")}</span>
                        </span>
                      </span>
                    </Td>
                    <Td className={`${TD_STACK} whitespace-nowrap text-muted-foreground tabular-nums md:max-xl:hidden`} data-label={t("adminColPhone", "Phone")}><span>{admin.phone || t("commonNotProvided", "Not provided")}</span></Td>
                    <Td className={TD_STACK} data-label={t("adminColClinic", "Clinic")}><span>{admin.clinic_name || dash}</span></Td>
                    <Td className={TD_STACK} data-label={t("adminColStatus", "Status")}><span>{admin.is_active === false
                      ? <Badge dot tone="neutral">{t("adminActiveNo", "Inactive")}</Badge>
                      : <Badge dot tone="success">{t("umStatusActive", "Active")}</Badge>}</span></Td>
                    <Td align="end" className={TD_STACK} data-label={t("umColActions", "Actions")}>
                      <span>
                        {/* Without an id there is nothing to address the reset to, and a
                            button that cannot work is worse than no button. */}
                        <Tooltip content={t("cdActionReset", "Reset password")}>
                          <Button className="md:max-xl:w-10 md:max-xl:px-0" disabled={saving || userId == null} onClick={() => { setNotice(""); setResetting(admin); }} size="sm" variant="secondary">
                            <KeyRound aria-hidden="true" className="size-4" />
                            <span className="md:max-xl:sr-only">{t("cdActionReset", "Reset password")}</span>
                          </Button>
                        </Tooltip>
                      </span>
                    </Td>
                  </Tr>;
                })}</tbody>
              </Table>
            </TableFrame>}
      </WbBody>
      {admins.length ? <ListFooter>
        <p className="text-paragraph-sm text-muted-foreground tabular-nums">{fill(words.shownOf, { shown: formatNumber(lang, visible.length), total: formatNumber(lang, admins.length) })}</p>
      </ListFooter> : null}
    </WbCard>

    {/* The scrim does not dismiss a form that may already hold typed input. */}
    <Modal
      dismissOnBackdrop={false}
      footer={<>
        <Button disabled={saving} onClick={closeAll} variant="secondary">{t("umCancel", "Cancel")}</Button>
        <Button disabled={saving} form={ADD_FORM_ID} type="submit" variant="primary">{saving ? t("umSaving", "Saving…") : t("acaCreate", "Create administrator")}</Button>
      </>}
      onClose={() => setAdding(false)}
      open={adding}
      size="md"
      title={t("acaAddTitle", "Add a clinic administrator")}
      titleId="aca-add-title"
    >
      <form className="grid gap-4 sm:grid-cols-2" id={ADD_FORM_ID} onSubmit={create}>
        <Field className="sm:col-span-2" label={t("composerRegFullName", "Full name")}>
          {(p) => <Input maxLength={100} minLength={2} name="full_name" required type="text" {...p} />}
        </Field>
        <Field label={t("adminColPhone", "Phone")}>
          {(p) => <Input inputMode="tel" maxLength={20} minLength={9} name="phone" placeholder="+998 90 123 45 67" required type="tel" {...p} />}
        </Field>
        <Field label={t("adminColClinic", "Clinic")}>
          {(p) => (
            <Select defaultValue="" name="clinic_id" required searchable={clinics.length > 8} {...p}>
              <option disabled value="">{t("adminCAPickClinic", "Select clinic")}</option>
              {clinics.map((clinic) => <option key={clinic.id} value={String(clinic.id)}>{clinic.name || `#${clinic.id}`}</option>)}
            </Select>
          )}
        </Field>
        <p className="text-paragraph-sm text-muted-foreground sm:col-span-2">{t("acaAddNote", "A sign-in password is issued once, on this screen, and an SMS setup link is sent to the same number.")}</p>
        {notice ? <Alert className="sm:col-span-2" role="alert" size="xsmall" status="error">{notice}</Alert> : null}
      </form>
    </Modal>

    <Modal
      description={resetting?.full_name || resetting?.phone}
      footer={<>
        <Button disabled={saving} onClick={closeAll} variant="secondary">{t("umCancel", "Cancel")}</Button>
        <Button data-autofocus="" disabled={saving} onClick={() => void reset()} variant="primary">{saving ? t("umSaving", "Saving…") : t("cdActionReset", "Reset password")}</Button>
      </>}
      hideClose
      onClose={() => setResetting(null)}
      open={resetting !== null}
      title={t("acaResetTitle", "Reset this administrator's password?")}
      titleId="aca-reset-title"
    >
      <div className="grid gap-4">
        <p className="text-paragraph-sm text-muted-foreground">{t("acaResetBody", "Every session this administrator has open is signed out at once. No SMS is sent — you hand the new password over yourself.")}</p>
        {notice ? <Alert role="alert" size="xsmall" status="error">{notice}</Alert> : null}
      </div>
    </Modal>

    <IssuedCredentialsDialog
      credentials={credentials}
      onDismiss={() => setCredentials(null)}
      title={t("acaCredsTitle", "Sign-in details for this clinic administrator")}
    />
  </div>;
}
