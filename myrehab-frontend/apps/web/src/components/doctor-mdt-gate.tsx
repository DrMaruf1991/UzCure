"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { ArrowRight, Check, FileText, KeyRound, Plus, RefreshCw, Search, Video } from "lucide-react";

import { UnsavedChangesGuard } from "@/components/uz/unsaved-changes-guard";
import { ConfirmDialog } from "@/components/uz/confirm-dialog";
import { Avatar, Badge, Button } from "@/components/uz/primitives";
import { Alert } from "@/components/uz/ui/alert";
import { SegmentedControl } from "@/components/uz/ui/choice";
import { DateTimePicker, Input, Label, SearchInput, Select, Textarea } from "@/components/uz/ui/field";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { Drawer, Modal } from "@/components/uz/ui/modal";
import { TabPanel, Tabs } from "@/components/uz/ui/tabs";
import { notify } from "@/components/uz/ui/toast";
import { Tooltip } from "@/components/uz/ui/tooltip";
import { WbBody, WbCard, WbFacts, WbFooter, WbHeader, WbIdentity, WbList, WbListRow, WbStepMark } from "@/components/uz/workbench";

import { apiFetch } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import { workspaceGateState } from "@/components/uz/workspace-gate";
import { MdtVideoCall, type MdtCall } from "@/components/mdt-video-call";
import { MdtPatientRecord } from "@/components/mdt-patient-record";
import { EmptyState, ErrorState, ForbiddenState, LoadingState, SignedOutState } from "@/components/uz/states";
import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { useSpecialtyNames } from "@/lib/specialties";
import { countFrom, expectObject, expectOptionalArray, readObject } from "@/lib/payload";
import { mdtCopy } from "@/lib/mdt-copy";
import { cn } from "@/lib/utils";

type MdtSession = {
  session_id: number;
  patient_id?: number | null;
  patient_label?: string | null;
  status?: string | null;
  conference_type?: string | null;
  urgency?: string | null;
  scheduled_start?: string | null;
  scheduled_end?: string | null;
  timezone?: string | null;
  source_scope?: string | null;
  requesting_doctor_id?: number | null;
  requesting_doctor_name?: string | null;
  invitations?: Array<{ user_id: number; status: string; name?: string | null; clinic_name?: string | null }>;
};

type MdtInvitation = {
  invitation_id: number;
  session_id: number;
  status?: string | null;
  channel?: string | null;
  urgency?: string | null;
  requesting_doctor_name?: string | null;
  scheduled_start?: string | null;
  session?: MdtSession | null;
};

type MdtAccessRequest = {
  request_id: number;
  status?: string | null;
  requested_scope?: string | null;
  approved_scope?: string | null;
  clinical_question?: string | null;
  requested_specialty?: string | null;
  urgency?: string | null;
  requesting_doctor_name?: string | null;
  owning_doctor_name?: string | null;
  owning_clinic_name?: string | null;
  requesting_clinic_name?: string | null;
  created_at?: string | null;
  case_packet_preview?: {
    available?: boolean;
    patient_label?: string | null;
    approved_scope?: string | null;
    clinical_question?: string | null;
  } | null;
};

type MdtDashboard = {
  today_meetings: MdtSession[];
  upcoming_meetings: MdtSession[];
  pending_invitations: MdtInvitation[];
  pending_access_requests: MdtAccessRequest[];
  live_meetings: MdtSession[];
  completed_recent: MdtSession[];
  decisions_pending: number;
  notification_status: string;
  notification_note?: string | null;
  notification_leads?: Record<string, string> | null;
};

type PatientOption = { patient_id: number; label: string; clinic_id?: number | null };
type DoctorOption = {
  user_id: number;
  full_name?: string | null;
  specialty?: string | null;
  clinic_name?: string | null;
  is_verified?: boolean | null;
  access_scope?: string | null;
};
type ApprovedAccessOption = MdtAccessRequest & {
  request_id: number;
  case_packet_preview?: {
    available?: boolean;
    patient_label?: string | null;
    approved_scope?: string | null;
    clinical_question?: string | null;
  } | null;
};

type PlanChangeProposal = {
  proposal_id: number;
  decision_id: number;
  current_plan_id?: number | null;
  proposed_by_name?: string | null;
  clinical_reason: string;
  impact?: Record<string, unknown> | null;
  status: string;
  resulting_plan_id?: number | null;
  decided_at?: string | null;
  created_at?: string | null;
};

type SessionAuditEvent = {
  id: number;
  event_type: string;
  actor_id: number;
  details?: Record<string, unknown> | null;
  created_at?: string | null;
};

type CasePacket = {
  patient_label?: string | null;
  privacy_level?: string | null;
  question_for_mdt?: string | null;
  reason_referral?: string | null;
  clinical_detail_redacted?: boolean;
};

type SessionDecision = {
  decision_id: number;
  decision_type: string;
  summary: string;
  rationale?: string | null;
  owner_user_id?: number | null;
  owner_name?: string | null;
  due_date?: string | null;
  status: string;
  created_at?: string | null;
};

type SessionRecommendation = {
  recommendation_id: number;
  author_name?: string | null;
  author_role?: string | null;
  specialty?: string | null;
  assessment: string;
  recommendation: string;
  rationale?: string | null;
  contraindications?: string | null;
  confidence?: string | null;
  rehab_plan_modification_suggested?: string;
  follow_up?: string | null;
  created_at?: string | null;
};

type CaseDetail = {
  session: MdtSession | null;
  auditTail: SessionAuditEvent[];
  casePacket: CasePacket | null;
  decisions: SessionDecision[];
  recommendations: SessionRecommendation[];
};

type CaseDetailState = "idle" | "loading" | "ready" | "error";

type JoinState =
  | { kind: "idle" }
  | { kind: "checking"; sessionId: number }
  | { kind: "refused"; sessionId: number; reason: string; opensAt: string | null }
  | { kind: "live"; sessionId: number; call: MdtCall }
  | { kind: "error"; sessionId: number };

// Audit event types actually written by _audit() in mdt_coordination.py
// (verified 2026-09-14). An event this map does not name still renders —
// de-snaked, same policy as lib/specialties.ts — rather than disappearing.
const MDT_EVENT_KEYS: Readonly<Record<string, string>> = Object.freeze({
  session_draft_saved: "mdtAuditDraftSaved",
  conference_scheduled: "mdtAuditScheduled",
  session_updated: "mdtAuditSessionUpdated",
  invitation_sent: "mdtAuditInvitationSent",
  invites_sent: "mdtAuditInvitesSent",
  invitation_accept: "mdtAuditInvitationAccept",
  invitation_decline: "mdtAuditInvitationDecline",
  invitation_delegate: "mdtAuditInvitationDelegate",
  invitation_revoked: "mdtAuditInvitationRevoked",
  invitation_expired: "mdtAuditInvitationExpired",
  participant_joined: "mdtAuditParticipantJoined",
  join_video: "mdtAuditJoinVideo",
  decision_saved: "mdtAuditDecisionSaved",
  recommendation_saved: "mdtAuditRecommendationSaved",
  chat_message: "mdtAuditChatMessage",
  file_upload: "mdtAuditFileUpload",
  session_closed: "mdtAuditSessionClosed",
});

function eventTypeLabel(value: string, t: (key: string, fallback?: string) => string): string {
  const key = MDT_EVENT_KEYS[value];
  return key ? t(key, "") || t("planFieldOther", "Other detail") : t("planFieldOther", "Other detail");
}

type State = "loading" | "signed-out" | "forbidden" | "ready" | "error";

const MDT_TERM_KEYS: Readonly<Record<string, string>> = Object.freeze({
  routine: "mdtTermRoutine",
  within_48h: "mdtTermWithin48h",
  urgent_today: "mdtTermUrgentToday",
  urgent: "mdtTermUrgent",
  normal: "mdtTermNormal",
  high: "mdtTermHigh",
  scheduled: "mdtTermScheduled",
  invitations_sent: "mdtTermInvitationsSent",
  accepted: "mdtTermAccepted",
  live_now: "mdtTermLiveNow",
  completed: "mdtTermCompleted",
  cancelled: "mdtTermCancelled",
  pending: "mdtTermPending",
  clarification_requested: "mdtTermClarificationRequested",
  approved: "mdtTermApproved",
  rejected: "mdtTermRejected",
  declined: "mdtTermDeclined",
  regular: "mdtTermRegular",
  discharge_planning: "mdtTermDischargePlanning",
  case_review: "mdtTermCaseReview",
  in_app: "mdtTermInApp",
  sms: "mdtTermSms",
  email: "mdtTermEmail",
  assigned: "mdtTermAssigned",
  clinic: "mdtTermClinic",
  own_clinic: "mdtTermClinic",
  external_request: "mdtExternalAccessTitle",
  full_case: "mdtTermFullCase",
  limited_clinical_packet: "mdtTermLimitedClinicalPacket",
  anonymized_second_opinion: "mdtTermAnonymizedSecondOpinion",
});

/* A server code this screen has no word for is named generically in the
   reader's language (planFieldOther); a code is never turned into English
   words (translation root, 2026-10-11). */

function localDateTimeValue(offsetMinutes = 60) {
  const next = new Date(Date.now() + offsetMinutes * 60_000);
  next.setSeconds(0, 0);
  const pad = (value: number) => String(value).padStart(2, "0");
  return [
    next.getFullYear(),
    pad(next.getMonth() + 1),
    pad(next.getDate()),
  ].join("-") + `T${pad(next.getHours())}:${pad(next.getMinutes())}`;
}

async function readJsonObject(response: Response, label: string) {
  return readObject<Record<string, unknown>>(response, label);
}

function responseErrorMessage(body: unknown, fallback: string) {
  if (body && typeof body === "object") {
    const record = body as Record<string, unknown>;
    if (typeof record.detail === "string") return record.detail;
    const error = record.error;
    if (error && typeof error === "object") {
      const errorRecord = error as Record<string, unknown>;
      if (typeof errorRecord.message === "string") return errorRecord.message;
      if (typeof errorRecord.code === "string") return errorRecord.code;
    }
    if (typeof record.message === "string") return record.message;
  }
  return fallback;
}

function mutationSummary(body: Record<string, unknown> | null, t: (key: string, fallback: string) => string) {
  if (!body) return null;
  const session = body.session && typeof body.session === "object" ? body.session as MdtSession : null;
  if (session) {
    return {
      title: session.patient_label || `${t("sessionIdLabelPrefix", "Session #")}${session.session_id}`,
      meta: [session.status, session.conference_type, session.scheduled_start].filter(Boolean).join(" · "),
    };
  }
  const request = body.access_request && typeof body.access_request === "object" ? body.access_request as MdtAccessRequest : null;
  if (request) {
    return {
      title: `${t("requestIdLabelPrefix", "Request #")}${request.request_id}`,
      meta: [request.status, request.requested_scope, request.urgency].filter(Boolean).join(" · "),
    };
  }
  return null;
}

export function DoctorMdtGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const copy = mdtCopy[lang];
  /* The ONE way a component names specialties: useSpecialtyNames() subscribes
     to the shared vocabulary (one request per page) and binds the reader's
     language, so `.label(value)` is what `specialtyLabel(value, lang)` was.
     `specialtyLabel` itself is module-private and not exported. */
  const specialties = useSpecialtyNames();
  const [state, setState] = useState<State>("loading");
  const [payload, setPayload] = useState<MdtDashboard | null>(null);
  const [patients, setPatients] = useState<PatientOption[]>([]);
  const [doctors, setDoctors] = useState<DoctorOption[]>([]);
  const [approvedAccess, setApprovedAccess] = useState<ApprovedAccessOption[]>([]);
  const [patientQuery, setPatientQuery] = useState("");
  const [doctorQuery, setDoctorQuery] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [createOpen, setCreateOpen] = useState(false);
  const [accessOpen, setAccessOpen] = useState(false);
  const [workTab, setWorkTab] = useState<"recommendation" | "stance" | "proposal">("recommendation");
  const [caseDetailFor, setCaseDetailFor] = useState<number | null>(null);
  const caseRef = useRef<HTMLDivElement>(null);
  const [selectedSessionId, setSelectedSessionId] = useState<number | null>(null);
  const [proposals, setProposals] = useState<PlanChangeProposal[]>([]);
  const [caseDetail, setCaseDetail] = useState<CaseDetail | null>(null);
  const [caseDetailState, setCaseDetailState] = useState<CaseDetailState>("idle");
  const [join, setJoin] = useState<JoinState>({ kind: "idle" });
  const [recommendationForm, setRecommendationForm] = useState({
    assessment: "",
    recommendation: "",
    rationale: "",
    contraindications: "",
    confidence: "moderate",
    rehabChange: "no",
    followUp: "",
  });
  const [stanceForm, setStanceForm] = useState({ decisionId: "", stance: "agree", comment: "" });
  const [actionForm, setActionForm] = useState({ decisionId: "", ownerUserId: "", action: "", dueDate: "" });
  const [proposalForm, setProposalForm] = useState({
    decisionId: "",
    currentPlanId: "",
    clinicalReason: "",
    impact: "",
  });
  const [proposalDecision, setProposalDecision] = useState({ note: "", rejectionReason: "" });
  const emptyCreateForm = () => ({
    patientId: "",
    sourceScope: "own_clinic",
    accessRequestId: "",
    conferenceType: "case_review",
    urgency: "routine",
    scheduledStart: localDateTimeValue(90),
    question: "",
    reason: "",
    privacyLevel: "full_case",
    invitedDoctorIds: [] as number[],
  });
  const [createForm, setCreateForm] = useState(emptyCreateForm);
  const [confirmProposal, setConfirmProposal] = useState<{ id: number; kind: "approve" | "reject" } | null>(null);
  const [accessForm, setAccessForm] = useState({
    remotePatientId: "",
    owningClinicId: "",
    requestedScope: "limited_clinical_packet",
    urgency: "routine",
    reason: "",
    clinicalQuestion: "",
    requestedSpecialty: "",
  });

  const term = useCallback(
    (value?: string | null) => {
      if (!value) return t("mdtNotRecorded", "Not recorded");
      if (value === "pending_approval") return copy.pendingApproval;
      const key = MDT_TERM_KEYS[value];
      return key ? t(key, "") || t("planFieldOther", "Other detail") : t("planFieldOther", "Other detail");
    },
    [copy.pendingApproval, t],
  );

  // `new Date(v).toLocaleString(lang)` bypassed the shared formatter, so MDT
  // meeting times were the one place in the app that did not get Uzbek month
  // names — Intl has no Uzbek calendar data, which is exactly why
  // lib/i18n/datetime.ts exists and substitutes them.
  //
  // Two behaviours are deliberately preserved, not "cleaned up":
  //   - date AND time. formatDateTime's default options are date-only; dropping
  //     the time from a scheduled multidisciplinary meeting would be a clinical
  //     regression, so the explicit option set is passed.
  //   - the "Not scheduled" fallback for a missing value.
  // And one is fixed: an unparseable timestamp used to render the literal string
  // "Invalid Date" (verified: new Date('not-a-date').toLocaleString('uz')).
  // formatDateTime returns '' for anything unparseable, so `||` now routes both
  // the missing and the malformed case to the same honest fallback.
  const when = useCallback(
    (value?: string | null) =>
      formatDateTime(lang, value, {
        day: "numeric",
        month: "short",
        year: "numeric",
        hour: "2-digit",
        minute: "2-digit",
      }) || t("mdtNotScheduled", "Not scheduled"),
    [lang, t],
  );

  const loadDashboard = useCallback(async () => {
    const response = await apiFetch("/mdt/dashboard");
    if (response.status === 401) {
      setState("signed-out");
      return;
    }
    if (response.status === 403) {
      setState("forbidden");
      return;
    }
    if (!response.ok) throw new Error("mdt dashboard");
    const body = await readJsonObject(response, "MDT dashboard");
    const nextPayload: MdtDashboard = {
      today_meetings: expectOptionalArray<MdtSession>(body.today_meetings, "MDT today_meetings"),
      upcoming_meetings: expectOptionalArray<MdtSession>(body.upcoming_meetings, "MDT upcoming_meetings"),
      pending_invitations: expectOptionalArray<MdtInvitation>(body.pending_invitations, "MDT pending_invitations"),
      pending_access_requests: expectOptionalArray<MdtAccessRequest>(body.pending_access_requests, "MDT pending_access_requests"),
      live_meetings: expectOptionalArray<MdtSession>(body.live_meetings, "MDT live_meetings"),
      completed_recent: expectOptionalArray<MdtSession>(body.completed_recent, "MDT completed_recent"),
      decisions_pending: countFrom(body.decisions_pending),
      notification_status: typeof body.notification_status === "string" ? body.notification_status : "not reported",
      notification_note: typeof body.notification_note === "string" ? body.notification_note : null,
      notification_leads: body.notification_leads && typeof body.notification_leads === "object" ? (body.notification_leads as Record<string, string>) : null,
    };
    setPayload(nextPayload);
    setState("ready");
  }, []);

  const loadPatients = useCallback(async (q = "") => {
    const response = await apiFetch(`/mdt/patients/search?q=${encodeURIComponent(q)}`);
    if (!response.ok) return;
    const body = await readJsonObject(response, "MDT patient search");
    setPatients(expectOptionalArray<PatientOption>(body.results, "MDT patient results"));
  }, []);

  const loadDoctors = useCallback(async (search = "", patientId = "") => {
    const forPatient = patientId ? `&patient_id=${encodeURIComponent(patientId)}` : "";
    const response = await apiFetch(`/mdt/eligible-doctors?search=${encodeURIComponent(search)}&limit=20${forPatient}`);
    if (!response.ok) return;
    const body = await readJsonObject(response, "MDT eligible doctors");
    setDoctors(expectOptionalArray<DoctorOption>(body.doctors, "MDT eligible doctors"));
  }, []);

  const [sessionDoctors, setSessionDoctors] = useState<DoctorOption[]>([]);
  const [inviteMoreIds, setInviteMoreIds] = useState<number[]>([]);

  const loadSessionDoctors = useCallback(async (patientId?: number | null) => {
    if (!patientId) return setSessionDoctors([]);
    const response = await apiFetch(`/mdt/eligible-doctors?limit=20&patient_id=${patientId}`);
    if (!response.ok) return setSessionDoctors([]);
    const body = await readJsonObject(response, "MDT session doctors");
    setSessionDoctors(expectOptionalArray<DoctorOption>(body.doctors, "MDT session doctors"));
  }, []);

  const loadApprovedAccess = useCallback(async () => {
    const response = await apiFetch("/mdt/access-requests/approved");
    if (!response.ok) return;
    const body = await readJsonObject(response, "MDT approved access");
    setApprovedAccess(expectOptionalArray<ApprovedAccessOption>(body.requests, "MDT approved access"));
  }, []);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const gate = workspaceGateState(session, "doctor");
        if (gate === "loading") return;
        if (gate === "signed-out" || gate === "forbidden") {
          if (active) setState(gate);
          return;
        }
        if (gate === "error") throw new Error("session");
        await loadDashboard();
        await Promise.all([loadPatients(), loadDoctors(), loadApprovedAccess()]);
      } catch {
        if (active) setState("error");
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [loadApprovedAccess, loadDashboard, loadDoctors, loadPatients, session, session.status]);

  const totals = useMemo(() => {
    if (!payload) return null;
    return {
      today: payload.today_meetings.length,
      live: payload.live_meetings.length,
      invitations: payload.pending_invitations.length,
      access: payload.pending_access_requests.length,
      decisions: payload.decisions_pending,
    };
  }, [payload]);

  const allSessions = useMemo(() => {
    if (!payload) return [];
    const seen = new Set<number>();
    return [...payload.live_meetings, ...payload.today_meetings, ...payload.upcoming_meetings]
      .filter((item) => {
        if (seen.has(item.session_id)) return false;
        seen.add(item.session_id);
        return true;
      })
      .slice(0, 24);
  }, [payload]);

  const canWrite = !session.readOnly;

  const loadPlanProposals = useCallback(async (sessionId: number) => {
    const response = await apiFetch(`/mdt/sessions/${sessionId}/plan-change-proposals`);
    if (!response.ok) {
      setProposals([]);
      return;
    }
    const body = await readJsonObject(response, "mdt plan proposals");
    setProposals(expectOptionalArray<PlanChangeProposal>(body.proposals, "mdt plan proposals"));
  }, []);

  // Case detail (DD-12): the summary, clinical question, participants,
  // decisions, recommendations and audit trail the server already holds for
  // this session — read-only, distinct from the write forms below it. Each
  // call degrades independently: a session that has no case-packet access
  // (redacted cross-clinic view) or no decisions yet still renders the parts
  // that did answer, rather than failing the whole panel.
  const loadCaseDetail = useCallback(async (sessionId: number) => {
    setCaseDetailState("loading");
    try {
      const [sessionRes, packetRes, decisionsRes, recsRes] = await Promise.all([
        apiFetch(`/mdt/sessions/${sessionId}`),
        apiFetch(`/mdt/sessions/${sessionId}/case-packet`),
        apiFetch(`/mdt/sessions/${sessionId}/decisions`),
        apiFetch(`/mdt/sessions/${sessionId}/recommendations`),
      ]);
      if (!sessionRes.ok) throw new Error(`mdt session detail ${sessionRes.status}`);
      const sessionBody = await readJsonObject(sessionRes, "mdt session detail");
      const sessionObj = sessionBody.session
        ? expectObject<MdtSession>(sessionBody.session, "mdt session detail session")
        : null;
      const auditTail = expectOptionalArray<SessionAuditEvent>(sessionBody.audit_tail, "mdt audit tail");

      let casePacket: CasePacket | null = null;
      if (packetRes.ok) {
        const packetBody = await readJsonObject(packetRes, "mdt case packet");
        casePacket = packetBody.case_packet
          ? expectObject<CasePacket>(packetBody.case_packet, "mdt case packet")
          : null;
      }

      let decisions: SessionDecision[] = [];
      if (decisionsRes.ok) {
        const decisionsBody = await readJsonObject(decisionsRes, "mdt decisions");
        decisions = expectOptionalArray<SessionDecision>(decisionsBody.decisions, "mdt decisions");
      }

      let recommendations: SessionRecommendation[] = [];
      if (recsRes.ok) {
        const recsBody = await readJsonObject(recsRes, "mdt recommendations");
        recommendations = expectOptionalArray<SessionRecommendation>(
          recsBody.recommendations,
          "mdt recommendations",
        );
      }

      setCaseDetail({ session: sessionObj, auditTail, casePacket, decisions, recommendations });
      setCaseDetailFor(sessionId);
      setCaseDetailState("ready");
      void loadSessionDoctors(sessionObj?.patient_id);
    } catch {
      setCaseDetailState("error");
    }
  }, [loadSessionDoctors]);

  const failed = (error: unknown) =>
    notify({ status: "error", title: copy.actionFailed, description: error instanceof Error ? error.message : t("commonUnexpectedError", "Unexpected error") });

  async function mutate(label: string, fn: () => Promise<Response>, successKey: string, fallback: string, onSuccess?: () => void) {
    setBusy(label);
    try {
      const response = await fn();
      const body = await response.json().catch(() => ({}));
      if (!response.ok) {
        const errorDetail = responseErrorMessage(body, `${response.status}`);
        throw new Error(errorDetail);
      }
      const summary = mutationSummary(body, t);
      // Toasts, from the kit: the outcome is announced (Base UI's live region)
      // and stays in view wherever on this long page the doctor acted.
      notify({ title: t(successKey, fallback), description: summary ? [summary.title, summary.meta].filter(Boolean).join(" · ") : undefined });
      onSuccess?.();
      await Promise.all([
        loadDashboard(),
        loadApprovedAccess(),
        selectedSessionId ? loadPlanProposals(selectedSessionId) : Promise.resolve(),
        selectedSessionId ? loadCaseDetail(selectedSessionId) : Promise.resolve(),
      ]);
    } catch (error) {
      failed(error);
    } finally {
      setBusy(null);
    }
  }

  const inviteMore = async () => {
    if (!selectedSessionId || !inviteMoreIds.length) return;
    setBusy("invite-more");
    try {
      const response = await apiFetch(`/mdt/sessions/${selectedSessionId}/invite`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ invited_doctor_ids: inviteMoreIds, channel: "in_app" }),
      });
      const body = (await response.json().catch(() => ({}))) as { refused_invitees?: Array<{ user_id: number }> };
      if (!response.ok) throw new Error(responseErrorMessage(body, `${response.status}`));
      const refused = (body.refused_invitees ?? []).map((r) => sessionDoctors.find((d) => d.user_id === r.user_id)?.full_name ?? `#${r.user_id}`);
      if (refused.length) notify({ status: "warning", title: fill(t("mdtInviteRefused", "Not invited: {names}. They need an approved access request for this patient."), { names: refused.join(", ") }) });
      else notify({ title: t("mdtInvitesSent", "Invitations sent.") });
      setInviteMoreIds([]);
      await loadCaseDetail(selectedSessionId);
    } catch (error) {
      failed(error);
    } finally {
      setBusy(null);
    }
  };

  const submitCreate = () =>
    mutate(
      "create",
      () =>
        apiFetch("/mdt/sessions", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            patient_id: Number(createForm.patientId),
            source_scope: createForm.sourceScope,
            access_request_id: createForm.accessRequestId ? Number(createForm.accessRequestId) : undefined,
            conference_type: createForm.conferenceType,
            urgency: createForm.urgency,
            scheduled_start: createForm.scheduledStart ? new Date(createForm.scheduledStart).toISOString() : undefined,
            scheduled_end: createForm.scheduledStart ? new Date(new Date(createForm.scheduledStart).getTime() + 45 * 60_000).toISOString() : undefined,
            timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Tashkent",
            question: createForm.question,
            reason_referral: createForm.reason,
            requested_specialties: [],
            privacy_level: createForm.privacyLevel,
            include_documents: { selected_scope: createForm.privacyLevel },
            invited_doctor_ids: createForm.invitedDoctorIds,
          }),
        }),
      "mdtMade",
      "Session created",
      // A saved referral is no longer unsaved: the form clears so the guard stands down.
      () => {
        setCreateForm(emptyCreateForm());
        setCreateOpen(false);
      },
    );

  const submitAccessRequest = () =>
    mutate(
      "access",
      () =>
        apiFetch("/mdt/access-requests", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            remote_patient_id: accessForm.remotePatientId,
            owning_clinic_id: Number(accessForm.owningClinicId),
            requested_scope: accessForm.requestedScope,
            urgency: accessForm.urgency,
            reason: accessForm.reason,
            clinical_question: accessForm.clinicalQuestion,
            requested_specialty: accessForm.requestedSpecialty || undefined,
          }),
        }),
      "mdtAccessRequestSubmitted",
      "Access request submitted.",
      () => setAccessOpen(false),
    );

  const respondInvitation = (invitationId: number, action: "accept" | "decline") =>
    mutate(
      `invite-${invitationId}-${action}`,
      () =>
        apiFetch(`/mdt/invitations/${invitationId}/respond`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action }),
        }),
      action === "accept" ? "mdtInviteAccepted" : "mdtInviteDeclined",
      action === "accept" ? "Invitation accepted." : "Invitation declined.",
    );

  const leaveCall = useCallback(() => setJoin({ kind: "idle" }), []);

  const joinCall = useCallback(
    async (sessionId: number) => {
      setJoin({ kind: "checking", sessionId });
      try {
        const response = await apiFetch(`/mdt/sessions/${sessionId}/join`, { method: "POST" });
        if (!response.ok) throw new Error(`mdt join ${response.status}`);
        const body = await readJsonObject(response, "mdt join");
        const video = body.video_sdk && typeof body.video_sdk === "object" ? (body.video_sdk as Record<string, unknown>) : null;
        if (body.join_allowed === true && video && typeof video.token === "string" && typeof video.session_name === "string") {
          setJoin({
            kind: "live",
            sessionId,
            call: {
              token: video.token,
              sessionName: video.session_name,
              displayName: typeof body.display_name === "string" ? body.display_name : t("mdtDoctorFallbackName", "Doctor"),
            },
          });
          return;
        }
        setJoin({
          kind: "refused",
          sessionId,
          reason: typeof body.reason === "string" ? body.reason : "video_unavailable",
          opensAt: typeof body.opens_at === "string" ? body.opens_at : null,
        });
      } catch {
        setJoin({ kind: "error", sessionId });
      }
    },
    [t],
  );

  const selectSession = (sessionId: number, path: "join" | "case-packet" | "decisions") => {
    setSelectedSessionId(sessionId);
    if (typeof window !== "undefined") {
      const url = new URL(window.location.href);
      url.searchParams.set("session", String(sessionId));
      window.history.replaceState(window.history.state, "", url);
    }
    // Opening a case (or another one) ends any call in progress; Join opens this case's.
    if (path === "join") void joinCall(sessionId);
    else setJoin({ kind: "idle" });
    void Promise.all([loadPlanProposals(sessionId), loadCaseDetail(sessionId)]);
    // Below xl the case opens under the list, and on a wide screen the list may
    // be scrolled past it: bring the opened case's top into view either way.
    if (typeof window !== "undefined") {
      window.requestAnimationFrame(() => {
        const node = caseRef.current;
        if (!node) return;
        const narrow = window.matchMedia("(max-width: 1279px)").matches;
        if (narrow || node.getBoundingClientRect().top < 0) node.scrollIntoView({ block: "start" });
      });
    }
  };

  const joinRefusal = (reason: string, opensAt: string | null) => {
    if (reason === "too_early") return fill(t("mdtJoinOpensAt", "The call opens at {time}."), { time: when(opensAt) });
    if (reason === "closed") return t("mdtJoinClosed", "The case conference is closed; its call has ended.");
    if (reason === "not_scheduled") return t("mdtJoinNotScheduled", "The case conference has no scheduled time, so its call cannot open.");
    return t("mdtJoinVideoUnavailable", "Video is not available for this case conference right now.");
  };

  // A selected session in the URL (?session=) is reopened after the dashboard
  // loads, once, so a refresh lands on the same case (board final round, 15).
  const restoredSession = useRef(false);
  useEffect(() => {
    if (restoredSession.current || state !== "ready" || typeof window === "undefined") return;
    const fromUrl = Number(new URLSearchParams(window.location.search).get("session"));
    if (Number.isInteger(fromUrl) && fromUrl > 0) {
      restoredSession.current = true;
      // deferred: the restore is a navigation, not part of this render
      window.setTimeout(() => selectSession(fromUrl, "decisions"), 0);
    }
    // selectSession is stable for the life of the gate; the effect keys on readiness only
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [state]);

  const submitRecommendation = () => {
    if (!selectedSessionId) return;
    void mutate(
      `recommendation-${selectedSessionId}`,
      () =>
        apiFetch(`/mdt/sessions/${selectedSessionId}/recommendations`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            assessment: recommendationForm.assessment,
            recommendation: recommendationForm.recommendation,
            rationale: recommendationForm.rationale || undefined,
            contraindications: recommendationForm.contraindications || undefined,
            confidence: recommendationForm.confidence,
            rehab_plan_modification_suggested: recommendationForm.rehabChange,
            follow_up: recommendationForm.followUp || undefined,
            evidence: [],
          }),
        }),
      "mdtRecommendationSaved",
      "Recommendation saved.",
    );
  };

  const submitStance = () => {
    if (!selectedSessionId || !stanceForm.decisionId) return;
    void mutate(
      `stance-${selectedSessionId}`,
      () =>
        apiFetch(`/mdt/sessions/${selectedSessionId}/decisions/${Number(stanceForm.decisionId)}/stance`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ stance: stanceForm.stance, comment: stanceForm.comment || undefined }),
        }),
      "mdtStanceSaved",
      "Decision stance recorded.",
    );
  };

  const submitActionItem = () => {
    if (!selectedSessionId) return;
    void mutate(
      `action-${selectedSessionId}`,
      () =>
        apiFetch(`/mdt/sessions/${selectedSessionId}/actions`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            decision_id: actionForm.decisionId ? Number(actionForm.decisionId) : undefined,
            owner_user_id: Number(actionForm.ownerUserId || session.userId),
            action: actionForm.action,
            due_date: actionForm.dueDate ? new Date(actionForm.dueDate).toISOString() : undefined,
          }),
        }),
      "mdtActionItemSaved",
      "Action item created.",
    );
  };

  const submitPlanProposal = () => {
    const decisionId = proposalForm.decisionId || stanceForm.decisionId;
    if (!selectedSessionId || !decisionId) return;
    let impact: Record<string, unknown> = {};
    if (proposalForm.impact.trim()) {
      try {
        impact = JSON.parse(proposalForm.impact) as Record<string, unknown>;
      } catch {
        notify({ status: "error", title: t("mdtImpactJsonInvalid", "Impact must be valid JSON.") });
        return;
      }
    }
    void mutate(
      `proposal-${selectedSessionId}`,
      () =>
        apiFetch(`/mdt/sessions/${selectedSessionId}/plan-change-proposals`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            decision_id: Number(decisionId),
            current_plan_id: proposalForm.currentPlanId ? Number(proposalForm.currentPlanId) : undefined,
            clinical_reason: proposalForm.clinicalReason,
            impact,
          }),
        }),
      "mdtPlanProposalSaved",
      "Plan-change proposal created.",
    );
  };

  const approveProposal = (proposalId: number) =>
    void mutate(
      `proposal-approve-${proposalId}`,
      () =>
        apiFetch(`/mdt/plan-change-proposals/${proposalId}/approve`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ approval_note: proposalDecision.note || undefined }),
        }),
      "mdtPlanProposalApproved",
      "Proposal approved into a new plan version.",
    );

  const rejectProposal = (proposalId: number) => {
    if (!proposalDecision.rejectionReason.trim()) {
      notify({ status: "error", title: t("mdtRejectReasonRequired", "Enter the clinical reason before rejecting this proposal.") });
      return;
    }
    void mutate(
      `proposal-reject-${proposalId}`,
      () =>
        apiFetch(`/mdt/plan-change-proposals/${proposalId}/reject`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ rejection_reason: proposalDecision.rejectionReason.trim() }),
        }),
      "mdtPlanProposalRejected",
      "Proposal rejected.",
    );
  };

  if (state === "loading") return <LoadingState label={t("docMdtLoading", "Loading the MDT centre")} rows={4} />;
  if (state === "signed-out") return <SignedOutState description={t("docMdtSignedOut", "Sign in before any MDT session, invitation, access request, or decision record is requested.")} />;
  if (state === "forbidden") return <ForbiddenState description={t("docMdtForbidden", "Your current role cannot open doctor-scoped case conference coordination data.")} />;
  if (state === "error" || !payload || !totals) {
    return (
      <ErrorState
        title={t("docMdtErrorTitle", "We could not load case conference data.")}
        description={t("docMdtErrorBody", "No cached, demo, or substitute data was used. Try again when the clinical coordination service is available.")}
        onRetry={() => window.location.reload()}
      />
    );
  }

  // Ten fields with no protection: a sidebar click threw the whole referral
  // away. Dirty means something clinical was typed or chosen and not yet saved.
  const createDirty = (() => {
    const blank = emptyCreateForm();
    return (Object.keys(blank) as Array<keyof typeof blank>).some((key) => {
      if (key === "scheduledStart") return false; // a default the user did not choose
      return JSON.stringify(createForm[key]) !== JSON.stringify(blank[key]);
    });
  })();
  const createReady =
    canWrite &&
    Number(createForm.patientId) > 0 &&
    createForm.question.trim().length >= 3 &&
    createForm.reason.trim().length >= 3 &&
    createForm.invitedDoctorIds.length > 0 &&
    Boolean(createForm.scheduledStart);
  const accessReady =
    canWrite &&
    accessForm.remotePatientId.trim().length > 0 &&
    Number(accessForm.owningClinicId) > 0 &&
    accessForm.reason.trim().length >= 3 &&
    accessForm.clinicalQuestion.trim().length >= 3;

  /* ------------------------------------------------------------ helpers -- */

  const shortWhen = (value?: string | null) =>
    formatDateTime(lang, value, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) || t("mdtNotScheduled", "Not scheduled");
  const sessionName = (item: { session_id: number; patient_label?: string | null }) =>
    item.patient_label || fill(t("mdtSessionNumber", "Session {id}"), { id: item.session_id });
  const statusTone = (value?: string | null) =>
    value === "live_now" ? "success" : value === "accepted" || value === "approved" ? "brand" : value === "completed" ? "success" : value === "cancelled" || value === "declined" || value === "rejected" ? "danger" : value === "pending" || value === "pending_approval" || value === "clarification_requested" ? "warning" : "neutral";
  const urgencyTone = (value?: string | null) => (value === "urgent_today" || value === "urgent" ? "danger" : value === "within_48h" || value === "high" ? "warning" : "neutral");

  const liveIds = new Set(payload.live_meetings.map((item) => item.session_id));
  const todayIds = new Set(payload.today_meetings.map((item) => item.session_id));
  const groups = [
    { key: "live", label: copy.groupLive, items: allSessions.filter((item) => liveIds.has(item.session_id)) },
    { key: "today", label: copy.groupToday, items: allSessions.filter((item) => !liveIds.has(item.session_id) && todayIds.has(item.session_id)) },
    { key: "upcoming", label: copy.groupUpcoming, items: allSessions.filter((item) => !liveIds.has(item.session_id) && !todayIds.has(item.session_id)) },
  ].filter((group) => group.items.length);

  const selectedSummary = allSessions.find((item) => item.session_id === selectedSessionId) ?? null;
  /* The detail on screen is the opened case's own: a previous case's detail is
     never shown under the next case's header while it loads. */
  const detail = caseDetail && caseDetailFor === selectedSessionId ? caseDetail : null;
  const caseSession = detail?.session ?? selectedSummary;
  const isOwner = canWrite && detail?.session?.requesting_doctor_id === session.userId;
  const joinHere = join.kind !== "idle" && join.sessionId === selectedSessionId ? join : null;

  const skeleton = (rows = 3) => (
    <WbBody aria-busy="true" className="grid gap-3" role="status">
      <span className="sr-only">{copy.caseLoading}</span>
      {Array.from({ length: rows }, (_, index) => (
        <span aria-hidden="true" className={cn("h-4 animate-pulse rounded-sm bg-weak motion-reduce:animate-none", index % 2 ? "w-2/5" : "w-4/5")} key={index} />
      ))}
    </WbBody>
  );
  /* Each detail card reads the one case-detail load: its content, a quiet
     note when the load failed (the summary card carries the alert and the
     retry), or a skeleton while it runs. */
  const withDetail = (render: (value: CaseDetail) => ReactNode, rows?: number) =>
    detail ? (
      render(detail)
    ) : caseDetailState === "error" ? (
      <WbBody>
        <p className="m-0 text-paragraph-sm text-muted-foreground">{t("mdtCaseDetailError", "Case detail could not be loaded.")}</p>
      </WbBody>
    ) : (
      skeleton(rows)
    );

  const participantOptions = (() => {
    const people = new Map<number, string>();
    if (detail?.session?.requesting_doctor_id) people.set(detail.session.requesting_doctor_id, detail.session.requesting_doctor_name || `#${detail.session.requesting_doctor_id}`);
    for (const invite of detail?.session?.invitations ?? []) if (!people.has(invite.user_id)) people.set(invite.user_id, invite.name || `#${invite.user_id}`);
    people.delete(session.userId ?? -1);
    return [{ value: "", label: copy.ownerMe }, ...[...people].map(([id, name]) => ({ value: String(id), label: name }))];
  })();
  const decisionOptions = (detail?.decisions ?? []).map((decision) => ({
    value: String(decision.decision_id),
    label: `#${decision.decision_id} · ${decision.summary}`,
    text: decision.summary,
  }));

  /* ------------------------------------------------------------- queue -- */

  const queueItem = (meeting: MdtSession) => {
    const selected = meeting.session_id === selectedSessionId;
    const people = meeting.invitations?.length ?? 0;
    return (
      <article
        aria-current={selected ? "true" : undefined}
        data-mdt-session-card=""
        className={cn(
          "grid gap-2.5 rounded-lg p-3 ring-1 ring-inset transition-colors duration-200",
          selected ? "bg-surface-2 ring-primary" : "ring-line hover:bg-weak",
        )}
        key={meeting.session_id}
      >
        <div className="flex min-w-0 items-start justify-between gap-3">
          <div className="grid min-w-0 gap-0.5">
            <h4 className="truncate text-label-sm text-foreground" translate="no">{sessionName(meeting)}</h4>
            <p className="m-0 text-paragraph-xs text-muted-foreground">
              {term(meeting.conference_type)} · {copy.participants(people)}
            </p>
          </div>
          <time className="shrink-0 pt-px text-paragraph-xs text-muted-foreground tabular-nums" dateTime={meeting.scheduled_start ?? undefined}>
            {shortWhen(meeting.scheduled_start)}
          </time>
        </div>
        <div className="flex flex-wrap gap-1.5">
          <Badge dot tone={statusTone(meeting.status)}>{term(meeting.status)}</Badge>
          <Badge tone={urgencyTone(meeting.urgency)}>{term(meeting.urgency)}</Badge>
        </div>
        {/* Join stays the last action on the card in every language. */}
        <div className="flex gap-2">
          <Button className="min-w-0 flex-1" onClick={() => selectSession(meeting.session_id, "decisions")} size="sm" variant={selected ? "lighter" : "secondary"}>
            <span className="truncate">{t("mdtDecisions", "Case decisions")}</span>
          </Button>
          <Button data-mdt-action="join" onClick={() => selectSession(meeting.session_id, "join")} size="sm" variant="secondary">
            <Video aria-hidden="true" className="size-4" />
            {t("mdtJoin", "Join")}
          </Button>
        </div>
      </article>
    );
  };

  const queueCard = (
    <WbCard aria-labelledby="mdt-queue-title">
      <WbHeader
        description={t("mdtBoardTitleUpcoming", "Today's and upcoming consilia")}
        meta={allSessions.length ? allSessions.length : undefined}
        title={t("mdtReviewQueue", "Cross-patient work queue")}
        titleId="mdt-queue-title"
      />
      {groups.length ? (
        <WbBody className="grid gap-5">
          {groups.map((group) => (
            <section aria-labelledby={`mdt-group-${group.key}`} className="grid gap-2" key={group.key}>
              <h3 className="flex items-center gap-2 text-label-xs text-muted-foreground" id={`mdt-group-${group.key}`}>
                {group.key === "live" ? <span aria-hidden="true" className="size-1.5 rounded-full bg-success-solid" /> : null}
                {group.label}
                <span className="text-soft-foreground tabular-nums">{group.items.length}</span>
              </h3>
              <div className="grid gap-2">{group.items.map(queueItem)}</div>
            </section>
          ))}
        </WbBody>
      ) : (
        <WbBody>
          <EmptyState
            action={
              <Button disabled={!canWrite} onClick={() => setCreateOpen(true)} size="sm" variant="secondary">
                <Plus aria-hidden="true" className="size-4" />
                {t("mdtCreate", "Create case conference")}
              </Button>
            }
            description={copy.queueEmptyBody}
            inline
            title={t("mdtEmptyUpcoming", "No case conferences are scheduled.")}
          />
        </WbBody>
      )}
      <p className="sr-only">
        {fill(t("mdtNotificationStatus", "Notification status: {status}"), { status: t(`mdtNotificationStatus_${payload.notification_status}`, payload.notification_status) })}
        {(() => {
          const missing = Object.entries(payload.notification_leads ?? {}).filter(([, v]) => v === "missing").map(([k]) => k);
          return missing.length ? ` ${fill(t("mdtRemindersMissing", "Not scheduled: {leads}."), { leads: missing.join(", ") })}` : "";
        })()}
      </p>
    </WbCard>
  );

  const invitationsCard = (
    <WbCard aria-labelledby="mdt-invites-title">
      <WbHeader meta={payload.pending_invitations.length || undefined} title={t("mdtMyInvitations", "My invitations")} titleId="mdt-invites-title" />
      {payload.pending_invitations.length ? (
        <WbList>
          {payload.pending_invitations.map((invite) => (
            <WbListRow className="grid gap-2" key={invite.invitation_id}>
              <div className="grid min-w-0 gap-0.5">
                <p className="m-0 truncate text-label-sm text-foreground" translate="no">
                  {invite.session?.patient_label || fill(t("mdtSessionNumber", "Session {id}"), { id: invite.session_id })}
                </p>
                <p className="m-0 text-paragraph-xs text-muted-foreground">
                  {[invite.requesting_doctor_name, shortWhen(invite.scheduled_start || invite.session?.scheduled_start), term(invite.urgency)].filter(Boolean).join(" · ")}
                </p>
              </div>
              <div className="flex gap-2">
                <Button className="flex-1" disabled={!canWrite || busy === `invite-${invite.invitation_id}-accept`} onClick={() => respondInvitation(invite.invitation_id, "accept")} size="sm" variant="secondary">
                  <Check aria-hidden="true" className="size-4" />
                  {t("mdtAccept", "Accept")}
                </Button>
                <Button className="flex-1" disabled={!canWrite || busy === `invite-${invite.invitation_id}-decline`} onClick={() => respondInvitation(invite.invitation_id, "decline")} size="sm" variant="ghost">
                  {t("mdtDecline", "Decline")}
                </Button>
              </div>
            </WbListRow>
          ))}
        </WbList>
      ) : (
        <WbBody>
          <p className="m-0 text-paragraph-sm text-muted-foreground">{t("mdtEmptyInvites", "No pending invitations.")}</p>
        </WbBody>
      )}
    </WbCard>
  );

  const accessCard = (
    <WbCard aria-labelledby="mdt-access-title">
      <WbHeader meta={payload.pending_access_requests.length || undefined} title={t("mdtAccessRequests", "Access requests")} titleId="mdt-access-title" />
      {payload.pending_access_requests.length ? (
        <WbList>
          {payload.pending_access_requests.map((request) => (
            <WbListRow className="grid gap-2" key={request.request_id}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="m-0 text-label-sm text-foreground tabular-nums">#{request.request_id}</p>
                <Badge dot tone={statusTone(request.status)}>{term(request.status)}</Badge>
              </div>
              <p className="m-0 text-paragraph-sm text-muted-foreground">{request.clinical_question || t("mdtClinicalQuestionMissing", "Clinical question not recorded.")}</p>
              <div className="flex flex-wrap gap-1.5">
                <Badge className="h-auto min-h-6 py-1 whitespace-normal" tone="outline">{term(request.requested_scope)}</Badge>
                <Badge tone={urgencyTone(request.urgency)}>{term(request.urgency)}</Badge>
              </div>
            </WbListRow>
          ))}
        </WbList>
      ) : (
        <WbBody>
          <p className="m-0 text-paragraph-sm text-muted-foreground">{t("mdtEmptyAccess", "No pending access requests.")}</p>
        </WbBody>
      )}
    </WbCard>
  );

  /* ------------------------------------------------------------ no case -- */

  const next = allSessions[0] ?? null;
  const noCase = (
    <div className="grid gap-section 2xl:grid-cols-2 2xl:auto-rows-fr">
      <WbCard aria-labelledby="mdt-next-title">
        <WbHeader description={copy.noCaseBody} title={copy.noCaseTitle} titleId="mdt-next-title" />
        {next ? (
          <>
            <WbBody className="grid gap-4">
              <div className="flex min-w-0 items-center gap-3">
                <Avatar className="size-10" name={sessionName(next)} />
                <div className="grid min-w-0 gap-0.5">
                  <p className="m-0 text-paragraph-xs text-muted-foreground">{copy.nextUp}</p>
                  <p className="m-0 truncate text-label-md text-foreground" translate="no">{sessionName(next)}</p>
                </div>
              </div>
              <WbFacts
                items={[
                  { key: "when", label: t("mdtDate", "Date and time"), value: when(next.scheduled_start) },
                  { key: "type", label: t("mdtMeetingType", "Conference type"), value: term(next.conference_type) },
                  { key: "urgency", label: t("mdtAccessUrgencyLabel", "Urgency"), value: <Badge tone={urgencyTone(next.urgency)}>{term(next.urgency)}</Badge> },
                  { key: "people", label: t("mdtSectionParticipants", "Participants"), value: copy.participants(next.invitations?.length ?? 0) },
                ]}
              />
            </WbBody>
            <WbFooter>
              <Button onClick={() => selectSession(next.session_id, "decisions")} size="sm" variant="primary">
                {copy.openCase}
                <ArrowRight aria-hidden="true" className="size-4" />
              </Button>
            </WbFooter>
          </>
        ) : (
          <WbBody>
            <p className="m-0 text-paragraph-sm text-muted-foreground">{t("mdtEmptyUpcoming", "No case conferences are scheduled.")}</p>
          </WbBody>
        )}
      </WbCard>
      <WbCard aria-labelledby="mdt-how-title">
        <WbHeader title={copy.howTitle} titleId="mdt-how-title" />
        <ol className="m-0 grid list-none divide-y divide-line p-0">
          {copy.how.map(([title, body], index) => (
            <li className="flex gap-3 px-panel py-3" key={title}>
              <WbStepMark className="mt-0.5" index={index + 1} state="todo" />
              <div className="grid min-w-0 gap-0.5">
                <p className="m-0 text-label-sm text-foreground">{title}</p>
                <p className="m-0 text-paragraph-xs text-muted-foreground">{body}</p>
              </div>
            </li>
          ))}
        </ol>
      </WbCard>
    </div>
  );

  /* --------------------------------------------------------------- case -- */

  const summaryCard = (
    <WbCard aria-labelledby="mdt-summary-title" className="scroll-mt-24 [grid-area:summary]" id="mdt-case-summary">
      <WbHeader meta={selectedSessionId ? `#${selectedSessionId}` : undefined} title={t("mdtCaseSummary", "Case summary")} titleId="mdt-summary-title" />
      {!detail && caseDetailState === "error" ? (
        <WbBody>
          <Alert
            action={
              <Button onClick={() => selectedSessionId && void loadCaseDetail(selectedSessionId)} size="sm" variant="secondary">
                <RefreshCw aria-hidden="true" className="size-4" />
                {t("refresh", "Refresh")}
              </Button>
            }
            role="alert"
            size="large"
            status="error"
            title={t("mdtCaseDetailError", "Case detail could not be loaded.")}
          />
        </WbBody>
      ) : (
        withDetail((value) => (
          <WbBody className="grid content-start gap-5">
            <div className="grid gap-1">
              <p className="m-0 text-paragraph-xs text-muted-foreground">{t("mdtQuestion", "Clinical question")}</p>
              <p className="m-0 text-paragraph-md break-words text-foreground">{value.casePacket?.question_for_mdt || t("mdtNotRecorded", "Not recorded")}</p>
            </div>
            <div className="grid gap-1">
              <p className="m-0 text-paragraph-xs text-muted-foreground">{t("mdtReasonReferral", "Reason for referral")}</p>
              <p className="m-0 text-paragraph-sm break-words text-foreground">
                {value.casePacket?.clinical_detail_redacted
                  ? t("mdtDetailRedacted", "Redacted for this privacy level")
                  : value.casePacket?.reason_referral || t("mdtNotRecorded", "Not recorded")}
              </p>
            </div>
            <WbFacts
              className="border-t border-line pt-4"
              items={[
                { key: "type", label: t("mdtMeetingType", "Conference type"), value: term(value.session?.conference_type ?? caseSession?.conference_type) },
                { key: "urgency", label: t("mdtAccessUrgencyLabel", "Urgency"), value: term(value.session?.urgency ?? caseSession?.urgency) },
                { key: "when", label: t("mdtDate", "Date and time"), value: when(value.session?.scheduled_start ?? caseSession?.scheduled_start) },
                { key: "scope", label: copy.sharedScope, value: term(value.casePacket?.privacy_level) },
              ]}
            />
          </WbBody>
        ), 5)
      )}
    </WbCard>
  );

  const peopleCard = (
    <WbCard aria-labelledby="mdt-people-title" className="[grid-area:people] @5xl:self-start">
      <WbHeader
        meta={detail?.session?.invitations?.length || undefined}
        title={t("mdtSectionParticipants", "Participants")}
        titleId="mdt-people-title"
      />
      {withDetail((value) => {
        const candidates = sessionDoctors.filter((doctor) => !value.session?.invitations?.some((i) => i.user_id === doctor.user_id));
        return (
          <>
            <WbList>
              {value.session?.requesting_doctor_name ? (
                <WbListRow>
                  <Avatar className="size-8 text-xs" name={value.session.requesting_doctor_name} />
                  <p className="m-0 min-w-0 flex-1 text-paragraph-sm text-foreground">
                    {fill(t("mdtCaseRequestedBy", "Requesting: {name}"), { name: value.session.requesting_doctor_name })}
                  </p>
                  <Badge tone="outline">{copy.organiser}</Badge>
                </WbListRow>
              ) : null}
              {value.session?.invitations?.length ? (
                value.session.invitations.map((invite) => (
                  <WbListRow key={invite.user_id}>
                    <Avatar className="size-8 text-xs" name={invite.name || String(invite.user_id)} />
                    <p className="m-0 min-w-0 flex-1 text-paragraph-sm text-foreground">
                      {invite.name
                        ? fill(
                            invite.clinic_name
                              ? t("mdtParticipantNamed", "{name}, {clinic}: {status}")
                              : t("mdtParticipantNameOnly", "{name}: {status}"),
                            { name: invite.name, clinic: invite.clinic_name ?? "", status: term(invite.status) },
                          )
                        : fill(t("mdtParticipantRow", "User #{id} — {status}"), { id: invite.user_id, status: term(invite.status) })}
                    </p>
                    <span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", invite.status === "accepted" ? "bg-success-solid" : invite.status === "declined" ? "bg-danger-solid" : "bg-warning-solid")} />
                  </WbListRow>
                ))
              ) : (
                <WbListRow>
                  <p className="m-0 text-paragraph-sm text-muted-foreground">{t("mdtNoParticipants", "No invited participants recorded.")}</p>
                </WbListRow>
              )}
            </WbList>
            {isOwner ? (
              <div className="grid gap-3 border-t border-line p-panel" data-testid="mdt-invite-more">
                <div className="flex flex-wrap items-baseline justify-between gap-2">
                  <h3 className="text-label-sm text-foreground">{t("mdtInviteMore", "Invite more doctors")}</h3>
                  {inviteMoreIds.length ? <span className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(copy.selected, { count: inviteMoreIds.length })}</span> : null}
                </div>
                {candidates.length ? (
                  <div className="grid gap-1.5">
                    {candidates.map((doctor) => {
                      const selected = inviteMoreIds.includes(doctor.user_id);
                      return (
                        <button
                          aria-pressed={selected}
                          className={cn(
                            "flex min-h-11 w-full min-w-0 items-center gap-3 rounded-lg px-3 py-2 text-left ring-1 ring-inset transition-colors duration-200",
                            selected ? "bg-primary-soft ring-primary/40" : "ring-line hover:bg-weak",
                          )}
                          key={doctor.user_id}
                          onClick={() => setInviteMoreIds((prev) => (selected ? prev.filter((id) => id !== doctor.user_id) : [...prev, doctor.user_id]))}
                          type="button"
                        >
                          <span className="grid min-w-0 flex-1">
                            <span className="truncate text-label-sm text-foreground">{doctor.full_name || t("mdtDoctorFallbackName", "Doctor")}</span>
                            <span className="truncate text-paragraph-xs text-muted-foreground" data-candidate-meta="">
                              {specialties.label(doctor.specialty) ?? t("mdtDoctorMetaFallback", "Specialty on profile")} · {doctor.clinic_name || t("mdtClinic", "Clinic")}
                            </span>
                          </span>
                          <span aria-hidden="true" className={cn("grid size-5 shrink-0 place-content-center rounded-sm ring-1 ring-inset", selected ? "bg-primary text-on-brand ring-primary" : "ring-line-strong")}>
                            {selected ? <Check className="size-3.5" strokeWidth={3} /> : null}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                ) : (
                  <p className="m-0 text-paragraph-xs text-muted-foreground">{copy.noMoreDoctors}</p>
                )}
                <Button className="justify-self-start" disabled={!inviteMoreIds.length || busy === "invite-more"} onClick={() => void inviteMore()} size="sm" variant="primary">
                  {t("mdtInviteSend", "Send invitations")}
                </Button>
              </div>
            ) : null}
          </>
        );
      }, 4)}
    </WbCard>
  );

  const recommendationsCard = (
    <WbCard aria-labelledby="mdt-recs-title" className="[grid-area:recs]">
      <WbHeader meta={detail?.recommendations.length || undefined} title={t("mdtRecommendationsList", "Recommendations")} titleId="mdt-recs-title" />
      {withDetail((value) =>
        value.recommendations.length ? (
          <WbList>
            {value.recommendations.map((rec) => (
              <WbListRow className="items-start" key={rec.recommendation_id}>
                <Avatar className="size-8 text-xs" name={rec.author_name || t("mdtDoctorFallbackName", "Doctor")} />
                <div className="grid min-w-0 flex-1 gap-1.5">
                  <p className="m-0 text-paragraph-xs text-muted-foreground">
                    <span className="font-medium text-foreground">{rec.author_name || t("mdtDoctorFallbackName", "Doctor")}</span>
                    {rec.specialty ? ` · ${specialties.label(rec.specialty) ?? rec.specialty}` : ""}
                  </p>
                  <p className="m-0 text-paragraph-sm break-words text-foreground">{rec.recommendation}</p>
                  {rec.follow_up ? (
                    <p className="m-0 text-paragraph-xs text-muted-foreground">{fill(t("mdtCaseFollowUpNote", "Follow-up: {text}"), { text: rec.follow_up })}</p>
                  ) : null}
                  <div className="flex flex-wrap gap-1.5">
                    {rec.confidence ? <Badge tone="outline">{t(`mdtConfidence${rec.confidence.charAt(0).toUpperCase()}${rec.confidence.slice(1)}`, t("planFieldOther", "Other detail"))}</Badge> : null}
                    {rec.rehab_plan_modification_suggested === "yes" ? <Badge tone="warning">{t("mdtPlanChangeSuggested", "Plan change suggested")}</Badge> : null}
                    {rec.rehab_plan_modification_suggested === "uncertain" ? <Badge tone="neutral">{t("mdtPlanChangeUncertain", "Plan change uncertain")}</Badge> : null}
                  </div>
                </div>
              </WbListRow>
            ))}
          </WbList>
        ) : (
          <WbBody>
            <p className="m-0 text-paragraph-sm text-muted-foreground">{t("mdtNoRecommendationsYet", "No recommendations recorded for this session yet.")}</p>
          </WbBody>
        ),
      )}
    </WbCard>
  );

  const decisionsCard = (
    <WbCard aria-labelledby="mdt-decisions-title" className="scroll-mt-24 [grid-area:decisions] @5xl:self-start" id="mdt-case-decisions">
      <WbHeader meta={detail?.decisions.length || undefined} title={t("mdtDecisions", "Case decisions")} titleId="mdt-decisions-title" />
      {withDetail((value) =>
        value.decisions.length ? (
          <WbList>
            {value.decisions.map((decision) => (
              <WbListRow className="items-start" key={decision.decision_id}>
                <div className="grid min-w-0 flex-1 gap-1">
                  <p className="m-0 text-label-sm break-words text-foreground">{decision.summary}</p>
                  <p className="m-0 text-paragraph-xs text-muted-foreground">
                    {t("mdtActionOwner", "Responsible owner")}: {decision.owner_name || t("mdtNotRecorded", "Not recorded")}
                  </p>
                  <p className="m-0 text-paragraph-xs text-muted-foreground tabular-nums">
                    {t("mdtActionDeadline", "Deadline")}: {when(decision.due_date)}
                  </p>
                </div>
                <Badge dot tone={statusTone(decision.status)}>{term(decision.status)}</Badge>
              </WbListRow>
            ))}
          </WbList>
        ) : (
          <WbBody>
            <p className="m-0 text-paragraph-sm text-muted-foreground">{t("mdtNoDecisionsYet", "No decisions recorded for this session yet.")}</p>
          </WbBody>
        ),
      )}
    </WbCard>
  );

  const decisionField = (id: string) => (
    <div className="grid min-w-0 content-start gap-1.5">
      <Label htmlFor={id}>{copy.decision}</Label>
      <Select
        disabled={!decisionOptions.length}
        id={id}
        onValueChange={(value) => setStanceForm((prev) => ({ ...prev, decisionId: value }))}
        options={decisionOptions}
        placeholder={decisionOptions.length ? copy.decisionNone : copy.decisionNeeded}
        value={stanceForm.decisionId}
      />
    </div>
  );

  const workCard = (
    <WbCard aria-labelledby="mdt-work-title" className="[grid-area:work]">
      <WbHeader description={copy.sessionRecordDesc} title={t("mdtStructuredWork", "Structured recommendation and decision work")} titleId="mdt-work-title" />
      <Tabs
        className="[&_[role=tablist]]:mx-panel [&_[role=tablist]]:mt-4"
        items={[
          { value: "recommendation", label: copy.tabRecommendation },
          { value: "stance", label: copy.tabStance },
          { value: "proposal", label: copy.tabProposal },
        ]}
        label={t("mdtStructuredWork", "Structured recommendation and decision work")}
        onValueChange={setWorkTab}
        value={workTab}
        variant="pill"
      >
        <TabPanel className="grid gap-4 p-panel" value="recommendation">
          <div className="grid gap-4 @3xl:grid-cols-2">
            <div className="grid min-w-0 content-start gap-1.5">
              <Label htmlFor="mdt-rec-assessment">{copy.assessment}</Label>
              <Textarea id="mdt-rec-assessment" onChange={(event) => setRecommendationForm((prev) => ({ ...prev, assessment: event.target.value }))} placeholder={t("mdtAssessmentPh", "Assessment...")} rows={3} value={recommendationForm.assessment} />
            </div>
            <div className="grid min-w-0 content-start gap-1.5">
              <Label htmlFor="mdt-rec-recommendation">{copy.recommendation}</Label>
              <Textarea id="mdt-rec-recommendation" onChange={(event) => setRecommendationForm((prev) => ({ ...prev, recommendation: event.target.value }))} placeholder={t("mdtRecommendationPh", "Recommendation...")} rows={3} value={recommendationForm.recommendation} />
            </div>
          </div>
          <div className="grid min-w-0 content-start gap-1.5">
            <Label htmlFor="mdt-rec-rationale">{copy.rationale}</Label>
            <Textarea className="min-h-16" id="mdt-rec-rationale" onChange={(event) => setRecommendationForm((prev) => ({ ...prev, rationale: event.target.value }))} placeholder={t("mdtRationalePh", "Supporting rationale...")} rows={2} value={recommendationForm.rationale} />
          </div>
          <div className="grid gap-4 @xl:grid-cols-2">
            <div className="grid min-w-0 content-start gap-1.5">
              <Label htmlFor="mdt-rec-confidence">{copy.confidence}</Label>
              <Select
                id="mdt-rec-confidence"
                onValueChange={(value) => setRecommendationForm((prev) => ({ ...prev, confidence: value }))}
                options={[
                  { value: "high", label: t("mdtConfidenceHigh", "High confidence") },
                  { value: "moderate", label: t("mdtConfidenceModerate", "Moderate confidence") },
                  { value: "low", label: t("mdtConfidenceLow", "Low confidence") },
                ]}
                value={recommendationForm.confidence}
              />
            </div>
            <div className="grid min-w-0 content-start gap-1.5">
              <Label htmlFor="mdt-rec-change">{copy.planChange}</Label>
              <Select
                id="mdt-rec-change"
                onValueChange={(value) => setRecommendationForm((prev) => ({ ...prev, rehabChange: value }))}
                options={[
                  { value: "no", label: t("mdtNoPlanChange", "No plan change") },
                  { value: "yes", label: t("mdtPlanChangeSuggested", "Plan change suggested") },
                  { value: "uncertain", label: t("mdtPlanChangeUncertain", "Plan change uncertain") },
                ]}
                value={recommendationForm.rehabChange}
              />
            </div>
          </div>
          <Button
            className="justify-self-end"
            disabled={!canWrite || busy?.startsWith("recommendation") || recommendationForm.assessment.length < 3 || recommendationForm.recommendation.length < 3}
            onClick={submitRecommendation}
            variant="primary"
          >
            {t("mdtSaveRecommendation", "Save recommendation")}
          </Button>
        </TabPanel>
        <TabPanel className="grid gap-4 p-panel" value="stance">
          <div className="grid gap-4 @3xl:grid-cols-[minmax(0,1fr)_auto] @3xl:items-end">
            {decisionField("mdt-stance-decision")}
            <div className="grid min-w-0 content-start gap-1.5">
              <span className="text-sm font-medium text-foreground" id="mdt-stance-label">{copy.stance}</span>
              <SegmentedControl
                label={copy.stance}
                onChange={(value) => setStanceForm((prev) => ({ ...prev, stance: value }))}
                options={[
                  { value: "agree", label: t("mdtAgree", "Agree") },
                  { value: "disagree", label: t("mdtDisagree", "Disagree") },
                  { value: "abstain", label: t("mdtAbstain", "Abstain") },
                ]}
                value={stanceForm.stance as "agree" | "disagree" | "abstain"}
              />
            </div>
          </div>
          <Button className="justify-self-end" disabled={!canWrite || !stanceForm.decisionId} onClick={submitStance} variant="secondary">
            {t("mdtRecordStance", "Record stance")}
          </Button>
          <div className="grid gap-4 border-t border-line pt-4">
            <div className="grid min-w-0 content-start gap-1.5">
              <Label htmlFor="mdt-action-text">{copy.actionItem}</Label>
              <Textarea className="min-h-16" id="mdt-action-text" onChange={(event) => setActionForm((prev) => ({ ...prev, action: event.target.value }))} placeholder={t("mdtActionPh", "Action item...")} rows={2} value={actionForm.action} />
            </div>
            <div className="grid gap-4 @xl:grid-cols-2">
              <div className="grid min-w-0 content-start gap-1.5">
                <Label htmlFor="mdt-action-owner">{copy.owner}</Label>
                <Select id="mdt-action-owner" onValueChange={(value) => setActionForm((prev) => ({ ...prev, ownerUserId: value }))} options={participantOptions} value={actionForm.ownerUserId} />
              </div>
              <div className="grid min-w-0 content-start gap-1.5">
                <Label htmlFor="mdt-action-due">{copy.dueDate}</Label>
                <DateTimePicker id="mdt-action-due" onValueChange={(value) => setActionForm((prev) => ({ ...prev, dueDate: value }))} value={actionForm.dueDate} />
              </div>
            </div>
            <Button className="justify-self-end" disabled={!canWrite || actionForm.action.length < 3} onClick={submitActionItem} variant="secondary">
              {t("mdtCreateActionItem", "Create action item")}
            </Button>
          </div>
        </TabPanel>
        <TabPanel className="grid gap-4 p-panel" value="proposal">
          {decisionField("mdt-proposal-decision")}
          <div className="grid min-w-0 content-start gap-1.5">
            <Label htmlFor="mdt-proposal-reason">{copy.clinicalReason}</Label>
            <Textarea id="mdt-proposal-reason" onChange={(event) => setProposalForm((prev) => ({ ...prev, clinicalReason: event.target.value }))} placeholder={t("mdtPlanProposalReasonPh", "Clinical reason for plan proposal...")} rows={3} value={proposalForm.clinicalReason} />
          </div>
          <div className="grid min-w-0 content-start gap-1.5">
            <Label htmlFor="mdt-proposal-impact">{copy.impact}</Label>
            <Textarea
              aria-describedby="mdt-proposal-impact-hint"
              className="min-h-16 font-mono text-xs"
              id="mdt-proposal-impact"
              onChange={(event) => setProposalForm((prev) => ({ ...prev, impact: event.target.value }))}
              placeholder='{"exercise_modified":["walking +5 minutes"],"precautions_added":["stop on chest pain"]}'
              rows={2}
              value={proposalForm.impact}
            />
            <p className="m-0 text-paragraph-xs text-muted-foreground" id="mdt-proposal-impact-hint">{copy.impactHint}</p>
          </div>
          <Button
            className="justify-self-end"
            disabled={!canWrite || !(proposalForm.decisionId || stanceForm.decisionId) || proposalForm.clinicalReason.length < 3}
            onClick={submitPlanProposal}
            variant="primary"
          >
            {t("mdtCreatePlanProposal", "Create plan-change proposal")}
          </Button>
        </TabPanel>
      </Tabs>
    </WbCard>
  );

  const proposalsCard = (
    <WbCard aria-labelledby="mdt-proposals-title" className="[grid-area:proposals]">
      <WbHeader
        actions={
          <Tooltip content={t("refresh", "Refresh")}>
            <Button aria-label={t("refresh", "Refresh")} className="size-10" onClick={() => selectedSessionId && void loadPlanProposals(selectedSessionId)} size="icon" variant="ghost">
              <RefreshCw aria-hidden="true" className="size-4" />
            </Button>
          </Tooltip>
        }
        description={t("mdtPlanProposalQueueDesc", "Approved MDT changes create a new approved plan version for clinician review. Nothing is delivered to the patient here.")}
        meta={proposals.length || undefined}
        title={t("mdtPlanProposalQueue", "Plan-change proposal queue")}
        titleId="mdt-proposals-title"
      />
      {proposals.length ? (
        <WbList>
          {proposals.map((proposal) => (
            <WbListRow className="grid gap-3" key={proposal.proposal_id}>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-label-sm text-foreground tabular-nums">{fill(t("mdtProposalNumber", "Proposal #{id}"), { id: proposal.proposal_id })}</span>
                <Badge dot tone={statusTone(proposal.status)}>{term(proposal.status)}</Badge>
                {proposal.resulting_plan_id ? <Badge tone="success">{fill(t("mdtResultingPlan", "Plan #{id}"), { id: proposal.resulting_plan_id })}</Badge> : null}
              </div>
              <div className="grid gap-0.5">
                <p className="m-0 text-paragraph-sm break-words text-foreground">{proposal.clinical_reason}</p>
                <p className="m-0 text-paragraph-xs text-muted-foreground">
                  {fill(t("mdtProposalMeta", "Decision #{decision}; proposed by {author}."), { decision: proposal.decision_id, author: proposal.proposed_by_name || t("mdtDoctorFallbackName", "Doctor") })}
                </p>
              </div>
              <pre className="m-0 max-h-28 overflow-auto rounded-md bg-surface-2 p-3 text-xs leading-5 text-foreground">{JSON.stringify(proposal.impact || {}, null, 2)}</pre>
              {proposal.status === "pending_approval" ? (
                <div className="grid gap-2 @3xl:grid-cols-2">
                  <Input aria-label={t("mdtApprovalNotePh", "Approval note")} onChange={(event) => setProposalDecision((prev) => ({ ...prev, note: event.target.value }))} placeholder={t("mdtApprovalNotePh", "Approval note")} value={proposalDecision.note} />
                  <Input aria-label={t("mdtRejectReasonPh", "Rejection reason")} onChange={(event) => setProposalDecision((prev) => ({ ...prev, rejectionReason: event.target.value }))} placeholder={t("mdtRejectReasonPh", "Rejection reason")} value={proposalDecision.rejectionReason} />
                  <div className="flex flex-wrap justify-end gap-2 @3xl:col-span-2">
                    <Button disabled={!canWrite || busy === `proposal-reject-${proposal.proposal_id}`} onClick={() => setConfirmProposal({ id: proposal.proposal_id, kind: "reject" })} size="sm" variant="danger-outline">
                      {t("reject", "Reject")}
                    </Button>
                    <Button disabled={!canWrite || busy === `proposal-approve-${proposal.proposal_id}`} onClick={() => setConfirmProposal({ id: proposal.proposal_id, kind: "approve" })} size="sm" variant="primary">
                      {t("approve", "Approve")}
                    </Button>
                  </div>
                </div>
              ) : null}
            </WbListRow>
          ))}
        </WbList>
      ) : (
        <WbBody>
          <p className="m-0 text-paragraph-sm text-muted-foreground">{t("mdtNoPlanProposals", "No MDT plan-change proposals have been recorded for this session.")}</p>
        </WbBody>
      )}
    </WbCard>
  );

  const auditCard = (
    <WbCard aria-labelledby="mdt-audit-title" className="[grid-area:audit]">
      <WbHeader meta={detail?.auditTail.length || undefined} title={t("mdtAuditTrail", "Audit trail")} titleId="mdt-audit-title" />
      {withDetail((value) =>
        value.auditTail.length ? (
          <ol className="m-0 grid list-none gap-0 p-panel">
            {value.auditTail.map((event, index) => (
              <li className="relative grid grid-cols-[0.75rem_minmax(0,1fr)] gap-3 pb-4 last:pb-0" key={event.id}>
                {index < value.auditTail.length - 1 ? <span aria-hidden="true" className="absolute top-3 bottom-0 left-[0.3125rem] w-px bg-line" /> : null}
                <span aria-hidden="true" className="mt-1.5 size-2.5 rounded-full bg-surface-1 ring-2 ring-line-strong" />
                <div className="grid min-w-0 gap-0.5">
                  <p className="m-0 text-paragraph-sm text-foreground">{eventTypeLabel(event.event_type, t)}</p>
                  <p className="m-0 text-paragraph-xs text-muted-foreground tabular-nums">{when(event.created_at)}</p>
                </div>
              </li>
            ))}
          </ol>
        ) : (
          <WbBody>
            <p className="m-0 text-paragraph-sm text-muted-foreground">{t("mdtNoAuditYet", "No audit events recorded for this session yet.")}</p>
          </WbBody>
        ),
      )}
    </WbCard>
  );

  const caseView = selectedSessionId ? (
    <>
      <WbIdentity
        actions={
          <>
            <Button onClick={() => document.getElementById("mdt-case-summary")?.scrollIntoView({ block: "start" })} size="sm" variant="ghost">
              <FileText aria-hidden="true" className="size-4" />
              {copy.jumpToPacket}
            </Button>
            {joinHere?.kind === "live" ? null : (
              <Button disabled={joinHere?.kind === "checking"} onClick={() => void joinCall(selectedSessionId)} size="sm" variant="primary">
                <Video aria-hidden="true" className="size-4" />
                {t("mdtJoin", "Join")}
              </Button>
            )}
          </>
        }
        badges={
          caseSession ? (
            <>
              <Badge dot tone={statusTone(caseSession.status)}>{term(caseSession.status)}</Badge>
              <Badge tone={urgencyTone(caseSession.urgency)}>{term(caseSession.urgency)}</Badge>
            </>
          ) : null
        }
        meta={
          caseSession
            ? [term(caseSession.conference_type), when(caseSession.scheduled_start), `#${selectedSessionId}`].join(" · ")
            : `#${selectedSessionId}`
        }
        name={caseSession ? sessionName(caseSession) : fill(t("mdtSessionNumber", "Session {id}"), { id: selectedSessionId })}
        titleId="mdt-case-title"
      />
      {joinHere ? (
        <section aria-live="polite" className="grid" data-testid="mdt-join-state">
          {joinHere.kind === "checking" ? (
            <Alert role="status" status="information">{t("mdtJoinChecking", "Opening the call…")}</Alert>
          ) : null}
          {joinHere.kind === "refused" ? (
            <Alert dismissLabel={copy.dismiss} onDismiss={leaveCall} size="large" status="warning" title={copy.callNotOpen}>
              {joinRefusal(joinHere.reason, joinHere.opensAt)}
            </Alert>
          ) : null}
          {joinHere.kind === "error" ? (
            <Alert dismissLabel={copy.dismiss} onDismiss={leaveCall} role="alert" status="error">
              {t("mdtJoinFailed", "The call could not be opened. Try again.")}
            </Alert>
          ) : null}
          {joinHere.kind === "live" ? <MdtVideoCall call={joinHere.call} onLeave={leaveCall} /> : null}
        </section>
      ) : null}
      {/* The case as one document. Container widths, not the viewport, set
          the arrangement: one column on a phone; summary beside participants
          and the record full width once the column is wide; and on a very
          wide screen participants, decisions and the audit trail become a
          rail beside the reading column. */}
      <div className="@container min-w-0">
        <div className="grid min-w-0 gap-section [grid-template-areas:'summary'_'people'_'record'_'recs'_'decisions'_'work'_'proposals'_'audit'] @2xl:grid-cols-2 @2xl:[grid-template-areas:'summary_people'_'record_record'_'recs_decisions'_'work_work'_'proposals_audit'] @5xl:grid-cols-[minmax(0,1fr)_20rem] @5xl:[grid-template-areas:'summary_people'_'record_people'_'recs_decisions'_'work_decisions'_'proposals_audit']">
          {summaryCard}
          {peopleCard}
          <div className="min-w-0 [grid-area:record]">
            <MdtPatientRecord key={selectedSessionId} sessionId={selectedSessionId} />
          </div>
          {recommendationsCard}
          {decisionsCard}
          {workCard}
          {proposalsCard}
          {auditCard}
        </div>
      </div>
    </>
  ) : null;

  /* --------------------------------------------------------- the dialogs -- */

  const field = (id: string, label: ReactNode, control: ReactNode, className?: string) => (
    <div className={cn("grid min-w-0 content-start gap-1.5", className)}>
      <Label htmlFor={id}>{label}</Label>
      {control}
    </div>
  );

  const createDrawer = (
    <Drawer
      bodyClassName="grid content-start gap-5"
      className="sm:w-[min(38rem,100%)]!"
      description={copy.createDesc}
      dismissOnBackdrop={!createDirty}
      footer={
        <>
          {!createReady ? <p className="m-0 mr-auto min-w-0 flex-1 basis-60 text-paragraph-xs text-muted-foreground">{copy.createNeeds}</p> : null}
          <Button onClick={() => setCreateOpen(false)} variant="secondary">
            {t("modalClose", "Close")}
          </Button>
          <Button disabled={!createReady || busy === "create"} onClick={submitCreate} variant="primary">
            {busy === "create" ? t("saving", "Saving...") : t("mdtCreate", "Create case conference")}
          </Button>
        </>
      }
      onClose={() => setCreateOpen(false)}
      open={createOpen}
      title={t("mdtCreate", "Create case conference")}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        {field(
          "mdt-create-patient-search",
          t("mdtPatientSearchLabel", "Patient name or ID"),
          <div className="flex gap-2">
            <SearchInput
              id="mdt-create-patient-search"
              onBlur={() => void loadPatients(patientQuery)}
              onChange={(event) => setPatientQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter") {
                  event.preventDefault();
                  void loadPatients(patientQuery);
                }
              }}
              placeholder={t("mdtPatientSearchPlaceholder", "Search by patient name or ID...")}
              value={patientQuery}
              wrapperClassName="min-w-0 flex-1"
            />
          </div>,
        )}
        {field(
          "mdt-create-patient",
          t("mdtPatient", "Patient match"),
          <Select
            id="mdt-create-patient"
            onValueChange={(patientId) => {
              setCreateForm((prev) => ({ ...prev, patientId, sourceScope: "own_clinic" }));
              void loadDoctors(doctorQuery, patientId);
            }}
            options={patients.map((patient) => ({ value: String(patient.patient_id), label: patient.label }))}
            placeholder={t("mdtChoosePatient", "Choose a patient")}
            value={createForm.patientId}
          />,
        )}
        {approvedAccess.length
          ? field(
              "mdt-create-access",
              t("mdtApprovedAccessSelectLabel", "Approved access request"),
              <Select
                id="mdt-create-access"
                onValueChange={(value) => {
                  const item = approvedAccess.find((request) => String(request.request_id) === value);
                  setCreateForm((prev) => ({
                    ...prev,
                    accessRequestId: value,
                    sourceScope: value ? "external_request" : "own_clinic",
                    patientId: item?.case_packet_preview?.available ? prev.patientId : prev.patientId,
                    question: item?.clinical_question || prev.question,
                  }));
                }}
                options={[
                  { value: "", label: t("mdtApprovedAccessPlaceholder", "Select approved access") },
                  ...approvedAccess.map((request) => ({
                    value: String(request.request_id),
                    label: `#${request.request_id} · ${request.case_packet_preview?.patient_label || request.owning_clinic_name || term(request.approved_scope)}`,
                  })),
                ]}
                value={createForm.accessRequestId}
              />,
              "sm:col-span-2",
            )
          : null}
        {field(
          "mdt-create-type",
          t("mdtMeetingType", "Conference type"),
          <Select
            id="mdt-create-type"
            onValueChange={(value) => setCreateForm((prev) => ({ ...prev, conferenceType: value }))}
            options={["case_review", "regular", "discharge_planning", "urgent"].map((value) => ({ value, label: term(value) }))}
            value={createForm.conferenceType}
          />,
        )}
        {field(
          "mdt-create-urgency",
          t("mdtAccessUrgencyLabel", "Urgency"),
          <Select
            id="mdt-create-urgency"
            onValueChange={(value) => setCreateForm((prev) => ({ ...prev, urgency: value }))}
            options={["routine", "within_48h", "urgent_today"].map((value) => ({ value, label: term(value) }))}
            value={createForm.urgency}
          />,
        )}
        {field(
          "mdt-create-when",
          t("mdtDate", "Date and time"),
          <DateTimePicker id="mdt-create-when" onValueChange={(value) => setCreateForm((prev) => ({ ...prev, scheduledStart: value }))} value={createForm.scheduledStart} />,
        )}
        {field(
          "mdt-create-scope",
          t("mdtAccessScopeLabel", "Sharing scope"),
          <Select
            id="mdt-create-scope"
            onValueChange={(value) => setCreateForm((prev) => ({ ...prev, privacyLevel: value }))}
            options={["full_case", "limited_clinical_packet", "anonymized_second_opinion"].map((value) => ({ value, label: term(value) }))}
            value={createForm.privacyLevel}
          />,
        )}
        {field(
          "mdt-create-question",
          t("mdtQuestion", "Clinical question"),
          <Textarea id="mdt-create-question" onChange={(event) => setCreateForm((prev) => ({ ...prev, question: event.target.value }))} placeholder={t("mdtQuestionPh", "What decision does the team need to make?")} rows={3} value={createForm.question} />,
          "sm:col-span-2",
        )}
        {field(
          "mdt-create-reason",
          t("mdtReasonReferral", "Reason for referral"),
          <Textarea id="mdt-create-reason" onChange={(event) => setCreateForm((prev) => ({ ...prev, reason: event.target.value }))} placeholder={t("mdtReasonReferralPh", "Clinical trigger, risk, uncertainty, or goal...")} rows={3} value={createForm.reason} />,
          "sm:col-span-2",
        )}
      </div>
      <section aria-labelledby="mdt-create-invite-title" className="grid gap-3 border-t border-line pt-5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h3 className="text-label-sm text-foreground" id="mdt-create-invite-title">{t("mdtInviteDoctors", "Invite clinicians")}</h3>
          {createForm.invitedDoctorIds.length ? (
            <span className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(copy.selected, { count: createForm.invitedDoctorIds.length })}</span>
          ) : null}
        </div>
        <p className="m-0 text-paragraph-xs text-muted-foreground">{copy.inviteHint}</p>
        <div className="flex gap-2">
          <SearchInput
            aria-label={t("mdtInviteDoctors", "Invite clinicians")}
            onBlur={() => void loadDoctors(doctorQuery, createForm.patientId)}
            onChange={(event) => setDoctorQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                void loadDoctors(doctorQuery, createForm.patientId);
              }
            }}
            placeholder={t("mdtDoctorSearchPh", "Search verified clinician...")}
            value={doctorQuery}
            wrapperClassName="min-w-0 flex-1"
          />
          <Button onClick={() => void loadDoctors(doctorQuery, createForm.patientId)} variant="secondary">
            <Search aria-hidden="true" className="size-4" />
            {t("umSearchAction", "Search")}
          </Button>
        </div>
        {doctors.length ? (
          <div className="grid gap-1.5">
            {doctors.map((doctor) => {
              const selected = createForm.invitedDoctorIds.includes(doctor.user_id);
              return (
                <button
                  aria-pressed={selected}
                  className={cn(
                    "flex min-h-12 w-full min-w-0 items-center gap-3 rounded-lg px-3 py-2 text-left ring-1 ring-inset transition-colors duration-200",
                    selected ? "bg-primary-soft ring-primary/40" : "ring-line hover:bg-weak",
                  )}
                  key={doctor.user_id}
                  onClick={() =>
                    setCreateForm((prev) => ({
                      ...prev,
                      invitedDoctorIds: selected ? prev.invitedDoctorIds.filter((id) => id !== doctor.user_id) : [...prev.invitedDoctorIds, doctor.user_id],
                    }))
                  }
                  type="button"
                >
                  <Avatar className="size-8 text-xs" name={doctor.full_name || t("mdtDoctorFallbackName", "Doctor")} />
                  <span className="grid min-w-0 flex-1">
                    <strong className="truncate text-label-sm font-medium text-foreground">{doctor.full_name || t("mdtDoctorFallbackName", "Doctor")}</strong>
                    {/* doctor.specialty is a backend key ("neurology"): the shared
                        vocabulary names it in the reader's language. */}
                    <span className="block truncate text-xs text-muted-foreground" data-candidate-meta="">{specialties.label(doctor.specialty) ?? t("mdtDoctorMetaFallback", "Specialty on profile")} · {doctor.clinic_name || t("mdtClinic", "Clinic")}</span>
                  </span>
                  {doctor.access_scope ? <Badge className="max-sm:hidden" tone="outline">{copy.otherClinic}</Badge> : null}
                  <span aria-hidden="true" className={cn("grid size-5 shrink-0 place-content-center rounded-sm ring-1 ring-inset", selected ? "bg-primary text-on-brand ring-primary" : "ring-line-strong")}>
                    {selected ? <Check className="size-3.5" strokeWidth={3} /> : null}
                  </span>
                </button>
              );
            })}
          </div>
        ) : (
          <p className="m-0 text-paragraph-sm text-muted-foreground">{copy.noDoctors}</p>
        )}
      </section>
    </Drawer>
  );

  const accessModal = (
    <Modal
      bodyClassName="grid content-start gap-4"
      description={copy.accessDesc}
      footer={
        <>
          <Button onClick={() => setAccessOpen(false)} variant="secondary">
            {t("modalClose", "Close")}
          </Button>
          <Button disabled={!accessReady || busy === "access"} onClick={submitAccessRequest} variant="primary">
            {busy === "access" ? t("saving", "Saving...") : t("mdtSubmitAccessRequest", "Submit access request")}
          </Button>
        </>
      }
      onClose={() => setAccessOpen(false)}
      open={accessOpen}
      size="md"
      title={t("mdtExternalAccessTitle", "External patient data access")}
    >
      <div className="grid gap-4 sm:grid-cols-2">
        {field("mdt-access-remote", t("mdtExternalPatientIdLabel", "Remote patient ID"), <Input id="mdt-access-remote" onChange={(event) => setAccessForm((prev) => ({ ...prev, remotePatientId: event.target.value }))} value={accessForm.remotePatientId} />)}
        {field("mdt-access-clinic", t("mdtOwningClinic", "Owning clinic ID"), <Input id="mdt-access-clinic" inputMode="numeric" onChange={(event) => setAccessForm((prev) => ({ ...prev, owningClinicId: event.target.value }))} value={accessForm.owningClinicId} />)}
        {field(
          "mdt-access-scope",
          t("mdtExternalAccessScopeLabel", "External access scope"),
          <Select
            id="mdt-access-scope"
            onValueChange={(value) => setAccessForm((prev) => ({ ...prev, requestedScope: value }))}
            options={["full_case", "limited_clinical_packet", "anonymized_second_opinion"].map((value) => ({ value, label: term(value) }))}
            value={accessForm.requestedScope}
          />,
          "sm:col-span-2",
        )}
        {field("mdt-access-reason", t("mdtExternalReasonLabel", "External access reason"), <Textarea id="mdt-access-reason" onChange={(event) => setAccessForm((prev) => ({ ...prev, reason: event.target.value }))} rows={3} value={accessForm.reason} />, "sm:col-span-2")}
        {field("mdt-access-question", t("mdtClinicalQuestionAccessLabel", "Clinical question for second opinion"), <Textarea id="mdt-access-question" onChange={(event) => setAccessForm((prev) => ({ ...prev, clinicalQuestion: event.target.value }))} rows={3} value={accessForm.clinicalQuestion} />, "sm:col-span-2")}
      </div>
    </Modal>
  );

  /* -------------------------------------------------------------- page -- */

  return (
    <div className="grid min-w-0 gap-section" data-screen="mdt">
      <UnsavedChangesGuard dirty={createDirty} what={t("mdtUnsavedWhat", "The case conference form")} />
      <ConfirmDialog
        open={confirmProposal !== null}
        title={confirmProposal?.kind === "approve" ? t("mdtConfirmApproveTitle", "Approve this proposal into a new plan version?") : t("mdtConfirmRejectTitle", "Reject this proposal?")}
        body={confirmProposal?.kind === "approve" ? t("mdtConfirmApproveBody", "A new approved plan version is created for clinician review; the patient's current plan is unchanged until it is delivered.") : t("mdtConfirmRejectBody", "The proposal is closed with your reason on the record. It cannot be reopened.")}
        confirmLabel={confirmProposal?.kind === "approve" ? t("approve", "Approve") : t("reject", "Reject")}
        tone={confirmProposal?.kind === "reject" ? "danger" : "primary"}
        onCancel={() => setConfirmProposal(null)}
        onConfirm={() => {
          const target = confirmProposal;
          setConfirmProposal(null);
          if (!target) return;
          if (target.kind === "approve") approveProposal(target.id);
          else rejectProposal(target.id);
        }}
      />

      <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <p className="m-0 max-w-3xl min-w-[min(100%,18rem)] flex-1 text-paragraph-sm text-muted-foreground">{copy.lead}</p>
        <div className="flex flex-wrap items-center gap-2">
          {session.readOnly ? <Badge dot tone="warning">{t("workspaceReadOnlyNotice", "This demonstration workspace is read-only.")}</Badge> : null}
          <Button data-mdt-action="access" onClick={() => setAccessOpen(true)} variant="secondary">
            <KeyRound aria-hidden="true" className="size-4" />
            {t("mdtAccessRequest", "Access request")}
          </Button>
          <Button data-mdt-action="create" onClick={() => setCreateOpen(true)} variant="primary">
            <Plus aria-hidden="true" className="size-4" />
            {t("mdtCreate", "Create case conference")}
            {createDirty ? <span className="sr-only">{` (${copy.draft})`}</span> : null}
            {createDirty ? <span aria-hidden="true" className="size-2 rounded-full bg-warning-solid ring-2 ring-on-brand/60" title={copy.draft} /> : null}
          </Button>
        </div>
      </header>

      <StatStrip aria-label={t("mdtOverviewAria", "MDT overview")} className="grid-cols-2 sm:grid-cols-5 max-sm:[&>*:last-child]:col-span-2">
        <StatCard hint={t("mdtKpiTodayHint", "Scheduled today.")} label={t("mdtToday", "Today")} source="today_meetings" value={totals.today} />
        <StatCard hint={t("mdtKpiLiveHint", "Ready near scheduled time.")} label={t("mdtLiveSoon", "Live soon")} source="live_meetings" value={totals.live} />
        <StatCard hint={t("mdtKpiInvHint", "Awaiting your response.")} label={t("mdtInvitations", "Invitations")} source="pending_invitations" value={totals.invitations} />
        <StatCard hint={t("mdtKpiAccessHint", "Cross-clinic data sharing.")} label={t("mdtAccessRequests", "Access requests")} source="pending_access_requests" value={totals.access} />
        <StatCard hint={t("mdtKpiDecisionsHint", "Linked next steps.")} label={t("mdtOpenDecisions", "Open decisions")} source="decisions_pending" value={totals.decisions} />
      </StatStrip>

      <div className="grid min-w-0 items-start gap-section xl:grid-cols-[22rem_minmax(0,1fr)]">
        <div className="grid min-w-0 content-start gap-section lg:grid-cols-2 xl:grid-cols-1">
          {queueCard}
          <div className="grid min-w-0 content-start gap-section">
            {invitationsCard}
            {accessCard}
          </div>
        </div>
        <div aria-labelledby={selectedSessionId ? "mdt-case-title" : undefined} className="grid min-w-0 scroll-mt-20 content-start gap-section" ref={caseRef} role={selectedSessionId ? "region" : undefined}>
          {caseView ?? noCase}
        </div>
      </div>

      {createDrawer}
      {accessModal}
    </div>
  );
}
