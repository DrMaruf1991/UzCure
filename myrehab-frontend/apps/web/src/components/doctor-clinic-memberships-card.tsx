"use client";

/**
 * A doctor's clinic memberships: invitations to answer, requests they sent,
 * and the clinics they belong to.
 *
 * WHY THIS EXISTS. POST /clinic/doctors creates every doctor — new or existing
 * — with an `invited` membership initiated by the administrator
 * (clinic_admin.py:1205), and the administrator cannot approve their own
 * invitation (clinic_admin.py:2084: "accepted by the doctor, not approved by
 * admin"). Only the doctor can, through POST /doctors/invitations/{id}/accept.
 * No screen in this product called that endpoint, so a doctor a clinic had just
 * enrolled could sign in and find no way to join: the clinic could not verify
 * them (403 DOCTOR_INVITATION_NOT_ACCEPTED), could not give them patients, and
 * did not even list them on its Doctors page. Measured on the local stack with
 * a synthetic doctor on 17 September 2026.
 *
 * Membership is account configuration, which is what Settings holds; the
 * doctor's own clinical pages stay untouched.
 */

import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { SettingsCard } from "@/components/account-sessions-card";
import { ConfirmDialog } from "@/components/uz/confirm-dialog";
import { Badge, Button } from "@/components/uz/primitives";
import { Alert } from "@/components/uz/ui/alert";
import { Field, Select } from "@/components/uz/ui/field";
import { WbList, WbListRow } from "@/components/uz/workbench";

export type DoctorMembership = {
  id: number;
  clinic_id: number;
  clinic_name?: string | null;
  status: string;
  initiated_by: string;
  created_at?: string | null;
};

type Decision = { kind: "accept" | "decline"; membership: DoctorMembership };
type Clinic = { id: number; name?: string | null; city?: string | null };

export function DoctorClinicMembershipsCard({ onMembershipChanged }: { onMembershipChanged?: () => void }) {
  const { t, lang } = useLanguage();
  const [rows, setRows] = useState<DoctorMembership[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [decision, setDecision] = useState<Decision | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ text: string; tone: "success" | "error" | "information" } | null>(null);

  const [version, setVersion] = useState(0);
  const load = useCallback(() => setVersion((value) => value + 1), []);
  const [clinics, setClinics] = useState<Clinic[]>([]);
  const [requestClinic, setRequestClinic] = useState("");

  /* The clinics a doctor may ask to join: GET /doctors/clinics already leaves
     out the ones they are an active member of (doctor_clinic_requests.py:91). */
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const response = await apiFetch("/doctors/clinics");
        if (!response.ok) return;
        const payload = (await response.json()) as { clinics?: unknown };
        if (active && Array.isArray(payload.clinics)) setClinics(payload.clinics as Clinic[]);
      } catch {
        /* The request form simply stays hidden; nothing else depends on it. */
      }
    })();
    return () => { active = false; };
  }, [version]);

  async function sendRequest() {
    const clinicId = Number(requestClinic);
    if (!clinicId) return;
    setBusy(true);
    setMessage(null);
    try {
      const response = await apiFetch("/doctors/join-requests", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ clinic_id: clinicId }),
      });
      if (response.status === 400 || response.status === 403) {
        setMessage({ tone: "information", text: t("dcmRequestRefused", "This clinic cannot take a request from you right now. The list shows your current memberships.") });
      } else if (!response.ok) {
        throw new Error(String(response.status));
      } else {
        setMessage({ tone: "success", text: t("dcmRequestSent", "Your request was sent. The clinic administrator decides on it.") });
        setRequestClinic("");
      }
    } catch {
      setMessage({ tone: "error", text: t("cdErrGeneric", "The action could not be completed.") });
    } finally {
      setBusy(false);
      load();
    }
  }

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const response = await apiFetch("/doctors/join-requests?scope=all");
        if (!response.ok) throw new Error(String(response.status));
        const payload = (await response.json()) as { requests?: unknown };
        if (active) {
          setRows(Array.isArray(payload.requests) ? (payload.requests as DoctorMembership[]) : []);
          setFailed(false);
        }
      } catch {
        if (active) setFailed(true);
      }
    })();
    return () => { active = false; };
  }, [version]);

  async function decide() {
    if (!decision) return;
    const { kind, membership } = decision;
    setBusy(true);
    setMessage(null);
    try {
      const response = await apiFetch(`/doctors/invitations/${membership.id}/${kind === "accept" ? "accept" : "reject"}`, { method: "POST" });
      if (response.status === 400 || response.status === 404) {
        setMessage({ tone: "information", text: t("dcmStale", "This invitation is no longer open. The list now shows its current state.") });
      } else if (!response.ok) {
        throw new Error(String(response.status));
      } else {
        setMessage({
          tone: "success",
          text: kind === "accept"
            ? t("dcmAccepted", "You joined {clinic}. Its workspace is available now.").replace("{clinic}", membership.clinic_name || "")
            : t("dcmDeclined", "The invitation from {clinic} was declined.").replace("{clinic}", membership.clinic_name || ""),
        });
        onMembershipChanged?.();
      }
    } catch {
      setMessage({ tone: "error", text: t("cdErrGeneric", "The action could not be completed.") });
    } finally {
      setBusy(false);
      setDecision(null);
      load();
    }
  }

  const invitations = (rows ?? []).filter((row) => row.status === "invited" && row.initiated_by === "admin");
  const requests = (rows ?? []).filter((row) => row.status === "invited" && row.initiated_by === "doctor");
  const memberships = (rows ?? []).filter((row) => row.status === "active");
  const clinicName = (row: DoctorMembership) => row.clinic_name || t("commonNotProvided", "Not provided");

  /* A clinic with an open invitation or request is answered above, not asked again. */
  const open = new Set([...invitations, ...requests].map((row) => row.clinic_id));
  const requestable = clinics.filter((clinic) => !open.has(clinic.id));
  const box = "overflow-hidden rounded-lg border border-line";

  return <SettingsCard aria-labelledby="dcm-title" title={t("dcmEyebrow", "Clinic memberships")} titleId="dcm-title">
    <ConfirmDialog
      body={decision?.kind === "accept"
        ? t("dcmConfirmAcceptBody", "You become a member of {clinic}. Its administrator can then verify your licence and assign patients to you.").replace("{clinic}", decision ? clinicName(decision.membership) : "")
        : t("dcmConfirmDeclineBody", "You will not join {clinic}. The clinic can invite you again later.").replace("{clinic}", decision ? clinicName(decision.membership) : "")}
      busy={busy}
      confirmLabel={decision?.kind === "accept" ? t("dcmAccept", "Accept invitation") : t("crqDecline", "Decline")}
      onCancel={() => setDecision(null)}
      onConfirm={() => void decide()}
      open={decision !== null}
      title={decision?.kind === "accept" ? t("dcmConfirmAcceptTitle", "Join this clinic?") : t("dcmConfirmDeclineTitle", "Decline this invitation?")}
      tone={decision?.kind === "accept" ? "primary" : "danger"}
    />
    {/* The card's one status region: e2e/clinic-membership-lifecycle reads the
        sentence of what just happened from it. */}
    {message ? <Alert role="status" status={message.tone}>{message.text}</Alert> : null}
    {failed ? <Alert role="alert" status="error">{t("dcmLoadFailed", "Clinic memberships could not be loaded. Nothing was changed.")}</Alert> : null}
    {!rows && !failed ? (
      <div aria-busy="true" className="grid gap-3">
        <span className="uz-shimmer h-4 w-32 rounded-sm bg-weak" />
        <span className="uz-shimmer h-12 rounded-lg bg-weak" />
      </div>
    ) : null}

    {/* "Member of N" is a heading: the lifecycle spec reads the count by it. */}
    {rows ? <section aria-labelledby="dcm-members-title" className="grid gap-3">
      <h3 className="text-foreground" id="dcm-members-title">{t("dcmActiveCount", "Member of {count}").replace("{count}", String(memberships.length))}</h3>
      {memberships.length ? <WbList className={box}>
        {memberships.map((row) => <WbListRow className="justify-between" key={row.id}>
          <span className="min-w-0 text-label-sm text-foreground">{clinicName(row)}</span>
          <Badge dot tone="success">{t("reqStatus_active", "Active")}</Badge>
        </WbListRow>)}
      </WbList> : !invitations.length && !requests.length ? <p className="text-paragraph-sm text-muted-foreground">{t("dcmNone", "You are not a member of any clinic and have no open invitations.")}</p> : null}
    </section> : null}

    {invitations.length ? <div aria-label={t("dcmInvitations", "Invitations to answer")} className="grid gap-3" role="group">
      <h3 className="text-foreground">{t("dcmInvitations", "Invitations to answer")}</h3>
      <WbList className={box}>
        {invitations.map((row) => <WbListRow className="flex-wrap" key={row.id}>
          <span className="grid min-w-0 flex-1 basis-48 gap-1">
            <span className="text-label-sm text-foreground">{clinicName(row)}</span>
            <span className="text-paragraph-xs text-muted-foreground">{t("crqColReceived", "Received")}: {day(row.created_at, lang)}</span>
          </span>
          <span className="flex flex-wrap gap-2">
            <Button disabled={busy} onClick={() => { setMessage(null); setDecision({ kind: "decline", membership: row }); }} size="sm" variant="secondary">{t("crqDecline", "Decline")}</Button>
            <Button disabled={busy} onClick={() => { setMessage(null); setDecision({ kind: "accept", membership: row }); }} size="sm" variant="primary">{t("dcmAccept", "Accept invitation")}</Button>
          </span>
        </WbListRow>)}
      </WbList>
    </div> : null}

    {requests.length ? <div aria-label={t("dcmRequestsSent", "Requests waiting for a clinic")} className="grid gap-3" role="group">
      <h3 className="text-foreground">{t("dcmRequestsSent", "Requests waiting for a clinic")}</h3>
      <WbList className={box}>
        {requests.map((row) => <WbListRow className="justify-between" key={row.id}>
          <span className="min-w-0 text-label-sm text-foreground">{clinicName(row)}</span>
          <Badge dot tone="warning">{t("reqStatus_invited", "Invited")}</Badge>
        </WbListRow>)}
      </WbList>
    </div> : null}

    {rows && requestable.length ? <div className="flex flex-wrap items-end gap-2">
      <Field className="min-w-[min(100%,16rem)] flex-1" label={t("dcmRequestLabel", "Ask to join a clinic")}>
        {(field) => (
          <Select disabled={busy} onChange={(event) => setRequestClinic(event.target.value)} value={requestClinic} {...field}>
            <option value="">{t("dcmRequestChoose", "Choose a clinic")}</option>
            {requestable.map((clinic) => <option key={clinic.id} value={clinic.id}>{clinic.name || clinic.id}{clinic.city ? ` · ${clinic.city}` : ""}</option>)}
          </Select>
        )}
      </Field>
      <Button disabled={busy || !requestClinic} onClick={() => void sendRequest()} size="sm" variant="secondary">{t("dcmRequestSend", "Send request")}</Button>
    </div> : null}
  </SettingsCard>;
}

function day(value: unknown, lang: LanguageCode): string {
  if (typeof value !== "string") return "—";
  return formatDateTime(lang, value, { day: "numeric", month: "short", year: "numeric" }) || "—";
}
