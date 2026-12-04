"use client";

/**
 * Clinic membership decisions: the doctor-sent join requests a clinic
 * administrator approves or declines, and the invitations the clinic sent.
 *
 * WHY THIS REPLACES THE READ-ONLY TABLE. /dashboard/clinic-requests rendered
 * GET /clinic/join-requests through the generic OperationsRouteGate, which can
 * only draw rows. The backend has always decided these requests —
 * POST /clinic/join-requests/{id}/approve and /reject (clinic_admin.py:2043,
 * :2140) — so a doctor who asked to join waited on a page whose administrator
 * could see the request and had no way to answer it. The table also asked only
 * for doctor-initiated rows (the endpoint's default `initiated_by=doctor`), so
 * an invitation the clinic itself had sent was visible nowhere and could not be
 * withdrawn (POST /clinic/invitations/{id}/cancel, clinic_admin.py:1998).
 *
 * THE SERVER DECIDES, THE SCREEN REFLECTS. Every decision is re-read from the
 * list endpoint after it returns; nothing is marked approved until the API has
 * answered 2xx. A request that another administrator decided in the meantime is
 * refused by the backend (400 "Cannot approve request with status …" or 404),
 * and the screen says so and reloads instead of pretending.
 *
 * APPROVAL IS NOT VERIFICATION. Accepting a membership does not verify the
 * doctor's licence (backend decision D1, clinic_admin.py:2110) — the
 * confirmation says that, because an administrator who believes approval makes
 * a doctor able to take patients will be surprised by the refusal later.
 *
 * Layout: the three counts, then one card per list in the order the work is
 * done — the requests awaiting this administrator, the invitations waiting on
 * a doctor, and the decided history (newest first, paged on the rows the page
 * already read). Each card is a region named by its title; the membership
 * specs find their rows by those names.
 */

import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";
import { clinicUiCopy } from "@/lib/clinic-ui-copy";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { useSpecialtyNames } from "@/lib/specialties";
import { cn } from "@/lib/utils";
import { ConfirmDialog } from "@/components/uz/confirm-dialog";
import { Avatar, Badge, Button } from "@/components/uz/primitives";
import { useSession } from "@/components/uz/session";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { WbBody, WbCard, WbHeader } from "@/components/uz/workbench";
import { CTBL, ClinicListSkeleton, ListFooter, NoticeRegion, usePaged } from "@/components/clinic-admin-parts";

export type MembershipRequest = {
  id: number;
  doctor_user_id: number;
  doctor_name: string | null;
  doctor_specialty: string | null;
  clinic_name?: string | null;
  status: string;
  initiated_by: string;
  title?: string | null;
  employment_type?: string | null;
  created_at?: string | null;
};

type ViewState = "loading" | "signed-out" | "forbidden" | "ready" | "error";
type Decision = { kind: "approve" | "reject" | "cancel"; request: MembershipRequest };

const dash = "—";
const DECIDED_PAGE = 10;

/** Rows the administrator can act on, rows they are waiting on, and history. */
export function partitionMembershipRequests(rows: MembershipRequest[]) {
  const awaitingDecision = rows.filter((row) => row.status === "invited" && row.initiated_by === "doctor");
  const invitationsSent = rows.filter((row) => row.status === "invited" && row.initiated_by === "admin");
  const decided = rows.filter((row) => row.status !== "invited");
  return { awaitingDecision, invitationsSent, decided };
}

/** Newest first; a row without a date keeps its place after the dated ones. */
const byNewest = (a: MembershipRequest, b: MembershipRequest) => (Date.parse(b.created_at ?? "") || 0) - (Date.parse(a.created_at ?? "") || 0);

export function ClinicRequestsGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const copy = clinicUiCopy[lang];
  const specialties = useSpecialtyNames();
  const [state, setState] = useState<ViewState>("loading");
  const [rows, setRows] = useState<MembershipRequest[]>([]);
  const [version, setVersion] = useState(0);
  const [notice, setNotice] = useState("");
  const [decision, setDecision] = useState<Decision | null>(null);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(() => setVersion((value) => value + 1), []);

  useEffect(() => {
    let current = true;
    async function load() {
      if (session.status === "signed-out") { setState("signed-out"); return; }
      if (session.status !== "ready") return;
      if (session.role !== "clinic_admin") { setState("forbidden"); return; }
      try {
        const response = await apiFetch("/clinic/join-requests?status_filter=all&initiated_by=all");
        if (!current) return;
        if (response.status === 401) { setState("signed-out"); return; }
        if (response.status === 403) { setState("forbidden"); return; }
        if (!response.ok) throw new Error("clinic join requests");
        const payload = (await response.json()) as { requests?: unknown };
        if (!current) return;
        setRows(Array.isArray(payload.requests) ? (payload.requests as MembershipRequest[]) : []);
        setState("ready");
      } catch {
        if (current) setState("error");
      }
    }
    void load();
    return () => { current = false; };
  }, [session.role, session.status, version]);

  const { awaitingDecision, invitationsSent, decided } = partitionMembershipRequests(rows);
  const history = usePaged([...decided].sort(byNewest), DECIDED_PAGE);

  async function decide() {
    if (!decision) return;
    const { kind, request } = decision;
    const path = kind === "approve"
      ? `/clinic/join-requests/${request.id}/approve`
      : kind === "reject"
        ? `/clinic/join-requests/${request.id}/reject`
        : `/clinic/invitations/${request.id}/cancel`;
    setBusy(true);
    setNotice("");
    try {
      const response = await apiFetch(path, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        // approve accepts an optional title/employment body; the others take none.
        body: kind === "approve" ? JSON.stringify({}) : undefined,
      });
      if (response.status === 401) { setState("signed-out"); return; }
      if (response.status === 403) { setNotice(t("sharedStateForbiddenDescription", "Your account does not have access here. No clinical data was displayed.")); return; }
      if (response.status === 400 || response.status === 404) {
        /* Already decided by someone else, or withdrawn by the doctor. The
           server's state wins; re-read it rather than keep a stale row. */
        setNotice(t("crqStale", "This request was already decided or withdrawn. The list now shows its current state."));
        return;
      }
      if (!response.ok) { setNotice(t("cdErrGeneric", "The action could not be completed.")); return; }
      setNotice(kind === "approve"
        ? t("crqApproved", "The request was approved. The doctor is now a member of this clinic.")
        : kind === "reject"
          ? t("crqRejected", "The request was declined. The doctor was not added.")
          : t("crqCancelled", "The invitation was withdrawn."));
    } catch {
      setNotice(t("cdErrGeneric", "The action could not be completed."));
    } finally {
      setBusy(false);
      setDecision(null);
      reload();
    }
  }

  if (state === "loading") return <ClinicListSkeleton label={t("clinicLoading", "Loading…")} rows={4} />;
  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState heading={t("accessRestrictedNotice", "This page is restricted.")} />;
  if (state === "error") return <ErrorState heading={t("roleModuleErrorTitle", "We could not load this page.")} onRetry={reload} />;

  const nameOf = (row: MembershipRequest) => row.doctor_name || t("commonNotProvided", "Not provided");
  const statusOf = (row: MembershipRequest) => t(`reqStatus_${row.status}`, row.status);
  const employmentOf = (row: MembershipRequest) => (row.employment_type ? t(`reqEmployment_${row.employment_type}`, row.employment_type) : dash);
  const specialtyOf = (row: MembershipRequest) => specialties.label(row.doctor_specialty) ?? dash;

  const confirmTitle = decision?.kind === "approve"
    ? t("crqConfirmApproveTitle", "Approve this join request?")
    : decision?.kind === "reject"
      ? t("crqConfirmRejectTitle", "Decline this join request?")
      : t("crqConfirmCancelTitle", "Withdraw this invitation?");
  const confirmBody = decision?.kind === "approve"
    ? t("crqConfirmApproveBody", "{name} becomes a member of this clinic. Approval does not verify their licence: verify them on the Doctors page before patients can be assigned to them.")
    : decision?.kind === "reject"
      ? t("crqConfirmRejectBody", "{name} is not added to this clinic. They can send a new request later.")
      : t("crqConfirmCancelBody", "The invitation to {name} is withdrawn and they can no longer accept it.");

  const col = {
    doctor: t("docColName", "Doctor"),
    specialty: t("reqColSpecialty", "Specialty"),
    employment: t("reqColEmployment", "Employment"),
    received: t("crqColReceived", "Received"),
    sent: t("crqColSent", "Sent"),
    initiated: t("reqColInitiatedBy", "Initiated by"),
    status: t("adminColStatus", "Status"),
    actions: t("umColActions", "Actions"),
  };
  const th = (label: string, end = false) => (
    <th className={cn(CTBL.th, end && "text-right")} role="columnheader" scope="col">{label}</th>
  );
  /* The doctor, as every list here names them: initials and the name. */
  const who = (row: MembershipRequest) => (
    <div className="flex min-w-0 items-center gap-3">
      <Avatar className="size-8" name={row.doctor_name || "?"} />
      <span className="min-w-0 text-label-sm text-foreground" translate="no">{nameOf(row)}</span>
    </div>
  );
  /* One column plan for the three tables, so their columns line up down the
     page: doctor · specialty · employment or initiator · date · action or status. */
  const cols = (
    <colgroup>
      <col className="@4xl/tbl:w-[26%]" />
      <col className="@4xl/tbl:w-[18%]" />
      <col className="@4xl/tbl:w-[16%]" />
      <col className="@4xl/tbl:w-[16%]" />
      <col className="@4xl/tbl:w-[24%]" />
    </colgroup>
  );

  return (
    <div className="grid min-w-0 gap-section">
      {/* The notice follows the figures: `.admin-user-notice` is the live
          region clinic-membership-lifecycle reads. Empty, it takes no room. */}
      <div className="grid min-w-0">
        <StatStrip aria-label={t("clinicRequestsTitle", "Join requests")} className="sm:grid-cols-3">
          <StatCard label={t("crqAwaiting", "Awaiting your decision")} source="clinic/join-requests[].status" value={awaitingDecision.length} />
          <StatCard label={t("crqInvitationsSent", "Invitations waiting for the doctor")} source="clinic/join-requests[].status" value={invitationsSent.length} />
          <StatCard label={t("crqDecided", "Decided")} source="clinic/join-requests[].status" value={decided.length} />
        </StatStrip>
        <NoticeRegion className="mt-section" notice={notice} />
      </div>

      <WbCard aria-labelledby="crq-awaiting-title">
        <WbHeader
          title={t("crqAwaiting", "Awaiting your decision")}
          titleId="crq-awaiting-title"
          meta={<span className="tabular-nums">{awaitingDecision.length}</span>}
          description={t("crqDesc", "Doctors who asked to join this clinic, and the invitations your clinic sent. Each decision is recorded in the administrative audit trail.")}
        />
        <WbBody className={CTBL.wrap} flush>
          {awaitingDecision.length ? (
            <table className={cn(CTBL.table, "@4xl/tbl:table-fixed")} role="table">
              {cols}
              <thead className={CTBL.head} role="rowgroup">
                <tr role="row">
                  {th(col.doctor)}
                  {th(col.specialty)}
                  {th(col.employment)}
                  {th(col.received)}
                  {th(col.actions, true)}
                </tr>
              </thead>
              <tbody className={CTBL.body} role="rowgroup">
                {awaitingDecision.map((row) => (
                  <tr className={CTBL.row} key={row.id} role="row">
                    <td className={cn(CTBL.td, CTBL.lead)} role="cell">{who(row)}</td>
                    <td className={CTBL.td} data-label={col.specialty} role="cell">{specialtyOf(row)}</td>
                    <td className={CTBL.td} data-label={col.employment} role="cell">{employmentOf(row)}</td>
                    <td className={cn(CTBL.td, "whitespace-nowrap tabular-nums")} data-label={col.received} role="cell">{when(row.created_at, lang)}</td>
                    <td className={cn(CTBL.td, CTBL.actions)} role="cell">
                      <div className="flex flex-wrap gap-2 @4xl/tbl:justify-end">
                        <Button variant="secondary" size="sm" disabled={busy} onClick={() => { setNotice(""); setDecision({ kind: "reject", request: row }); }}>
                          {t("crqDecline", "Decline")}
                        </Button>
                        <Button variant="outline" size="sm" disabled={busy} onClick={() => { setNotice(""); setDecision({ kind: "approve", request: row }); }}>
                          {t("cdApprove", "Approve")}
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <EmptyState size="inline" title={t("clinicNoRequests", "No pending requests")} />
          )}
        </WbBody>
      </WbCard>

      <WbCard aria-labelledby="crq-invited-title">
        <WbHeader title={t("crqInvitationsSent", "Invitations waiting for the doctor")} titleId="crq-invited-title" meta={<span className="tabular-nums">{invitationsSent.length}</span>} />
        <WbBody className={CTBL.wrap} flush>
          {invitationsSent.length ? (
            <table className={cn(CTBL.table, "@4xl/tbl:table-fixed")} role="table">
              {cols}
              <thead className={CTBL.head} role="rowgroup">
                <tr role="row">
                  {th(col.doctor)}
                  {th(col.specialty)}
                  {th(col.employment)}
                  {th(col.sent)}
                  {th(col.actions, true)}
                </tr>
              </thead>
              <tbody className={CTBL.body} role="rowgroup">
                {invitationsSent.map((row) => (
                  <tr className={CTBL.row} key={row.id} role="row">
                    <td className={cn(CTBL.td, CTBL.lead)} role="cell">{who(row)}</td>
                    <td className={CTBL.td} data-label={col.specialty} role="cell">{specialtyOf(row)}</td>
                    <td className={CTBL.td} data-label={col.employment} role="cell">{employmentOf(row)}</td>
                    <td className={cn(CTBL.td, "whitespace-nowrap tabular-nums")} data-label={col.sent} role="cell">{when(row.created_at, lang)}</td>
                    <td className={cn(CTBL.td, CTBL.actions)} role="cell">
                      <div className="flex @4xl/tbl:justify-end">
                        <Button variant="secondary" size="sm" disabled={busy} onClick={() => { setNotice(""); setDecision({ kind: "cancel", request: row }); }}>
                          {t("crqWithdraw", "Withdraw invitation")}
                        </Button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <EmptyState size="inline" title={t("crqNoInvitations", "No invitations are waiting for a doctor's answer.")} />
          )}
        </WbBody>
      </WbCard>

      {decided.length ? (
        <WbCard aria-labelledby="crq-decided-title">
          <WbHeader title={t("crqDecided", "Decided")} titleId="crq-decided-title" meta={<span className="tabular-nums">{decided.length}</span>} />
          <WbBody className={CTBL.wrap} flush>
            <table className={cn(CTBL.table, "@4xl/tbl:table-fixed")} role="table">
              {cols}
              <thead className={CTBL.head} role="rowgroup">
                <tr role="row">
                  {th(col.doctor)}
                  {th(col.specialty)}
                  {th(col.initiated)}
                  {th(col.received)}
                  {th(col.status, true)}
                </tr>
              </thead>
              <tbody className={CTBL.body} role="rowgroup">
                {history.pageRows.map((row) => (
                  <tr className={CTBL.row} key={row.id} role="row">
                    <td className={cn(CTBL.td, CTBL.lead)} role="cell">{who(row)}</td>
                    <td className={CTBL.td} data-label={col.specialty} role="cell">{specialtyOf(row)}</td>
                    <td className={CTBL.td} data-label={col.initiated} role="cell">{t(`reqInitiatedBy_${row.initiated_by}`, row.initiated_by)}</td>
                    <td className={cn(CTBL.td, "whitespace-nowrap tabular-nums")} data-label={col.received} role="cell">{when(row.created_at, lang)}</td>
                    <td className={cn(CTBL.td, "@4xl/tbl:text-right")} data-label={col.status} role="cell">
                      <Badge dot tone={statusTone(row.status)}>{statusOf(row)}</Badge>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </WbBody>
          <ListFooter from={history.from} label={copy.decidedPages} onPageChange={history.setPage} page={history.page} to={history.to} total={history.total} totalPages={history.totalPages} />
        </WbCard>
      ) : null}

      <ConfirmDialog
        busy={busy}
        body={confirmBody.replace("{name}", decision ? nameOf(decision.request) : "")}
        confirmLabel={decision?.kind === "approve" ? t("cdApprove", "Approve") : decision?.kind === "reject" ? t("crqDecline", "Decline") : t("crqWithdraw", "Withdraw invitation")}
        onCancel={() => setDecision(null)}
        onConfirm={() => void decide()}
        open={decision !== null}
        title={confirmTitle}
        tone={decision?.kind === "approve" ? "primary" : "danger"}
      />
    </div>
  );
}

/** Badge tone for a decided membership's status; unknown statuses stay neutral. */
function statusTone(status: string): "success" | "danger" | "warning" | "neutral" {
  if (status === "active") return "success";
  if (status === "rejected") return "danger";
  if (status === "suspended") return "warning";
  return "neutral";
}

function when(value: unknown, lang: LanguageCode): string {
  if (typeof value !== "string") return dash;
  return formatDateTime(lang, value, { day: "numeric", month: "short", year: "numeric" }) || dash;
}
