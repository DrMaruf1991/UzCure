'use client';
import { normalizePlanLanguage, planPresentation, presentationReadProblem } from '@/lib/plan-presentation';

import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { FormEvent, useEffect, useLayoutEffect, useState, useCallback, useMemo, useRef, type ComponentType } from 'react';
import { apiFetch } from '@/lib/api';
import { readUntilAnswered, useJobPoll } from '@/lib/use-job-poll';
import { readActivationReceipt, readJobRecord, type ActivationReceipt, type JobRecord } from '@/lib/job-contract';
import { PlanGenerationProgress } from '@/components/uz/plan-generation-progress';
import { FancyButton, RiIcon } from '@/components/uz/align';
import { Button } from '@/components/uz/primitives';
import dynamic from 'next/dynamic';
import type { DecisionBlocker } from '@/components/uz/plan-workspace';

/* THE PLAN SCREEN IS ITS OWN CHUNK. Profiled on staging (CDP, 2026-09-29): the
   one long task of a plan load was V8 parse/compile ("(program)" 251-257 ms)
   plus webpack module evaluation of the page chunk, not any function of the
   plan. Loading the workspace on demand takes its parse and evaluation out of
   the route's first task; the job record is being fetched meanwhile, so the
   split costs no wall time. */
type PlanWorkspaceProps = React.ComponentProps<typeof import('@/components/uz/plan-workspace').PlanWorkspace>;
const PlanWorkspace = dynamic(() => import('@/components/uz/plan-workspace').then((m) => m.PlanWorkspace), {
  ssr: false,
  loading: () => <div className="dashboard-state" data-screen="progress" role="status" aria-busy="true" />,
});
import { PlanEditProvenance } from '@/components/uz/plan-edit-provenance';
import { fill, useLanguage } from '@/lib/i18n';
import { counted } from '@/lib/i18n/counted';
import { formatDateTime } from '@/lib/i18n/datetime';
import { readRefusal, RefusalText, type Refusal } from '@/lib/refusal';
import { bcp47OfPlanLanguage } from '@/lib/plan-language';
import { useSession } from '@/components/uz/session';
import { DoctorPlansGate } from '@/components/doctor-plans-gate';
import { PLAN_DECISION_CLOSED_COPY } from '@/components/plan-decision-closed-copy';
import { clearDraft, readDraft } from '@/components/uz/intake-draft';
import { draftScope } from '@/lib/clinical-drafts';
import { PLAN_SCREEN_COPY } from '@/lib/plan-screen-copy';
import { PLAN_EDIT_RECOVERY_COPY } from '@/lib/plan-edit-recovery-copy';
import { usePlanRevisionReadback } from '@/lib/use-plan-revision-readback';
import { decisionRefusal } from '@/lib/plan-decision';
import { Modal } from '@/components/uz/ui/modal';
import { reviewDecisionScope, useReviewDecisionDraft } from '@/lib/use-review-decision-draft';
import { acceptPlanReviewRead, createPlanReviewReadSequence } from '@/lib/plan-review-read';
import { readPlanReview } from '@/lib/plan-review-contract';
import { reviewClosedReason } from '@/lib/review-closed-copy';
import { hasCompleteGeneration } from '@/lib/generation-completion';
import { canSubmitPlanReview } from '@/lib/plan-review-decision';
import { PLAN_REVIEW_GATE_COPY } from '@/lib/plan-review-gate-copy';
import { readRefusalDetails, refusalStatement } from '@/lib/plan-refusal-details';

/* The two halves of the decision and the line that names a gate on approval. */
const DECISION_HALF = 'grid min-w-0 content-start gap-2.5 rounded-[10px] p-3.5 ring-1 ring-line ring-inset';
const DECISION_HINT = 'm-0 text-paragraph-xs text-muted-foreground';

/** Sticky decision actions can target controls inside the collapsed review layer. */
function revealReviewElement(id: string): HTMLElement | null {
  const node = document.getElementById(id);
  for (let ancestor = node?.parentElement; ancestor; ancestor = ancestor.parentElement) {
    if (ancestor instanceof HTMLDetailsElement) ancestor.open = true;
  }
  return node;
}

/* The job as GET /plans/jobs/{id} returns it (C3, lib/job-contract). The
   fields this screen reads — patient_id, failure_class, output_language,
   edit_count, has_original_result — are all on it. */
type Job = JobRecord;
type Approval = { plan_id: number; patient_id: number; status: 'approved'; approved_at: string; delivered_at?: string; version_number?: number; visibility_max_phase?: number };
type State = 'loading' | 'invalid' | 'signed-out' | 'forbidden' | 'not-found' | 'ready' | 'error';

const COPY = {
  en: {
    title: 'Physician plan review',
    body: 'Review every generated recommendation, patient-applicability statement, safety gate, dose, progression rule, and evidence reference before taking action.',
    safety: 'Safety decision',
    content: 'Generated clinical plan',
    approve: 'Approve reviewed plan',
    approving: 'Approving…',
    reject: 'Reject plan',
    rejecting: 'Rejecting…',
    deliver: 'Deliver approved plan',
    delivering: 'Delivering…',
    note: 'Note (optional)',
    noteRequired: 'Enter a clinical review note before approving this plan.',
    reason: 'Reason for rejection',
    reasonRequired: 'Enter a clinical rationale before rejecting this plan.',
    ack: 'I reviewed and acknowledge the critical patient-specific safety findings.',
    approved: 'Plan approved',
    delivered: 'Approved plan delivered',
    rejected: 'Plan rejected',
    failed: 'The action failed. No local or substitute state was created.',
    back: 'Return to review queue',
    unavailable: 'The plan result is unavailable, so approval is withheld.',
    confirmApproveTitle: 'Approve and send this plan?',
    confirmApproveBody: '{patient} will see this plan as soon as you approve it.',
    confirmRejectTitle: 'Reject this plan?',
    confirmRejectBody: 'This draft will be closed and cannot be approved later. A new plan would have to be generated.',
    confirmYes: 'Confirm',
    confirmNo: 'Go back',
    confirmPatient: 'The patient'
  },
  uz: {
    title: 'Shifokor reja koʻrigi',
    body: 'Harakat qilishdan oldin har bir tavsiya, bemorga moslik, xavfsizlik nazorati, doza, rivojlanish qoidasi va dalil manbasini tekshiring.',
    safety: 'Xavfsizlik qarori',
    content: 'Yaratilgan klinik reja',
    approve: 'Koʻrilgan rejani tasdiqlash',
    approving: 'Tasdiqlanmoqda…',
    reject: 'Rejani rad etish',
    rejecting: 'Rad etilmoqda…',
    deliver: 'Tasdiqlangan rejani yetkazish',
    delivering: 'Yetkazilmoqda…',
    note: 'Izoh (ixtiyoriy)',
    noteRequired: 'Rejani tasdiqlashdan oldin klinik koʻrik izohini kiriting.',
    reason: 'Rad etish sababi',
    reasonRequired: 'Rejani rad etishdan oldin klinik asosni kiriting.',
    ack: 'Muhim bemorga xos xavfsizlik xulosalarini koʻrib chiqdim va tan olaman.',
    approved: 'Reja tasdiqlandi',
    delivered: 'Tasdiqlangan reja yetkazildi',
    rejected: 'Reja rad etildi',
    failed: 'Amal bajarilmadi. Mahalliy yoki oʻrnini bosuvchi holat yaratilmagan.',
    back: 'Koʻrib chiqish navbatiga qaytish',
    unavailable: 'Reja natijasi mavjud emas, shuning uchun tasdiqlash toʻxtatildi.',
    confirmApproveTitle: 'Rejani tasdiqlab, yuborasizmi?',
    confirmApproveBody: '{patient} rejani tasdiqlashingiz bilanoq koʻradi.',
    confirmRejectTitle: 'Rejani rad etasizmi?',
    confirmRejectBody: 'Bu qoralama yopiladi va keyin tasdiqlab boʻlmaydi. Yangi reja yaratish kerak boʻladi.',
    confirmYes: 'Tasdiqlash',
    confirmNo: 'Orqaga qaytish',
    confirmPatient: 'Bemor'
  },
  ru: {
    title: 'Врачебная проверка плана',
    body: 'До действия проверьте каждую рекомендацию, применимость к пациенту, ограничение безопасности, дозу, правило прогрессии и источник доказательств.',
    safety: 'Решение по безопасности',
    content: 'Сгенерированный клинический план',
    approve: 'Утвердить проверенный план',
    approving: 'Утверждение…',
    reject: 'Отклонить план',
    rejecting: 'Отклонение…',
    deliver: 'Передать утверждённый план',
    delivering: 'Передача…',
    note: 'Комментарий (необязательно)',
    noteRequired: 'Перед утверждением плана укажите комментарий по результатам клинической проверки.',
    reason: 'Причина отклонения',
    reasonRequired: 'Перед отклонением плана укажите клиническое обоснование.',
    ack: 'Я проверил и подтверждаю критические выводы безопасности для этого пациента.',
    approved: 'План утверждён',
    delivered: 'Утверждённый план передан',
    rejected: 'План отклонён',
    failed: 'Действие не выполнено. Локальное или подменное состояние не создавалось.',
    back: 'Вернуться в очередь проверки',
    unavailable: 'Результат плана недоступен, поэтому утверждение заблокировано.',
    confirmApproveTitle: 'Утвердить и отправить этот план?',
    confirmApproveBody: '{patient} увидит этот план сразу после утверждения.',
    confirmRejectTitle: 'Отклонить этот план?',
    confirmRejectBody: 'Этот черновик будет закрыт, и утвердить его позже будет нельзя. Потребуется создать новый план.',
    confirmYes: 'Подтвердить',
    confirmNo: 'Вернуться',
    confirmPatient: 'Пациент'
  },
  'uz-Cyrl': {
    title: 'Шифокор режа кўриги',
    body: 'Ҳаракат қилишдан олдин ҳар бир тавсия, беморга мослик, хавфсизлик назорати, доза, ривожланиш қоидаси ва далил манбасини текширинг.',
    safety: 'Хавфсизлик қарори',
    content: 'Яратилган клиник режа',
    approve: 'Кўрилган режани тасдиқлаш',
    approving: 'Тасдиқланмоқда…',
    reject: 'Режани рад этиш',
    rejecting: 'Рад этилмоқда…',
    deliver: 'Тасдиқланган режани етказиш',
    delivering: 'Етказилмоқда…',
    note: 'Изоҳ (ихтиёрий)',
    noteRequired: 'Режани тасдиқлашдан олдин клиник кўрик изоҳини киритинг.',
    reason: 'Рад этиш сабаби',
    reasonRequired: 'Режани рад этишдан олдин клиник асосни киритинг.',
    ack: 'Муҳим беморга хос хавфсизлик хулосаларини кўриб чиқдим ва тан оламан.',
    approved: 'Режа тасдиқланди',
    delivered: 'Тасдиқланган режа етказилди',
    rejected: 'Режа рад этилди',
    failed: 'Амал бажарилмади. Маҳаллий ёки ўрнини босувчи ҳолат яратилмаган.',
    back: 'Кўриб чиқиш навбатига қайтиш',
    unavailable: 'Режа натижаси мавжуд эмас, шунинг учун тасдиқлаш тўхтатилди.',
    confirmApproveTitle: 'Режани тасдиқлаб, юборасизми?',
    confirmApproveBody: '{patient} режани тасдиқлашингиз биланоқ кўради.',
    confirmRejectTitle: 'Режани рад этасизми?',
    confirmRejectBody: 'Бу қоралама ёпилади ва кейин тасдиқлаб бўлмайди. Янги режа яратиш керак бўлади.',
    confirmYes: 'Тасдиқлаш',
    confirmNo: 'Орқага қайтиш',
    confirmPatient: 'Бемор'
  }
} as const;

function approvalOf(receipt: ActivationReceipt): Approval {
  return { plan_id: receipt.plan_id, patient_id: receipt.patient_id, status: 'approved', approved_at: receipt.approved_at,
    delivered_at: receipt.delivered_at, version_number: receipt.version_number, visibility_max_phase: receipt.visibility_max_phase };
}

/** The approved plan, read back from its activation receipt (C7). A plan
    approved through the legacy route has none; its plan id then comes from
    THIS patient's approved jobs — never from the doctor's latest 100, which
    lost the Deliver button past the hundredth (review-frontend §0 item 5).
    GET /plans/{id}/delivery is not asked: it is patient-only and answered
    doctors 404 "Patient not found" (prod-facts). */
async function recoverApproval(jobId: string, patientId: number | null, approvedAt: string): Promise<Approval | null> {
  if (patientId === null) return null;
  try {
    const activation = await apiFetch(`/plans/jobs/${encodeURIComponent(jobId)}/activation`);
    if (activation.ok) {
      const receipt = readActivationReceipt(await activation.json(), jobId, patientId);
      return receipt ? approvalOf(receipt) : null;
    }
    if (activation.status !== 404) return null;
    const listed = await apiFetch(`/plans/jobs?status=approved&patient_id=${encodeURIComponent(String(patientId))}&limit=100`);
    if (!listed.ok) return null;
    const body = (await listed.json()) as { items?: Array<Record<string, unknown>> };
    const match = (body.items ?? []).find((item) => item.job_id === jobId);
    return typeof match?.plan_id === 'number' ? { plan_id: match.plan_id, patient_id: patientId, status: 'approved', approved_at: approvedAt } : null;
  } catch {
    return null;
  }
}

function validJobId(value: string | null): string | null {
  return value && /^[a-zA-Z0-9-]{8,128}$/.test(value) ? value : null;
}
/** States in which a PLAN exists, so the Generated Plan is what to show.
    Every other state — running, held for clinician input, failed, cancelled —
    is the Progress screen's to state and to explain. The doctor sees three
    screens: the case input, the live progression, the generated plan
    (docs/mandates/2026-09-05-three-screen-doctor-ux-mandate.md). A hold or a
    failure is explained INSIDE the progression and leads back to the case;
    it never gets a page of its own. */
const PLAN_STATES = new Set(['succeeded', 'approving', 'approved', 'rejected']);

export function DoctorPlanReviewGate() {
  const session = useSession();
  const router = useRouter();
  const search = useSearchParams();
  const jobId = validJobId(search.get('job_id'));
  const viewLanguage = search.get('presentation_language');
  const normalizedViewLanguage = normalizePlanLanguage(viewLanguage);
  const selectedPresentation = normalizedViewLanguage ? `?presentation_language=${normalizedViewLanguage}` : '';
  /* The attachments v2 left out of this generation (POST /plans/jobs
     `documents_not_attached`, NEVER-FAIL d34). Only the receipt carries them —
     the job read does not — so the composer hands them over in the URL. */
  const documentsNotAttached = (search.get('documents_not_attached') ?? '')
    .split(',')
    .map((value) => Number(value))
    .filter((value) => Number.isInteger(value) && value > 0);
  const { lang, t } = useLanguage();
  const copy = COPY[lang];
  const screen = PLAN_SCREEN_COPY[lang];
  const closed = PLAN_DECISION_CLOSED_COPY[lang];
  const [state, setState] = useState<State>(jobId ? 'loading' : 'invalid');
  /* A read the server keeps throttling (429 with Retry-After) can hold the
     loading state for minutes; after 12 s the screen says so and offers a
     reload rather than looking stalled. */
  const [loadingSlow, setLoadingSlow] = useState(false);
  useEffect(() => {
    if (state !== 'loading') return;
    const timer = window.setTimeout(() => setLoadingSlow(true), 12_000);
    return () => window.clearTimeout(timer);
  }, [state]);
  const [job, setJob] = useState<Job | null>(null);
  const [readAsked, setReadAsked] = useState<string | null>(viewLanguage);
  /* EACH READ IS JUDGED AGAINST THE LANGUAGE IT WAS ASKED FOR (Astra R3, A-05), never the live URL. The URL changes
     at the click while the previous read is still held; joining the two at render time manufactured a false INVALID
     («refused by its checks») or borrowed the previous language's state for 140-750 ms and flipped the branch twice
     (two refresh GETs). The asked language is stored with the read when it is accepted (below); a read that answers
     another language is still refused for the language it was asked for. */
  const readLanguage = readAsked;
  // Keep the accepted view while the requested read is pending, but never
  // edit or decide through its previous language. Aliases name one intent.
  const presentationReadPending = (normalizedViewLanguage ?? viewLanguage)
    !== (normalizePlanLanguage(readLanguage) ?? readLanguage);
  const presentationProblem = job?.result ? presentationReadProblem(job.result, readLanguage, job.output_language) : null;
  const reviewState = useMemo(() => readPlanReview(job), [job]);
  const review = reviewState.available ? reviewState.review : undefined;
  const reviewCopy = PLAN_REVIEW_GATE_COPY[lang];
  /* THE PLAN'S CHUNK IS FETCHED WHILE THE RUN IS WATCHED. Split off on
     2026-09-29, it was first requested at the handover, so a delivered plan
     sat behind the chunk's fetch and React's reveal of the loading fallback,
     a presentation timer the handover must not wait on
     (progression-handover-gate: with time frozen the plan never appeared).
     Loaded during the run, the plan opens on the poll that delivers it. */
  const watchingRun = job !== null && !PLAN_STATES.has(job.status);
  const [LoadedPlanWorkspace, setLoadedPlanWorkspace] = useState<ComponentType<PlanWorkspaceProps> | null>(null);
  useEffect(() => {
    if (!watchingRun) return;
    let active = true;
    /* Rendered directly once loaded: through the lazy wrapper even a loaded
       chunk suspends once, and the fallback's reveal is a React timer. */
    void import('@/components/uz/plan-workspace').then((module) => {
      if (active) setLoadedPlanWorkspace(() => module.PlanWorkspace);
    }).catch(() => { /* the lazy wrapper loads it at the handover instead */ });
    return () => { active = false; };
  }, [watchingRun]);
  const [approval, setApproval] = useState<Approval | null>(null);
  const [readSequence] = useState(createPlanReviewReadSequence);
  /* Every edit needs the server's projected document as well as its revision:
     new/changed findings have authoritative identities only after read-back. */
  const revisionReadback = usePlanRevisionReadback(jobId ?? '', useCallback((record: Job) => {
    setJob((current) => acceptPlanReviewRead(current, record));
  }, [setJob]), readSequence);
  const revisionPending = revisionReadback.pending;
  const [openEditors, setOpenEditors] = useState(0);
  const [editSaving, setEditSaving] = useState(false);
  const onDecisionState = useCallback((state: { pendingFindings?: number; pendingDrafts?: number; openEditors?: number; saving: boolean }) => {
    setOpenEditors(state.openEditors ?? 0);
    setEditSaving(state.saving);
  }, []);
  /* One decision per safety finding, by the server's finding_id; the approve
     request carries them and the server refuses an approval without one for
     every finding (or with any marked Stop). */
  const decisionScope = useMemo(() => reviewDecisionScope(job), [job]);
  const currentDecisionScope = useRef(decisionScope);
  useLayoutEffect(() => { currentDecisionScope.current = decisionScope; }, [decisionScope]);
  const [findingDispositions, setFindingDispositions] = useReviewDecisionDraft<Array<{ finding_id: string; disposition: 'acknowledged' | 'amended' | 'stopped'; note?: string }>>(decisionScope, []);
  const onDispositionsChange = useCallback((next: Array<{ finding_id: string; disposition: 'acknowledged' | 'amended' | 'stopped'; note?: string }>) => setFindingDispositions(next), [setFindingDispositions]);
  /* Server refusals are worded from their machine reason in the interface
     language; safe validation details remain available without raw errors. */
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  /* Exercises the server asked about (no demonstration in the catalog) that
     the doctor accepts without a video. Sent with the approval; the server
     refuses an approval while any such question is unanswered. */
  /* The assigned patient's name for the progression's identity line. The job
     carries patient_id; the roster carries the name. Read once per job. */
  const [patientName, setPatientName] = useState<string | null>(null);
  const [patientDiagnosis, setPatientDiagnosis] = useState<string | null>(null);
  /* WHOSE PLAN, FROM THE PATIENT RECORD (UI-R6). This read used to be skipped
     for a produced plan on the assumption that the plan "names its patient in
     plan_metadata"; the model writes that field, and wrote "" or "Not
     provided" on 4/4 staging plans (staging-probes/UI-R6/before.txt). The
     record's name is the doctor's own roster row for the job's patient_id; a
     roster that cannot be read leaves the record id, never model text. */
  const patientIdForName = job ? job.patient_id ?? null : null;
  useEffect(() => {
    if (patientIdForName === null || session.role !== 'doctor') return;
    let active = true;
    void (async () => {
      try {
        const response = await apiFetch('/doctor-patient/my');
        if (!response.ok) return;
        const roster = (await response.json()) as Array<{ patient_id: number; name?: string | null; diagnosis?: string | null }>;
        const match = Array.isArray(roster) ? roster.find((item) => item.patient_id === patientIdForName) : null;
        if (active) {
          setPatientName(match?.name ?? null);
          setPatientDiagnosis(match?.diagnosis ?? null);
        }
      } catch {
        /* the identity line falls back to the ID */
      }
    })();
    return () => {
      active = false;
    };
  }, [patientIdForName, session.role]);
  const [note, setNote] = useState('');
  const [reason, setReason] = useState('');
  const [acknowledged, setAcknowledged] = useReviewDecisionDraft(decisionScope, false);
  const [confirming, setConfirming] = useState<'approve' | 'reject' | null>(null);
  const [action, setAction] = useState<'' | 'approve' | 'reject' | 'deliver'>('');
  const [backgrounded, setBackgrounded] = useState(false);
  const [message, setMessage] = useState('');
  /* What the decision says back is brought into view where it is written: the
     decision sits in the plan's review column, which scrolls on its own, and a
     refusal rendered below the button that caused it was out of sight. */
  useEffect(() => {
    if (!message && !refusal) return;
    const inputId = message === copy.noteRequired ? 'approval-note' : message === copy.reasonRequired ? 'rejection-reason' : null;
    const node = revealReviewElement(inputId ?? 'plan-review-message');
    if (!node) return;
    if (inputId) node.focus({ preventScroll: true });
    const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    node.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'nearest' });
  }, [message, refusal, copy.noteRequired, copy.reasonRequired]);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    const readTicket = readSequence.begin();
    void (async () => {
      if (!jobId) return setState('invalid');
      if (session.role !== 'doctor') return setState('forbidden');
      try {
        /* A throttled or dropped read is not a missing plan. A single 429 used
           to replace the whole screen with "the plan result is unavailable, so
           approval is withheld" while the generation was running normally.
           Three retries then a final error (N8 / H2-4.3: "429 shown final"),
           and a network failure retried with no check that the screen was
           still there. Only the answers that cannot change are final; a 429,
           a 5xx and a dropped connection are asked again with the poll's own
           backoff, until they answer or the doctor leaves (the abort below). */
        const response = await readUntilAnswered(
          (signal) => apiFetch(`/plans/jobs/${encodeURIComponent(jobId)}${selectedPresentation}`, { cache: 'default', signal }),
          { signal: controller.signal },
        );
        if (!response || !active || !readSequence.current(readTicket)) return;
        if (response.status === 401) return active && setState('signed-out');
        if (response.status === 403) return active && setState('forbidden');
        /* A job that does not exist is not a job you are not allowed to see.
           Reporting it as a permission boundary told the doctor they lacked
           access to something that simply is not there. */
        if (response.status === 404) return active && setState('not-found');
        if (!response.ok) throw new Error();
        /* The one job decoder (lib/job-contract), as the poll and the edit
           read-back use it: another job, a malformed record or a body that
           is not this job's is refused, never cast and shown (R10). */
        const payload = readJobRecord(await response.json(), jobId) as Job | null;
        if (!payload) throw new Error('job_identity');
        if (active && readSequence.current(readTicket)) {
          setReadAsked(viewLanguage);
          setJob(current => acceptPlanReviewRead(current, payload));
          setState('ready');
        }

        /* An approved plan was unreachable after a reload. `approval` was only
           ever set by the approve handler, so reopening the job left it null:
           no Deliver button, and no Approve/Reject either because those require
           status 'succeeded'. The plan sat approved in the database with no way
           forward from the UI.

           The cause is an API asymmetry, not this component. GET
           /plans/jobs/{id} does NOT carry plan_id — verified against the live
           payload — while GET /plans/jobs DOES. Deliver needs plan_id, so the
           screen could only ever hold it transiently from the approve response.
           Reading it back from the endpoint that has it restores the workflow;
           it is not inferred, and a job with no plan_id yet stays undeliverable. */
        // An approved job's plan id is recovered by its own effect below.
      } catch {
        if (active && readSequence.current(readTicket)) setState('error');
      }
    })();
    return () => {
      active = false;
      controller.abort();
    };
  }, [jobId, session.role, selectedPresentation, viewLanguage, readSequence]);

  /* `approving` IS NOT TERMINAL. The backend moves succeeded → approving →
     approved, or releases the claim back to succeeded when the write fails
     (approval_use_case.py). Opening a job in that window used to freeze the
     screen on the snapshot with no decision controls (Astra challenge
     2026-09-05). While it is approving, the record is read by the one job
     poll (lib/use-job-poll): the server's poll_after_ms, backoff after a
     failure, Retry-After honoured, nothing asked while the tab is hidden, the
     request aborted when the screen goes. It was its own fixed two-second
     loop, uncapped and blind to 429 (N8 / UA-6 / H2-4.3). When it reaches
     `approved`, the plan id is recovered the same way the initial load
     recovers it, so Deliver appears without a reload. */
  const approvingJobId = job && job.status === 'approving' ? job.job_id : null;
  const untilSettled = useCallback((record: JobRecord) => record.status !== 'approving', []);
  const approvingPoll = useJobPoll(approvingJobId ?? '', { enabled: Boolean(approvingJobId), patientId: job?.patient_id ?? null, until: untilSettled });
  const approvingRead = approvingPoll.job;
  /* Each new read is folded into the job once, during render (React's
     "adjust state when an input changes"), never by an effect. */
  const [foldedRead, setFoldedRead] = useState<JobRecord | null>(null);
  if (approvingRead && approvingRead !== foldedRead && approvingRead.job_id === approvingJobId) {
    setFoldedRead(approvingRead);
    const settled = approvingRead as unknown as Job;
    setJob((current) => acceptPlanReviewRead(current, settled));
  }

  /* THE APPROVED PLAN'S ID, whichever way `approved` was reached — the
     initial load, the approve button, or the poll above. Its own effect, so
     the poll's cleanup (which runs the moment the status changes) cannot
     discard the answer, and a failed lookup is retried a bounded number of
     times rather than leaving the doctor without Deliver until a reload. */
  const approvedJobId = job && job.status === 'approved' && !approval ? job.job_id : null;
  const approvedAt = job?.completed_at ?? '';
  const approvedPatientId = job?.patient_id ?? null;
  const [recoveryTick, setRecoveryTick] = useState(0);
  useEffect(() => {
    if (!approvedJobId || recoveryTick > 5) return;
    let active = true;
    const delay = recoveryTick === 0 ? 0 : 3000;
    const timer = window.setTimeout(async () => {
      const recovered = await recoverApproval(approvedJobId, approvedPatientId, approvedAt);
      if (!active) return;
      if (recovered) setApproval(recovered);
      else setRecoveryTick((tick) => tick + 1);
    }, delay);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [approvedJobId, approvedPatientId, approvedAt, recoveryTick]);

  /* A plan exists for this patient, so the case draft that produced it has
     done its work. It is kept through a hold or a failure — the doctor is sent
     back to it — and released here, on the one screen that proves a plan.
     Only THAT draft: a revision the doctor wrote after it, which joined this
     job unused (C6) and is still unsent, is not this plan's case (re-review
     of I1). */
  const planPatientId = job && PLAN_STATES.has(job.status) ? job.patient_id ?? null : null;
  const planJobId = planPatientId ? job?.job_id ?? null : null;
  useEffect(() => {
    if (planPatientId && planJobId && readDraft(planPatientId, draftScope(session.userId, session.clinicSlug))?.submittedJobId === planJobId) clearDraft();
  }, [planPatientId, planJobId, session.userId, session.clinicSlug]);

  const pendingCopy = t('planRevisionPending', 'Confirming the plan revision with the server before approval can be offered.');

  async function act(kind: 'approve' | 'reject' | 'deliver', event?: FormEvent, confirmed = false) {
    event?.preventDefault();
    // Confirm closes the modal first: a guard below that refuses shows its message on the screen, not behind the modal.
    if (confirmed) setConfirming(null);
    if (session.readOnly) return;
    if (!jobId) return;
    if (presentationReadPending) return;
    if (kind !== 'deliver') revealReviewElement('plan-decision');
    if (!reviewState.available) {
      setMessage(reviewClosedReason(reviewState, revisionPending) === 'pending' ? pendingCopy : reviewCopy.unavailable);
      return;
    }
    if (kind !== 'reject' && presentationProblem) {
      setMessage(t('planPresentationNotReadyTitle', 'The selected plan language is not ready'));
      return;
    }
    // A new attempt retires the last refusal, so a validation line below is not hidden behind it.
    setRefusal(null);
    /* ONE APPROVE ACTION (owner order 2026-10-11): the server needs no
       approval note (ApproveRequestDTO.note is optional), so the screen asks
       for none; only the safety decisions block approval. */
    if (editSaving) {
      setMessage(t('planApproveWhileSaving', 'A plan edit is being saved; approval opens when the server has confirmed it.'));
      return;
    }
    if (revisionPending) {
      setMessage(pendingCopy);
      return;
    }
    if (openEditors > 0) {
      setMessage(counted(t, lang, 'planApproveEditorsOpen', openEditors));
      return;
    }
    if (kind === 'approve' && !canSubmitPlanReview(reviewState, { openEditors, saving: editSaving, readbackPending: revisionPending })) {
      setMessage(reviewCopy.blocked);
      document.getElementById('plan-review-queue')?.scrollIntoView({ block: 'center' });
      return;
    }
    if (kind !== 'deliver' && decisionRefusal(kind, reason)) {
      setMessage(copy.reasonRequired);
      document.getElementById('rejection-reason')?.focus();
      return;
    }
    if (kind !== 'deliver' && !confirmed) {
      setConfirming(kind);
      return;
    }
    setConfirming(null);
    setAction(kind);
    let answered = false;
    let refused: Refusal | null = null;
    setMessage('');
    try {
      const path =
        kind === 'approve'
          ? `/plans/jobs/${jobId}/approve-activate`
          : kind === 'deliver' && approval
            ? `/plans/${approval.plan_id}/deliver`
            : `/plans/jobs/${jobId}/${kind}`;
      const body =
        kind === 'approve'
          ? {
              ...(note.trim() ? { note: note.trim() } : {}),
              critical_safety_acknowledged: acknowledged,
              /* THE REVISION REVIEWED. The server refuses an approval whose
                 edit_count no longer matches the job, so a plan edited after
                 this screen loaded is never approved unseen. */
              expected_edit_count: reviewState.review.readiness.revision,
              ...(job?.result && planPresentation(job.result) ? { expected_master_revision: planPresentation(job.result)!.master_revision } : {}),
              expected_patient_id: job?.patient_id,
              finding_dispositions: findingDispositions,
            }
          : kind === 'reject'
            ? (reason.trim() ? { reason: reason.trim() } : {})
            : undefined;
      /* Approving writes the whole plan — phases, exercises, medications,
         daily tasks — in one transaction, and the shared 12s default aborted
         the request client-side while the server went on to commit it. The
         doctor was told the action had failed on a plan that was approved.

         The key is stable per job and action for the same reason it is on the
         composer: the server keeps a replay cache against it, and a fresh uuid
         per attempt means a retry after a timeout is treated as a new
         decision rather than the same one. */
      const response = await apiFetch(
        path,
        {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            'Idempotency-Key': `plan-${kind}-${jobId ?? 'none'}`
          },
          body: body ? JSON.stringify(body) : undefined
        },
        45000
      );
      answered = response.status < 500;
      if (!response.ok) {
        refused = await readRefusal(response);
        /* v2 refuses every approval and rejection precondition as one 409
           JOB_NOT_APPROVABLE with an English message (approval_use_case.py
           :665-868, :957), whose sentence here said "cannot be approved" even
           for a rejection. A stale revision is one of them and is knowable:
           the job's edit_count is read again, and when it moved the doctor is
           told to reload rather than left to guess. */
        if (!refused.reason && refused.code === 'JOB_NOT_APPROVABLE' && jobId) {
          if (kind === 'reject') refused = { ...refused, code: 'REJECT_REFUSED' };
          else if (kind === 'approve') {
            const fresh = await apiFetch(`/plans/jobs/${encodeURIComponent(jobId)}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
            const current = fresh && typeof fresh === 'object' && typeof (fresh as { edit_count?: unknown }).edit_count === 'number' ? (fresh as { edit_count: number }).edit_count : null;
            if (current !== null && current !== (job?.edit_count ?? 0)) refused = { ...refused, code: 'APPROVAL_REVISION_STALE' };
          }
        }
        throw new Error(refused.message);
      }
      if (kind === 'approve') {
        // C7: one transaction approved, wrote and delivered; the receipt says so.
        const receipt = readActivationReceipt(await response.json(), jobId, job?.patient_id ?? -1, reviewState.review.readiness.revision);
        if (!receipt) {
          setMessage(t('planActivationUnconfirmed', 'Activation could not be confirmed. Reload the saved plan before trying again.'));
          return;
        }
        setApproval(approvalOf(receipt));
        setJob((current) => (current ? { ...current, status: 'approved', edit_count: receipt.activated_edit_count } : current));
        setMessage(copy.delivered);
      }
      if (kind === 'reject') {
        setJob((current) => (current ? { ...current, status: 'rejected' } : current));
        setMessage(copy.rejected);
      }
      if (kind === 'deliver') {
        /* The server states when it delivered; the lifecycle advances from
           that record, not from the click (board round 2, D6). */
        let deliveredAt = '';
        try {
          const payload = (await response.json()) as { delivered_at?: unknown };
          deliveredAt = typeof payload.delivered_at === 'string' ? payload.delivered_at : '';
        } catch {
          deliveredAt = '';
        }
        if (deliveredAt) {
          setApproval((current) => (current ? { ...current, delivered_at: deliveredAt } : current));
          setMessage(copy.delivered);
        } else {
          /* The server did not state a delivery time. Nothing is invented; the
             doctor is told to read the plan record rather than shown a step. */
          setMessage(t('planDeliveryUnconfirmed', 'The server accepted the delivery request but did not state when it delivered. Check the plan record before telling the patient.'));
        }
      }
    } catch {
      /* No answer to approve-activate, or a 5xx, is not "it failed": the
         transaction may have committed. The receipt route is a read with no
         side effect. */
      if (kind === 'approve' && !answered && jobId) {
        const recovered = await recoverApproval(jobId, job?.patient_id ?? null, '');
        if (recovered?.delivered_at) {
          setApproval(recovered);
          setJob((current) => (current ? { ...current, status: 'approved' } : current));
          setMessage(copy.delivered);
          return;
        }
      }
      // A refusal is stated from its code. An approval with no answer and no
      // receipt yet may still be committing: unconfirmed, never "it failed"
      // (final review I3). Anything else unanswered is the failure line.
      if (refused) setRefusal(refused);
      else if (kind === 'approve' && !answered) setMessage(t('planActivationUnconfirmed', 'Activation could not be confirmed. Reload the saved plan before trying again.'));
      else setMessage(copy.failed);
    } finally {
      setAction('');
    }
  }

  if (state === 'loading')
    return (
      /* THE SHELL GEOMETRY MUST BE IN PLACE BEFORE THE JOB RESOLVES, NOT AFTER.
         Without a data-screen marker here, the no-scroll shell's `:has()`
         rules (rehab-generation.css:80-132) do not match while this loading
         placeholder is on screen, so the ancestor around `main` sits in normal
         flow; the instant the job resolves to a non-terminal status and
         PlanGenerationProgress mounts with its own data-screen="progress" root,
         that ancestor snaps to the fixed 100dvh flex column and the route head
         disappears, and `main` jumps — measured live, CLS 0.255 on a failed
         job and 0.213 on a held one (root css:rg-screen-mount-shift). Carrying
         the same marker through the loading placeholder means that geometry
         is already settled at first paint, so nothing moves when the real
         progression mounts. A job that turns out to already have a plan
         renders PlanWorkspace instead (data-screen="plan", not matched by the
         no-scroll rules), so this only affects the two states that share the
         no-scroll contract — loading and progress — and the plan path is
         unaffected because its own route head is now also hidden (see
         rehab-generation.css's route-head rule). */
      <div className="dashboard-state" data-screen="progress" role="status" aria-busy="true">
        <p>{copy.body}</p>
        {loadingSlow ? (
          <p data-loading-slow="">
            {t('planLoadingSlow', 'The plan is taking longer than usual to load; the server may be asking us to wait.')}{' '}
            <button className="dashboard-primary" onClick={() => location.reload()} type="button">
              {t('shared.empty.retry', 'Try again')}
            </button>
          </p>
        ) : null}
      </div>
    );
  if (state === 'invalid')
    return (
      <div className="dashboard-state">
        <h2>{copy.unavailable}</h2>
        <Link className="dashboard-primary" href="/dashboard/inbox" prefetch={false}>
          {copy.back}
        </Link>
      </div>
    );
  if (state === 'signed-out')
    return (
      <div className="dashboard-state">
        <h2>{t("sharedStateSignedOutTitle", "Sign in to continue.")}</h2>
        <Link className="dashboard-primary" href="/login" prefetch={false}>
          {t("sharedStateSignIn", "Sign in securely")}
        </Link>
      </div>
    );
  if (state === 'forbidden')
    return (
      <div className="dashboard-state">
        <h2>{t("planAccessDeniedTitle", "You do not have access to this")}</h2>
        <p>{t("docPlanReviewScope", "No plan result was displayed outside its doctor and clinic scope.")}</p>
        <Link className="dashboard-primary" href="/dashboard/inbox" prefetch={false}>
          {copy.back}
        </Link>
      </div>
    );
  /* A job that is genuinely gone gets its own answer and a way onward, rather
     than borrowing the access refusal above it. */
  if (state === 'not-found')
    return (
      <div className="dashboard-state">
        <h2>{t("planNotFoundTitle", "This plan is no longer available")}</h2>
        <p>{t("planNotFoundBody", "It may have been removed. Nothing was changed.")}</p>
        <Link className="dashboard-primary" href="/dashboard/inbox" prefetch={false}>
          {copy.back}
        </Link>
      </div>
    );
  if (state === 'error' || !job)
    return (
      <div className="dashboard-state">
        <h2>{copy.unavailable}</h2>
        <button className="dashboard-primary" onClick={() => location.reload()} type="button">
          {t("shared.empty.retry", "Try again")}
        </button>
      </div>
    );
  // No plan yet — running, held, failed or cancelled — so the run itself is
  // the screen: polled from the same record, stating its outcome in place. A
  // produced plan is handed over by the progression the moment it observes
  // one; a run with no plan is explained there and goes back to the case
  // input for the same patient. The reconciliation form that used to sit here
  // was a fourth screen, and resuming it launched a second full paid
  // generation (production jobs cedd73ec → 80cd759c, 2026-09-05).
  if (!PLAN_STATES.has(job.status)) {
    const backToCase = job.patient_id
      ? `/dashboard/composer?patient_id=${encodeURIComponent(String(job.patient_id))}&source_job_id=${encodeURIComponent(job.job_id)}`
      : '/dashboard/composer';
    return (
      /* The run's frame fills the workspace height from xl (its rail and panel
         scroll inside themselves), with the way back under it. */
      <div className="grid min-w-0 gap-3 xl:h-full xl:grid-rows-[minmax(0,1fr)_auto]">
        {/* Backgrounded, this collapses to the badge — but it stays mounted, so
            the run keeps being polled and still hands over the moment it
            settles. Unmounting it would have stopped watching a generation
            that is still executing on the server. */}
        <PlanGenerationProgress
          /* Keyed by job: a new job id mounts a fresh progression, so the
             previous job's last record never stands in for the next one's. */
          key={job.job_id}
          jobId={job.job_id}
          initialJob={job}
          documentsNotAttached={documentsNotAttached.length}
          minimized={backgrounded}
          onBackground={() => setBackgrounded(true)}
          onRestore={() => setBackgrounded(false)}
          onSettled={(settled) => setJob((current) => acceptPlanReviewRead(current, settled as Job))}
          onLeave={() => router.push(backToCase)}
          patient={{ id: job.patient_id ?? null, name: patientName, diagnosis: patientDiagnosis }}
          documentLangCode={bcp47OfPlanLanguage(job.output_language)}
        />
        <Link className="inline-flex min-h-10 items-center gap-1.5 justify-self-start text-label-sm text-muted-foreground no-underline hover:text-foreground" href="/dashboard/inbox" prefetch={false}>
          <i aria-hidden="true" className="ri-arrow-left-line text-base" />
          {copy.back}
        </Link>
      </div>
    );
  }

  // The plan body is written in the PATIENT's language, which is routinely not
  // the language the clinician is reading the interface in. Measured live: a
  // Cyrillic interface showed 9,683 Latin characters of plan with nothing
  // saying why, so a correct plan read as a translation failure. The job now
  // reports its own language; this states it, and only when the two differ —
  // saying "written in Russian" on a Russian interface is noise.
  const PLAN_LANG_COPY: Record<string, [string, string]> = {
    en: ['planLangEn', 'English'],
    ru: ['planLangRu', 'Russian'],
    uz: ['planLangUz', 'Uzbek (Latin)'],
    'uz-cyrl': ['planLangUzCyrl', 'Uzbek (Cyrillic)'],
    english: ['planLangEn', 'English'],
    russian: ['planLangRu', 'Russian'],
    uzbek: ['planLangUz', 'Uzbek (Latin)'],
    uzbek_cyrillic: ['planLangUzCyrl', 'Uzbek (Cyrillic)']
  };
  const planLangKey = (job.output_language || '').toLowerCase();
  const planLangEntry = PLAN_LANG_COPY[planLangKey] ?? null;
  // Compare on the same normalised code the map is keyed by, so "uzbek" and
  // "uz" are one language rather than two.
  const planLangCode = planLangEntry
    ? (Object.keys(PLAN_LANG_COPY).find((key) => PLAN_LANG_COPY[key] === planLangEntry) ?? planLangKey)
    : '';
  const uiLangCode = lang.toLowerCase();
  /* Only a job with a plan reaches this point (PLAN_STATES above). A failed
     or cancelled run is stated by the progression, in the words its failure
     class earns, and never paints a plan screen with nothing in it. */
  const showPlanLang = !!planLangEntry && planLangCode !== uiLangCode
    && !(planLangCode === 'uz-cyrl' && uiLangCode === 'uz-cyrl');

  const hasReviewableResult = job.status === 'succeeded' && Boolean(job.result);
  // Lifecycle determines whether a decision form is relevant. Clinical
  // readiness is exclusively the revision-bound server projection below.
  const canApprove = reviewState.available && hasReviewableResult && !approval;
  const canReject = reviewState.available && hasReviewableResult && !approval;

  /* WHY NO DECISION IS OPEN, stated in the panel instead of by its absence.
     `hasReviewableResult` is false for every terminal status except
     'succeeded' — approving, approved, rejected — so the `canApprove ||
     canReject` guard below dropped the entire section for all of them: both
     explanatory halves AND the note that says what a decision does. A doctor
     reopening an approved job met the whole plan with nothing at the foot of it
     and no statement of why, which is the unexplained absence this panel was
     built to remove, one branch over. Two statuses are excluded rather than
     handled: a job that never finished has no plan body, so there is nothing to
     decide about and the stop is already named above; and
     'needs_clinician_input' returns its own reconciliation screen at :535,
     above this, so it never reaches the panel and a sentence for it here would
     be dead. */
  /* THE APPROVED BRANCH IS TWO SENTENCES, because the step it used to promise
     is not always offered. Deliver renders from `approval`, recovered by the
     second call above, and that call is deliberately allowed to fail without
     blocking the review — so on a failed lookup the panel said "Delivery is the
     remaining step" beside no Deliver button and no statement that anything had
     gone wrong. Measured on the dev server with GET /plans/jobs?status=approved
     fulfilled 500: same note, `deliverPresent: false`. The screen now names the
     step only when it can be taken, and names the failure when it cannot. */
  // Prefer the job's own field (api:doctor-delivery-state); `approval` is the
  // pre-fix fallback, kept for an API deployed before this field existed.
  const deliveredAt = job.delivered_at ?? approval?.delivered_at ?? null;
  const closedReason = !reviewState.available ? (reviewClosedReason(reviewState, revisionPending) === 'pending' ? pendingCopy : reviewCopy.unavailable) :
    !hasReviewableResult && Boolean(job.result)
      ? job.status === 'approving'
        ? closed.approving
        : job.status === 'approved'
          ? deliveredAt
            ? closed.approvedDelivered.replace('{when}', formatDateTime(lang, deliveredAt))
            : approval
              ? closed.approvedDeliverable
              : closed.approvedNoControl
          : job.status === 'rejected'
            ? closed.rejected
            : closed.other
      : '';

  /* PATIENT_VISIBLE_STATUSES (be/app/domain/plan/lifecycle.py) is the
     backend's own definition of "past delivery": delivered, active, paused,
     and completed. Treating only the literal 'delivered' as delivered meant a
     plan that had progressed to active/paused/completed — because delivery
     genuinely happened, sometime before this field existed, or because the
     patient has since been using it — still showed an enabled Deliver
     button, offering to re-fire POST /plans/{id}/deliver on a plan that was
     already past that step. */
  const delivered =
    Boolean(deliveredAt) ||
    job.plan_status === 'delivered' ||
    job.plan_status === 'active' ||
    job.plan_status === 'paused' ||
    job.plan_status === 'completed';
  /* WHAT THE DECISION SAID BACK — a refusal, a missing note, a stale revision —
     is read where the decision was taken. It stood at the foot of the page;
     with the decision in the plan's review column that put a refused approval's
     reason out of sight of the button that caused it. */
  const reviewMessage = (
    <div
      className="text-paragraph-sm text-foreground empty:hidden"
      id="plan-review-message"
      role={
        refusal || message === copy.failed || message === copy.noteRequired || message === copy.reasonRequired
          ? 'alert'
          : 'status'
      }
    >
      {refusal ? <RefusalText refusal={refusal} showDiagnostics={false} /> : <span>{message}</span>}
    </div>
  );
  /* THE DECISION, BUILT ONCE. It is placed in the plan's review column
     (PlanWorkspace decisionPanel), beside the plan it decides; only when there
     is no plan body to sit beside does it stand on its own. */
  /* Every gate on approval, named once: the decision form's button and the
     decision bar's approve action are disabled by, and point at, the same list. */
  /* THE BLOCKERS, ONCE, IN ORDER OF WHERE THEY ARE RESOLVED. The decision
     bar shows the first as a way to it; the note form names them all; the
     approve action is described by their ids. */
  // Preserve server order, details and resolution. Request-level requirements
  // remain visible after a local answer: only the server can close a task.
  const coversRefusedView = (blocker: NonNullable<typeof review>['readiness']['blockers'][number]) =>
    blocker.reason === 'PRESENTATION_NOT_READY' && blocker.details.scope !== 'doctor_review' && Boolean(presentationProblem)
      && normalizePlanLanguage(blocker.details.language) === presentationProblem?.language
      && blocker.details.state === presentationProblem?.viewState;
  const serverNamesRefusedView = review?.readiness.blockers.some(coversRefusedView) ?? false;
  const serverBlockers = (review?.readiness.blockers ?? []).map((blocker, index) => ({
    id: `approve-server-blocker-${index}`,
    target: coversRefusedView(blocker) ? 'plan-not-ready-title'
      : blocker.reason === 'CRITICAL_ACK_REQUIRED' ? 'plan-decision' : 'plan-review-queue',
    label: refusalStatement(blocker.reason, readRefusalDetails(blocker.details), lang),
    resolution: blocker.resolution,
    details: blocker.details,
    taskId: review?.decision_queue.find(task => task.blocking_reason === blocker.reason)?.id,
    reason: blocker.reason,
  }));
  const localBlockers: DecisionBlocker[] = [
    openEditors > 0
      ? { id: 'approve-blocked-editing', target: 'plan-decision', label: counted(t, lang, 'planApproveEditorsOpen', openEditors) }
      : null,
    editSaving ? { id: 'approve-blocked-saving', target: 'plan-decision', label: t('planApproveWhileSaving', 'A plan edit is being saved; approval opens when the server has confirmed it.') } : null,
    revisionPending ? { id: 'approve-blocked', target: 'plan-decision', label: pendingCopy } : null,
    presentationReadPending ? { id: 'approve-blocked-presentation-read', target: 'plan-decision', label: t('planPresentationReading', 'Loading the selected plan language…') } : null,
    // A server refusal of this very view already states the gate. Keep the
    // local defense when the response is malformed or names another language.
    presentationProblem && !serverNamesRefusedView ? { id: 'approve-blocked-presentation', target: 'plan-not-ready-title', label: t('planPresentationNotReadyTitle', 'The selected plan language is not ready') } : null,
  ].filter((entry): entry is DecisionBlocker => entry !== null);
  /* EVERY gate the server states describes the approve control, including one a
     review task also carries (Astra R-3b: with the task-backed gates filtered out
     the button was disabled with no stated reason wherever the review panel is a
     closed drawer). The task record remains the place to resolve it. */
  const blockerList: DecisionBlocker[] = [...serverBlockers, ...localBlockers];
  const approveBlockers = blockerList.map((entry) => entry.id).join(' ');
  const workflowBlocked = editSaving || revisionPending || presentationReadPending || openEditors > 0;
  /* A server gate that only an edit, a record or a job change resolves closes the control;
     one answered within the approval request itself (approval_request) leaves it open. */
  const gatedByServer = serverBlockers.some((entry) => entry.resolution !== 'approval_request');
  const approveDisabled = session.readOnly || action !== '' || presentationReadPending || Boolean(presentationProblem) || gatedByServer || !canSubmitPlanReview(reviewState, { openEditors, saving: editSaving, readbackPending: revisionPending });
  const decisionPanel = closedReason || canApprove || canReject ? (
      <section aria-labelledby="plan-decision-title" className="grid min-w-0 scroll-mt-[calc(var(--uz-topbar-height,4rem)+var(--plan-bar-h,3.5rem)+1rem)] gap-4 outline-none xl:scroll-mt-4 print:hidden" id="plan-decision" data-rg-decision data-review-contract={reviewState.available ? 'available' : reviewState.reason}>
        <div className="grid gap-1" data-decision-head="">
          <h2 className="m-0 flex min-h-10 items-center gap-2">
            <RiIcon className="text-xl text-soft-foreground" name="checkbox-circle-line" />
            <span className="text-label-md text-foreground" id="plan-decision-title">{copy.safety}</span>
          </h2>
          {/* Whose plan and which revision are the head's and the bar's (each fact once). */}
          {closedReason ? <p className="m-0 text-paragraph-sm text-muted-foreground" data-decision-note="">{closedReason}</p> : null}
          {!reviewState.available ? <Button variant="secondary" disabled={workflowBlocked} onClick={() => window.location.reload()} type="button">{reviewCopy.reload}</Button> : null}
          {approval?.delivered_at ? (
            <p className="m-0 text-paragraph-sm text-foreground" data-plan-id={approval.plan_id} data-testid="activation-receipt">
              {fill(t('planActivationReceipt', 'Plan #{plan} · version {version} · visible to the patient up to phase {phase}'), {
                plan: approval.plan_id,
                version: approval.version_number ?? '—',
                phase: approval.visibility_max_phase ?? '—',
              })}{' '}
              <Link className="text-primary" href={`/dashboard/patient-chart?patient_id=${approval.patient_id}`} prefetch={false}>{t('planOpenPatient360', 'Open Patient 360')}</Link>
            </p>
          ) : null}
        </div>
        <div className="grid gap-3" data-decision-forms="">
        {canApprove ? (
        <form className={DECISION_HALF} data-decision-half="approve" id="plan-approve-form" noValidate onSubmit={(event) => void act('approve', event)}>
          <label className="text-label-sm text-foreground" htmlFor="approval-note">{copy.note}</label>
          <textarea
            id="approval-note"
            aria-invalid={message === copy.noteRequired || undefined}
            aria-describedby={message === copy.noteRequired ? 'plan-review-message' : undefined}
            className="min-h-24!"
            rows={3}
            maxLength={2000}
            value={note}
            onChange={(event) => setNote(event.target.value)}
          />
          {review?.readiness.blockers.some(blocker => blocker.reason === 'CRITICAL_ACK_REQUIRED') ? (
            <label className="flex min-h-10 cursor-pointer items-start gap-2 py-1 text-paragraph-sm text-foreground">
              <input
                id="critical-safety-acknowledgement"
                checked={acknowledged}
                className="mt-0.5"
                onChange={(event) => setAcknowledged(event.target.checked)}
                type="checkbox"
              />
              {copy.ack}
            </label>
          ) : null}
          {/* ONE APPROVE CONTROL: the decision bar's. This form holds what the
              approval records (the note, the acknowledgement) and names every
              gate on it; the bar's action submits it (form="plan-approve-form")
              and is disabled by, and described by, the same list. */}
          {blockerList.length ? (
            /* Shown in the decision bar on every tab; here it describes the
               approve control for assistive technology only (each fact once). */
            <ul aria-live="polite" className="sr-only m-0 grid list-none gap-1 p-0" data-approve-blockers="">
              {blockerList.map((entry) => (
                <li className={DECISION_HINT} id={entry.id} key={entry.id} data-review-resolution={'resolution' in entry ? String(entry.resolution) : undefined}>
                  <RiIcon className="mr-1 text-sm align-[-2px]" name="lock-line" />
                  {entry.label}
                  {'resolution' in entry && entry.resolution === 'reload' ? <Button variant="secondary" disabled={workflowBlocked} onClick={() => window.location.reload()} type="button">{reviewCopy.reload}</Button> : null}
                </li>
              ))}
            </ul>
          ) : review?.readiness.approvable ? (
            <p className={DECISION_HINT} data-approve-ready="">
              {t('planApproveReady', 'Nothing blocks the approval: the decision bar below sends this revision to the patient.')}
            </p>
          ) : <p className={DECISION_HINT}>{reviewCopy.blocked}</p>}
          {review?.readiness.blockers.some(blocker => blocker.resolution === 'approval_request') ? <p className={DECISION_HINT} data-approval-request-pending="">{reviewCopy.request}</p> : null}
        </form>
        ) : (
          /* Deliberate, and it says so: approval_use_case.py refuses a
             fail-closed result outright, and the doctor's route forward is the
             rejection beside this. When the whole decision is closed the reason
             is stated above and this half only says that it is shut. */
          <div className={DECISION_HALF} data-decision-half="blocked">
            <strong className="text-label-sm text-foreground">{copy.approve}</strong>
            <p className="m-0 text-paragraph-sm text-muted-foreground" data-decision-reason="">
              {closedReason ? closed.half : reviewCopy.blocked}
            </p>
          </div>
        )}
        {canReject ? (
        <form className={DECISION_HALF} data-decision-half="reject" id="plan-reject-form" noValidate onSubmit={(event) => void act('reject', event)}>
          <label className="text-label-sm text-foreground" htmlFor="rejection-reason">{copy.reason}</label>
          <textarea
            id="rejection-reason"
            aria-invalid={message === copy.reasonRequired || undefined}
            aria-describedby={message === copy.reasonRequired ? 'plan-review-message' : undefined}
            className="min-h-24!"
            rows={4}
            maxLength={500}
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        </form>
        ) : (
          /* The mirror of the block above: when rejection is shut, this half
             says only that it is shut; the reason is stated above. */
          <div className={DECISION_HALF} data-decision-half="blocked">
            <strong className="text-label-sm text-foreground">{copy.reject}</strong>
            <p className="m-0 text-paragraph-sm text-muted-foreground" data-decision-reason="">{closed.half}</p>
          </div>
        )}
        </div>
        <Modal
          dismissOnBackdrop={!action}
          footer={
            <>
              <Button disabled={!!action} onClick={() => setConfirming(null)} variant="secondary">{copy.confirmNo}</Button>
              <Button disabled={!!action} onClick={() => confirming && void act(confirming, undefined, true)} variant="primary" data-dialog-confirm="">{copy.confirmYes}</Button>
            </>
          }
          onClose={() => setConfirming(null)}
          open={confirming !== null}
          size="md"
          title={confirming === 'reject' ? copy.confirmRejectTitle : copy.confirmApproveTitle}
        >
          <p className="m-0 text-paragraph-sm text-foreground">
            {confirming === 'reject' ? copy.confirmRejectBody : fill(copy.confirmApproveBody, { patient: patientName ?? copy.confirmPatient })}
          </p>
        </Modal>
        {reviewMessage}
        </section>
  ) : null;

  /* THE DECISION BAR'S ACTIONS, at the foot of the plan's panel. They are the
     decision's own submits (form="…"), so they meet exactly the rules the
     forms above meet: a missing note or reason is asked for and focused,
     every approval gate disables the approve action and names itself. Deliver
     is offered only for an approved, undelivered plan, and exactly once. */
  const decisionActions = reviewState.available && approval && !approval.delivered_at ? (
    <FancyButton
      aria-disabled={delivered || session.readOnly || action !== '' || workflowBlocked || Boolean(presentationProblem)}
      data-deliver=""
      disabled={delivered || session.readOnly || action !== '' || workflowBlocked || Boolean(presentationProblem)}
      onClick={() => void act('deliver')}
      size="lg"
    >
      <RiIcon className="text-lg" name="send-plane-line" />
      {delivered ? copy.delivered : action === 'deliver' ? copy.delivering : copy.deliver}
    </FancyButton>
  ) : canApprove || canReject ? (
    <>
      {canReject ? (
        <Button data-bar-action="reject" disabled={session.readOnly || action !== '' || workflowBlocked} form="plan-reject-form" type="submit" variant="danger-outline">
          <RiIcon className="text-base" name="close-circle-line" />
          {screen.rejectAction}
        </Button>
      ) : null}
      {canApprove ? (
        <FancyButton aria-describedby={approveBlockers || undefined} data-bar-action="approve" data-testid="approve-activate" disabled={approveDisabled} form="plan-approve-form" size="lg" type="submit">
          {action === 'approve' ? copy.approving : screen.approveAction}
          <RiIcon className="text-lg" name="arrow-right-line" />
        </FancyButton>
      ) : null}
    </>
  ) : null;

  /* The chunk loaded during the run, rendered without a Suspense boundary. */
  const Workspace = LoadedPlanWorkspace ?? PlanWorkspace;

  return (
    /* The plan's frame fills the workspace height from xl (its rail and panel
       scroll inside themselves), with the way back under it. */
    /* Natural height: the workflow pane is the plan's one scroller (composer-shell.tsx `compact`). */
    <div className="grid min-w-0 gap-3 print:block print:h-auto">
      <p className="sr-only">{copy.title}</p>
      {/* WHAT THE RUN REACHED, FROM THE PERSISTED OUTCOME (NEW-1 web, S2): a
          technically stopped draft is stated as the technical stop it is, never
          as "language versions not verified" (staging 61560468 and bbc6df55,
          2026-10-11, staging-probes/NEW-1-web/before.txt). A draft_incomplete
          plan's incompleteness is stated HERE, once, whether or not the read
          carries a presentation: the head's language line names the languages
          (buttons) and the translation scope, never that generation is
          incomplete, so suppressing this notice for a presentation (UI-R5,
          49fb1d74) left a real draft's READY view stating it nowhere. The one
          exception is a view whose selected language is not ready: that screen
          states its own refusal (presentationProblem, the same reader the
          workspace uses), and this notice is not doubled there. */}
      {/* OWNER EXPERIMENT (engine generation_strategy.py): a plan the single-request
          experiment generated says so, from the job's own record, never inferred. */}
      {job.generation_strategy === 'single_llm' ? (
        <p className="m-0 rounded-lg border border-line p-3 text-paragraph-sm text-muted-foreground" role="status" data-plan-strategy="single_llm">{t('planStrategySingleRequest', 'Generated by the single-request experiment')}</p>
      ) : null}
      {/* THE VENDOR DECISION (engine provider_selection.py): a plan served by a
          vendor other than the configured one says so, from the job's own
          durable record, with the reason the engine recorded. Never inferred. */}
      {job.provider_selection?.substituted ? (
        <p className="m-0 rounded-lg border border-line p-3 text-paragraph-sm text-muted-foreground" role="status" data-plan-provider={job.provider_selection.effective} data-plan-provider-configured={job.provider_selection.configured} data-plan-provider-reason={job.provider_selection.reason}>
          {fill(t('planVendorSubstituted', 'Generated by {effective}: the configured {configured} service could not serve this plan ({reason}).'), {
            effective: t(`planVendor.${job.provider_selection.effective}`, job.provider_selection.effective),
            configured: t(`planVendor.${job.provider_selection.configured}`, job.provider_selection.configured),
            reason: t(`planVendorReason.${job.provider_selection.reason}`, job.provider_selection.reason),
          })}
        </p>
      ) : null}
      {job.outcome === 'stopped_technical' ? (
        <p className="m-0 rounded-lg border border-line p-3 text-paragraph-sm" role="status" data-generation-completion="stopped_technical" data-plan-technical-stop="" data-plan-stop-retryable={String(job.retryable ?? 'unknown')}>
          <b className="block font-medium">{t('prog.state.draftTechnicalStop', 'Draft saved · stopped for a technical reason')}</b>
          {/* The record's retry verdict decides the advice (lib/plan-failures planFailureCopy;
              Astra C28 F10: a retryable:false stop invited "a new generation"). */}
          {job.retryable === false
            ? t('prog.state.draftTechnicalStopBodyNotRetryable', 'No verified plan was generated, for a technical reason. The saved draft names the cause. This attempt cannot be resumed; write the plan yourself, or contact your clinic administrator before starting again.')
            : t('prog.state.draftTechnicalStopBody', 'No verified plan was generated, for a technical reason. The saved draft names the cause; write the plan yourself or start a new generation.')}
        </p>
      ) : job.outcome === 'draft_incomplete' && job.generation_completion != null && !hasCompleteGeneration(job.generation_completion, job.result) && !presentationProblem ? (
        <p className="m-0 rounded-lg border border-line p-3 text-paragraph-sm" role="status" data-generation-completion="incomplete">
          {t('prog.state.planIncompleteBody', 'The saved draft is available for review. Some language versions are not verified, so generation is not complete.')}
        </p>
      ) : null}
      {revisionPending ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line p-3" data-revision-readback={revisionReadback.state} role={revisionReadback.state === 'failed' ? 'alert' : 'status'}>
          <p className="m-0 min-w-0 flex-1 text-paragraph-sm">
            {revisionReadback.state === 'failed' ? PLAN_EDIT_RECOVERY_COPY[lang].readback : PLAN_EDIT_RECOVERY_COPY[lang].reading}
          </p>
          {revisionReadback.state === 'failed' ? <Button variant="secondary" onClick={() => void revisionReadback.retry()}>{PLAN_EDIT_RECOVERY_COPY[lang].retry}</Button> : null}
        </div>
      ) : null}
      {job.result ? (
        <section aria-label={copy.content} className="contents">
          {/* canEdit gates the one real mutation the API offers: the edit
              endpoint accepts an edited plan only while the job is
              'succeeded', so a read-only session or an already-approved plan
              must not render a control that cannot succeed. Nor a plan a newer
              generation replaced: the server refuses its edits (EPISODE_NOT_CURRENT). */}
          <Workspace
            key={decisionScope}
            review={review}
            documentLanguage={showPlanLang ? t(planLangEntry![0], planLangEntry![1]) : null}
            escalated={job.escalation_level === 'escalated'}
            escalationCodes={job.escalation_reasons ?? undefined}
            documentLangCode={bcp47OfPlanLanguage(job.output_language)}
            requestedPresentationLanguage={readLanguage}
            declaredPresentationLanguage={job.output_language}
            canEdit={reviewState.available && !session.readOnly && !approval && !revisionPending && !presentationReadPending && job.status === 'succeeded' && (job.episode_status ?? 'open') === 'open'}
            presentationSwitchDisabled={revisionPending}
            jobId={job.job_id}
            patientId={job.patient_id ?? null}
            patientName={patientName}
            revision={typeof job.edit_count === 'number' ? job.edit_count : undefined}
            onDecisionState={onDecisionState}
            onDispositionsChange={onDispositionsChange}
            lifecycleStatus={job.status}
            onResultChanged={(next, editCount) => {
              if (currentDecisionScope.current !== decisionScope) return;
              /* Re-read after EVERY edit, not only when the revision is
                 unknown: the row's dose applicability is a server projection
                 and a saved value must change its state on screen (board,
                 cycle 15 round). While the read is in flight approval is
                 withheld exactly as before. */
              if (job.job_id) {
                const previousRevision = job.edit_count ?? 0;
                revisionReadback.begin(previousRevision, editCount, job.patient_id ?? null);
              }
              /* Retire unsaved answers. The authoritative readback alone
                 restores durable decisions whose clinical subject still holds. */
              setFindingDispositions([]);
              // Changed clinical content is not the content that was acknowledged.
              setAcknowledged(false);
              setJob((current) =>
                current
                  ? ({
                      ...current,
                      result: next,
                      /* The revision the approval will quote. Unknown until
                         the server states it: an invented +1 could approve a
                         revision the server never numbered (board round 2, D6). */
                      edit_count: editCount ?? current.edit_count,
                      has_original_result: true,
                    } as Job)
                  : current,
              );
            }}
            decisionActions={decisionActions}
            decisionBlockers={blockerList}
            decisionPanel={decisionPanel}
            editProvenance={
              job.edit_count ? (
                <PlanEditProvenance
                  currentExercises={(
                    (job.result?.phases as Array<Record<string, unknown>> | undefined) ?? []
                  ).reduce((sum, phase) => sum + ((phase?.exercises as unknown[]) ?? []).length, 0)}
                  editCount={job.edit_count}
                  hasOriginal={!!job.has_original_result}
                  jobId={job.job_id}
                />
              ) : null
            }
            reviewingDoctor={session.displayName}
            result={job.result as Record<string, unknown>}
          />
        </section>
      ) : (
        <div className="grid gap-4">
          <p className="m-0 text-paragraph-sm text-foreground" role="alert">{copy.unavailable}</p>
          {/* ONE DECISION, BOTH HALVES OF IT, IN ONE PLACE — also when there is
              no plan body to sit beside: the unavailable half says so, and
              closedReason names the state of the job that shut it. */}
          {decisionPanel}
          {decisionPanel ? null : reviewMessage}
        </div>
      )}
      <Link className="inline-flex min-h-10 items-center gap-1.5 justify-self-start text-label-sm text-muted-foreground no-underline hover:text-foreground print:hidden" href="/dashboard/inbox" prefetch={false}>
        <RiIcon className="text-base" name="arrow-left-line" />
        {copy.back}
      </Link>
      {job.result && !decisionPanel ? reviewMessage : null}
    </div>
  );
}

export function DoctorPlanWorkspaceGate() {
  const search = useSearchParams();
  const jobId = search.get('job_id');
  /* KEYED BY JOB ID, SO A NEW JOB STARTS FROM NOTHING. The review gate used to
     reset neither the job nor the decision state when the URL's job changed:
     while the next record was in flight it still showed the previous plan
     while approve/reject targeted the new id, and an earlier approval survived
     onto a job that had none (Astra audit 2026-09-05, P1). */
  return jobId ? <DoctorPlanReviewGate key={jobId} /> : <DoctorPlansGate />;
}
