"use client";
import { ABSTAINING_VERDICTS, isPlanVerdict } from "@/lib/plan-verdicts";
import { localizedEditPending, masterEditFields, normalizePlanLanguage, pendingSentences, remapSentenceLanguages, setAtPath, spliceRowAt, planPresentation, presentationAllowsEdit, presentationReadProblem, presentationRefreshOffer } from '@/lib/plan-presentation';
import { MEDICATION_SCHEDULE_KEYS, MEDICATION_TIMING_CONFIRMATION_FLAG, medicationScheduleChanged, medicationScheduleUnresolved, medicationTimingProblem, medicationWordingEdited, renderMedicationSchedule, type ScheduleLanguage } from "@/lib/medication-timing";
import { PlanUnconfirmedSentences } from '@/components/uz/plan-unconfirmed-sentences';
import { PlanPresentationRefresh } from '@/components/uz/plan-presentation-refresh';

/**
 * The generated rehabilitation plan, as a clinical review workspace.
 *
 * Two ideas carry this screen.
 *
 * DENSITY. Sections are accordions, each header stating a count derived from
 * the payload rather than a static label; all section bodies remain mounted
 * for reliable search, navigation and print. Per exercise the ten guidance fields collapse into
 * one bar that states what is inside it BEFORE it is opened, counted by
 * severity: a contraindication is never behind a neutral label.
 *
 * ONE DECISION. The screen exists to produce a decision, so the decision is
 * permanent furniture: the leading safety layer summarizes authoritative
 * review counts and expands to every task, source and decision control.
 * Approve and reject actions remain pinned at the foot of the pane;
 * collapsing details never changes the server approval gate.
 *
 * ONE SCROLLER. The plan is a long document and scrolls as one, in the
 * workflow pane (.rehab-workflow); the rail is sticky beside it and the head
 * compacts into a 56px strip once scrolled past. Measured before this
 * (2026-09-29, 20 captures): three nested scrollers, a reading pane of
 * 258-708px of the viewport, and 5.7k px of blank scroll behind them.
 *
 * Built only on --uz-* tokens and the workspace primitives. Sections render
 * only when the payload has them or the doctor may fill them; an empty
 * section the doctor may fill is one line that says so (EmptySection).
 *
 * The readers of the record live in plan-review/model.ts; the exercise row in
 * plan-review/exercise-row.tsx; the section grammar in plan-review-parts.tsx.
 */
import { useRouter } from "next/navigation";
import { Fragment, useCallback, useEffect, useMemo, useRef, useState, type ReactElement, type ReactNode } from "react";
import { flushSync } from "react-dom";

import { Button } from "@/components/uz/primitives";
import { RiIcon, StatusBadge, Tag } from "@/components/uz/align";
import { ComposerShell } from "@/components/uz/composer-shell";
import { Alert } from "@/components/uz/ui/alert";
import { Radio, SegmentedControl } from "@/components/uz/ui/choice";
import { DatePicker } from "@/components/uz/ui/date-picker";
import { Select } from "@/components/uz/ui/select";
import {
  Callout,
  DoseDayChart,
  EmptySection,
  PlanSection,
  useScrollSpy,
  SECTION_SCROLL_MARGIN,
  type HourCount,
  scrollPaneOf,
} from "@/components/uz/plan-review-parts";
import { usePlanPhaseActions } from "./plan-phase-actions";
import { localizedRefusalCopy, PRESENTATION_STATE_COPY } from "@/lib/plan-refusal-copy";
import { TimelineConfirm } from "@/components/uz/plan-timeline-confirm";
import { DisclosureConfirm, PlanSafetyReview, SourcePreparationReview, safetyReviewOf, ACUTE } from "@/components/uz/plan-safety-review";
import { CaseRestrictionsRecord, CurrentFunctionScheduleRecord, EveryExerciseTag, InteractionBindings, MedicationReviewRecord, NeedClosureRecord, SexBySourceRecord } from "@/components/uz/plan-case-records";
import { PlanEvidence, planEvidenceOf } from "@/components/uz/plan-evidence";
import { PlanDocumentLocale } from "@/components/uz/plan-document-locale";
import { Clin, DocLangContext, heldSentenceMarker } from "@/components/uz/plan-doc-lang";
import { useRevisionBoundDispositions, type FindingDispositions } from "@/lib/use-revision-bound-dispositions";
import { PLAN_WORKSTATION_COPY } from "@/lib/plan-workstation-copy";
import type { PlanReview, ReviewDecisionItem } from "@/lib/plan-review-contract";
import { OWN_PLACE, PlanReviewTasks, type TaskFinding } from "@/components/uz/plan-review-tasks";
import { evidenceGapRows, PlanEvidenceGaps } from "@/components/uz/plan-evidence-gaps";
import { queueFindingDispositions } from "@/lib/plan-review-queue";
import { PLAN_REVIEW_QUEUE_COPY } from "@/lib/plan-review-queue-copy";
import { PLAN_REVIEW_TASKS_COPY } from "@/lib/plan-review-tasks-copy";
import { SectionEditor, useSectionEditor } from "@/components/uz/plan-section-editor";
import { PlanSafetyBar } from "@/components/uz/plan-safety-bar";
import { PlanReviewRail, PlanReviewRailToggle, type RailTask } from "@/components/uz/plan-review-rail";
import { PlanGlance, type GlanceCell } from "@/components/uz/plan-glance";
import { PatientPreviewButton } from "@/components/uz/plan-patient-preview";
import { PlanSentenceAttestation } from "@/components/uz/plan-sentence-attestation";
import { ClinicalContext, EditHistory } from "@/components/uz/plan-ws-parts";
import { alertTone, interactionSeverity, safetyAlertSeverity } from "@/lib/alert-severity";
import { formatPlanEscalations } from "@/lib/plan-escalations";
import { createPlanConditionMeter, measureReviewCondition, countUnrecognizedPlanFields, PLAN_RENDERED_FIELDS } from "@/lib/plan-condition";
import { createRowHandlerCache, type RowActions } from "@/lib/stable-row-handlers";
import type { ExerciseMediaScope } from "@/components/uz/exercise-video";
import { readJobRecord, type MediaConfirmed } from "@/lib/job-contract";
import { apiFetch } from "@/lib/api";
import { fill, useLanguage } from "@/lib/i18n";
import { corpusCounted, counted, countedParts, countedText } from "@/lib/i18n/counted";
import { formatDateTime } from "@/lib/i18n/datetime";
import { PLAN_SCREEN_COPY } from "@/lib/plan-screen-copy";
import { readRefusal, RefusalText, refusalText, type Refusal } from "@/lib/refusal";
import { planRefusalReasonText } from "@/lib/plan-refusal-copy";
import { isRetiredOmission } from "@/lib/retired-plan-fields";
import { planCopyEnvelope } from "@/lib/plan-copy";
import { cn } from "@/lib/utils";
import { primaryPlanSection } from "@/lib/plan-review-navigation";
import { PLAN_DOCUMENT_LOCATIONS, PLAN_FIELD_HOME as FIELD_HOME, type PlanReadingHome } from "@/lib/plan-document-locations";
import { planItemAnchor, resolvePlanFindingTarget, type PlanFindingTarget } from "@/lib/plan-finding-target";

import { Cite, Fact } from "./plan-review/atoms";
import { ExerciseRow, FieldNoteList, FieldNoteMarker, PRESCRIPTION_GRID, type ExerciseDraft, type FieldNote, type ExerciseReviewContext } from "./plan-review/exercise-row";
import { RegistrySafetyRecord } from "./plan-review/registry-safety-recording";
import { registrySafetyRecordingByPath } from "@/lib/registry-safety-recording";
import {
  VERDICT_TILE,
  LIFECYCLE_FALLBACK,
  approvalCompleted,
  attributeValueLabel,
  clampsByPosition,
  clockLabel,
  doctorFindingDetail,
  exerciseContinuations,
  blockerExtraTargets,
  findingLocation,
  findingSubjectLang,
  isDict,
  list,
  minutesOfDay,
  phaseSpans,
  phaseWeekLabel,
  severityTone,
  statedWeekRange,
  text,
  unscheduledMedications,
  withoutApplicability,
  type Dict,
} from "./plan-review/model";

const NO_ESCALATIONS: readonly unknown[] = [];
/* How long the screen must be still before the self-check measures it (FE-4). */
const PLAN_CONDITION_SETTLE_MS = 150;
/* Sections mounted at first paint: overview, context, goals; phases and the rest follow in the idle slot. */


/* Each section's Remix mark: decoration beside a title that already says it. */
const SECTION_ICONS: Record<string, string> = {
  overview: "file-list-3-line",
  context: "stethoscope-line",
  goals: "focus-3-line",
  phases: "run-line",
  meds: "capsule-line",
  interactions: "error-warning-line",
  assessments: "clipboard-line", monitoring: "clipboard-line",
  diet: "restaurant-line",
  safety: "alarm-warning-line",
  findings: "shield-check-line",
  claims: "article-line",
  references: "book-2-line",
  history: "history-line",
};

/** The job's revision as the server holds it now, or null when it cannot be read. */
async function currentRevisionOf(jobId: string): Promise<number | null> {
  try {
    const response = await apiFetch("/plans/jobs/" + encodeURIComponent(jobId));
    if (!response.ok) return null;
    /* The one job decoder (lib/job-contract): another job's record is not this plan's revision. */
    const record = readJobRecord(await response.json(), jobId);
    return typeof record?.edit_count === "number" ? record.edit_count : null;
  } catch {
    return null;
  }
}

/* THE FIVE TABS of the owner's reference structure (2026-10-11), and which
   tab holds each section and each review anchor. */
type PlanTab = "overview" | "rehab" | "safety" | "meds" | "review";
const TAB_SECTIONS: Record<PlanTab, string[]> = {
  overview: ["overview", "goals", "context"],
  rehab: ["phases"],
  safety: ["safety", "assessments", "monitoring"],
  meds: ["meds", "interactions", "diet"],
  review: ["claims", "references", "history"],
};

/* Where each measured plan field is drawn: its tab, and the section whose
   body must be mounted for it to be on screen (null: always on its tab). */

/** Where a server finding points on this screen: the row's current path
    (findings[i].row, plan-review/1.2.0), or why there is no link. */
function placeFinding(finding: Dict, t: (key: string, fallback: string) => string): { path: string; where?: string } {
  const authored = text(finding.claim_path);
  const row = isDict(finding.row) ? finding.row : null;
  if (!row) return { path: authored };
  if (row.delivered === true && typeof row.path === "string" && row.path) {
    const depth = row.path.split(".").length;
    return { path: [row.path, ...authored.split(".").slice(depth)].join(".") };
  }
  const exercise = /^phases\.\d+\.exercises\.\d+/.test(authored);
  /* Not in the plan the doctor sees (false), or a stored job whose row nothing
     proves (null): named, never linked to a neighbour. */
  return {
    path: "",
    where: row.delivered === false
      ? exercise ? t("planFindingAtExerciseRemoved", "an exercise removed from the plan") : t("planFindingAtItemRemoved", "an item removed from the plan")
      : t("planFindingAtRowUnproven", "a plan row this record cannot place"),
  };
}

/** What still blocks the decision, as the gate names it (the bar shows the first). */
export type DecisionBlocker = { id: string; label: string; target: string };

export function PlanWorkspace(props: Parameters<typeof PlanWorkspaceBody>[0]) {
  return <PlanDocumentLocale language={props.documentLangCode}><PlanWorkspaceBody {...props} /></PlanDocumentLocale>;
}

function PlanWorkspaceBody({
  result,
  jobId,
  canEdit,
  documentLanguage = null,
  escalated = false,
  escalationCodes = NO_ESCALATIONS,
  documentLangCode = null,
  requestedPresentationLanguage = null,
  presentationSwitchDisabled = false,
  declaredPresentationLanguage,
  onResultChanged,
  onDecisionState,
  onDispositionsChange,
  lifecycleStatus = null,
  revision,
  patientId = null,
  patientName = null,
  reviewingDoctor = null,
  decisionPanel = null,
  decisionActions = null,
  decisionBlockers = [],
  review,
  editProvenance = null,
}: {
  result: Dict;
  /** Validated, revision-bound server review contract. */
  review?: PlanReview;
  /** The approval note and rejection reason, owned by DoctorPlanReviewGate (it
      holds the mutations). Placed at the end of the document, beside the plan
      it decides; the actions themselves live in the sticky bar. */
  decisionPanel?: ReactNode;
  /** The decision's own actions for the sticky bar (reject, approve and send, deliver), owned by the gate. */
  decisionActions?: ReactNode;
  /** Every gate on approval the review gate enforces, in the bar's words. */
  decisionBlockers?: DecisionBlocker[];
  /** How the doctor's edits relate to the generated draft (PlanEditProvenance), placed in the body. */
  editProvenance?: ReactNode;
  /** Authenticated reviewer, not inferred as the author of this generation. */
  reviewingDoctor?: string | null;
  /** Present when the plan can be mutated through POST /plans/jobs/{id}/edit. */
  jobId?: string;
  canEdit?: boolean;
  /** The language the plan text was written in, named for the doctor. */
  documentLanguage?: string | null;
  /** The server escalated this plan: it is said once, in the band. */
  escalated?: boolean;
  /** Server escalation codes are worded within the recorded plan language. */
  escalationCodes?: readonly unknown[];
  /** BCP 47 tag of the plan text, for language-of-parts. */
  documentLangCode?: string | null;
  /** Current route selection, independent of the response's claimed intent. */
  requestedPresentationLanguage?: string | null;
  /** An accepted edit must finish readback before another language read can supersede it. */
  presentationSwitchDisabled?: boolean;
  /** Raw outer receipt language; do not turn a malformed label into absence. */
  declaredPresentationLanguage?: string | null;
  /** The edited plan and the server's new revision number, which the
      approval must quote — an approval of an older revision is refused. */
  onResultChanged?: (next: Dict, editCount?: number) => void;
  /** Claim paths (phases.{i}.exercises.{j}) the doctor accepts without a video. */
  /** What still stands between this plan and a decision: the review gate
      withholds approval while a finding or a draft exercise is unresolved. */
  onDecisionState?: (state: { pendingFindings: number; pendingDrafts: number; openEditors: number; urgent: number; total: number; saving: boolean }) => void;
  /** The job's lifecycle status (succeeded, approved, rejected, delivered…): printed on every export. */
  lifecycleStatus?: string | null;
  /** The doctor's disposition per safety finding (server finding_id), sent with the approval. */
  onDispositionsChange?: (dispositions: Array<{ finding_id: string; disposition: "acknowledged" | "amended" | "stopped"; note?: string }>) => void;
  /** The revision on screen (job.edit_count). Every edit quotes it, so an
      edit made against a plan that has since moved on is refused (409), never
      merged over the newer plan. */
  revision?: number;
  /** The job's patient: every media request is bound to it (C8). */
  patientId?: number | null;
  /** The patient record's name (the doctor's roster row for patientId), never plan_metadata (UI-R6). */
  patientName?: string | null;
}) {
  const { t, lang } = useLanguage();
  const router = useRouter();
  const presentation = planPresentation(result);
  const heldPaths = useMemo(() => new Set((presentation?.held_sentences ?? []).map((row) => row.path)), [presentation]);
  const heldLabel = t("planHeldSentenceLabel", "Not verified — confirm or edit");
  const heldAt = (path: string) => heldSentenceMarker(path, heldPaths, heldLabel);
  const [initialEditLanguage, setInitialEditLanguage] = useState<{ jobId: string | null | undefined; language: string }>({ jobId, language: '' });
  const declaredEditLanguage = initialEditLanguage.jobId === jobId ? initialEditLanguage.language : '';
  const c = PLAN_SCREEN_COPY[lang];
  const workstationCopy = PLAN_WORKSTATION_COPY[lang];
  const queueCopy = PLAN_REVIEW_QUEUE_COPY[lang];
  const tasksCopy = PLAN_REVIEW_TASKS_COPY[lang];
  /* THE SCREEN STATES ITS OWN CONDITION (lib/plan-condition.ts): after every
     change to what is drawn, each prose string of each rendered field is
     looked for in the workspace's text, and what is missing is written on
     the root with its payload path. Specs and the live capture assert on it. */
  /* ONCE PER PLAN, NOT PER FRAME (FE-4). The payload walk is the meter's,
     made once for this plan; the paths the renderer words itself are fixed by
     the plan too. A burst of DOM mutations (typing in an editor, a section
     opening) is measured once, after it settles, and a screen whose text did
     not change is not measured at all (lib/plan-condition). */
  const unrecognizedPlanFields = countUnrecognizedPlanFields(result);
  const conditionMeter = useMemo(() => createPlanConditionMeter(result), [result]);
  /* Declared by the renderer's own rule: a finding detail that is the
     pipeline's known diagnostic template is worded by the finding's
     translated headline (doctorFindingDetail). */
  const wordedPaths = useMemo(
    () =>
      new Set(
        list(result.findings).flatMap((row, index) =>
          isDict(row) && text(row.detail) && !doctorFindingDetail(text(row.detail), text(row.code)) ? [`findings.${index}.detail`] : [],
        ),
      ),
    [result.findings],
  );
  const languageNames: Record<string, [string, string]> = { en: ["planLangEn", "English"], ru: ["planLangRu", "Russian"], uz: ["planLangUz", "Uzbek (Latin)"], "uz-Cyrl": ["planLangUzCyrl", "Uzbek (Cyrillic)"] };
  const languageName = documentLangCode && languageNames[documentLangCode];
  const displayedLanguage = languageName ? t(languageName[0], languageName[1]) : documentLanguage;
  const meta = isDict(result.plan_metadata) ? result.plan_metadata : {};
  const approvedRecord = approvalCompleted(lifecycleStatus);
  const aiDisclosure = isDict(result.ai_disclosure) ? result.ai_disclosure : null;
  const phases = useMemo(() => list(result.phases).filter(isDict), [result.phases]);
  /* Read from the payload, not derived from an empty phases array: a plan can
     legitimately be short, and only abstention_reason distinguishes "withheld"
     from "small". */
  const abstention = text(result.abstention_reason);
  /* THE DRAFT HAS NO PLAN (engine doctor_draft.empty_draft_body): an
     abstention and no phases. Plan-content statements (the empty medication
     note, unrecognized content) describe a plan, so they are not drawn. */
  const noPlanGenerated = Boolean(abstention) && list(result.phases).length === 0;
  const meds = useMemo(() => list(result.medication_schedule).filter(isDict), [result.medication_schedule]);
  /* Medications the case named that the plan could not schedule, because the
     record carried no dose, route or administration time. The backend withholds
     the entry rather than invent an instruction — correct — but it used to do it
     in silence, and a plan with no medication section reads exactly like a
     patient on no medication. An accepted record's medicine and an excerpt the
     case assessment read as one are both stated, each as what it is. */
  const unscheduled = useMemo(() => unscheduledMedications(result), [result]);
  const unscheduledMeds = useMemo(() => [...unscheduled.recorded, ...unscheduled.assessed], [unscheduled]);
  const interactions = useMemo(() => list(result.drug_interactions).filter(isDict), [result.drug_interactions]);
  /* Clinical uncertainties, explained omissions and original terms are shown
     in Overview. Operator-only availability logs remain in the job record. */
  const generationMeta = isDict(result.__meta) ? result.__meta : {};
  const generationSafety = isDict(generationMeta.safety) ? generationMeta.safety : {};
  /* A LIST, WHICH IS WHAT THE SERVER HAS ALWAYS SENT (entities.py
     reassessment: list[str]); a plain string is still accepted, because a
     plan written before the field became a list is still openable. */
  const reassessmentSource = Array.isArray(result.reassessment) ? list(result.reassessment) : [result.reassessment];
  const reassessment = reassessmentSource.map(text).filter(Boolean);
  const hasReassessment = reassessment.length > 0;
  /* Doctor-owned (never model-authored); required before approval (D7). */
  const redFlagsSource = list(result.red_flags);
  const redFlags = redFlagsSource.map(text).filter(Boolean);
  // Removed from the output schema 2026-07-26, so new plans carry none. Plans
  // written before that still do, under "assessments".
  const assessments = list(result.assessments).filter(isDict);
  const diet = isDict(result.diet_plan) ? result.diet_plan : null;
  /* Patient-specific safety alerts ({alert, detail}, entities.py:538). */
  const alerts = useMemo(
    () =>
      list(result.safety_alerts)
        .filter(isDict)
        .map((row) => ({ alert: text(row.alert), detail: text(row.detail), finding_id: text(row.finding_id) }))
        .filter((row) => row.alert || row.detail),
    [result.safety_alerts],
  );
  /* ONE SERVER FINDING, READ BY ITS ID (UI-R1). The server groups findings
     into its decision_queue tasks (task.finding_ids); the screen reads each
     finding by id to word it inside that one task record, and builds no list
     or grouping of its own (the client list and groupReviewFindings drew the
     same records a second time, with their own radios and their own count). */
  const findingById = useMemo(() => {
    const gaps = new Map(evidenceGapRows(result).flatMap((gap) => (gap.finding_id ? [[gap.finding_id, gap] as const] : [])));
    const byId = new Map<string, TaskFinding>();
    for (const row of list(result.findings).filter(isDict)) {
      const id = text(row.finding_id);
      if (!id || byId.has(id)) continue;
      const gap = gaps.get(id);
      /* WHERE THE ROW IS NOW, AS THE SERVER PLACED IT (plan-review/1.2.0
         findings[i].row, engine root 4.1): every finding about a plan row
         carries the row's current path, or says it is not delivered (false) or
         unproven (null, a job stored before row identities). A field below the
         row is the claim path with its row prefix replaced by row.path. The
         client never shifts a path by withheld rows. */
      const place = placeFinding(row, t);
      /* ONE STATEMENT PER FINDING (Astra F7, 2026-10-17: the locale headline
         and the server's detail printed the same sentence twice). The detail is
         the record's own words (engine review_localization, in the plan's
         language). When it is in the interface language it IS the statement,
         and no client headline for the same code is printed beside it. In
         another language the headline (interface language) stands and the
         record's words follow, tagged with their language. A finding whose
         detail the abstention alert already states says nothing more here
         (Astra F-3: one stop said five times). */
      const recordDetail = text(row.detail);
      const alreadyStated = Boolean(recordDetail) && recordDetail === text(result.abstention_reason);
      const detail = alreadyStated ? "" : doctorFindingDetail(recordDetail, text(row.code));
      const detailLang = text(row.detail_language) || undefined;
      const detailInInterfaceLanguage = Boolean(detail) && (detailLang ?? "").toLowerCase() === lang.toLowerCase();
      const localeHeadline = t(text(row.message_key) || `finding.${text(row.code)}`, "");
      /* The code's own headline always heads the finding (test-finding-headlines:
         every code the engine words has one). The record's sentence follows it
         only when it says something the headline does not: the same sentence in
         the interface language is one statement, never two. */
      const sameStatement = (a: string, b: string) => a.replace(/\s+/g, " ").trim() === b.replace(/\s+/g, " ").trim();
      const headline = alreadyStated ? "" : localeHeadline || (detailInInterfaceLanguage ? detail : t("finding.generic", "Verification recorded a finding on this plan. Decide how to proceed."));
      byId.set(id, {
        finding_id: id,
        headline,
        claimPath: place.path,
        where: place.where,
        detail: detailInInterfaceLanguage && (!localeHeadline || sameStatement(localeHeadline, detail)) ? "" : detail,
        detailLang,
        /* The item's own words (backend finding_subjects): what tells two
           findings with the same headline apart (staging job e7df28f5). */
        subject: text(row.subject),
        subjectLang: findingSubjectLang(text(row.subject_source), documentLangCode, text(row.subject_language) || null),
        gap: gap ? { domain: gap.domain, items: gap.affected_items } : undefined,
      });
    }
    /* A safety alert the server identified is decided in its own task, by the
       alert's own words. */
    for (const row of list(result.safety_alerts).filter(isDict)) {
      const id = text(row.finding_id);
      if (!id || byId.has(id)) continue;
      byId.set(id, { finding_id: id, headline: text(row.alert), subject: text(row.detail), subjectLang: documentLangCode ?? undefined, detail: "", claimPath: "" });
    }
    return byId;
  }, [result, t, documentLangCode, lang]);

  /* EDITABLE NOTES ARE MARKED WHERE THEY ARE (UI-R9, plan-review/1.2.0). Each
     review.notes editable_field note is a quiet mark on the exercise row or
     the phase it names (the programme length: on the head's duration), whose
     body holds the note's headline and the server's detail; approving
     confirms it. It is never a row of the review panel. */
  const noteOf = useCallback((task: ReviewDecisionItem): FieldNote | null => {
    const findings = task.finding_ids.map((id) => findingById.get(id)).filter((row): row is TaskFinding => Boolean(row));
    const headline = findings.map((row) => row.headline).find(Boolean) || queueCopy.kinds[task.kind];
    if (!headline) return null;
    const details = [...new Map(findings.filter((row) => row.detail).map((row) => [`${row.detailLang}:${row.detail}`, { text: row.detail, lang: row.detailLang }])).values()];
    const subjects = [...new Map(findings.filter((row) => row.subject).map((row) => [row.subject.trim().toLowerCase(), { text: row.subject, lang: row.subjectLang }])).values()];
    return { headline, subjects, details, findingIds: findings.map((row) => row.finding_id) };
  }, [findingById, queueCopy]);
  const fieldNotes = useMemo(() => {
    const notes = new Map<string, FieldNote[]>();
    for (const task of review?.notes ?? []) {
      /* Every editable note with a row or phase to mark (a finding group, an
         exercise draft, ...); the programme length and the start date have
         their own places (the head's duration, the overview's start date). */
      if (task.gate !== "editable_field" || task.kind === "timeline" || OWN_PLACE.has(task.kind)) continue;
      const note = noteOf(task);
      if (!note) continue;
      for (const path of task.targets) {
        const at = /^phases\.\d+\.exercises\.\d+/.exec(path)?.[0] ?? /^phases\.\d+/.exec(path)?.[0];
        if (!at) continue;
        const list = notes.get(at) ?? [];
        const same = list.find((row) => row.headline === note.headline);
        if (same) notes.set(at, list.map((row) => (row === same ? { ...row, subjects: [...new Map([...row.subjects, ...note.subjects].map((d) => [d.text.trim().toLowerCase(), d])).values()], details: [...new Map([...row.details, ...note.details].map((d) => [`${d.lang}:${d.text}`, d])).values()], findingIds: [...new Set([...row.findingIds, ...note.findingIds])] } : row)));
        else notes.set(at, [...list, note]);
      }
    }
    return notes;
  }, [review, noteOf]);

  /* An editable note is PLACED when the plan on screen draws a mark for one of
     its targets (an exercise row or a phase's criteria); any other editable
     note is read among the Evidence notes, so its words are never lost. */
  const notePlaced = useCallback((task: ReviewDecisionItem) => task.kind !== "timeline" && !OWN_PLACE.has(task.kind) && task.targets.some((path) => {
    const at = /^phases\.\d+\.exercises\.\d+/.exec(path)?.[0] ?? /^phases\.\d+/.exec(path)?.[0] ?? "";
    return Boolean(at) && fieldNotes.has(at) && resolvePlanFindingTarget(path, result) !== null;
  }), [fieldNotes, result]);

  /* ONE EXERCISE ACROSS PHASES (engine root 4.4): the server links each
     continuation to the occurrence it continues (`continues_occurrence`, an
     occurrence_id); the rows of one exercise are drawn as one progression. */
  const continuations = useMemo(
    () => exerciseContinuations(phases, (index) => text(phases[index]?.phase_name) || fill(t("planPhaseN", "Phase {n}"), { n: index + 1 })),
    [phases, t],
  );

  const omittedSections = useMemo(
    () =>
      list(result.omitted_sections)
        .map((row, index) => ({ row, index }))
        .filter((entry): entry is { row: Dict; index: number } => isDict(entry.row))
        /* An omission of a section the plan no longer has (a result stored
           before 2026-10-01) is not drawn (lib/retired-plan-fields). */
        .filter(({ row }) => !isRetiredOmission(row))
        /* The row's own payload index: its held-sentence marks are read by path. */
        .map(({ row, index }) => ({ index, section: text(row.section), reason: text(row.reason), keys: list(row.section_keys).map((key) => text(key)) }))
        .filter((row) => row.section || row.reason),
    [result.omitted_sections],
  );
  /* THE AUTHOR'S NOTE ON THE MEDICINES (Astra C28 F3; staging 2026-10-27): an
     omission the engine bound to medication_schedule (omitted_sections[].section_keys)
     is stated once, in the medicines section, whether or not the schedule has rows
     (the table cannot know it lists every medicine); not again under "Not covered
     by this plan". A fixed "No medicines are recorded" line is printed only when
     the record holds no schedule, no medicine and no such note. */
  const medsOmissions = useMemo(() => omittedSections.filter((row) => row.keys.includes("medication_schedule")), [omittedSections]);
  const unplacedOmissions = useMemo(() => omittedSections.filter((row) => !medsOmissions.includes(row)), [omittedSections, medsOmissions]);
  const uncertainty = useMemo(() => list(result.uncertainty).map((value) => text(value)).filter(Boolean), [result.uncertainty]);
  const uncertaintyIndices = useMemo(() => list(result.uncertainty).flatMap((value, index) => text(value) ? [index] : []), [result.uncertainty]);
  const originalTerms = useMemo(() => list(result.untranslated_terms).map(text).filter(Boolean), [result.untranslated_terms]);

  /* Joined once per payload rather than per row. */
  const clampMap = useMemo(() => clampsByPosition(result), [result]);

  const totalWeeks = Number(text(meta.total_duration_weeks)) || 0;
  const verdict = text(result.verdict).toLowerCase();
  const verdictTile = isPlanVerdict(verdict) ? VERDICT_TILE[verdict] : null;
  const withheld = phases.length === 0 || ABSTAINING_VERDICTS.has(verdict);
  /* A DOCTOR DRAFT IS NOT A CLOSURE (v2 NEVER-FAIL d34). An internal stop is
     delivered as an abstaining body with no phases and the escalation
     `generation_draft_awaiting_doctor` (candidate_runner.py:556); its promise is
     "write the plan yourself", and an edit that gives it phases turns it into
     the doctor's plan (approval_use_case._record_a_plan_the_doctor_wrote). The
     screen said "Clinical closure required … cannot be activated" and, with no
     phase, hid the phases section and its Add phase control, so the draft could
     only be rejected. */
  const doctorDraft = [...list(result.escalation_reasons), ...escalationCodes].some(
    (row) => (typeof row === "string" ? row : isDict(row) ? text(row.code) : "") === "generation_draft_awaiting_doctor",
  );

  const spans = useMemo(() => phaseSpans(phases, totalWeeks), [phases, totalWeeks]);
  const statedRanges = useMemo(() => phases.map((phase) => statedWeekRange(text(phase.duration))), [phases]);
  const statedDays = spans ? Math.round(spans.reduce((sum, span) => sum + span, 0) * 7) : 0;

  const exerciseCount = useMemo(() => phases.reduce((sum, phase) => sum + list(phase.exercises).length, 0), [phases]);

  // Evidence sources travel per exercise; the references section is that set,
  // deduplicated, rather than a list the payload does not carry.
  /* Per-claim provenance: what grounds each consequential statement (A-FE-5). */
  const claimItems = useMemo(() => planEvidenceOf(result), [result]);
  /* Registry identity per row, from the server's position binding
     (__meta.exercise_provenance, rebound on every edit). The row's identity is
     its claim path; this only makes React remount a row whose exercise changed. */
  const registryIds = useMemo(() => {
    const rows = list(result.phases).filter(isDict);
    const ids = new Map<string, string>();
    for (const entry of list(generationMeta.exercise_provenance).filter(isDict)) {
      const at = rows.findIndex((phase) => Number(phase.phase_number) === Number(entry.phase_number));
      if (at >= 0 && text(entry.exercise_id)) ids.set(`phases.${at}.exercises.${Number(entry.index)}`, text(entry.exercise_id));
    }
    return ids;
  }, [result.phases, generationMeta.exercise_provenance]);

  /* DRAFT EXERCISES (`__meta.artifact.exercise_drafts`, keyed by claim path):
     what the pipeline recorded, and whether the doctor has since confirmed
     the same registry exercise at that path (`__meta.exercise_confirmations`).
     An exercise the doctor removed or replaced is no longer a draft — the
     registry id at the path no longer matches the record's. */
  const exerciseDrafts = useMemo(() => {
    const artifact = isDict(generationMeta.artifact) ? generationMeta.artifact : {};
    const record = isDict(artifact.exercise_drafts) ? artifact.exercise_drafts : {};
    const confirmations = isDict(generationMeta.exercise_confirmations) ? generationMeta.exercise_confirmations : {};
    const drafts = new Map<string, ExerciseDraft>();
    for (const [path, raw] of Object.entries(record)) {
      if (!isDict(raw)) continue;
      const registryId = text(raw.registry_id);
      const present = registryIds.get(path) ?? "";
      if (!present || (registryId && present !== registryId)) continue;
      const confirmed = isDict(confirmations[path]) && text((confirmations[path] as Dict).exercise_id) === present;
      drafts.set(path, { registryId, verdict: text(raw.verdict), reason: text(raw.reason), reasonDetail: text(raw.reason_detail), withheldFields: list(raw.withheld_fields).map(text).filter(Boolean), confirmed });
    }
    return drafts;
  }, [generationMeta.artifact, generationMeta.exercise_confirmations, registryIds]);

  /* Retained Doctor proposals are keyed by DELIVERED paths. Original finding
     paths can name a different row after pruning; they must never label that
     neighbour. A refused child field also makes its exercise unverified. */
  const unverifiedExercises = useMemo(() => {
    const artifact = isDict(generationMeta.artifact) ? generationMeta.artifact : {};
    const proposals = isDict(artifact.doctor_review_proposals) ? artifact.doctor_review_proposals : {};
    const contexts = new Map<string, ExerciseReviewContext[]>();
    for (const [path, proposal] of Object.entries(proposals)) {
      if (!isDict(proposal) || proposal.verified === true) continue;
      const exercisePath = path.match(/^(phases\.\d+\.exercises\.\d+)(?:\.|$)/)?.[1];
      if (!exercisePath) continue;
      const lines = new Map((contexts.get(exercisePath) ?? []).map(line => [line.identity, line]));
      for (const [constraintIndex, constraint] of (Array.isArray(proposal.authored_constraints) ? proposal.authored_constraints : []).entries()) {
        if (!isDict(constraint)) continue;
        const held = isDict(constraint.presentation_held_paths) ? constraint.presentation_held_paths : {};
        for (const [index, missing] of (Array.isArray(constraint.missing_support) ? constraint.missing_support : []).entries()) {
          if (!text(missing)) continue;
          const identity = `${path}.authored_constraints.${constraintIndex}.missing_support.${index}`;
          lines.set(identity, { identity, text: text(missing), heldPath: text(held[`missing_support.${index}`]) || undefined });
        }
        if (text(constraint.clarification_request)) {
          const identity = `${path}.authored_constraints.${constraintIndex}.clarification_request`;
          lines.set(identity, { identity, text: text(constraint.clarification_request), heldPath: text(held.clarification_request) || undefined });
        }
      }
      contexts.set(exercisePath, [...lines.values()]);
    }
    return contexts;
  }, [generationMeta.artifact]);

  // A reference's existence does not endorse its application to an unverified
  // exercise. Retain the source/link, carry pending use through deduplication.
  const { references, referencePmids } = useMemo(() => {
    const sources = new Map<string, { grade: string; review: boolean }>();
    const pmids = new Map<string, boolean>();
    phases.forEach((phase, phaseIndex) => list(phase.exercises).forEach((exercise, index) => {
      if (!isDict(exercise)) return;
      const path = `phases.${phaseIndex}.exercises.${index}`;
      const draft = exerciseDrafts.get(path);
      const review = unverifiedExercises.has(path) || Boolean(draft && !draft.confirmed);
      const source = text(exercise.evidence_source);
      if (source) sources.set(source, { grade: sources.get(source)?.grade || text(exercise.evidence_level), review: review || Boolean(sources.get(source)?.review) });
      list(exercise.evidence_pmids).map(text).filter(pmid => /^\d{5,9}$/.test(pmid)).forEach(pmid => pmids.set(pmid, review || Boolean(pmids.get(pmid))));
    }));
    return { references: [...sources.entries()], referencePmids: [...pmids.entries()] };
  }, [phases, exerciseDrafts, unverifiedExercises]);

  /* SAFETY WORDING THE VERIFIER DID NOT CONFIRM (`__meta.artifact.safety_awaiting_doctor`,
     keyed by the withheld path: safety_alerts.N). The author's proposal is NOT
     in the plan; it is shown in the safety section as a proposal, labelled
     unverified, for the doctor to adopt (an edit of their own, through /edit
     with the revision) or discard (this session). A proposal already present
     in the plan verbatim is the doctor's adoption and is no longer offered.
     The record holds safety alerts only; a path under any other head is not a
     proposal this screen can place, and is not offered. */
  type SafetyProposal = { path: string; text: string; detail: string; reason: string };
  const [discardedProposals, setDiscardedProposals] = useState<Set<string>>(() => new Set());
  const safetyProposals = useMemo<SafetyProposal[]>(() => {
    const artifact = isDict(generationMeta.artifact) ? generationMeta.artifact : {};
    const record = isDict(artifact.safety_awaiting_doctor) ? artifact.safety_awaiting_doctor : {};
    const out: SafetyProposal[] = [];
    for (const [path, raw] of Object.entries(record)) {
      if (!isDict(raw) || raw.verified === true || path.split(".")[0] !== "safety_alerts") continue;
      const authored = raw.authored;
      const proposalText = isDict(authored) ? text(authored.alert) || text(authored.title) : text(authored);
      const detail = isDict(authored) ? text(authored.detail) : "";
      if (!proposalText && !detail) continue;
      const already = alerts.some((row) => row.alert === proposalText && row.detail === detail);
      if (already || discardedProposals.has(path)) continue;
      out.push({ path, text: proposalText, detail, reason: text(raw.reason) });
    }
    return out;
  }, [generationMeta.artifact, alerts, discardedProposals]);


  /* The plan needs the width more than the app menu does (see the hook). */
  const [open, setOpen] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  /* the unconfirmed-sentence panel is due (set by the refresh status row, rendered below it) */
  const [rewritePanel, setRewritePanel] = useState<{ unconfirmed: string[] } | null>(null);
  const [failure, setFailure] = useState<string | Refusal>("");

  const [activeNavigation, setActiveNavigation] = useState(0);
  const [timelineOpen, setTimelineOpen] = useState(false);
  const [phaseView, setPhaseView] = useState<number | "all">(0);
  const [printing, setPrinting] = useState(false);
  useEffect(() => {
    const before = () => flushSync(() => setPrinting(true));
    const after = () => setPrinting(false);
    window.addEventListener("beforeprint", before);
    window.addEventListener("afterprint", after);
    return () => { window.removeEventListener("beforeprint", before); window.removeEventListener("afterprint", after); };
  }, []);
  /* A jump moves keyboard focus to the destination as well as the viewport,
     at the speed the reader asked for (no smooth scroll under reduced motion). */
  const jumpTo = useCallback((id: string) => {
    const target = document.getElementById(id);
    if (!target) return;
    if (target instanceof HTMLDetailsElement) target.open = true;
    let ancestor = target.parentElement;
    while (ancestor) {
      if (ancestor instanceof HTMLDetailsElement) ancestor.open = true;
      ancestor = ancestor.parentElement;
    }
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    target.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
    if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "-1");
    target.focus({ preventScroll: true });
  }, []);

  const toggle = useCallback((id: string, next: boolean) => {
    setOpen((current) => ({ ...current, [id]: next }));
  }, [setOpen]);

  /* THE CONTRAINDICATIONS THIS PLAN STATES, gathered from every exercise
     (entities.py Exercise.contraindications). Read-only here: each is edited
     on its own row, and a click goes there. The plan has no list of its own,
     so nothing is invented in its place. */
  const exerciseContraindications = useMemo(
    () =>
      phases.flatMap((phase, phaseIndex) =>
        list(phase.exercises)
          .filter(isDict)
          .map((exercise, exerciseIndex) => ({ name: text(exercise.name), value: text(exercise.contraindications), path: `phases.${phaseIndex}.exercises.${exerciseIndex}`, phaseIndex }))
          .filter((row) => row.value),
      ),
    [phases],
  );

  const editable = Boolean(canEdit && jobId && review && presentationAllowsEdit(result));
  /* NO PLAN IN THE RECORD, NO PLAN SCAFFOLD (owner rule 2026-10-17; Astra F9:
     a stopped_technical draft with phases [], goals [], medication_schedule []
     drew a blank title row with a lone pencil, the Overview / Goals / Phases /
     Medications / Monitoring / Evidence strip, "Add goal", "Order / Add / Edit /
     Delete", "No medicines are recorded for this plan", "Nothing recorded yet",
     "Change history" and a start-date default). The screen draws what the
     record holds; the draft's authoring sections appear when the doctor
     chooses to write the plan from the record's own DRAFT_HAS_NO_PLAN task. */
  const [authoring, setAuthoring] = useState(false);
  const planScaffold = !noPlanGenerated || authoring;
  const scaffoldEditable = editable && planScaffold;
  const editHistoryCount = list(generationMeta.edit_history).length;
  const registrySafety = useMemo(() => registrySafetyRecordingByPath(result, review), [result, review]);
  const registrySafetyRows = useMemo(() => phases.flatMap((phase, phaseIndex) =>
    list(phase.exercises).flatMap((exercise, exerciseIndex) => {
      const path = `phases.${phaseIndex}.exercises.${exerciseIndex}`;
      const recording = registrySafety.get(path);
      return isDict(exercise) && recording ? [{ path, name: text(exercise.name), recording }] : [];
    }),
  ), [phases, registrySafety]);
  const dietHasContent = Boolean(diet && [diet.tailored_for, diet.recommended_foods, diet.foods_to_avoid, diet.supplements, diet.additional_recommendations].some(value => list(value).length));
  const sections = useMemo(() => {
    const ids = ["overview"];
    if (list(result.case_facts).length) ids.push("context");
    if (list(result.goals).length || planScaffold) ids.push("goals");
    // A doctor draft has no phase yet, and this section is where it gets one.
    if (phases.length || (doctorDraft && scaffoldEditable)) ids.push("phases");
    if (meds.length || unscheduledMeds.length || medsOmissions.length || interactions.length || scaffoldEditable) ids.push("meds");
    if (interactions.length || scaffoldEditable) ids.push("interactions");
    if (assessments.length) ids.push("assessments");
    if (hasReassessment || redFlags.length || scaffoldEditable) ids.push("monitoring");
    // Nutrition is secondary context, never the next task in an urgent
    // withheld decision; the payload remains intact for audit/export.
    if (dietHasContent && !withheld) ids.push("diet");
    /* THE DOCTOR'S SAFETY DECISIONS, in two sections of their own: the
       patient-specific alerts (with the unverified alert wording and the
       contraindications by exercise) and the verification findings. Each
       finding and each identified alert is decided by name before approval. */
    if (alerts.length || safetyProposals.length || exerciseContraindications.length || registrySafetyRows.length || scaffoldEditable) ids.push("safety");
    if (claimItems.length) ids.push("claims");
    if (references.length || referencePmids.length) ids.push("references");
    if (editHistoryCount || planScaffold) ids.push("history");
    // A combined parent can exist without its own payload (sources without
    // claim evidence). Every disclosure and print action must open that
    // parent as well as the child; navigation alone is not the inventory.
    return [...new Set(ids.flatMap(id => [primaryPlanSection(id), id]))];
  }, [claimItems, phases, doctorDraft, meds, unscheduledMeds, interactions, assessments, hasReassessment, dietHasContent, withheld, alerts, safetyProposals, exerciseContraindications, registrySafetyRows, references, referencePmids, result, scaffoldEditable, planScaffold, editHistoryCount]);
  const kindsInQueue = useMemo(() => new Set(review?.decision_queue.map((task) => task.kind) ?? []), [review]);

  /* THE SECTION INDEX: every section on screen, in reading order, each with
     its own title and count. */
  const SECTION_TITLES: Record<string, string> = {
    monitoring: workstationCopy.monitoring,
    overview: t("planSecOverview", "Plan overview"),
    context: t("planSecContext", "What the case states"),
    goals: t("planSecGoals", "Rehabilitation goals"),
    phases: t("planSecPhases", "Rehabilitation phases and exercises"),
    /* The plan does not prescribe: the medicines are the case's record, and the
       title says so (2026-09-26); the doses across the day are drawn inside. */
    meds: t("planMedRecordTitle", "Medicines recorded in the case"),
    interactions: t("planSecInteractions", "Drug interactions and alerts"),
    assessments: t("planSecAssessments", "Recommended assessments"),
    diet: t("planDietTitle", "Individualized diet plan"),
    safety: t("planSafetyAlerts", "Safety alerts for this patient"),
    claims: t("planEvidenceTitle", "Evidence and sources"),
    references: t("planSecReferences", "References and sources"),
    history: t("planSecHistory", "Change history"),
  };
  const editHistory = list(generationMeta.edit_history);
  /* A section's count, worded with its noun (the section head) ... */
  const sectionCount = (id: string): string | undefined => {
    /* One counted message per section (lib/i18n/counted.ts, root CG). */
    const n = (value: number, key: string) => (value ? counted(t, lang, key, value) : undefined);
    switch (id) {
      case "context": return n(list(result.case_facts).length, "planFactCountLower");
      case "goals": return n(list(result.goals).length, "planGoalCountLower");
      case "meds": return n(meds.length, "planMedCountLower");
      case "interactions": return n(interactions.length, "planInteractionCountLower");
      case "assessments": return n(assessments.length, "planAssessmentCountLower");
      /* Bare numbers, as the diet's: the rows the section lists. */
      case "safety": return alerts.length ? String(alerts.length) : undefined;
      case "claims": return n(claimItems.length, "planStatementCountLower");
      case "references": return n(references.length + referencePmids.length, "planSourceCountLower");
      case "history": return n(editHistory.length, "planRevisionCountLower");
      default: return undefined;
    }
  };
  /* Patient 360's evidence entry lands with #evidence: the Evidence & review
     tab is selected at first render (see `tab`). */
  /* WHAT IS OPEN. The clinical sections a doctor signs for start open; an
     empty section the doctor may fill is one line (EmptySection) and stays
     open too — a collapsed empty section read as a section with content. The
     per-statement evidence and the change history open on demand. */
  const DEFAULT_CLOSED = new Set(["goals", "context", "claims", "references", "history"]);
  /* A closed section's body is not mounted (PlanSection); printing opens all. */
  const isOpen = (id: string): boolean => printing || (open[id] ?? !DEFAULT_CLOSED.has(id));

  // The tab bar wraps in translated/tablet layouts. Sticky headings and
  // anchor offsets must use its measured height rather than a fixed 56px.
  useEffect(() => {
    const workspace = document.querySelector<HTMLElement>('[data-plan-workstation]');
    const strip = workspace?.querySelector<HTMLElement>('[data-plan-strip]');
    if (!workspace || !strip) return;
    const bar = workspace.querySelector<HTMLElement>('[data-plan-decision-bar]');
    const main = workspace.querySelector<HTMLElement>('[data-plan-main]');
    const measure = () => {
      workspace.style.setProperty('--plan-strip-h', `${strip.getBoundingClientRect().height}px`);
      /* The review panel's height and the drawer's foot come from MEASURED positions, not a
         sum of estimated parts (Astra R-1/R-1b: a status notice above the card, outside any
         summed part, left the panel 44–61 px under the decision bar at 1440/1600; R-2b: the
         bar sits 16 px above the viewport bottom, so the drawer's foot assumed a flush bar).
         --plan-rail-doc-top: the panel's document top at scroll 0 (everything above it included);
         --plan-bar-h / --plan-bar-inset: the bar's height and its measured gap to the viewport
         bottom while it is stuck. */
      // The plan scrolls in its pane (the shell's main area) or in the window: positions
      // are taken relative to that pane, whose top edge is fixed on screen.
      const pane = scrollPaneOf(main ?? bar);
      const scrollable = pane ? pane.scrollHeight > pane.clientHeight : document.documentElement.scrollHeight > window.innerHeight;
      const scrolled = pane ? pane.scrollTop : window.scrollY;
      if (bar) {
        const box = bar.getBoundingClientRect();
        workspace.style.setProperty('--plan-bar-h', `${box.height}px`);
        const onScreen = scrollable && box.bottom <= window.innerHeight;
        workspace.style.setProperty('--plan-bar-inset', `${onScreen ? Math.min(160, Math.max(0, Math.round(window.innerHeight - box.bottom))) : 0}px`);
      }
      if (main) workspace.style.setProperty('--plan-rail-doc-top', `${main.getBoundingClientRect().top + scrolled + parseFloat(getComputedStyle(main).paddingTop || '0')}px`);
    };
    measure();
    // Once more after the first layout: the bar is stuck only when the document is taller
    // than the viewport, which the first synchronous read can precede.
    const settled = window.requestAnimationFrame(measure);
    const observer = new ResizeObserver(measure);
    observer.observe(strip);
    if (bar) observer.observe(bar);
    // What stands above the card (a status notice, the top bar) is outside the workspace;
    // its appearance changes the document height, which the body's box reports (the root
    // element's box is the viewport and never grows with content).
    observer.observe(document.body);
    window.addEventListener('resize', measure);
    // The bar is released from the viewport bottom at the pane's end (Astra R-2d: 68 px
    // measured vs 16 kept), so its inset follows the scroll, one read per frame.
    let frame = 0;
    const onScroll = () => { if (!frame) frame = window.requestAnimationFrame(() => { frame = 0; measure(); }); };
    document.addEventListener('scroll', onScroll, { capture: true, passive: true });
    return () => {
      window.cancelAnimationFrame(settled); if (frame) window.cancelAnimationFrame(frame);
      observer.disconnect(); window.removeEventListener('resize', measure);
      document.removeEventListener('scroll', onScroll, { capture: true } as EventListenerOptions);
    };
  }, []);

  /* OPEN PRESCRIPTION EDITORS, by row key. While any is open the decision
     waits: approving would submit the revision without the correction being
     typed (design board, closing round P1). */
  const [openEditors, setOpenEditors] = useState<Set<string>>(() => new Set());
  const editorChanged = useCallback((key: string, open: boolean) => {
    setOpenEditors((current) => {
      if (current.has(key) === open) return current;
      const next = new Set(current);
      if (open) next.add(key); else next.delete(key);
      return next;
    });
  }, []);
  const [startDateEdit, setStartDateEdit] = useState<{ base: string; value: string } | null>(null);
  const phaseEditorChanged = useCallback((open: boolean) => editorChanged("section:phases", open), [editorChanged]);
  const savedStartDate = text(meta.start_date);
  /* The date the server will write at approval when none is saved (v2
     routes._clinical_result_view `start_date_default`, approval_use_case.py:229). */
  const startDateDefault = isDict(result.start_date_default) ? text(result.start_date_default.date) : "";
  /* A plan date (YYYY-MM-DD) in the reader's language, never the raw ISO string
     or a CLDR fallback like "2026 M07 20" (owner reference v3 defect). */
  const dayLabel = (value: string) => (value ? formatDateTime(lang, value, { day: "numeric", month: "long", year: "numeric", timeZone: "UTC" }) || value : "");
  const draftStartDate = startDateEdit?.base === savedStartDate ? startDateEdit.value : savedStartDate;
  const startDateEditing = draftStartDate !== savedStartDate;

  /* FINDING DISPOSITIONS. Every safety finding the server identified needs one
     of three decisions before approval is offered: acknowledged, amended or
     stopped. The server enforces the same rule; this keeps the decision
     visible and the approve button honest (board, cycle-3 order item 5). */
  type Disposition = "acknowledged" | "amended" | "stopped";
  const [localDispositions, setDispositions] = useRevisionBoundDispositions(jobId, revision);
  const recordedDispositions = useMemo<FindingDispositions>(() => {
    const values: FindingDispositions = {};
    for (const task of review?.decision_queue ?? []) {
      Object.assign(values, queueFindingDispositions(task));
    }
    return values;
  }, [review]);
  const dispositions = useMemo(() => ({ ...recordedDispositions, ...localDispositions }), [recordedDispositions, localDispositions]);
  const findingIds = useMemo(() => [...new Set(review?.decision_queue.flatMap((task) => task.finding_ids) ?? [])], [review]);
  /* Emitted only when the decided set actually changes (the board proved a
     render loop: a fresh array every render → parent setState → render). */
  const decided = useMemo(
    () => findingIds.filter((id) => dispositions[id]?.disposition).map((id) => ({ finding_id: id, disposition: dispositions[id].disposition as Disposition, note: dispositions[id].note || undefined })),
    [dispositions, findingIds],
  );
  const decidedKey = JSON.stringify(decided);
  const lastDecidedKey = useRef<string | null>(null);
  useEffect(() => {
    if (!onDispositionsChange || lastDecidedKey.current === decidedKey) return;
    lastDecidedKey.current = decidedKey;
    onDispositionsChange(decided);
  }, [decided, decidedKey, onDispositionsChange]);
  /* The three decisions and the note, for ONE SERVER TASK: the doctor decides
     it once and the decision is recorded on every finding id the server put in
     it (the approval gate counts ids, so none may be left undecided). Drawn
     only inside that task's record (plan-review-tasks.tsx, UI-R1). */
  const decisionFor = (task: ReviewDecisionItem, label: string) => {
    const fids = task.finding_ids.filter((id) => findingIds.includes(id));
    const fid = fids[0];
    if (!fid || !editable) return null;
    const allowed = (["acknowledged", "amended", "stopped"] as const).filter((value) => task.allowed_actions.includes(value));
    if (!allowed.length) return null;
    const current = dispositions[fid];
    const setAll = (patch: (prior: { disposition: Disposition | null; note: string } | undefined) => { disposition: Disposition | null; note: string }) =>
      setDispositions((all) => ({ ...all, ...Object.fromEntries(fids.map((id) => [id, patch(all[id] ?? recordedDispositions[id])])) }));
    return (
      <fieldset className="relative m-0 grid min-w-0 gap-2 border-0 p-0" data-decision-for={fid} data-finding-decide="" id={`plan-finding-decision-${encodeURIComponent(fid)}`}>
        <legend className="sr-only" data-finding-decide-for="">{fill(t("planFindingDecideFor", "Decision for: {finding}"), { finding: label })}</legend>
        {/* The decision and the optional note share one line: eleven stacked
            note fields made the findings three screens long at 1366x768
            (staging, 30 Sep 2026). */}
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1.5">
          {(
            [
              ["acknowledged", "planFindingAck", "Acknowledge"],
              ["amended", "planFindingAmended", "Plan amended"],
              ["stopped", "planFindingStop", "Stop"],
            ] as const
          ).filter(([value]) => allowed.includes(value)).map(([value, key, fallback]) => (
            <Radio
              checked={current?.disposition === value}
              data-testid={value === "acknowledged" ? "finding-disposition-accept" : undefined}
              key={value}
              label={t(key, fallback)}
              name={`finding-${fid}`}
              onChange={() => setAll((prior) => ({ disposition: value, note: prior?.note ?? "" }))}
              value={value}
            />
          ))}
          <input
            aria-label={t("planFindingNote", "Note (optional)")}
            className="min-w-[14rem] flex-1"
            maxLength={500}
            onChange={(event) => {
              const note = event.target.value;
              setAll((prior) => ({ disposition: prior?.disposition ?? null, note }));
            }}
            placeholder={t("planFindingNote", "Note (optional)")}
            value={current?.note ?? ""}
          />
        </div>
        {current?.disposition === "stopped" ? (
          <p className="m-0 text-paragraph-sm text-danger" data-finding-stop="" role="status">
            {t("planFindingStopHint", "Marked Stop: approval is refused until the plan is amended or rejected.")}
          </p>
        ) : null}
      </fieldset>
    );
  };


  // These are local workflow guards only. Clinical readiness and task counts
  // come exclusively from the revision-bound server review contract.
  useEffect(() => {
    if (!onDecisionState) return;
    onDecisionState({ pendingFindings: 0, pendingDrafts: 0, openEditors: openEditors.size + Number(startDateEditing), urgent: review?.counts.by_severity.critical ?? 0, total: review?.counts.total ?? 0, saving: busy });
  }, [onDecisionState, review, busy, openEditors, startDateEditing]);

  /**
   * The one real mutation this screen performs. POST /plans/jobs/{id}/edit
   * validates the WHOLE edited plan against the GeneratedPlan schema and
   * replaces the stored result, so what is sent is the current plan changed in
   * one place — not a patch the endpoint does not accept. Deliberately not
   * optimistic: nothing is shown as changed until the server has saved it, and
   * a schema rejection has to be read rather than silently reverted.
   */
  const commitPlan = useCallback(
    async (mutate: (draft: Dict) => void, registrySelections?: Record<string, string>, sentenceLanguages?: Record<string, string>, context?: "panel", onWrongScript?: (info: { language: string; paths: string[] }) => void) => {
      if (!jobId || !presentationAllowsEdit(result)) return false;
      const editFields = masterEditFields(result, declaredEditLanguage);
      if (!editFields.edited_language) {
        setFailure(t("planInitialEditLanguageRequired", "Choose the language of your edited text before saving. Your changes are still open."));
        return false;
      }
      setFailure("");
      setBusy(true);
      try {
        const next = JSON.parse(JSON.stringify(result)) as Dict;
        mutate(next);
        const response = await apiFetch(
          "/plans/jobs/" + encodeURIComponent(jobId) + "/edit",
          {
            method: "POST",
            headers: {
              "Content-Type": "application/json",
              "Idempotency-Key": crypto.randomUUID(),
            },
            body: JSON.stringify({ edited_result: withoutApplicability(next), ...editFields, ...(registrySelections ? { registry_selections: registrySelections } : {}), ...(sentenceLanguages && Object.keys(sentenceLanguages).length ? { sentence_languages: sentenceLanguages } : {}), expected_edit_count: typeof revision === "number" ? revision : 0 }),
          },
          30000,
        );
        if (!response.ok) {
          const refusal = await readRefusal(response);
          /* A refused edit is often a stale one: someone saved a newer
             revision. The screen asks the server for the job's revision now
             and names the two numbers when they differ. */
          const current = refusal.status === 409 && typeof revision === "number" ? await currentRevisionOf(jobId) : null;
          setFailure(
            current !== null && current !== revision
              ? fill(t("planEditStale", "This plan was edited after you opened it (revision {current}; you edited revision {yours}). Your change was not saved. Reload the plan and repeat your change on the current version."), { current, yours: String(revision) })
              /* v2 refuses every edit precondition as 409 JOB_NOT_APPROVABLE
                 (approval_use_case.py:994-1296), whose sentence says the plan
                 "cannot be approved": an edit is named as an edit. */
              : refusal.code === "JOB_NOT_APPROVABLE" ? { ...refusal, code: "EDIT_REFUSED", context } : { ...refusal, context },
          );
          if (refusal.reason === "EDIT_TEXT_WRONG_SCRIPT" && context !== "panel" && refusal.details?.language && refusal.details.paths?.length && !(current !== null && current !== revision)) {
            onWrongScript?.({ language: refusal.details.language, paths: refusal.details.paths }); // only to the editor that asked
          }
          return false;
        }
        /* The server's revision number for this edit travels up with the
           plan: the approve request quotes it. */
        let editCount: number | undefined;
        try {
          const body = (await response.json()) as { edit_count?: unknown };
          editCount = typeof body.edit_count === "number" ? body.edit_count : undefined;
        } catch {
          editCount = undefined;
        }
        onResultChanged?.(next, editCount);
        return true;
      } catch (error) {
        setFailure(error instanceof Error && error.message === "unresolved_path"
          ? t("planUnconfirmedReload", "The plan on screen no longer matches the saved plan. Nothing was saved. Reload the plan and try again.")
          : t("shared.empty.retry", "Try again"));
        return false;
      } finally {
        setBusy(false);
      }
    },
    [jobId, result, onResultChanged, t, revision, declaredEditLanguage],
  );

  const adoptProposal = useCallback(
    (proposal: SafetyProposal) =>
      commitPlan((next) => {
        next.safety_alerts = [...list(next.safety_alerts), { alert: proposal.text, detail: proposal.detail }];
      }),
    [commitPlan],
  );

  const removeExercise = useCallback(
    (phaseIndex: number, exerciseIndex: number) =>
      commitPlan((next) => {
        const phase = list(next.phases)[phaseIndex];
        if (!isDict(phase)) throw new Error("phase");
        phase.exercises = list(phase.exercises).filter((_, index) => index !== exerciseIndex);
      }),
    [commitPlan],
  );

  const moveExercise = useCallback(
    (phaseIndex: number, exerciseIndex: number, delta: -1 | 1) =>
      commitPlan((next) => {
        const phase = list(next.phases)[phaseIndex];
        if (!isDict(phase)) throw new Error("phase");
        const rows = list(phase.exercises);
        const target = exerciseIndex + delta;
        if (target < 0 || target >= rows.length) return;
        const [row] = rows.splice(exerciseIndex, 1);
        rows.splice(target, 0, row);
        phase.exercises = rows;
      }),
    [commitPlan],
  );

  const editExercise = useCallback(
    (phaseIndex: number, exerciseIndex: number, patch: Record<string, unknown>) =>
      commitPlan((next) => {
        const phase = list(next.phases)[phaseIndex];
        if (!isDict(phase)) throw new Error("phase");
        const exercise = list(phase.exercises)[exerciseIndex];
        if (!isDict(exercise)) throw new Error("exercise");
        // The schema takes null for an absent numeric dose and "" for an
        // absent frequency; the whole document is revalidated server-side.
        for (const [key, value] of Object.entries(patch)) exercise[key] = value;
      }),
    [commitPlan],
  );

  /* The doctor confirms a draft exercise as written: an ordinary revision-bound
     edit carrying plan_metadata.confirmed_exercises, which the server consumes
     into __meta.exercise_confirmations (approval_use_case.py). */
  const confirmDraft = useCallback(
    (path: string) =>
      commitPlan((next) => {
        const metadata = isDict(next.plan_metadata) ? next.plan_metadata : {};
        next.plan_metadata = metadata;
        metadata.confirmed_exercises = [path];
      }),
    [commitPlan],
  );

  /* Detaching a demonstration is an ordinary edit: the validator accepts an
     empty URL, and the registry's own state for the movement returns. */
  const removeVideo = useCallback(
    (phaseIndex: number, exerciseIndex: number) =>
      commitPlan((next) => {
        const phase = list(next.phases)[phaseIndex];
        if (!isDict(phase)) throw new Error("phase");
        const exercise = list(phase.exercises)[exerciseIndex];
        if (!isDict(exercise)) throw new Error("exercise");
        exercise.video_url = "";
        exercise.has_video = false;
        delete exercise.video_source;
        delete exercise.media_asset_id;
        if (text(exercise.media_state) === "available") exercise.media_state = "unavailable";
      }),
    [commitPlan],
  );

  /* C8: the server bound the confirmed demonstration to this exercise and
     numbered a new revision; the gate re-reads the job and adopts the server's
     document for that revision (doctor-plan-review-gate onResultChanged). */
  const videoConfirmed = useCallback(
    (phaseIndex: number, exerciseIndex: number, confirmed: MediaConfirmed) => {
      const next = JSON.parse(JSON.stringify(result)) as Dict;
      const phase = list(next.phases)[phaseIndex];
      const exercise = isDict(phase) ? list(phase.exercises)[exerciseIndex] : null;
      if (isDict(exercise)) Object.assign(exercise, { video_url: confirmed.video_url, has_video: true, media_state: "available", video_source: "doctor_confirmed", media_asset_id: confirmed.asset_id });
      onResultChanged?.(next, confirmed.edit_count);
    },
    [result, onResultChanged],
  );

  /* ROW PROPS THAT HOLD STILL (FE-4 / N9): one handler set per row path, the
     same object every render, calling the latest actions; one media scope
     per row per revision; the preview candidates read once per payload. The
     memoized ExerciseRow then re-renders only when its own row changed. */
  const rowActions = useRef<RowActions>({
    confirmDraft,
    remove: removeExercise,
    editDose: editExercise,
    move: moveExercise,
    removeVideo,
    videoConfirmed,
  });
  useEffect(() => {
    rowActions.current = {
      confirmDraft,
      remove: removeExercise,
      editDose: editExercise,
      move: moveExercise,
      removeVideo,
      videoConfirmed,
    };
  }, [confirmDraft, removeExercise, editExercise, moveExercise, removeVideo, videoConfirmed]);
  /* The getter is called only from a row's event handler, after commit, never
     during render; the ref is how a handler that keeps its identity reaches
     the latest actions. */
  // eslint-disable-next-line react-hooks/refs
  const rowHandlers = useMemo(() => createRowHandlerCache(() => rowActions.current), []);
  /* What a demonstration is previewed and confirmed against (C8), one object
     per row for this revision: a new revision is a new scope. */
  const mediaScopes = useMemo(() => {
    const scopes = new Map<string, ExerciseMediaScope>();
    if (!editable || typeof patientId !== "number" || typeof revision !== "number" || !jobId) return scopes;
    phases.forEach((phase, phaseIndex) =>
      list(phase.exercises).forEach((_, exerciseIndex) => {
        const exercisePath = `phases.${phaseIndex}.exercises.${exerciseIndex}`;
        scopes.set(exercisePath, { jobId, patientId, revision, exercisePath, masterRevision: presentation?.master_revision ?? null });
      }),
    );
    return scopes;
  }, [editable, jobId, patientId, revision, phases, presentation?.master_revision]);
  const mediaScopeFor = (path: string): ExerciseMediaScope | undefined => mediaScopes.get(path);
  const previewCandidates = useMemo(() => {
    const byPath = new Map<string, string>();
    for (const binding of list(generationSafety.media_bindings).filter(isDict)) {
      const path = text(binding.claim_path);
      if (path && !byPath.has(path)) byPath.set(path, text(binding.preview_candidate_url));
    }
    return byPath;
  }, [generationSafety.media_bindings]);

  /* The phases section's own edits (add from the registry or a new phase, edit phases, delete). */
  const phaseActions = usePlanPhaseActions({ phases, busy, language: documentLangCode || lang, onSave: commitPlan, onEditingChange: phaseEditorChanged, enabled: editable });

  /* WHAT A ROW STILL ASKS OF THE DOCTOR. Read from the same server fields the
     decision list counts, so "needs attention" here and the decision item
     cannot disagree about the same exercise. */
  const rowNeedsAttention = useCallback(
    (_exercise: Dict, path: string) =>
      Boolean(review?.decision_queue.some((task) => task.severity !== "none" && task.targets.some((target) => target === path || target.startsWith(path + ".")))),
    [review],
  );
  const attentionRows = useMemo(() => {
    let count = 0;
    phases.forEach((phase, phaseIndex) =>
      list(phase.exercises).forEach((exercise, exerciseIndex) => {
        if (isDict(exercise) && rowNeedsAttention(exercise, `phases.${phaseIndex}.exercises.${exerciseIndex}`)) count += 1;
      }),
    );
    return count;
  }, [phases, rowNeedsAttention]);

  /* The doctor's view of the prescription tables. Neither changes the plan. */
  const [exerciseFilter, setExerciseFilter] = useState<"all" | "attention">("all");
  const [exerciseOrder, setExerciseOrder] = useState<"plan" | "name" | "days">("plan");
  const orderedExercises = useCallback(
    (exercises: Dict[]) => {
      const rows = exercises.map((exercise, index) => ({ exercise, index }));
      if (exerciseOrder === "name") {
        rows.sort((a, b) => text(a.exercise.name).localeCompare(text(b.exercise.name), documentLangCode ?? lang) || a.index - b.index);
      } else if (exerciseOrder === "days") {
        rows.sort((a, b) => (Number(b.exercise.days_per_week) || 0) - (Number(a.exercise.days_per_week) || 0) || a.index - b.index);
      }
      return rows;
    },
    [exerciseOrder, documentLangCode, lang],
  );

  /* THE PHASE CARDS ARE THE PHASE NAVIGATION (UI-R5): a card selects its
     phase's prescription; "all" shows every phase. */
  const jumpToSection = useCallback((id: string) => {
    setOpen((current) => ({ ...current, [primaryPlanSection(id)]: true, [id]: true }));
    window.setTimeout(() => jumpTo(id), 0);
  }, [jumpTo]);
  const phaseLabel = (phase: Dict, index: number) => text(phase.phase_name) || fill(t("planPhaseN", "Phase {n}"), { n: index + 1 });
  const jumpToFinding = (target: PlanFindingTarget) => {
    const phaseAt = /^phases\.(\d+)/.exec(target.itemPath ?? "")?.[1] ?? /^plan-phase-(\d+)$/.exec(target.anchorId)?.[1];
    if (phaseAt !== undefined) setPhaseView(Number(phaseAt));
    setOpen((current) => ({ ...current, [target.primarySectionId]: true, [target.sectionId]: true }));
    // An exact target must also be visible when the attention filter is active.
    if (target.itemPath?.startsWith("phases.")) setExerciseFilter("all");
    window.setTimeout(() => {
      const item = document.getElementById(target.anchorId);
      jumpTo(item && !item.hidden ? target.anchorId : target.sectionId);
    }, 0);
  };
  const phaseWeeks = (index: number) => {
    if (!spans) return text(phases[index]?.duration);
    const range = statedRanges[index] ? statedRanges[index]!.join("-") : phaseWeekLabel(spans, index);
    /* One week is "Week 2", not "Weeks 2-2". */
    const single = /^(\d+)-\1$/.exec(range);
    return single ? fill(c.weekN, { n: single[1] }) : fill(t("planWeeksRange", "Weeks {range}"), { range });
  };
  const lifecycleLabel = t(`planLifecycle_${lifecycleStatus || "unknown"}`, LIFECYCLE_FALLBACK[lifecycleStatus || "unknown"] ?? (lifecycleStatus || "unknown"));

  /* ======================================================= EDITING ==
     ONE SAVE PATH FOR EVERY SECTION. Each editor below changes one field of
     the STRUCTURED plan and hands it to `commitPlan` (POST /edit: whole-plan
     validation, revision check, the server's attributed history). Nothing is
     shown as changed until the server has saved it. */
  const saveTo = (apply: (draft: Dict, next: unknown[]) => void) => (next: unknown[], _change?: unknown, sentenceLanguages?: Record<string, string>, onWrongScript?: (info: { language: string; paths: string[] }) => void) => commitPlan((draft) => apply(draft, next), undefined, sentenceLanguages, undefined, onWrongScript);
  const openSection = (id: string) => () => setOpen((current) => ({ ...current, [primaryPlanSection(id)]: true, [id]: true }));
  const goalsList = list(result.goals).filter(isDict);
  const contextFacts = list(result.case_facts);
  /* An empty section the doctor may fill: one line, one action. */
  /* The section's toolbar already carries + Add; the line only says what is
     (not) there. */
  const emptyLine = (id: string, icon: string, message: string) =>
    function renderEmptyLine() {
      return <EmptySection icon={icon} id={id} text={message} />;
    };
  /* The server's reason the last save was refused, for the editor that asked. */
  /* The section editors print this beside the field. It was the server's raw
     message — English on every screen language; it is the refusal's sentence. */
  const failureText = typeof failure === "string" ? failure : failure ? refusalText(t, failure, lang) : "";

  const goalKindLabel = (kind: string) =>
    t(`planGoalKind_${kind || "primary"}`, kind === "functional" ? "Functional" : kind === "outcome" ? "Measurable outcome" : "Primary");
  const goalsEditor = useSectionEditor({
    revision,
    onEditingChange: editorChanged,
    id: "goals",
    itemPath: "goals",
    sectionName: t("planSecGoals", "Goals"),
    items: goalsList,
    fields: [
      { key: "text", label: t("planGoalText", "Goal"), kind: "textarea", required: true, maxLength: 500, clinical: true },
      { key: "kind", label: t("planGoalKind", "Type"), kind: "select", options: ["primary", "functional", "outcome"].map((value) => ({ value, label: goalKindLabel(value) })) },
      { key: "measure", label: t("planGoalMeasure", "How it is measured"), kind: "text", maxLength: 300, clinical: true },
    ],
    blank: () => ({ text: "", kind: "primary", measure: "" }),
    itemName: (item) => text((item as Dict).text),
    renderItem: (item, index) => {
      const goal = item as Dict;
      return (
        <div className="grid gap-1.5" data-goal="">
          <span className="flex flex-wrap items-center gap-2">
            <Tag icon={text(goal.kind) === "outcome" ? "line-chart-line" : text(goal.kind) === "functional" ? "walk-line" : "focus-3-line"}>{goalKindLabel(text(goal.kind))}</Tag>
            <span className="text-paragraph-sm text-foreground">
              <Clin held={heldAt(`goals.${index}.text`)}>{text(goal.text)}</Clin>
            </span>
          </span>
          {text(goal.measure) ? (
            <span className="text-paragraph-sm text-muted-foreground">
              {t("planGoalMeasure", "How it is measured")}: <Clin held={heldAt(`goals.${index}.measure`)}>{text(goal.measure)}</Clin>
            </span>
          ) : null}
        </div>
      );
    },
    canEdit: scaffoldEditable,
    busy,
    saveError: failureText,
    save: saveTo((draft, next) => {
      draft.goals = next;
    }),
    planLang: documentLangCode,
    maxItems: 30,
    emptyText: t("planGoalsEmpty", "No plan-level goals yet. Each phase's goal is listed below."),
    addLabel: t("planGoalAdd", "Add goal"),
    renderEmpty: emptyLine("goals", "focus-3-line", t("planGoalsEmpty", "No plan-level goals yet. Each phase's goal is listed below.")),
    onActivate: openSection("goals"),
    itemClassName: "rounded-[10px] bg-surface-1 p-3 ring-1 ring-line ring-inset",
  });
  /* ISO weekday numbers (Monday 1) named in the interface language: the
     calendar names of the week of Monday 2026-10-05, never a word table. */
  const weekdayOptions = [1, 2, 3, 4, 5, 6, 7].map((day) => ({ value: String(day), label: formatDateTime(lang, new Date(Date.UTC(2026, 9, 4 + day, 12)), { weekday: "short", timeZone: "UTC" }) }));
  const medsEditor = useSectionEditor({
    revision,
    onEditingChange: editorChanged,
    id: "meds",
    itemPath: "medication_schedule",
    sectionName: t("planMedRecordTitle", "Medicines recorded in the case"),
    items: meds,
    /* ONE SCHEDULE PER MEDICINE: THE STRUCTURED FIELDS (ASTRA-02, R4-01).
       The engine schedules from dose_times and the structured timing fields
       (MedicationScheduleEntry; prescription_time.structured_timing); `time`,
       `frequency` and `duration` are wording the patient reads. Every
       structured field is edited here, empty meaning "not stated in the
       record" (never filled in from the wording), and a changed schedule is
       saved only with the doctor's explicit confirmation. Since ASTRA-02 run 5
       the wording is never editable and the schedule the doctor and patient
       read is rendered from the structured fields (renderMedicationSchedule);
       a changed row that cannot be rendered is unresolved and refused, by the
       form and by the server (medication_edit_contract). */
    fields: [
      { key: "medication", label: t("planColMedication", "Medication"), kind: "text", required: true, maxLength: 200, clinical: true },
      { key: "dose", label: t("planMedDose", "Dose"), kind: "text", maxLength: 120, clinical: true },
      /* `time`, `frequency` and `duration` are provenance (ASTRA-02 run 5):
         the generated or quoted wording, shown read-only, never edited and
         never operative. The schedule is the structured fields below. */
      { key: "dose_times", label: t("planMedDoseTimes", "Dose clock times (24-hour, HH:MM)"), kind: "clocks", maxLength: 60, hint: t("planMedDoseTimesHint", "The clock times this medicine is proposed at. Separate times with commas, for example 08:00, 20:00. Reminders start only after the medicine is reconciled.") },
      { key: "doses_per_day", label: t("planMedDosesPerDay", "Doses per day"), kind: "number", integer: { min: 1, max: 12 }, hint: t("planMedNotStatedHint", "Leave empty when the record does not state it.") },
      { key: "interval_days", label: t("planMedIntervalDays", "Every how many days (1 = every day)"), kind: "number", integer: { min: 1, max: 366 }, hint: t("planMedNotStatedHint", "Leave empty when the record does not state it.") },
      { key: "weekdays", label: t("planMedWeekdays", "On these weekdays"), kind: "weekdays", options: weekdayOptions },
      { key: "as_needed", label: t("planMedAsNeeded", "Taken as needed"), kind: "boolean", options: [{ value: "false", label: t("planMedAsNeededNo", "No, or not stated") }, { value: "true", label: t("planMedAsNeededYes", "Yes, the record states as needed") }] },
      { key: "course_days", label: t("planMedCourseDays", "Course length in days"), kind: "number", integer: { min: 1, max: 3650 }, hint: t("planMedNotStatedHint", "Leave empty when the record does not state it.") },
      { key: "open_course", label: t("planMedOpenCourse", "Ongoing course with no end"), kind: "boolean", options: [{ value: "false", label: t("planMedOpenCourseNo", "No, or not stated") }, { value: "true", label: t("planMedOpenCourseYes", "Yes, the record states an ongoing course") }] },
      { key: "instructions", label: t("planMedInstructions", "How it is taken"), kind: "text", maxLength: 300, clinical: true },
      { key: "notes", label: t("planMedConsideration", "Consideration for rehabilitation"), kind: "textarea", maxLength: 1000, clinical: true },
    ],
    reconcile: {
      keys: MEDICATION_SCHEDULE_KEYS,
      label: t("planMedScheduleReconcile", "I have checked the schedule as set in the structured fields (clock times, doses per day, interval, weekdays, as needed, course length). This is the schedule the patient sees and reminders follow; the original wording is kept only as the record's text."),
      required: t("planMedScheduleReconcileRequired", "This medicine's schedule changed. Check the structured schedule, then tick the confirmation."),
    },
    blank: () => ({ medication: "", dose: "", time: "", frequency: "", duration: "", instructions: "", notes: "", dose_times: [], evidence_pmids: [] }),
    /* What the doctor sees must be what is scheduled: a `time` that is itself
       clock times must name the same clocks as dose_times, a stated daily
       count must match them, and the structured fields must be ones the engine
       can schedule together. Only a changed schedule is checked, exactly as the
       server does: an unrelated edit never forces a schedule decision (R4-01). */
    validate: (item, base) => {
      if (!medicationScheduleChanged(base, item)) return null;
      const wording = medicationWordingEdited(base, item);
      if (wording.length) {
        return { key: "dose_times", message: t("planMedWordingIsProvenance", "The original schedule wording is the record's text and cannot be changed. Set the schedule in the structured fields.") };
      }
      const unresolved = medicationScheduleUnresolved(item);
      if (unresolved.length) {
        return { key: unresolved[0], message: t("planMedScheduleUnresolved", "This medicine's schedule cannot be read from its structured fields. State how often (interval or weekdays, or as needed), the doses per day or clock times, and the course length (or an ongoing course).") };
      }
      /* `time` is provenance, never compared as a schedule: a stale clock in
         the wording must not block the doctor's structured clocks. */
      const problem = medicationTimingProblem({ ...item, time: null });
      if (!problem) return null;
      if (problem.code === "fields_contradict") {
        return { key: problem.field, message: t("planMedScheduleContradicts", "These schedule fields cannot be used together: as needed has no interval or weekdays, weekdays and an interval exclude each other, and an ongoing course has no length. Correct them.") };
      }
      const timeField = t("planMedWhen", "Time of day");
      const doseField = t("planMedDoseTimes", "Dose clock times (24-hour, HH:MM)");
      const doseValue = problem.doseTimes.length ? problem.doseTimes.join(", ") : "—";
      return problem.code === "label_disagrees"
        ? { key: "dose_times", message: fill(t("planMedTimeDisagrees", "{timeField} ({timeValue}) does not match {doseField} ({doseValue}). Reminders follow {doseField}; make the two the same."), { timeField, timeValue: problem.label, doseField, doseValue }) }
        : { key: "dose_times", message: fill(t("planMedDoseCountDisagrees", "Doses a day stated in the record for this medicine: {count}. Enter exactly that many in {doseField}, or leave it empty to set the clock schedule later."), { count: String(problem.dosesPerDay), doseField }) };
    },
    itemName: (item) => text((item as Dict).medication),
    renderItem: (item, index) => {
      const med = item as Dict;
      /* Clock pills for real HH:MM dose times; the time of day as the record
         words it; "not set" only when neither is stated. */
      const clock = list(med.dose_times)
        .map(text)
        .map((value) => ({ value, minutes: minutesOfDay(value) }))
        .filter((dose): dose is { value: string; minutes: number } => dose.minutes !== null)
        .sort((a, b) => a.minutes - b.minutes);
      /* The operative schedule, rendered from the structured fields only
         (ASTRA-02 run 5); the wording below it is provenance. */
      const operative = renderMedicationSchedule(med, lang as ScheduleLanguage);
      const provenanceFields = ["time", "frequency", "duration"].filter(field => text(med[field]));
      const provenance = provenanceFields.map(field => text(med[field]));
      const provenanceNodes = provenanceFields.map((field, at) => <Fragment key={field}>{at ? " · " : null}<Clin held={heldAt(`medication_schedule.${index}.${field}`)}>{text(med[field])}</Clin></Fragment>);
      return (
        <div className="grid gap-2" data-med="">
          <p className="m-0 flex flex-wrap items-center gap-2">
            <span className="text-label-md text-foreground" data-med-name="">
              <Clin held={heldAt(`medication_schedule.${index}.medication`)}>{text(med.medication)}</Clin>
            </span>
            {text(med.dose) ? (
              <Tag>
                <Clin held={heldAt(`medication_schedule.${index}.dose`)}>{text(med.dose)}</Clin>
              </Tag>
            ) : (
              <StatusBadge data-med-state="dose-missing" icon="error-warning-fill" status="warning">
                {c.doseNotStated}
              </StatusBadge>
            )}
          </p>
          {text(med.instructions) ? (
            <p className="m-0 text-paragraph-sm text-muted-foreground">
              <Clin held={heldAt(`medication_schedule.${index}.instructions`)}>{text(med.instructions)}</Clin>
            </p>
          ) : null}
          <div className="grid gap-1.5">
            {operative ? (
              <span className="text-paragraph-sm text-foreground" data-med-schedule="operative">
                {operative}
              </span>
            ) : (
              /* No structured schedule: the case's own wording is the row's
                 schedule line, marked once (no per-row boilerplate). */
              <span className="inline-flex min-w-0 items-start gap-1 text-paragraph-sm text-warning-soft-foreground" data-med-schedule="unresolved">
                <span aria-label={t("planMedScheduleNotStructured", "Schedule not stated in the structured fields")} className="mt-0.5 inline-flex shrink-0" role="img" title={t("planMedScheduleNotStructured", "Schedule not stated in the structured fields")}>
                  <RiIcon className="text-sm" name="error-warning-fill" />
                </span>
                {provenance.length ? <span className="min-w-0 [overflow-wrap:anywhere]" data-med-wording="provenance"><>{provenanceNodes}</></span> : <span>{t("planMedScheduleNotStructured", "Schedule not stated in the structured fields")}</span>}
              </span>
            )}
            {clock.length ? (
              <span className="flex flex-wrap gap-1.5" aria-label={t("planMedWhen", "Time of day")}>
                {clock.map((dose) => (
                  <span className="inline-flex min-h-6 items-center rounded-md bg-weak px-2 text-label-xs text-foreground tabular-nums" key={dose.value}>
                    {clockLabel(dose.minutes)}
                  </span>
                ))}
              </span>
            ) : null}
          </div>
          {provenance.length && operative ? (
            <p className="m-0 text-paragraph-xs text-muted-foreground" data-med-wording="provenance" title={t("planMedSourceWording", "Original wording (not used for scheduling)")}>
              <>{provenanceNodes}</>
            </p>
          ) : null}
          {text(med.notes) ? (
            <details className="group/note border-t border-line pt-1.5" data-medication-note="">
              <summary className="inline-flex min-h-10 cursor-pointer list-none items-center gap-1 text-label-sm text-primary [&::-webkit-details-marker]:hidden">
                <RiIcon className="text-lg transition-transform group-open/note:rotate-90" name="arrow-right-s-line" />
                {c.clinicalNote}
              </summary>
              <p className="m-0 mt-1 text-paragraph-sm text-foreground">
                <span className="sr-only">{t("planMedConsideration", "Consideration for rehabilitation")}: </span>
                <Clin held={heldAt(`medication_schedule.${index}.notes`)}>{text(med.notes)}</Clin>
              </p>
            </details>
          ) : null}
        </div>
      );
    },
    canEdit: scaffoldEditable,
    busy,
    saveError: failureText,
    /* The confirmation travels with the save, by row path; the server consumes
       it and records who confirmed the schedule (medication_edit_contract). */
    save: (next, change, sentenceLanguages, onWrongScript) =>
      commitPlan((draft) => {
        draft.medication_schedule = next;
        if (change?.reconciled) {
          const metadata = isDict(draft.plan_metadata) ? draft.plan_metadata : {};
          draft.plan_metadata = metadata;
          metadata[MEDICATION_TIMING_CONFIRMATION_FLAG] = [`medication_schedule.${change.index}`];
        }
      }, undefined, sentenceLanguages, undefined, onWrongScript),
    planLang: documentLangCode,
    maxItems: 40,
    emptyText: t("planMedEmpty", "No medicines are recorded for this plan."),
    addLabel: t("planMedAdd", "Add medicine"),
    /* The record's note on the medicines is drawn once in the section (medsOmissions);
       nothing here beside it or beside a case that names medicines (the alert above
       lists them); the locale sentence only when the record truly holds no medicine. */
    renderEmpty: medsOmissions.length || unscheduledMeds.length
      ? function renderNothingBesideTheCase() { return null; }
      : emptyLine("meds", "capsule-line", t("planMedEmpty", "No medicines are recorded for this plan.")),
    onActivate: openSection("meds"),
    listClassName: "grid auto-rows-fr gap-3 @2xl:grid-cols-2 @5xl:grid-cols-3",
    itemClassName: "rounded-[10px] bg-surface-1 p-3.5 ring-1 ring-line ring-inset",
  });
  const severityLabel = (value: string) => attributeValueLabel(t, "interaction_severity", value);
  const interactionsEditor = useSectionEditor({
    revision,
    onEditingChange: editorChanged,
    id: "interactions",
    itemPath: "drug_interactions",
    sectionName: t("planSecInteractions", "Drug interactions and alerts"),
    items: interactions,
    fields: [
      { key: "title", label: t("planDdiTitle", "Interaction"), kind: "text", required: true, maxLength: 200, clinical: true },
      { key: "description", label: t("planDdiDescription", "What it means for rehabilitation"), kind: "textarea", required: true, maxLength: 1000, clinical: true },
      { key: "severity", label: t("planDdiSeverity", "Severity"), kind: "select", options: ["Caution", "Block", "OK"].map((value) => ({ value, label: severityLabel(value) })) },
    ],
    blank: () => ({ title: "", description: "", severity: "Caution", source: "ai_extension" }),
    /* SEVERITY FIRST, THE WORST ONES FIRST: ordered by the `severity` field
       the backend sends, never by reading the description. */
    displayOrder: (items) => {
      const rank = { danger: 0, warning: 1, neutral: 2 } as const;
      return items
        .map((row, index) => ({ index, rank: rank[severityTone(text(isDict(row) ? row.severity : ""))] }))
        .sort((a, b) => a.rank - b.rank || a.index - b.index)
        .map((entry) => entry.index);
    },
    itemName: (item) => text((item as Dict).title),
    renderItem: (item, index) => {
      const row = item as Dict;
      /* An interaction is an alert, and an alert is red (lib/alert-severity):
         Block and Caution alike; only an explicit OK is not an alert. */
      const level = review?.decision_queue.find((task) => task.targets.some((path) => path === `drug_interactions.${index}` || path.startsWith(`drug_interactions.${index}.`)))?.severity ?? interactionSeverity(row);
      const tone = alertTone(level);
      return (
        <div className={cn("grid h-full content-start gap-1.5 border-l-[3px] pl-3.5", tone === "danger" ? "border-danger" : tone === "warning" ? "border-warning" : "border-line-strong")} data-alert-severity={level} data-ddi={tone}>
          <p className="m-0 flex items-start justify-between gap-3">
            <span className="text-label-md text-foreground">
              <Clin held={heldAt(`drug_interactions.${index}.title`)}>{text(row.title)}</Clin>
            </span>
            {text(row.severity) ? (
              /* The colour is the alert's (red for Block and Caution); the mark
                 and the word still tell a stop from a caution. */
              <StatusBadge className="shrink-0" data-ddi-severity={tone} icon={{ danger: "close-circle-fill", warning: "error-warning-fill", neutral: "checkbox-circle-fill" }[severityTone(text(row.severity))]} status={tone === "danger" ? "danger" : tone === "warning" ? "warning" : "success"}>
                {severityLabel(text(row.severity))}
              </StatusBadge>
            ) : null}
          </p>
          <p className="m-0 text-paragraph-sm text-muted-foreground">
            <Clin held={heldAt(`drug_interactions.${index}.description`)}>{text(row.description)}</Clin>
          </p>
          {text(row.source) ? <p className="m-0 text-paragraph-sm text-muted-foreground">{attributeValueLabel(t, "interaction_source", text(row.source))}</p> : null}
          <InteractionBindings result={result} row={row} />
        </div>
      );
    },
    canEdit: scaffoldEditable,
    busy,
    saveError: failureText,
    save: saveTo((draft, next) => {
      draft.drug_interactions = next;
    }),
    planLang: documentLangCode,
    maxItems: 40,
    /* NOT A CHECKED NEGATIVE (PL-6). Nothing checks interactions: the plan's
       author lists what it lists, and no rule engine exists by design. An
       empty list is said to be exactly that, never "none found". */
    emptyText: t("planDdiNotChecked", "No drug interactions are listed in this plan."),
    addLabel: t("planDdiAdd", "Add interaction"),
    renderEmpty: emptyLine("interactions", "error-warning-line", t("planDdiNotChecked", "No drug interactions are listed in this plan.")),
    onActivate: openSection("interactions"),
    listClassName: "grid auto-rows-fr gap-3 @3xl:grid-cols-2",
    itemClassName: "rounded-[10px] bg-surface-1 py-3 pr-3.5 ring-1 ring-line ring-inset",
  });
  /* THE PATIENT-SPECIFIC SAFETY ALERTS, each with the doctor's decision when
     the server identified it (finding_id): acknowledged, amended or stopped.
     The editor keeps its own id (`safety-alerts`); the section is `safety`. */
  const safetyEditor = useSectionEditor({
    revision,
    onEditingChange: editorChanged,
    id: "safety-alerts",
    itemPath: "safety_alerts",
    sectionName: t("planSafetyAlerts", "Safety alerts for this patient"),
    items: list(result.safety_alerts).filter(isDict),
    fields: [
      { key: "alert", label: t("planSafetyAlertTitle", "Safety concern"), kind: "text", required: true, clinical: true },
      { key: "detail", label: t("planSafetyAlertDetail", "Clinical detail"), kind: "textarea", required: true, clinical: true },
    ],
    blank: () => ({ alert: "", detail: "" }),
    itemName: (item) => text((item as Dict).alert),
    renderItem: (item, index) => {
      const row = item as Dict;
      const fid = text(row.finding_id);
      const current = fid ? dispositions[fid] : undefined;
      /* A safety alert is red (owner rule 2026-10-05), unless the server
         itself declares it something less (lib/alert-severity). */
      const level = review?.decision_queue.find((task) => task.finding_ids.includes(fid))?.severity ?? safetyAlertSeverity(row);
      return (
        <div
          className={cn("grid gap-2.5 rounded-[10px] border-l-[3px] bg-weak/60 px-3.5 py-3", level === "critical" ? "border-danger" : level === "attention" ? "border-warning" : "border-line-strong")}
          data-safety-alert={level}
          /* The alert is plan content; its decision is its review task's
             (UI-R1). These name the link to that task, not a second record. */
          data-alert-disposition={current?.disposition ?? (fid ? review?.decision_queue.some((task) => task.finding_ids.includes(fid) && task.current_decision !== null) ? "recorded" : "pending" : undefined)}
          data-alert-finding={fid || undefined}
        >
          <p className="m-0 text-paragraph-sm text-foreground">
            {text(row.alert) ? <b className="font-medium"><Clin held={heldAt(`safety_alerts.${index}.alert`)}>{text(row.alert)}</Clin></b> : null}
            {row.alert && row.detail ? " — " : null}
            <Clin held={heldAt(`safety_alerts.${index}.detail`)}>{text(row.detail)}</Clin>
          </p>
          <EveryExerciseTag alert={row} />
        </div>
      );
    },
    canEdit: scaffoldEditable,
    busy,
    saveError: failureText,
    save: saveTo((draft, next) => {
      draft.safety_alerts = next;
    }),
    planLang: documentLangCode,
    maxItems: 40,
    emptyText: t("planSafetyAlertsEmpty", "No safety alerts are recorded."),
    addLabel: t("planSafetyAlertAdd", "Add safety alert"),
    renderEmpty: emptyLine("safety-alerts", "alarm-warning-line", t("planSafetyAlertsEmpty", "No safety alerts are recorded.")),
    onActivate: openSection("safety"),
  });
  const dietEntries = diet
    ? [diet.tailored_for, diet.recommended_foods, diet.foods_to_avoid, diet.supplements, diet.additional_recommendations].reduce<number>((total, entries) => total + list(entries).length, 0)
    : 0;
  /* Where a history change is, in the doctor's language: never a raw path. */
  const HISTORY_HEADS: Record<string, [string, string]> = {
    goals: ["planSecGoals", "Goals"],
    plan_metadata: ["planSecOverview", "Plan overview"],
    diet_plan: ["planEyebrowDiet", "Nutrition"],
    drug_interactions: ["planSecInteractions", "Drug interactions and alerts"],
    medication_schedule: ["planMedSchedule", "Medication schedule"],
    reassessment: ["planOvReassess", "Reassessment"],
    phases: ["planEyebrowPhases", "Phases"],
  };
  const historyWhere = (path: string) => {
    const head = path.split(/[.[]/, 1)[0];
    if (head === "phases") return findingLocation(t, path).named || t("planEyebrowPhases", "Phases");
    const known = HISTORY_HEADS[head];
    if (known) return t(known[0], known[1]);
    return findingLocation(t, path).named || t("planHistoryElsewhere", "Plan");
  };
  /* A list of sentences (reassessments, recommendations): one field. */
  const sentenceList = (
    id: string,
    sectionName: string,
    label: string,
    items: unknown[],
    apply: (draft: Dict, next: unknown[]) => void,
    addLabel: string,
    itemPath = id,
    maxItems?: number,
  ) => ({
    id,
    sectionName,
    items: items.map(text).filter(Boolean),
    scalar: true,
    fields: [{ key: "value", label, kind: "textarea" as const, maxLength: 1000 }],
    blank: () => ({}),
    itemName: (item: unknown) => text(item).slice(0, 80),
    renderItem: (item: unknown, index: number) => <Clin held={heldAt(`${itemPath}.${items.flatMap((value, sourceIndex) => text(value) ? [sourceIndex] : [])[index]}`)}>{text(item)}</Clin>,
    canEdit: editable,
    busy,
    saveError: failureText,
    save: saveTo(apply),
    planLang: documentLangCode,
    emptyText: t("planNothingYet", "Nothing recorded yet."),
    addLabel,
    maxItems,
  });

  /* ========================================================== RENDER ==
     The owner's reference in the composer's Align UI frame: the rail carries
     the compact stepper and the section index (scroll-spy); the panel holds a
     56px identity strip, the plan's head, the verdict lead row, its figures,
     the phase timeline and the review checklist, then
     the sections one under the other, the decision's note at the end, and at
     the pane's foot the one decision bar. */
  const verdictLabel = verdictTile ? t(verdictTile.key, verdictTile.fallback) : "";
  const escalationReasons = formatPlanEscalations(escalationCodes, t, lang);
  const verdictStatus = verdict === "proceed" ? ("success" as const) : verdict === "caution" ? ("warning" as const) : ("danger" as const);
  const verdictIcon = verdict === "proceed" ? "checkbox-circle-fill" : verdict === "caution" ? "error-warning-fill" : "close-circle-fill";
  const stateLabel = editHistory.length && !approvedRecord ? `${lifecycleLabel} · ${t("planStateModified", "edited")}` : lifecycleLabel;
  const stateStatus = approvedRecord ? ("success" as const) : lifecycleStatus === "rejected" ? ("danger" as const) : review?.counts.blocking ? ("warning" as const) : ("information" as const);
  const stateIcon = approvedRecord ? "checkbox-circle-fill" : lifecycleStatus === "rejected" ? "close-circle-fill" : "draft-line";
  const stateKey = approvedRecord ? "approved" : lifecycleStatus === "rejected" ? "danger" : review?.counts.blocking ? "attention" : review?.readiness.approvable ? "ready" : "unverified";
  const diagnosis = text(meta.diagnosis_short);
  const diagnosisEditor = useSectionEditor({
    id: "diagnosis", sectionName: workstationCopy.diagnosis, revision,
    onEditingChange: editorChanged, canEdit: editable, busy, planLang: documentLangCode,
    items: [meta], maxItems: 1,
    fields: [{ key: "diagnosis_short", label: workstationCopy.diagnosis, kind: "textarea", required: true, maxLength: 300, clinical: true }],
    blank: () => ({ diagnosis_short: "" }), itemName: () => workstationCopy.diagnosis,
    renderItem: () => null, emptyText: t("planNothingYet", "Nothing recorded yet."),
    saveError: typeof failure === "string" ? failure : failure ? <RefusalText refusal={failure} showDiagnostics={false} /> : null,
    save: (rows, _change, sentenceLanguages, onWrongScript) => commitPlan((draft) => {
      if (!isDict(rows[0])) throw new Error("diagnosis");
      draft.plan_metadata = { ...(isDict(draft.plan_metadata) ? draft.plan_metadata : {}), diagnosis_short: rows[0].diagnosis_short };
    }, undefined, sentenceLanguages, undefined, onWrongScript),
  });
  /* A plan with no phases has no programme length to state. */
  const durationValue = !phases.length
    ? ""
    : text(meta.total_duration_weeks)
      ? countedText(lang, c.weeksShort, text(meta.total_duration_weeks))
      : text(meta.total_duration_days)
        ? countedText(lang, c.daysShort, text(meta.total_duration_days))
        : statedDays > 0
          ? countedText(lang, c.daysShort, statedDays)
          : "";

  /* WHERE EACH FINDING AND EACH EVIDENCE GAP IS DRAWN (web r9, the meter is
     tab-aware per row): a decision's findings and gaps in its record on the
     review tab; a record note (and an editable note with no place) as a line
     of Evidence notes on the review tab; an editable note at its place in the
     plan (measured where its mark is mounted); the programme-length note on
     the head's duration (every tab); a gap no decision carries on Monitoring
     & safety. A row whose home is not in view is folded, never lost. */
  const rowHomes = useMemo(() => {
    const homes = new Map<string, PlanReadingHome | "all" | "placed">();
    for (const task of review?.decision_queue ?? []) for (const id of task.finding_ids) homes.set(id, "attention");
    for (const task of review?.notes ?? []) {
      let home: PlanReadingHome | "all" | "placed" = "attention";
      if (task.gate === "editable_field" && task.kind === "timeline") home = durationValue ? "all" : "attention";
      else if (task.gate === "editable_field" && notePlaced(task)) home = "placed";
      for (const id of task.finding_ids) if (!homes.has(id)) homes.set(id, home);
    }
    const rows: Array<{ path: string; id: string; home: PlanReadingHome | "all" | "placed" }> = [];
    list(result.findings).forEach((row, index) => {
      const id = isDict(row) ? text(row.finding_id) : "";
      rows.push({ path: `findings.${index}`, id, home: homes.get(id) ?? "attention" });
    });
    list(result.evidence_gaps).forEach((row, index) => {
      const id = isDict(row) ? text(row.finding_id) : "";
      rows.push({ path: `evidence_gaps.${index}`, id, home: "attention" });
    });
    return rows;
  }, [review, result, notePlaced, durationValue]);

  useEffect(() => {
    const root = document.querySelector<HTMLElement>('[data-testid="plan-workspace"]');
    if (!root) return;
    let timer = 0;
    let reported = "";
    const state = () => {
      timer = 0;
      /* Plan fields whose tab or section is not mounted (UI-R4: only the tab
         in view is mounted, a closed section's body is not). */
      const mounted = new Set([...root.querySelectorAll<HTMLElement>("[data-section-body]")].filter((body) => body.childElementCount > 0).map((body) => body.getAttribute("data-section-body") ?? ""));
      /* The findings an editable note's mark carries where it is mounted. */
      const placedIds = new Set([...root.querySelectorAll<HTMLElement>("[data-field-note-body][data-finding-ids]")].flatMap((node) => (node.getAttribute("data-finding-ids") ?? "").split(" ").filter(Boolean)));
      const activeTabs = new Set([...root.querySelectorAll<HTMLElement>("[data-plan-reading-group]")].filter((panel) => !panel.closest("details:not([open])")).map((panel) => panel.getAttribute("data-plan-reading-group") || ""));
      const folded = [
        ...Object.entries(FIELD_HOME).filter(([, [home, section]]) => !activeTabs.has(home) || (section !== null && !mounted.has(section))).map(([field]) => field),
        ...Object.entries(PLAN_DOCUMENT_LOCATIONS).filter(([, location]) => location.disclosure && !root.querySelector<HTMLDetailsElement>(`#${location.disclosure}`)?.open).map(([field]) => field),
        /* A phase not in view on the Rehabilitation tab (its card selects it). */
        ...list(result.phases).map((_, index) => `phases.${index}`).filter((path) => !root.querySelector(`[data-phase-index="${path.split(".")[1]}"]`)),
        /* An exercise whose guidance is not opened (UI-R3: it opens under the row). */
        ...[...root.querySelectorAll<HTMLElement>("[data-exercise-path]:not([data-exercise-open])")].map((row) => row.getAttribute("data-exercise-path") ?? ""),
        /* A finding or gap drawn on a tab not in view, or at a place in the plan that is not mounted. */
        ...rowHomes.filter((row) => {
          if (row.home === "all") return false;
          if (row.home === "placed") return !placedIds.has(row.id);
          return !activeTabs.has(row.home);
        }).map((row) => row.path),
      ];
      /* LANG-2: a plan not ready in its requested language draws no body by
         design (its English master is internal): every field is folded, said. */
      const condition = conditionMeter.measure(root.textContent ?? "", wordedPaths, root.getAttribute("data-plan-presentation-state") === "not-ready" ? [...PLAN_RENDERED_FIELDS] : folded);
      /* A media question is one record of its group: the group's head states
         the kind, severity and blocking once for all of them. */
      const renderedTasks = new Map([...root.querySelectorAll<HTMLElement>('[data-review-task]')].map(row => [row.getAttribute('data-review-task') ?? '', `${row.closest('[data-review-media-group]')?.querySelector('[data-review-media-head]')?.textContent ?? ''} ${row.textContent ?? ''}`]));
      const reviewCondition = review ? measureReviewCondition(review, lang, renderedTasks, activeTabs.has("attention")) : null;
      root.setAttribute('data-review-condition', JSON.stringify(reviewCondition));
      root.setAttribute('data-review-lost', String(reviewCondition?.lost.length ?? 0));
      root.setAttribute('data-plan-unrecognized-fields', String(unrecognizedPlanFields));
      const statement = JSON.stringify(condition);
      if (root.getAttribute("data-plan-condition") !== statement) root.setAttribute("data-plan-condition", statement);
      /* Which tab this statement measured: a reader waits for its own tab (a stale statement read as clean). */
      root.setAttribute("data-plan-measured-tab", [...activeTabs].join(" "));
      root.setAttribute("data-plan-lost", String(condition.lost.length));
      const lostPaths = condition.lost.map((loss) => loss.path).join(",");
      if (lostPaths && lostPaths !== reported) console.warn(`[plan-condition] plan fields not on screen (${condition.lost.length}): ${lostPaths}`);
      reported = lostPaths;
    };
    const schedule = () => {
      if (timer) window.clearTimeout(timer);
      timer = window.setTimeout(state, PLAN_CONDITION_SETTLE_MS);
    };
    state();
    const observer = new MutationObserver(schedule);
    observer.observe(root, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ["open"] });
    return () => { observer.disconnect(); if (timer) window.clearTimeout(timer); };
  }, [conditionMeter, wordedPaths, review, lang, unrecognizedPlanFields, rowHomes, result.phases]);
  /* A zero is not a figure worth a tile: the record says so in one muted line. */
  const zeroMeds = Array.isArray(result.medication_schedule) && !meds.length;
  const zeroInteractions = Array.isArray(result.drug_interactions) && !interactions.length;
  /* An empty interaction list is not an interaction check (PL-6): said so. */
  /* No generated plan (a fail-closed draft: abstention reason, no phases) has
     no medication schedule to call empty: only the abstention is said. */
  const zeroNote = noPlanGenerated ? "" : zeroMeds && zeroInteractions
    ? t("planZeroMedsInteractionsNotChecked", "This plan has no medication schedule and lists no drug interactions. No interaction check was performed: check the patient's medicines against an interaction reference.")
    : zeroMeds
      ? t("planZeroMeds", "This plan has no medication schedule.")
      : zeroInteractions
        ? t("planDdiNotChecked", "No drug interactions are listed in this plan.")
        : "";
  /* Doses across the day, from the schedule's own HH:MM times. */
  const dosePoints = (() => {
    const byMinute = new Map<number, number>();
    for (const med of meds) {
      for (const value of list(med.dose_times).map(text)) {
        const minutes = minutesOfDay(value);
        if (minutes !== null) byMinute.set(minutes, (byMinute.get(minutes) ?? 0) + 1);
      }
    }
    return [...byMinute.entries()].sort((a, b) => a[0] - b[0]).map(([minutes, count]) => ({ minutes, label: clockLabel(minutes), count }));
  })();
  const doseTotal = dosePoints.reduce((sum, point) => sum + point.count, 0);
  const dosePeak = dosePoints.reduce<HourCount | null>((best, point) => (!best || point.count > best.count ? point : best), null);

  const sectionTitle = (id: string) => SECTION_TITLES[id] ?? id;
  const checklistOpen = !approvedRecord;
  /* What a save announces once the server has numbered it (audit 3). */
  const [savedNote, setSavedNote] = useState("");
  const lastRevision = useRef(revision);
  useEffect(() => {
    if (typeof revision === "number" && lastRevision.current !== undefined && revision > (lastRevision.current ?? -1)) {
      setSavedNote(fill(t("planSavedRevision", "Saved, revision {n}"), { n: revision }));
    }
    lastRevision.current = revision;
  }, [revision, t]);

  const section = (
    id: string,
    children: ReactNode,
    extra: { tools?: ReactNode; count?: ReactNode; badges?: ReactNode; tone?: "danger"; collapsible?: boolean } = {},
  ) => (
    <PlanSection
      badges={extra.badges}
      count={extra.count ?? sectionCount(id)}
      icon={SECTION_ICONS[id] ?? "file-list-3-line"}
      id={id}
      key={id}
      onToggle={extra.collapsible === false ? undefined : (next) => toggle(id, next)}
      open={extra.collapsible === false ? true : isOpen(id)}
      level={primaryPlanSection(id) !== id ? 3 : 2}
      title={sectionTitle(id)}
      tone={extra.tone}
      tools={extra.tools}
    >
      {children}
    </PlanSection>
  );

  /* THE START DATE: edited inside its review task when the server asks for
     it (UI-R1: the record and its control in one place), otherwise here. */
  const startDateTask = review?.decision_queue.find((task) => task.kind === "start_date") ?? null;
  const startDateEditor = (task: ReviewDecisionItem | null = null) => (
    <div className="grid gap-2" data-start-date-editor="">
      {task ? <label className="text-label-xs text-muted-foreground" htmlFor="plan-start-date">{t("planStartDate", "Start date")}</label> : null}
      {editable ? (
        <span className="flex flex-wrap items-center gap-2">
          <span className="hidden tabular-nums print:inline">{savedStartDate || t("planUnscheduled", "Not scheduled")}</span>
          {/* The kit's date picker, not the browser's: its placeholder and
              calendar are in the interface language (R10). */}
          <DatePicker
            className="w-48"
            disabled={busy}
            id="plan-start-date"
            onValueChange={(value) => setStartDateEdit({ base: savedStartDate, value })}
            value={draftStartDate}
          />
          <Button
            disabled={busy || !draftStartDate || draftStartDate === text(meta.start_date)}
            onClick={() =>
              void commitPlan((next) => {
                if (!isDict(next.plan_metadata)) throw new Error("plan_metadata");
                next.plan_metadata.start_date = draftStartDate;
              })
            }
            size="sm"
            type="button"
            variant="secondary"
          >
            {t("planSaveStartDate", "Save start date")}
          </Button>
        </span>
      ) : (
        <span className="tabular-nums">{dayLabel(text(meta.start_date) || startDateDefault) || t("planUnscheduled", "Not scheduled")}</span>
      )}
      {!text(meta.start_date) && startDateDefault ? (
        /* v2 PL-8: the server states the date an undated plan takes (its
           approval date) and applies it at approval; a date the doctor
           saves replaces it. */
        <span className="text-paragraph-sm text-muted-foreground" data-start-date-default={startDateDefault} role="status">
          {fill(t("planStartDateDefault", "Not set: the plan starts on its approval date ({date}) unless you save another date."), { date: dayLabel(startDateDefault) })}
        </span>
      ) : editable && task?.blocks_approval ? (
        <span className="text-paragraph-sm text-warning-soft-foreground" role="status">
          {t("planStartDateRequired", "Set and save a start date before approving this unscheduled draft.")}
        </span>
      ) : null}
    </div>
  );

  const overviewCells: Array<(extra: string) => ReactNode> = [
    /* The verdict's reason only: the head states the verdict itself. */
    ...(verdictTile && escalationReasons[0] && !text(meta.abstention_reason ?? result.abstention_reason)
      ? [(extra: string) => (
          <Fact className={extra} data-plan-verdict-reason="" interfaceText key="verdict" label={workstationCopy.attention}>
            {escalationReasons[0]}
          </Fact>
        )]
      : []),
    /* The duration is stated once, in the head's figures. */
    ...(!durationValue && phases.length && (text(meta.total_duration_weeks) || text(meta.total_duration_days))
      ? [
          (extra: string) => (
            <Fact className={extra} interfaceText key="duration" label={t("planTotalDuration", "Total duration")}>
              <span className="tabular-nums">
                {[
                  text(meta.total_duration_weeks) ? counted(t, lang, "planUnitWeeks", text(meta.total_duration_weeks)) : "",
                  text(meta.total_duration_days) ? counted(t, lang, "planUnitDays", text(meta.total_duration_days)) : "",
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            </Fact>
          ),
        ]
      : []),
    (extra) => (
      <div className={cn("grid min-w-0 content-start gap-1 bg-surface-1 px-4 py-3", extra)} data-start-date="" key="start">
        <dt className="text-label-xs text-muted-foreground">
          {editable && !startDateTask ? <label htmlFor="plan-start-date">{t("planStartDate", "Start date")}</label> : t("planStartDate", "Start date")}
        </dt>
        <dd className="m-0 grid gap-2 text-paragraph-sm text-foreground">
          {editable && !startDateTask ? startDateEditor() : (
            <>
              <span className="tabular-nums">{dayLabel(text(meta.start_date) || startDateDefault) || t("planUnscheduled", "Not scheduled")}</span>
              {/* Read-only too: the served default is a statement about the plan (v2 PL-8). */}
              {!text(meta.start_date) && startDateDefault && !startDateTask ? (
                <span className="text-paragraph-sm text-muted-foreground" data-start-date-default={startDateDefault} role="status">
                  {fill(t("planStartDateDefault", "Not set: the plan starts on its approval date ({date}) unless you save another date."), { date: dayLabel(startDateDefault) })}
                </span>
              ) : null}
            </>
          )}
        </dd>
      </div>
    ),
    ...(text(meta.post_discharge_note)
      ? [
          (extra: string) => (
            <Fact className={extra} held={heldAt("plan_metadata.post_discharge_note")} key="discharge" label={c.factAfterDischarge}>
              {text(meta.post_discharge_note)}
            </Fact>
          ),
        ]
      : []),
    /* Drawn only when the record states a lighter day (owner rule 2026-10-17: no
       "Not stated" line for a field the record does not hold; Astra OR-1). */
    ...(text(meta.reward_day) ? [(extra: string) => (
      <Fact
        className={extra}
        held={heldAt("plan_metadata.reward_day")}
        data-recorded-field="plan_metadata.reward_day"
        data-recorded-state="recorded"
        key="reward"
        label={t("planRewardDay", "Lighter day")}
      >
        {text(meta.reward_day)}
      </Fact>
    )] : []),
    /* Zero is not a cap: the field means "no cap stated" when it is 0. */
    ...(text(meta.post_discharge_cap_weeks) && Number(text(meta.post_discharge_cap_weeks)) > 0
      ? [
          (extra: string) => (
            <Fact className={extra} interfaceText key="cap" label={t("planPostDischargeCapLabel", "Post-discharge cap")}>
              {counted(t, lang, "planPostDischargeCap", text(meta.post_discharge_cap_weeks))}
            </Fact>
          ),
        ]
      : []),
  ];


  const phaseCountText = (index: number) => counted(t, lang, "planExerciseCountLower", list(phases[index]?.exercises).length);
  /* The phase cards: the phases' own numbers, weeks and names, each a way into
     its prescription. The same cards select the phase on the Rehabilitation tab. */
  const phaseCards = (selected: number | "all", onPick: (index: number) => void, withCounts: boolean) => (
    <ol className="m-0 grid list-none gap-2 p-0 [grid-template-columns:repeat(auto-fit,minmax(min(100%,12.5rem),1fr))]" data-plan-phase-cards="">
      {phases.map((phase, index) => (
        <li className="min-w-0" key={index}>
          <button
            aria-current={selected === index ? "step" : undefined}
            className={cn("grid h-full w-full min-w-0 content-start gap-1 rounded-[10px] px-3 py-2.5 text-left ring-1 ring-inset transition-colors duration-200 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring", selected === index ? "bg-[color-mix(in_oklab,var(--color-primary)_7%,var(--color-surface-1))] ring-primary" : "bg-surface-1 ring-line hover:bg-weak")}
            data-phase-card={index}
            onClick={() => onPick(index)}
            type="button"
          >
            <span className="flex min-w-0 items-center gap-2 text-label-xs text-muted-foreground">
              <span className="grid size-6 shrink-0 place-content-center rounded-md tabular-nums" data-phase-step={Math.min(index + 1, 4)}>{text(phase.phase_number) || index + 1}</span>
              {/* The plan's own duration words when they state the weeks (each fact
                  in the plan's words, measured like any field); a derived label otherwise. */}
              <span className="min-w-0 truncate">{statedRanges[index] && text(phase.duration) ? <Clin held={heldAt(`phases.${index}.duration`)}>{text(phase.duration)}</Clin> : phaseWeeks(index) ? spans ? phaseWeeks(index) : <Clin>{phaseWeeks(index)}</Clin> : null}</span>
            </span>
            <span className="text-label-sm text-foreground [overflow-wrap:anywhere]" id={withCounts ? undefined : `plan-phase-card-name-${index}`}>{text(phase.phase_name) ? <Clin held={heldAt(`phases.${index}.phase_name`)}>{text(phase.phase_name)}</Clin> : phaseLabel(phase, index)}</span>
            {withCounts ? <span className="text-paragraph-xs text-muted-foreground">{phaseCountText(index)}</span> : null}
          </button>
        </li>
      ))}
    </ol>
  );

  /* WHOSE PLAN (UI-R6): the patient record's identity, never the model's
     plan_metadata (which wrote "Not provided" on 4/4 staging plans). */
  const patientDisplayName = patientName?.trim() || fill(workstationCopy.patientRecord, { id: String(patientId ?? "—") });
  const patientIdentity = typeof patientId === "number" ? (
    <a className="inline-flex min-h-8 items-center gap-1 font-medium text-foreground underline-offset-4 hover:underline" data-plan-patient="" data-plan-patient-source={patientName?.trim() ? "record" : "record-id"} href={`/dashboard/patient-chart?patient_id=${patientId}`} translate="no">
      <RiIcon className="text-sm text-soft-foreground" name="user-heart-line" />
      {patientDisplayName}
    </a>
  ) : null;

  /* ---------------------------------------------------------- sections -- */
  const sectionNodes: ReactElement<{ id: string; children: ReactNode }>[] = [];
  const planLimitations = (<>
{unplacedOmissions.length || uncertainty.length || originalTerms.length ? (
          <div className="grid gap-2 rounded-[10px] px-3.5 py-3 ring-1 ring-line ring-inset" data-plan-not-covered="">
            {unplacedOmissions.length ? (
              <div className="grid gap-1">
                <h3 className="m-0 text-label-sm text-foreground">
                  {t("planOmittedTitle", "Not covered by this plan")} <span className="text-muted-foreground tabular-nums">{unplacedOmissions.length}</span>
                </h3>
                <ul className="m-0 grid list-none gap-1.5 p-0">
                  {unplacedOmissions.map((row) => (
                    <li className="grid gap-0.5 text-paragraph-sm" data-omitted-section="" key={`${row.section}-${row.index}`}>
                      <span className="font-medium text-foreground">
                        <Clin held={heldAt(`omitted_sections.${row.index}.section`)}>{row.section}</Clin>
                      </span>
                      {row.reason ? (
                        <span className="text-muted-foreground">
                          <Clin held={heldAt(`omitted_sections.${row.index}.reason`)}>{row.reason}</Clin>
                        </span>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {uncertainty.length ? (
              <details className="group/unc text-paragraph-sm" data-plan-uncertainty="" id="plan-uncertainty">
                <summary data-disclosure-toggle="" className="inline-flex min-h-8 cursor-pointer list-none items-center gap-1 text-label-sm text-foreground [&::-webkit-details-marker]:hidden">
                  <RiIcon className="text-base transition-transform group-open/unc:rotate-90" name="arrow-right-s-line" />
                  {t("planUncertaintyTitle", "What remains uncertain")} <span className="text-muted-foreground tabular-nums">{uncertainty.length}</span>
                </summary>
                <ul className="m-0 mt-1 grid list-disc gap-1 pl-5 marker:text-soft-foreground">
                  {uncertainty.map((line, index) => (
                    <li key={index}>
                      <Clin held={heldAt(`uncertainty.${uncertaintyIndices[index]}`)}>{line}</Clin>
                    </li>
                  ))}
                </ul>
              </details>
            ) : null}
            {/* THE TERMS KEPT IN THEIR ORIGINAL FORM. The server's language
                check accepts exactly these words on the author's declaration
                and checks only their shape (backend language_check.py
                _without_declared_proper_names), so whether each is a published
                name or a phrase left untranslated is the doctor's to see: fail
                closed, and measured like any rendered field
                (plan-rendered-fields.json). Each term is in its own language,
                not the plan's: lang="" says unknown, as for a source excerpt. */}
            {originalTerms.length ? (
              <div className="grid gap-1 text-paragraph-sm" data-plan-original-terms="">
                <h3 className="m-0 text-label-sm text-foreground">
                  {t("planOriginalTermsLabel", "Terms kept in their original form")}
                </h3>
                <ul className="m-0 grid list-disc gap-1 pl-5 marker:text-soft-foreground">
                  {originalTerms.map((term, index) => (
                    <li key={index}>
                      <span data-clinical-text="" lang="">
                        {term}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        ) : null}
  </>);

  if (planScaffold) sectionNodes.push(
    section(
      "overview",
      <>
        <dl className="plan-overview-facts" data-plan-facts="">
          {overviewCells.map((render) => render(""))}
        </dl>
        {/* WHAT THE PLAN DID NOT COVER, AND WHY (zero silent field loss). The
            generator states each deferred section with its reason and what
            remains uncertain; without these an empty section read as "nothing
            needed" (staging 30 Sep: 6 of 6 fresh plans carried 3-5 deferred
            sections, none shown). */}

      </>,
    ),
  );

  if (contextFacts.length) sectionNodes.push(section("context", <ClinicalContext facts={contextFacts} />));

  if (goalsList.length || planScaffold) sectionNodes.push(
    section(
      "goals",
      <>
        {goalsEditor.body}

      </>,
      { tools: goalsEditor.toolbar },
    ),
  );

  if (phases.length || (doctorDraft && scaffoldEditable)) {
    sectionNodes.push(
      section(
        "phases",
        <>
          {phaseActions.body}
          {/* THE PHASE CARDS ARE THE PHASE NAVIGATION (UI-R5): one phase's
              prescription at a time, or every phase. */}
          {phases.length > 1 ? (
            <div className="grid grid-cols-[minmax(0,1fr)_auto] items-stretch gap-3" data-phase-selector="">
              {phaseCards(phaseView, setPhaseView, false)}
              <button aria-pressed={phaseView === "all"} className={cn("min-h-9 rounded-[10px] px-3 text-label-sm ring-1 ring-inset", phaseView === "all" ? "text-primary ring-primary" : "text-primary ring-line hover:bg-weak")} data-phase-all="" onClick={() => setPhaseView(phaseView === "all" ? 0 : "all")} type="button">
                {workstationCopy.allPhases}
              </button>
            </div>
          ) : null}
          <ol className="m-0 grid list-none gap-5 p-0" data-phase-list="">
            {phases.map((phase, phaseIndex) => {
              if (phases.length > 1 && phaseView !== "all" && phaseView !== phaseIndex && !printing) return null;
              /* With one phase in view its card names it: the heading is kept
                 for the outline, not drawn a second time. */
              const namedByCard = phases.length > 1 && phaseView !== "all" && !printing;
              const exercises = list(phase.exercises).filter(isDict);
              const goal = text(phase.goal);
              const entry = text(phase.entry_criteria);
              const progression = text(phase.progression_criteria);
              /* WHEN TO STEP BACK: read by phase_progression.py to hold or move a
                 patient down a phase, so the plan that says it is approved on a
                 screen that says it. */
              const regression = text(phase.regression_criteria);
              const rows = orderedExercises(exercises);
              const visibleRows = rows.filter(({ exercise, index }) => exerciseFilter === "all" || rowNeedsAttention(exercise, `phases.${phaseIndex}.exercises.${index}`));
              /* THE WEEK CHIP, ONCE (R9). The plan's own duration text already
                 states the week range in the plan's language when it parses as
                 one; only a duration the screen had to derive is worded here,
                 with the plan's prose beside it when that says more (dates). */
              const duration = text(phase.duration);
              const weekChip = statedRanges[phaseIndex] && duration ? <Clin held={heldAt(`phases.${phaseIndex}.duration`)}>{duration}</Clin> : phaseWeeks(phaseIndex) ? (
                <>
                  {spans ? phaseWeeks(phaseIndex) : <Clin>{phaseWeeks(phaseIndex)}</Clin>}
                  {spans && duration && duration !== phaseWeeks(phaseIndex) && !/^\s*\d+\s*$/.test(duration) ? (
                    <>
                      {" · "}
                      <Clin held={heldAt(`phases.${phaseIndex}.duration`)}>{duration}</Clin>
                    </>
                  ) : null}
                </>
              ) : null;
              return (
                <li
                  aria-labelledby={namedByCard ? `plan-phase-card-name-${phaseIndex}` : undefined}
                  className={cn(SECTION_SCROLL_MARGIN, "grid min-w-0 gap-3 outline-none")}
                  data-phase-index={phaseIndex}
                  id={`plan-phase-${phaseIndex}`}
                  key={text(phase.phase_name) + phaseIndex}
                >
                    {namedByCard ? null : (
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <h3 className="m-0 text-label-md! text-foreground" data-phase-name="">
                        <Clin held={heldAt(`phases.${phaseIndex}.phase_name`)}>{text(phase.phase_name)}</Clin>
                      </h3>
                      <span className="flex flex-wrap gap-1.5">
                        {weekChip ? (
                          <Tag data-phase-duration="" icon="calendar-2-line">
                            {weekChip}
                          </Tag>
                        ) : null}
                        <Tag icon="run-line">{counted(t, lang, "planExerciseCountLower", exercises.length)}</Tag>
                      </span>
                    </div>
                    )}
                    {goal ? (
                      <p className="m-0 text-paragraph-sm text-foreground">
                        <b className="font-medium">{t("planPhaseGoal", "Goal")}:</b> <Clin held={heldAt(`phases.${phaseIndex}.goal`)}>{goal}</Clin>
                      </p>
                    ) : null}
                    {entry || progression || regression ? <details className="rounded-lg border border-line px-3 py-2" data-phase-criteria="">
                      <summary className="cursor-pointer text-label-sm text-muted-foreground">{workstationCopy.criteria}{fieldNotes.get(`phases.${phaseIndex}`) ? <span className="ml-1 inline-flex align-[-2px] text-warning-soft-foreground" data-plan-field-marker="note"><RiIcon className="text-sm" label={tasksCopy.noteMarker} name="sticky-note-line" /></span> : null}</summary>
                      <div className="grid gap-2 pt-3">
                    {fieldNotes.get(`phases.${phaseIndex}`) ? <FieldNoteList notes={fieldNotes.get(`phases.${phaseIndex}`)!} /> : null}
                    {entry ? (
                      <Callout data-phase-criterion="entry" label={t("planPhaseEntry", "Entry criteria")} tone="primary">
                        <Clin held={heldAt(`phases.${phaseIndex}.entry_criteria`)}>{entry}</Clin>
                      </Callout>
                    ) : null}
                    {progression ? (
                      <Callout data-phase-criterion="progression" label={t("planPhaseProgress", "Progression criteria")} tone="success">
                        <Clin held={heldAt(`phases.${phaseIndex}.progression_criteria`)}>{progression}</Clin>
                      </Callout>
                    ) : null}
                    {regression ? (
                      <Callout data-phase-criterion="regression" label={t("planPhaseRegress", "Step back or hold if")} tone="warning">
                        <Clin held={heldAt(`phases.${phaseIndex}.regression_criteria`)}>{regression}</Clin>
                      </Callout>
                    ) : null}
                      </div>
                    </details> : null}
                    {exercises.length ? (
                      /* A prescription is tabular: dose, frequency and guidance line
                         up so exercises can be compared, and the header row stays in
                         view while the rows scroll. Below the five-column width each
                         row is a card. */
                      <div className="min-w-0" id={phaseIndex === 0 ? "plan-exercises" : undefined}>
                        {/* The table is the prescription line's grid, so its head cells
                            stay pinned under the strip for the whole table while the
                            rows scroll (rows keep the same template; the head's inset
                            equals the rows' padding, so columns align exactly). */}
                        <table className={cn("block w-full @2xl:grid @2xl:gap-x-4 @2xl:gap-y-1 @2xl:px-3.5", PRESCRIPTION_GRID)} data-exercise-table="">
                          <thead className="hidden @2xl:contents" data-exercise-head="">
                            <tr className="contents">
                              {[
                                t("planColExercise", "Exercise"),
                                t("planColDosage", "Dosage"),
                                t("planColFrequency", "Frequency"),
                                t("planExAssistance", "Assistance"),
                                t("planColVideo", "Video"),
                                "",
                              ].map((label, column) => (
                                /* OPAQUE ACROSS THE WHOLE ROW. Each pinned cell paints only its
                                   own box; the grid's 1rem column gap and the table's 0.875rem
                                   inset stayed transparent, so the rows scrolling beneath showed
                                   through between the labels (LIVE, preview 2026-10-09: "ге|Дозировка").
                                   Each cell reaches half a gap to either side (the outer cells
                                   the full inset) with equal padding, so labels keep their x. */
                                <th className="sticky top-[var(--plan-strip-h,3.5rem)] z-[var(--uz-z-raised)] -mx-2 bg-surface-1 px-2 py-1.5 text-left text-label-xs font-medium text-muted-foreground first:-ml-3.5 first:pl-3.5 last:-mr-3.5 last:pr-3.5" data-exercise-col="" key={column} scope="col">
                                  {label || <span className="sr-only">{t("planPhaseActions", "Manage phases and exercises")}</span>}
                                </th>
                              ))}
                            </tr>
                          </thead>
                          <tbody className="grid gap-2 @2xl:col-span-6 @2xl:-mx-3.5">
                            {rows.map(({ exercise, index: exerciseIndex }) => {
                              const path = `phases.${phaseIndex}.exercises.${exerciseIndex}`;
                              /* A row being edited is never filtered away: its open editor
                                 holds approval back, and a hidden one would hold it back with
                                 nothing on screen saying why. */
                              const shown = visibleRows.some((row) => row.index === exerciseIndex) || openEditors.has(path);
                              const handlers = rowHandlers(phaseIndex, exerciseIndex);
                              return (
                                <ExerciseRow
                                  registryNotRecorded={registrySafety.get(path)?.fields}
                                  notes={fieldNotes.get(path)}
                                  continuation={continuations.get(path)}
                                  adjustments={clampMap.get(`${phaseIndex}:${exerciseIndex}`)}
                                  busy={busy}
                                  draft={exerciseDrafts.get(path)}
                                  evidenceUnverified={unverifiedExercises.has(path)}
                                  evidenceReviewContext={unverifiedExercises.get(path)}
                                  exercise={exercise}
                                  heldFields={heldPaths}
                                  review={review?.exercises.find((item) => item.path === path)}
                                  videoReviewCandidate={previewCandidates.get(path) ?? ""}
                                  hidden={!shown}
                                  key={`${path}:${registryIds.get(path) ?? `ai:${text(exercise.name)}`}`}
                                  mediaScope={mediaScopeFor(path)}
                                  number={exerciseIndex + 1}
                                  approved={approvedRecord}
                                  onDelete={editable ? handlers.remove : undefined}
                                  onEditDose={editable ? handlers.editDose : undefined}
                                  onEditingChange={editorChanged}
                                  onMove={editable && exerciseOrder === "plan" ? handlers.move(exerciseIndex > 0, exerciseIndex < exercises.length - 1) : undefined}
                                  onRemoveVideo={editable && text(exercise.video_url) ? handlers.removeVideo : undefined}
                                  onVideoConfirmed={handlers.videoConfirmed}
                                  path={path}
                                  printing={printing}
                                />
                              );
                            })}
                          </tbody>
                        </table>
                        {!visibleRows.length ? <p className="m-0 px-3 py-3 text-paragraph-sm text-muted-foreground">{t("planExFilterNone", "No exercise in this phase needs attention.")}</p> : null}
                      </div>
                    ) : null}
                </li>
              );
            })}
          </ol>
        </>,
        {
          tools: (
            <>
          {/* The doctor's lens on the prescription tables: every exercise or
              only those still asking something; plan order or another.
              Neither changes the plan. */}
          <div className="flex flex-wrap items-center gap-2" data-exercise-tools="">
            <div data-exercise-filter="">
              <SegmentedControl
                label={c.exerciseFilter}
                name="plan-exercise-filter"
                onChange={(value) => setExerciseFilter(value)}
                options={[
                  { value: "all", label: t("planExFilterAll", "All exercises") },
                  { value: "attention", label: fill(t("planExFilterAttention", "Needs attention · {n}"), { n: attentionRows }) },
                ]}
                size="sm"
                value={exerciseFilter}
              />
            </div>
            <div className="flex items-center gap-2">
              <span className="text-label-sm text-muted-foreground" id="plan-exercise-order">
                {t("planExSortLabel", "Order")}
              </span>
              <Select
                aria-labelledby="plan-exercise-order"
                className="w-48"
                onValueChange={(value) => setExerciseOrder(value as "plan" | "name" | "days")}
                options={[
                  { value: "plan", label: t("planExSortPlan", "Plan order") },
                  { value: "name", label: t("planExSortName", "Name A–Z") },
                  { value: "days", label: t("planExSortDays", "Days per week") },
                ]}
                size="sm"
                value={exerciseOrder}
              />
            </div>
          </div>
              {phaseActions.toolbar}
            </>
          ),
        },
      ),
    );
  }

  if (meds.length || unscheduledMeds.length || medsOmissions.length || interactions.length || scaffoldEditable) {
    sectionNodes.push(
      section(
        "meds",
        <>
          {unscheduledMeds.length && unscheduled.scheduled ? (
            /* A SCHEDULED PLAN IS STILL COMPARED WITH THE CASE (FE-1). Nothing
               links a schedule entry to the case fact it came from, so the
               screen cannot say which named medicine is missing; it lists every
               medicine the case names, for the doctor to compare. */
            <Alert data-med-compare="" role="note" size="large" status="warning" title={t("planMedCompareTitle", "Medicines the case names")} variant="lighter">
              <div className="grid gap-1">
                {/* The record's medicines under a factual title; no advisory sentence (Astra S-6d). */}
                <ul className="m-0 grid list-none gap-1 p-0">
                  {unscheduled.recorded.map((name, index) => (
                    <li key={`r${index}`}>
                      <Clin>{name}</Clin>
                    </li>
                  ))}
                  {unscheduled.assessed.map((quote, index) => (
                    <li key={`a${index}`}>
                      <q lang="">{quote}</q>
                    </li>
                  ))}
                </ul>
              </div>
            </Alert>
          ) : unscheduledMeds.length ? (
            <Alert data-med-missing="" role="note" size="large" status="warning" title={t("planMedMissingTitle", "Prescription details needed")} variant="lighter">
              {unscheduled.recorded.length ? (
                <p className="m-0" data-med-missing-recorded="">
                  {fill(
                    t("planMedMissingBody", "The case names {drugs}, but no dose, route or administration time was recorded, so no adherence task was created. Add the prescription to schedule these."),
                    { drugs: unscheduled.recorded.join(", ") },
                  )}
                </p>
              ) : null}
              {/* The case assessment's reading, not a record: said as such,
                  with the doctor's own words, never the assessment's paraphrase. */}
              {unscheduled.assessed.length ? (
                <div className={cn("grid gap-1", unscheduled.recorded.length ? "mt-2" : null)} data-med-missing-assessed="">
                  <p className="m-0">
                    {t("planMedMissingAssessed", "The case assessment read these words from the text you submitted as a medicine. That reading has not been independently verified, and this plan schedules no medicine, so no adherence task was created. Check the patient's record and add the prescription to schedule it.")}
                  </p>
                  <ul className="m-0 grid list-none gap-1 p-0">
                    {unscheduled.assessed.map((quote, index) => (
                      <li key={index}>
                        <q lang="">{quote}</q>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : null}
            </Alert>
          ) : null}
          {dosePoints.length ? (
            <div className="grid gap-3" data-doses="">
              <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
                <h3 className="m-0 text-label-sm text-foreground">{c.dosesTitle}</h3>
                {dosePeak ? <p className="m-0 text-paragraph-xs text-muted-foreground">{countedText(lang, c.dosesSummary, doseTotal, { peak: dosePeak.count, time: dosePeak.label })}</p> : null}
              </div>
              <DoseDayChart label={`${c.dosesChartLabel}: ${dosePoints.map((point) => `${point.label} ${point.count}`).join(", ")}`} peakMinutes={dosePeak?.minutes ?? null} points={dosePoints} />
            </div>
          ) : null}
          {/* The schedule editor (and its "no medicines are recorded for this plan"
              line) describes a plan: drawn for a record that holds one, or once
              the doctor writes one; the case's own medicines above stay. */}
          {medsOmissions.length ? (
            <div className="grid gap-2" data-omission-placed="medication_schedule">
              <h3 className="m-0 text-label-sm text-foreground">{t("planMedOmissionNote", "The plan's note on the medicines")}</h3>
              {medsOmissions.map((row) => (
                <div className="flex min-h-12 flex-wrap items-center gap-x-3 gap-y-2 rounded-[10px] bg-weak/60 px-4 py-2.5" data-omitted-section="" key={row.index}>
                  <RiIcon className="text-lg text-soft-foreground" name="capsule-line" />
                  <span className="grid min-w-[12rem] flex-1 gap-0.5 text-paragraph-sm">
                    {row.section ? <span className="font-medium text-foreground"><Clin held={heldAt(`omitted_sections.${row.index}.section`)}>{row.section}</Clin></span> : null}
                    {row.reason ? <span className="text-muted-foreground"><Clin held={heldAt(`omitted_sections.${row.index}.reason`)}>{row.reason}</Clin></span> : null}
                  </span>
                </div>
              ))}
            </div>
          ) : null}
          {meds.length || planScaffold ? medsEditor.body : null}
        </>,
        { tools: meds.length || planScaffold ? medsEditor.toolbar : undefined },
      ),
    );
  }

  if (interactions.length || scaffoldEditable) {
    sectionNodes.push(
      section("interactions", interactionsEditor.body, {
        tools: interactionsEditor.toolbar,
        collapsible: false,
        tone: interactions.some((row) => interactionSeverity(row) === "critical") ? "danger" : undefined,
      }),
    );
  }

  if (assessments.length) {
    sectionNodes.push(
      section(
        "assessments",
        <ul className="m-0 grid list-none auto-rows-fr gap-3 p-0 @3xl:grid-cols-2">
          {assessments.map((row, index) => (
            <li className="grid content-start gap-1.5 rounded-[10px] p-3.5 ring-1 ring-line ring-inset" data-assessment="" id={planItemAnchor(`assessments.${index}`) ?? undefined} data-plan-item-path={`assessments.${index}`} key={text(row.name) + index}>
              <p className="m-0 flex flex-wrap items-center gap-2">
                <span className="text-label-sm text-foreground">
                  <Clin>{text(row.name)}</Clin>
                </span>
                {text(row.timing) ? (
                  <Tag icon="time-line">
                    <span className="sr-only">{t("planAssessTiming", "Timing")}: </span>
                    <Clin>{text(row.timing)}</Clin>
                  </Tag>
                ) : null}
              </p>
              {text(row.reason) ? (
                <p className="m-0 text-paragraph-sm text-muted-foreground">
                  <span className="sr-only">{t("planAssessWhy", "Rationale")}: </span>
                  <Clin>{text(row.reason)}</Clin>
                </p>
              ) : null}
            </li>
          ))}
        </ul>,
      ),
    );
  }

  if (reassessment.length || redFlags.length || scaffoldEditable) sectionNodes.push(section("monitoring", <>
{reassessment.length || scaffoldEditable ? (
          <SectionEditor
            revision={revision}
            onEditingChange={editorChanged}
            heading={t("planOvReassess", "Reassessment")}
            {...sentenceList("reassessment", t("planOvReassess", "Reassessment"), t("planReassessItem", "Reassessment"), reassessmentSource, (draft, next) => {
              draft.reassessment = next;
            }, t("planReassessAdd", "Add reassessment"))}
            itemClassName="text-paragraph-sm text-foreground marker:text-primary"
            listClassName="m-0 grid list-disc gap-1.5 pl-5"
            renderEmpty={emptyLine("reassessment", "calendar-check-line", t("planNothingYet", "Nothing recorded yet."))}
          />
        ) : null}
{redFlags.length || scaffoldEditable ? <>
          <SectionEditor
            revision={revision}
            onEditingChange={editorChanged}
            heading={t("planRedFlags", "Red flags")}
            {...sentenceList("red_flags", t("planRedFlags", "Red flags"), t("planRedFlags", "Red flags"), redFlagsSource, (draft, next) => {
              draft.red_flags = next;
            }, t("planRedFlagAdd", "Add a red flag"), "red_flags", 20)}
            itemClassName="text-paragraph-sm text-foreground marker:text-primary"
            listClassName="m-0 grid list-disc gap-1.5 pl-5"
            renderEmpty={emptyLine("red_flags", "alarm-warning-line", t("planNothingYet", "Nothing recorded yet."))}
          />
          <p className="m-0 text-paragraph-xs text-muted-foreground">{t("planRedFlagsHelp", "Signs that mean the patient stops and contacts the care team. Required before approval.")}</p>
</> : null}
  </>));

  if (diet && dietHasContent && !withheld) {
    const dietLists = [
      { id: "diet-for", items: list(diet.tailored_for) },
      { id: "diet-recommended", items: list(diet.recommended_foods) },
      { id: "diet-avoid", items: list(diet.foods_to_avoid) },
      { id: "diet-supplements", items: list(diet.supplements) },
      { id: "diet-more", items: list(diet.additional_recommendations) },
    ];
    const dietEmpty = dietLists.every((entry) => !entry.items.length);
    sectionNodes.push(
      section(
        "diet",
        <>
          {/* AN EMPTY DIET IS ONE LINE. Five ghost "+ heading" rows stacked
              330px tall (R6); now the five lists the doctor may start are
              offered on one row under the one line that says none is recorded.
              The line is the section's availability note (c9c0e43d): empty is
              an observed record state, not a decision that nutrition guidance
              is unnecessary, and it links to nothing that was removed. */}
          <div className={cn("grid gap-5", dietEmpty && "gap-3 [&_[data-edit-add]]:mt-0")}>
            {dietEmpty ? <EmptySection data-section-availability="unavailable" icon="restaurant-line" id="diet" role="note" text={t("planDietEmpty", "No diet guidance is recorded for this plan.")} /> : null}
            <div className={cn(dietEmpty ? "flex flex-wrap items-center gap-2" : "contents")}>
              <SectionEditor
            revision={revision}
            onEditingChange={editorChanged}
                compactEmpty
                heading={t("planDietTailoredFor", "Tailored for")}
                itemPath="diet_plan.tailored_for"
                {...sentenceList("diet-for", t("planDietTailoredFor", "Tailored for"), t("planDietCondition", "Condition or need"), list(diet.tailored_for), (draft, next) => {
                  if (!isDict(draft.diet_plan)) throw new Error("diet_plan");
                  draft.diet_plan.tailored_for = next;
                }, t("planEditAdd", "Add"), "diet_plan.tailored_for")}
                itemClassName="inline-flex min-h-7 items-center rounded-md px-2.5 py-1 text-label-sm text-muted-foreground ring-1 ring-line ring-inset"
                listClassName="m-0 flex list-none flex-wrap gap-2 p-0"
              />
              <div className={cn(dietEmpty ? "contents" : "grid gap-5 @3xl:grid-cols-2")}>
                <SectionEditor
            revision={revision}
            onEditingChange={editorChanged}
                  blank={() => ({ category: "", examples: "", purpose: "" })}
                  busy={busy}
                  canEdit={editable}
                  compactEmpty
                  emptyText={t("planNothingYet", "Nothing recorded yet.")}
                  fields={[
                    { key: "category", label: t("planFoodCategory", "Food group"), kind: "text", required: true, maxLength: 120, clinical: true },
                    { key: "examples", label: t("planFoodExamples", "Examples"), kind: "text", maxLength: 300, clinical: true },
                    { key: "purpose", label: t("planFoodPurpose", "Why"), kind: "text", maxLength: 300, clinical: true },
                  ]}
                  headRuleClassName="border-b-2 border-success pb-1.5"
                  heading={t("planDietRecommended", "Recommended foods")}
                  headingClassName="text-label-sm text-success-soft-foreground"
                  id="diet-recommended"
                  itemPath="diet_plan.recommended_foods"
                  itemClassName="rounded-[10px] border-l-[3px] border-success bg-weak/60 px-3.5 py-2.5"
                  itemName={(item) => text((item as Dict).category)}
                  items={list(diet.recommended_foods).filter(isDict)}
                  planLang={documentLangCode}
                  renderItem={(item, index) => (
                    <span className="grid gap-0.5 text-paragraph-sm" data-food="recommended">
                      <span>
                        <b className="font-medium text-foreground">
                          <Clin held={heldAt(`diet_plan.recommended_foods.${index}.category`)}>{text((item as Dict).category)}</Clin>
                        </b>
                        {text((item as Dict).examples) ? (
                          <span className="text-muted-foreground">
                            {" — "}
                            <Clin held={heldAt(`diet_plan.recommended_foods.${index}.examples`)}>{text((item as Dict).examples)}</Clin>
                          </span>
                        ) : null}
                      </span>
                      {text((item as Dict).purpose) ? (
                        <span className="text-paragraph-sm text-muted-foreground">
                          <Clin held={heldAt(`diet_plan.recommended_foods.${index}.purpose`)}>{text((item as Dict).purpose)}</Clin>
                        </span>
                      ) : null}
                    </span>
                  )}
                  save={saveTo((draft, next) => {
                    if (!isDict(draft.diet_plan)) throw new Error("diet_plan");
                    draft.diet_plan.recommended_foods = next;
                  })}
                  saveError={failureText}
                  sectionName={t("planDietRecommended", "Recommended foods")}
                />
                <SectionEditor
            revision={revision}
            onEditingChange={editorChanged}
                  blank={() => ({ category: "", reason: "" })}
                  busy={busy}
                  canEdit={editable}
                  compactEmpty
                  emptyText={t("planNothingYet", "Nothing recorded yet.")}
                  fields={[
                    { key: "category", label: t("planFoodCategory", "Food group"), kind: "text", required: true, maxLength: 120, clinical: true },
                    { key: "reason", label: t("planFoodReason", "Why avoid it"), kind: "text", maxLength: 300, clinical: true },
                  ]}
                  headRuleClassName="border-b-2 border-danger pb-1.5"
                  heading={t("planDietAvoid", "Foods to avoid")}
                  headingClassName="text-label-sm text-danger"
                  id="diet-avoid"
                  itemPath="diet_plan.foods_to_avoid"
                  itemClassName="rounded-[10px] border-l-[3px] border-danger bg-weak/60 px-3.5 py-2.5"
                  itemName={(item) => text((item as Dict).category)}
                  items={list(diet.foods_to_avoid).filter(isDict)}
                  planLang={documentLangCode}
                  renderItem={(item, index) => (
                    <span className="text-paragraph-sm" data-food="avoid">
                      <b className="font-medium text-foreground">
                        <Clin held={heldAt(`diet_plan.foods_to_avoid.${index}.category`)}>{text((item as Dict).category)}</Clin>
                      </b>
                      {text((item as Dict).reason) ? (
                        <span className="text-muted-foreground">
                          {" — "}
                          <Clin held={heldAt(`diet_plan.foods_to_avoid.${index}.reason`)}>{text((item as Dict).reason)}</Clin>
                        </span>
                      ) : null}
                    </span>
                  )}
                  save={saveTo((draft, next) => {
                    if (!isDict(draft.diet_plan)) throw new Error("diet_plan");
                    draft.diet_plan.foods_to_avoid = next;
                  })}
                  saveError={failureText}
                  sectionName={t("planDietAvoid", "Foods to avoid")}
                />
              </div>
              <SectionEditor
            revision={revision}
            onEditingChange={editorChanged}
                blank={() => ({ name: "", reason: "", frequency: "", duration: "", evidence_pmids: [] })}
                busy={busy}
                canEdit={editable}
                compactEmpty
                emptyText={t("planNothingYet", "Nothing recorded yet.")}
                fields={[
                  { key: "name", label: t("planSuppName", "Supplement"), kind: "text", required: true, maxLength: 120, clinical: true },
                  { key: "reason", label: t("planSuppReason", "Reason"), kind: "text", maxLength: 300, clinical: true },
                  { key: "frequency", label: t("planSuppFrequency", "Frequency"), kind: "text", maxLength: 120, clinical: true },
                  { key: "duration", label: t("planSuppDuration", "Duration"), kind: "text", maxLength: 120, clinical: true },
                ]}
                heading={t("planDietSupplements", "Supplements")}
                id="diet-supplements"
                itemPath="diet_plan.supplements"
                itemClassName="rounded-[10px] px-3.5 py-2.5 ring-1 ring-line ring-inset"
                itemName={(item) => text((item as Dict).name)}
                items={list(diet.supplements).filter(isDict)}
                planLang={documentLangCode}
                renderItem={(item, index) => {
                  const row = item as Dict;
                  const detailFields = ["reason", "frequency", "duration"].filter(field => text(row[field]));
                  const detail = detailFields.map(field => text(row[field]));
                  return (
                    <span className="grid gap-0.5 text-paragraph-sm">
                      <b className="font-medium text-foreground">
                        <Clin held={heldAt(`diet_plan.supplements.${index}.name`)}>{text(row.name)}</Clin>
                      </b>
                      {detail.length ? (
                        <span className="text-paragraph-sm text-muted-foreground">
                          <>{detailFields.map((field, at) => <Fragment key={field}>{at ? " · " : null}<Clin held={heldAt(`diet_plan.supplements.${index}.${field}`)}>{text(row[field])}</Clin></Fragment>)}</>
                        </span>
                      ) : null}
                    </span>
                  );
                }}
                save={saveTo((draft, next) => {
                  if (!isDict(draft.diet_plan)) throw new Error("diet_plan");
                  draft.diet_plan.supplements = next;
                })}
                saveError={failureText}
                sectionName={t("planDietSupplements", "Supplements")}
              />
              <SectionEditor
            revision={revision}
            onEditingChange={editorChanged}
                compactEmpty
                headRuleClassName="border-b border-line pb-1.5"
                heading={t("planDietMore", "Additional recommendations")}
                itemPath="diet_plan.additional_recommendations"
                {...sentenceList("diet-more", t("planDietMore", "Additional recommendations"), t("planDietRecommendation", "Recommendation"), list(diet.additional_recommendations), (draft, next) => {
                  if (!isDict(draft.diet_plan)) throw new Error("diet_plan");
                  draft.diet_plan.additional_recommendations = next;
                }, t("planEditAdd", "Add"), "diet_plan.additional_recommendations")}
                itemClassName="text-paragraph-sm text-foreground marker:text-primary"
                listClassName="m-0 grid list-disc gap-1.5 pl-5"
              />
            </div>
          </div>
        </>,
        { count: dietEntries ? String(dietEntries) : undefined },
      ),
    );
  }

  /* THE DOCTOR'S SAFETY DECISIONS, in two sections. SAFETY: the
     patient-specific alerts, each decided by name when the server identified
     it; the alert wording verification did not confirm, offered to adopt (an
     edit of the doctor's own) or discard; and the contraindications each
     exercise states, gathered read-only (each is edited on its own row, and a
     click goes there). FINDINGS: what verification recorded on this plan,
     each decided by name. Approval waits on every identified alert and
     finding (the server refuses it otherwise). */
  if (alerts.length || safetyProposals.length || exerciseContraindications.length || registrySafetyRows.length || scaffoldEditable) {
    sectionNodes.push(
      section(
        "safety",
        <>
          <div className="grid min-w-0 gap-2.5" data-safety-alerts="">
            {safetyEditor.body}
          </div>
          {safetyProposals.length ? (
            <ul className="m-0 grid list-none gap-2 p-0" data-safety-proposals="">
              {safetyProposals.map((proposal) => (
                <li className="grid gap-1.5 rounded-[10px] border-l-[3px] border-line-strong bg-surface-1 px-3.5 py-2.5 ring-1 ring-line ring-inset" data-safety-proposal={proposal.path} key={proposal.path}>
                  <p className="m-0">
                    <StatusBadge icon="question-line" status="warning">{t("planProposalTitle", "Proposed — not verified")}</StatusBadge>
                  </p>
                  <p className="m-0 text-paragraph-sm text-foreground">
                    <Clin>{proposal.text}</Clin>
                    {proposal.detail ? (
                      <span className="text-muted-foreground">
                        {" — "}
                        <Clin>{proposal.detail}</Clin>
                      </span>
                    ) : null}
                  </p>
                  <p className="m-0 text-paragraph-xs text-muted-foreground">
                    {t("planProposalBody", "Verification did not confirm this wording, so it is not in the plan. Adopt it as your own edit, or discard it.")}
                    {proposal.reason ? <> <code lang="en">{proposal.reason}</code></> : null}
                  </p>
                  {editable ? (
                    <span className="flex flex-wrap gap-2">
                      <Button data-proposal-adopt="" disabled={busy} onClick={() => void adoptProposal(proposal)} size="sm" variant="primary">
                        <RiIcon className="text-base" name="check-line" />
                        {t("planProposalAdopt", "Adopt")}
                      </Button>
                      <Button data-proposal-discard="" disabled={busy} onClick={() => setDiscardedProposals((current) => new Set([...current, proposal.path]))} size="sm" variant="ghost">
                        <RiIcon className="text-base" name="close-line" />
                        {t("planProposalDiscard", "Discard")}
                      </Button>
                    </span>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : null}
          {registrySafetyRows.length ? (
            <div className="grid gap-2" data-registry-safety-summary="">
              <h3 className="m-0 text-label-sm text-foreground">{t("planRegistryRecordingTitle")}</h3>
              {registrySafetyRows.map(row => <div className="flex flex-wrap items-baseline gap-x-2" key={row.path}>
                <button className="w-fit text-label-sm text-primary underline-offset-4 hover:underline" data-registry-safety-target={planItemAnchor(row.path) ?? undefined} onClick={() => {
                  const target = resolvePlanFindingTarget(row.path, result);
                  if (target) jumpToFinding(target);
                }} type="button"><Clin>{row.name}</Clin></button>
                <RegistrySafetyRecord compact recording={row.recording} />
              </div>)}
            </div>
          ) : null}
          {exerciseContraindications.length ? (
            <div className="grid gap-2.5" data-exercise-contraindications="">
              <h3 className="m-0 border-b-2 border-danger pb-1.5 text-label-sm text-danger">{t("planExerciseContraTitle", "Contraindications by exercise")}</h3>
              <ul className="m-0 grid list-none gap-1.5 p-0">
                {exerciseContraindications.map((row) => (
                  <li className="flex flex-wrap items-baseline gap-x-2 text-paragraph-sm text-foreground" key={row.path}>
                    <button className="text-label-sm text-primary underline-offset-4 hover:underline" data-contraindication-target={planItemAnchor(row.path) ?? undefined} onClick={() => {
                      // This path already addresses the displayed prescription.
                      const target = resolvePlanFindingTarget(row.path, result);
                      if (target) jumpToFinding(target);
                    }} type="button">
                      <Clin>{row.name}</Clin>
                    </button>
                    <span className="text-muted-foreground">—</span>
                    <Clin>{row.value}</Clin>
                  </li>
                ))}
              </ul>
              {editable ? <p className="m-0 text-paragraph-xs text-muted-foreground">{t("planExerciseContraNote", "Edited on each exercise's row; there is no plan-level contraindication list in this record.")}</p> : null}
            </div>
          ) : null}
        </>,
        { tools: safetyEditor.toolbar },
      ),
    );
  }

  if (claimItems.length) sectionNodes.push(section("claims", <PlanEvidence items={claimItems} language={documentLangCode} />));

  if (references.length || referencePmids.length) {
    sectionNodes.push(
      section(
        "references",
        /* THE LIST ITSELF: a section that is open shows its sources; the
           section's own toggle is the one disclosure (R6). */
        <div className="grid gap-1.5">
        {/* Said once for the list (each fact once): a catalogue grade is recorded metadata. */}
        {references.some(([, { grade }]) => grade) ? (
          <p className="m-0 text-paragraph-xs text-muted-foreground" data-catalog-evidence-note="">
            {t("planCatalogEvidenceNote", "Recorded catalogue metadata. It does not establish support or suitability for this patient.")}
          </p>
        ) : null}
        <ul className="m-0 grid list-none divide-y divide-line rounded-[10px] p-0 ring-1 ring-line ring-inset" data-references="">
          {references.map(([source, { grade, review }]) => (
            <li className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-paragraph-sm text-foreground" data-reference="" key={source}>
              <Cite>{source}</Cite>
              {review ? <Tag>{t("planReferenceReview", "Use in this plan requires Doctor review")}</Tag> : grade ? <Tag data-catalog-grade="">{t("planCatalogGrade", "Catalogue grade") + " " + grade}</Tag> : null}
            </li>
          ))}
          {referencePmids.map(([pmid, review]) => (
            <li className="flex flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-paragraph-sm" key={`pmid-${pmid}`}>
              <a
                className="inline-flex min-h-8 items-center gap-1 text-primary tabular-nums underline-offset-4 hover:underline"
                href={`https://pubmed.ncbi.nlm.nih.gov/${pmid}/`}
                rel="noreferrer noopener"
                target="_blank"
                title={t("planExOpenPubMed", "Open this study on PubMed")}
              >
                <Cite>PubMed {pmid}</Cite>
                <RiIcon className="text-sm" name="external-link-line" />
              </a>
              {review ? <Tag>{t("planReferenceReview", "Use in this plan requires Doctor review")}</Tag> : null}
            </li>
          ))}
        </ul>
        </div>,
        { collapsible: false },
      ),
    );
  }

  /* WHO CHANGED WHAT: the server's attributed record of every edit (its body
     mounts when the doctor opens it). */
  if (editHistory.length || planScaffold) sectionNodes.push(section("history", <EditHistory history={editHistory} whereOf={(path) => historyWhere(path)} />));

  /* FROM A REVIEW TASK INTO THE PLAN: the task names plan paths (its
     targets, its findings' claim paths); the screen moves to where that path
     is drawn, or names it without a link when it is not on this screen. */
  const reviewTargetOf = (path: string) => {
    const target = path ? resolvePlanFindingTarget(path, result) : null;
    return target && (sections.includes(target.sectionId) || target.sectionId === "plan-uncertainty" && uncertainty.length > 0) ? target : null;
  };
  const showReviewPath = (path: string) => {
    const target = reviewTargetOf(path);
    if (target) jumpToFinding(target);
  };
  const reviewWhereOf = (path: string) => (path ? findingLocation(t, path).named : "");
  const exerciseNameAt = (path: string) => {
    const [, phaseIndex, , exerciseIndex] = path.split(".");
    const exercise = list(phases[Number(phaseIndex)]?.exercises)[Number(exerciseIndex)];
    return isDict(exercise) ? text(exercise.name) : "";
  };
  /* Bodies only this workspace can draw: its timeline and start-date editors
     and a draft exercise's confirmation, each inside its one task record. */
  const reviewTaskBody = (task: ReviewDecisionItem): ReactNode | undefined => {
    /* THE RECORD'S OWN TASK IS THE WAY INTO WRITING (owner rule 2026-10-17):
       a draft with no plan offers its authoring sections from this task, not
       as a scaffold drawn for a plan the record does not hold. */
    if (task.kind === "required_content" && task.blocking_reason === "DRAFT_HAS_NO_PLAN" && doctorDraft && editable && !planScaffold) {
      return (
        <>
          <p className="m-0 text-paragraph-sm text-foreground" data-review-task-reason={task.blocking_reason}>{planRefusalReasonText(task.blocking_reason, lang)}</p>
          <Button data-plan-write-plan="" disabled={busy} onClick={() => { setAuthoring(true); window.setTimeout(() => jumpToSection("phases"), 50); }} size="sm" variant="primary">
            <RiIcon className="text-base" name="edit-line" />
            {workstationCopy.writePlan}
          </Button>
        </>
      );
    }
    if (task.kind === "timeline") {
      return editable && task.allowed_actions.includes("confirm")
        ? <div id="plan-timeline-review"><TimelineConfirm busy={busy} metadata={meta} onConfirm={commitPlan} phases={phases} planLanguage={documentLangCode || lang} /></div>
        : undefined;
    }
    if (task.kind === "start_date") return startDateEditor(task);
    if (task.kind === "exercise_draft") {
      const path = task.targets[0] ?? "";
      const draft = exerciseDrafts.get(path);
      return (
        <div className="grid gap-1.5" data-exercise-draft={draft?.verdict || "draft"}>
          <p className="m-0 text-paragraph-sm text-foreground">
            <Clin>{exerciseNameAt(path)}</Clin>
          </p>
          {draft?.reasonDetail ? <p className="m-0 text-paragraph-xs text-muted-foreground"><Clin>{draft.reasonDetail}</Clin></p> : null}
          <span className="flex flex-wrap items-center gap-2">
            {editable && task.allowed_actions.includes("confirm") ? (
              <Button data-exercise-draft-confirm="" disabled={busy} onClick={() => void confirmDraft(path)} size="sm" variant="primary">
                <RiIcon className="text-base" name="check-line" />
                {t("planExDraftConfirm", "Confirm as written")}
              </Button>
            ) : null}
            {reviewTargetOf(path) ? (
              <Button data-review-task-show={path} onClick={() => showReviewPath(path)} size="sm" variant="ghost">{t("planEditExercise", "Edit exercise")}</Button>
            ) : null}
          </span>
        </div>
      );
    }
    return undefined;
  };

  const saveCopy = useCallback(() => {
    if (openEditors.size > 0) return;
    const copy = planCopyEnvelope({ result, jobId, revision, lifecycleStatus, language: documentLangCode,
      exportedAt: new Date().toISOString(), notice: approvedRecord
        ? t("planCopyRecordNotice", "Saved record snapshot. Check current delivery authorization before use.")
        : t("planCopyDraftNotice", "Draft — not for patient delivery.") });
    const url = URL.createObjectURL(new Blob([JSON.stringify(copy, null, 2)], { type: "application/json" }));
    const link = document.createElement("a");
    link.href = url;
    link.download = "uzcure-generated-rehab-plan.json";
    link.click();
    URL.revokeObjectURL(url);
  }, [result, jobId, revision, lifecycleStatus, documentLangCode, approvedRecord, openEditors, t]);

  /* One schema-driven document, one source-linked safety disclosure, one
     final decision. Section navigation moves focus without swapping bodies. */
  const timelineField = review?.notes.find((task) => task.kind === "timeline" && task.gate === "editable_field") ?? null;
  const timelineNotes = (review?.notes ?? []).filter((task) => task.kind === "timeline" && task.gate === "editable_field").map(noteOf).filter((note): note is FieldNote => note !== null);
  const tabNodes = (id: PlanTab) => TAB_SECTIONS[id].map((section) => sectionNodes.find((node) => node.props.id === section)).filter((node): node is ReactElement<{ id: string; children: ReactNode }> => Boolean(node));
  const nodeFor = (id: string) => sectionNodes.find((node) => node.props.id === id) ?? null;
  const safetyRecord = safetyReviewOf(result);
  const currentAcute = safetyRecord?.concerns.filter((concern) =>
    concern.state === "PRESENT" && concern.currency === "CURRENT_UNRESOLVED"
    || safetyRecord.state === ACUTE && (!concern.currency || concern.currency === "UNCLEAR") && concern.state !== "ABSENT"
  ).map((concern) => concern.concern).filter(Boolean) ?? [];
  // A signed acute state without detailed concerns still stays visible.
  if (!currentAcute.length && safetyRecord?.state === ACUTE && safetyRecord.reason) currentAcute.push(safetyRecord.reason);
  /* A signed acute state whose concern text is blank adds no words of the interface
     here (Astra OR-2): the acute task is drawn by its own record (safety bar, panel). */
  const safetySummary = review ? fill(workstationCopy.reviewSummary, { total: review.counts.total, decided: review.counts.decided, notes: review.counts.notes }) : queueCopy.unavailable;
  const reviewTasks = review ? (
    <PlanReviewTasks busy={busy} canShow={(path) => reviewTargetOf(path) !== null}
      decision={(task, label) => decisionFor(task, label)} decisionFormId="plan-approve-form"
      editable={editable} findingOf={(id) => findingById.get(id) ?? null}
      bodyFor={reviewTaskBody} onConfirm={commitPlan} result={result} review={review}
      show={showReviewPath} timelinePlaced={Boolean(durationValue)} isPlaced={notePlaced} whereOf={reviewWhereOf} />
  ) : <p className="m-0 text-paragraph-sm text-muted-foreground">{queueCopy.unavailable}</p>;
  const safetyContent = (
    <div className="grid min-w-0 gap-4" data-plan-reading-group="attention">
      {reviewTasks}
      {kindsInQueue.has("acute_review") ? null : <PlanSafetyReview review={review} busy={busy} editable={editable} onDecide={commitPlan} result={result} />}
      <PlanEvidenceGaps lang={lang} result={result} review={review ?? null} decidedInTasks={findingIds} />
      {kindsInQueue.has("source_preparation") ? null : <SourcePreparationReview review={review} busy={busy} editable={editable} onConfirm={commitPlan} result={result} />}
      {kindsInQueue.has("disclosure") ? null : <DisclosureConfirm review={review} busy={busy} editable={editable} onConfirm={commitPlan} result={result} />}
      {nodeFor("safety")}
      {nodeFor("interactions")}
      {planLimitations}
      {zeroNote ? <p className="m-0 text-paragraph-sm text-muted-foreground" data-plan-zero-note="">{zeroNote}</p> : null}
      <CaseRestrictionsRecord result={result} />
    </div>
  );
  /* THE REVIEW RECORD ALONE, for a read whose plan body is withheld (Astra C28
     F1, staging 809b2b22: the uz job's every presentation was UNVERIFIED, the
     decision bar said "decide the findings" and linked to #plan-review-queue,
     and the not-ready screen mounted no queue, no task, no finding). The
     server serves its decisions, notes and findings in that read; the
     presentation state stays as stated, and no plan-body section is drawn. */
  const reviewRecord = (
    <div className="grid min-w-0 gap-4" data-plan-reading-group="attention">
      {reviewTasks}
      {kindsInQueue.has("acute_review") ? null : <PlanSafetyReview review={review} busy={busy} editable={editable} onDecide={commitPlan} result={result} />}
      <PlanEvidenceGaps lang={lang} result={result} review={review ?? null} decidedInTasks={findingIds} />
      {kindsInQueue.has("source_preparation") ? null : <SourcePreparationReview review={review} busy={busy} editable={editable} onConfirm={commitPlan} result={result} />}
      {kindsInQueue.has("disclosure") ? null : <DisclosureConfirm review={review} busy={busy} editable={editable} onConfirm={commitPlan} result={result} />}
    </div>
  );
  const workspaceNav = [
    { id: "overview", label: workstationCopy.nav.overview },
    { id: "goals", label: workstationCopy.nav.goals },
    { id: "phases", label: workstationCopy.nav.phases },
    { id: "meds", label: workstationCopy.nav.meds },
    { id: "monitoring", label: workstationCopy.nav.monitoring },
    { id: "diet", label: workstationCopy.nav.diet },
    { id: "plan-evidence-section", label: workstationCopy.nav.evidence },
  /* A strip entry only for a section that is drawn (its anchor exists): the
     case facts sit in the overview GROUP without an overview SECTION on a
     planless record, and a link to "#overview" would lead nowhere. */
  ].filter((item) => item.id === "plan-evidence-section" ? planScaffold || tabNodes("review").length > 0 : sections.includes(item.id) && nodeFor(item.id) !== null);
  useScrollSpy(workspaceNav.map((item) => item.id), setActiveNavigation);
  useEffect(() => {
    const navigateHash = () => {
      const hash = window.location.hash.slice(1);
      const aliases: Record<string, string> = { evidence: "plan-evidence-section", review: "plan-evidence-section", rehab: "phases", safety: "plan-safety-bar" };
      const target = aliases[hash] ?? hash;
      if (target && document.getElementById(target)) jumpToSection(target);
    };
    navigateHash();
    window.addEventListener("hashchange", navigateHash);
    return () => window.removeEventListener("hashchange", navigateHash);
  }, [jobId, jumpToSection]);
  const workspaceDocument = (
    <>
      <div className="plan-document-group" data-plan-reading-group="overview">
        {tabNodes("overview").map((node) => <Fragment key={node.props.id}>{node}</Fragment>)}
        <SexBySourceRecord result={result} />
        <CurrentFunctionScheduleRecord result={result} />
      </div>
      <div className="plan-document-group" data-plan-reading-group="rehab">{nodeFor("phases")}</div>
      <div className="plan-document-group" data-plan-reading-group="meds">{nodeFor("meds")}<MedicationReviewRecord result={result} /></div>
      <div className="plan-document-group" data-plan-reading-group="safety">{nodeFor("assessments")}{nodeFor("monitoring")}</div>
      <div className="plan-document-group" data-plan-reading-group="meds">{nodeFor("diet")}</div>
      <div className="plan-document-group" data-plan-reading-group="review" id="plan-evidence-section">
        <NeedClosureRecord result={result} />
        {tabNodes("review").map((node) => <Fragment key={node.props.id}>{node}</Fragment>)}
      </div>
      <div className="plan-final-review" data-plan-decision-slot="">{decisionPanel}</div>
    </>
  );

  /* THE STICKY DOCTOR REVIEW PANEL AND THE AT-A-GLANCE LINE (owner directive
     2026-10-17). Every value below is a supplied record; an absent one is said
     to be absent. Decisions stay where they are taken (the safety bar); the
     panel jumps there. */
  const [railOpen, setRailOpen] = useState(false);
  const railCopy = workstationCopy.rail;
  const glanceCopy = workstationCopy.glance;
  const railTasks: RailTask[] = (review?.decision_queue ?? [])
    .filter((task) => task.current_decision === null && (task.severity !== "none" || task.blocks_approval))
    .map((task) => ({
      id: task.id,
      title: queueCopy.kinds[task.kind],
      severity: task.severity,
      severityLabel: queueCopy.severity[task.severity],
      why: task.blocking_reason ? planRefusalReasonText(task.blocking_reason, lang) : (queueCopy.sections[task.kind] ?? queueCopy.gates[task.gate]),
      blocks: task.blocks_approval,
      jumpable: task.targets.some((target) => reviewTargetOf(target) !== null),
    }));
  const openSafetyBarAt = (taskId: string) => {
    const bar = document.getElementById("plan-safety-bar") as HTMLDetailsElement | null;
    if (bar) bar.open = true;
    window.setTimeout(() => {
      const item = document.querySelector<HTMLElement>(`[data-review-task="${taskId}"]`);
      (item ?? bar)?.scrollIntoView({ block: "start", behavior: "smooth" });
      item?.focus?.();
    }, 0);
  };
  const railJump = (task: RailTask) => {
    const target = review?.decision_queue.find((row) => row.id === task.id)?.targets.find((path) => reviewTargetOf(path) !== null);
    // A header field (plan_metadata.*) is reached at the head, not at the overview section (Astra A-1).
    if (target && target.startsWith("plan_metadata.")) jumpToHeadField(target);
    else if (target) showReviewPath(target); else openSafetyBarAt(task.id);
    setRailOpen(false);
  };
  const railResolve = (task: RailTask) => { openSafetyBarAt(task.id); setRailOpen(false); };
  /* The gate's blockers as the SERVER states them (review.readiness.blockers), each with
     its localized reason; the bar's own filtered list dropped task-backed reasons (Astra R-3). */
  const presentationStateLabels = Object.fromEntries(Object.entries(PRESENTATION_STATE_COPY).map(([state, copy]) => [state, localizedRefusalCopy(copy, lang)]));
  const railBlockers = (review?.readiness.blockers ?? []).map((blocker) => {
    const task = review?.decision_queue.find((row) => row.blocking_reason === blocker.reason);
    // Every path the task names that this screen draws (Astra A-1b: only the first was reachable).
    /* A blank required section is pointed at itself (details.paths, e.g. red_flags), not at the decision panel. */
    const blankPaths = blocker.reason === "REQUIRED_SECTION_BLANK" ? (blocker.details as { paths?: string[] }).paths ?? [] : [];
    const targets = [...(task?.targets ?? []), ...blankPaths].filter((path) => reviewTargetOf(path) !== null);
    return {
      id: blocker.reason, label: planRefusalReasonText(blocker.reason, lang), target: targets[0] ?? "plan-safety-bar",
      more: blockerExtraTargets(targets, reviewWhereOf, (path) => (path.startsWith("plan_metadata.") ? path : reviewTargetOf(path)?.anchorId ?? path)),
    };
  });
  /* A header field (plan_metadata.*) is reached at its own element: focused and marked for a
     moment, so the jump is visible on a screen that was already at the head (Astra A-1b). */
  const jumpToHeadField = (path: string) => {
    jumpToSection("plan-identity");
    window.setTimeout(() => {
      const field = document.querySelector<HTMLElement>(`[data-plan-head-field="${path.slice("plan_metadata.".length)}"]`) ?? document.getElementById("plan-identity");
      if (!field) return;
      if (!field.hasAttribute("tabindex")) field.setAttribute("tabindex", "-1");
      field.focus({ preventScroll: true });
      field.setAttribute("data-plan-jump-target", "");
      window.setTimeout(() => field.removeAttribute("data-plan-jump-target"), 2000);
    }, 50);
  };
  const railJumpTo = (target: string) => {
    if (target === "plan-safety-bar") { const bar = document.getElementById("plan-safety-bar") as HTMLDetailsElement | null; if (bar) bar.open = true; }
    if (target.startsWith("plan_metadata.")) jumpToHeadField(target); else if (reviewTargetOf(target) !== null) showReviewPath(target); else jumpToSection(target);
    setRailOpen(false);
  };
  const railSaveState: "saved" | "saving" | "unsaved" | null = !jobId ? null : busy ? "saving" : openEditors.size ? "unsaved" : "saved";
  /* The goal the record ranks first: one it marks primary, else the first it lists
     (labelled as listed, not as primary); its kind, when stated, names the cell. */
  const primaryGoal = goalsList.find((goal) => text(goal.kind) === "primary") ?? goalsList[0];
  const primaryGoalLabel = primaryGoal && text(primaryGoal.kind) ? (text(primaryGoal.kind) === "primary" ? glanceCopy.goal : goalKindLabel(text(primaryGoal.kind))) : glanceCopy.goalListed;
  /* The phases the record NAMES, in its order; an unnamed phase adds no words here. */
  const namedPhases = phases.map((phase) => text(phase.phase_name)).filter(Boolean);
  const glanceConcern = currentAcute[0] ?? null;
  /* Only what the record holds (owner rule 2026-10-17): no cell for an absent
     field, no synthetic "current phase", no heuristic "main intervention". */
  const glanceCandidates: Array<GlanceCell | null> = [
    primaryGoal ? { id: "goal" as const, label: primaryGoalLabel, value: <Clin>{text(primaryGoal.text)}</Clin> } : null,
    namedPhases.length ? { id: "phases" as const, label: glanceCopy.phases, value: <Clin>{namedPhases.join(" → ")}</Clin> } : null,
    durationValue ? { id: "duration" as const, label: glanceCopy.duration, value: durationValue } : null,
    reassessment.length ? { id: "monitoring" as const, label: glanceCopy.monitoring, value: <Clin>{reassessment[0]}</Clin> } : null,
    /* The record's own concern words, or no cell (Astra OR-2f: a task-kind name stood in
       for a blank concern); the review task itself is drawn by its record in the bar/panel. */
    glanceConcern ? { id: "concern" as const, label: glanceCopy.concern, tone: "danger" as const, value: <Clin>{glanceConcern}</Clin> } : null,
  ];
  const glanceCells: GlanceCell[] = glanceCandidates.filter((cell): cell is GlanceCell => cell !== null);
  /* THE HEAD'S ONE LINE OF FIGURES: the plan's own, each stated once. */
  /* Each figure is ONE counted message (lib/i18n/counted.ts, root CG), its
     number set apart: never a tile title glued to a number ("5 Машқлар" in
     uz-Cyrl on e1498120, where Uzbek keeps the noun singular). */
  const headFigure = (n: number, key: string) => {
    const { before, number, after } = countedParts(lang, corpusCounted(t, key, lang), n);
    return <span data-head-count={key}>{before}<b className="text-label-md text-foreground tabular-nums">{number}</b>{after}</span>;
  };
  const headStats = [
    durationValue ? { id: "duration", node: (
      <span className="inline-flex items-center gap-1.5" data-plan-duration="">
        <RiIcon className="text-base text-soft-foreground" name="time-line" />
        {durationValue}
        {timelineNotes.length ? <FieldNoteMarker notes={timelineNotes} /> : null}
        {timelineField && editable ? (
          /* UI-R9: the proposed programme length is an editable field, marked
             at its place and edited there; approving confirms it. */
          <Button aria-expanded={timelineOpen} aria-label={tasksCopy.editLength} className="size-7 text-warning-soft-foreground" data-plan-field-marker="timeline" onClick={() => setTimelineOpen(!timelineOpen)} size="icon" title={tasksCopy.editLength} variant="ghost">
            <RiIcon className="text-sm" name="pencil-line" />
          </Button>
        ) : null}
      </span>
    ) } : null,
    verdictTile ? { id: "verdict", node: <StatusBadge data-plan-verdict={verdictStatus} icon={verdictIcon} status={verdictStatus}>{verdictLabel}</StatusBadge> } : null,
    phases.length ? { id: "phases", node: headFigure(phases.length, "planPhaseCountLower") } : null,
    exerciseCount ? { id: "exercises", node: headFigure(exerciseCount, "planExerciseCountLower") } : null,
    meds.length ? { id: "medications", node: headFigure(meds.length, "planMedCountLower") } : null,
  ].filter((stat): stat is { id: string; node: ReactElement } => stat !== null);

  const blocker = decisionBlockers[0];
  const statusLine = (
    <span className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1" data-plan-status="">
      <StatusBadge className="shrink-0" data-plan-state={stateKey} icon={stateIcon} status={stateStatus}>{stateLabel}</StatusBadge>
      {typeof revision === "number" ? <span className="shrink-0 text-paragraph-sm text-muted-foreground tabular-nums" data-head-fact="revision">{t("planIdentityRevision", "Revision")} {revision}</span> : null}
      {blocker && checklistOpen ? (
        <a
          className="inline-flex min-h-8 min-w-0 flex-1 items-start gap-1.5 rounded-[10px] px-2 py-1 text-label-xs text-warning-soft-foreground transition-colors hover:bg-weak"
          data-plan-bar-blocker={blocker.id}
          data-plan-bar-blockers={decisionBlockers.length}
          href={"#" + blocker.target}
          onClick={(event) => {
            event.preventDefault();
            jumpToSection(blocker.target);
          }}
          title={blocker.label}
        >
          <RiIcon className="mt-px shrink-0 text-base" name="lock-line" />
          <span className="line-clamp-1 min-w-0 whitespace-normal [overflow-wrap:anywhere]">{blocker.label}</span>
          {decisionBlockers.length > 1 ? <span className="shrink-0 tabular-nums" data-plan-bar-blockers-more="">+{decisionBlockers.length - 1}</span> : null}
        </a>
      ) : null}
    </span>
  );

  const languageChoices = [['en', 'planLangEn', 'English'], ['ru', 'planLangRu', 'Russian'], ['uz', 'planLangUz', 'Uzbek (Latin)'], ['uz-cyrl', 'planLangUzCyrl', 'Uzbek (Cyrillic)']] as const;
  /* One statement of the languages' state: a held refresh says it itself. */
  const presentationNote = !presentation || presentationRefreshOffer(presentation) === "held" ? "" : localizedEditPending(result)
    ? t('planLocalizedEditPending', 'Your edit is saved in the language you wrote it in. Prepare plan translations to put the changed sentences into the English master and the other languages; approval and delivery stay unavailable until they are checked.')
    : t('planPresentationScope', 'This view translates the plan body. Original source quotations retain their recorded language.');

  /* Every public language may be explicitly selected. Missing or mismatched
     responses withhold the body; an internal master is never a fallback. */
  const notReady = presentationReadProblem(result, requestedPresentationLanguage, declaredPresentationLanguage);
  /* OWNER-REQUIREMENTS 1: a plan requested in ru, uz or uz-Cyrl is never served in English, not on an explicit
     request (engine f8c61f6 refuses that read as NOT_OFFERED); English is offered only for an English plan. */
  const readingChoices = presentation && presentation.requested_language !== 'en'
    ? languageChoices.filter(([code]) => code !== 'en') : languageChoices;
  const heldLanguage = languageChoices.find(([code]) => code === presentation?.displayed_language);
  const heldLanguageName = heldLanguage ? t(heldLanguage[1], heldLanguage[2]) : t('planIdentityLanguage', 'Plan language');
  /* The doctor's own sentences that could not be confirmed. In the language they were saved in (and only there,
     where the body is theirs to edit) they are rewritten or removed in ONE plan edit; in any other language the
     not-ready screen only names the fields and switches the view. */
  const pendingEdit = presentation?.pending_localized_edit;
  const editLanguage = pendingEdit?.language;
  const languageNameOf = (code: string | undefined) => { const c = languageChoices.find(([x]) => x === code); return c ? t(c[1], c[2]) : (code ?? ""); };
  const pendingRows = pendingSentences(presentation);
  const rewriteSentences = presentation && editLanguage && presentation.editable && presentation.displayed_language === editLanguage && pendingRows.length ? {
    language: editLanguage, languageName: languageNameOf(editLanguage), sentences: pendingRows,
    onSave: async (rewrites: { path: string; text: string }[], removals: string[], languages: Record<string, string>) => {
      const apply = (draft: Dict) => rewrites.every((row) => setAtPath(draft, row.path, row.text))
        && [...removals].sort((a, b) => b.split(".").length - a.split(".").length || Number(b.split(".").at(-1)) - Number(a.split(".").at(-1)) || (a < b ? 1 : -1)).every((row) => spliceRowAt(draft, row));
      /* commitPlan applies it to a copy of the plan on screen first: a path that does not resolve throws before
         anything is sent, and the doctor is told to reload (the screen no longer matches the saved plan). */
      return commitPlan((draft) => { if (!apply(draft)) throw new Error("unresolved_path"); }, undefined, remapSentenceLanguages(languages, removals), "panel");
    },
  } : null;
  const editLanguageCode = normalizePlanLanguage(editLanguage);
  const otherLanguageEdit = presentation && editLanguageCode && pendingEdit && notReady && notReady.language !== editLanguageCode && Array.isArray(pendingEdit.paths) && pendingEdit.paths.length && jobId ? {
    languageName: languageNameOf(editLanguageCode), viewName: languageNameOf(notReady.language), paths: pendingEdit.paths, disabled: presentationSwitchDisabled || busy || openEditors.size > 0,
    onSwitch: () => router.push(`?job_id=${encodeURIComponent(jobId)}&presentation_language=${editLanguageCode}`, { scroll: false }),
  } : null;
  if (notReady) {
    const named = languageChoices.find(([code]) => code === notReady.language);
    const requestedName = named ? t(named[1], named[2]) : t('planIdentityLanguage', 'Plan language');
    return (
      <ComposerShell aria-labelledby="plan-not-ready-title" compact current="plan" data-plan-presentation-state="not-ready" data-plan-workstation="" data-screen="plan" data-testid="plan-workspace" lang={lang}>
        <header className="grid gap-1.5 px-5 pt-4 pb-3 sm:px-6" data-plan-identity="">
          <p className="m-0 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-paragraph-xs text-muted-foreground">
            <span className="text-label-xs">{c.heroLabel}</span>
            {patientIdentity}
          </p>
        </header>
        <div className="grid min-w-0 gap-5 px-5 py-5 sm:px-6" data-plan-main="">
          <Alert data-plan-not-ready={notReady.language} data-plan-not-ready-state={notReady.viewState} role="status" size="large" status="warning" title={<span id="plan-not-ready-title">{t("planPresentationNotReadyTitle", "The selected plan language is not ready")}</span>} variant="lighter">
            <div className="grid gap-3">
              <p className="m-0">{fill(t("planPresentationNotReady", "The verified plan in {language} is unavailable. No other language is substituted. Approval and delivery remain unavailable for this view."), { language: requestedName })}</p>
              {notReady.viewState ? <p className="m-0 text-paragraph-sm text-muted-foreground" data-plan-not-ready-reason="">{t(`planNotReadyState_${notReady.viewState}`, t("planNotReadyState_MISSING", "The translation has not been prepared."))}</p> : null}
              {jobId ? (
                <span aria-label={t("planIdentityLanguage", "Plan language")} className="flex flex-wrap items-center gap-1" data-plan-presentation-choices="" role="group">
                  {readingChoices.map(([code, key, fallback]) => (
                    <Button className="h-8 min-h-8 px-2 text-label-xs" data-presentation-language={code} data-presentation-state={presentation?.locale_states?.[code]} disabled={presentationSwitchDisabled || busy || openEditors.size > 0} key={code} onClick={() => router.push(`?job_id=${encodeURIComponent(jobId)}&presentation_language=${code}`, { scroll: false })} size="sm" variant="ghost">{t(key, fallback)}</Button>
                  ))}
                </span>
              ) : null}
              {jobId && presentation ? <PlanPresentationRefresh key={`${jobId}:${presentation.master_revision}`} jobId={jobId} patientId={patientId} canAttest={Boolean(presentation.not_ready?.sentences?.length)} staleView={notReady.viewState === 'STALE'} otherLanguage={otherLanguageEdit} revision={presentation.master_revision} enabled={Boolean(canEdit && review && !busy)} offer={presentationRefreshOffer(presentation)} /> : null}
              {/* B2: the doctor writes the sentences this language could not present; one independent check decides. */}
              {jobId && presentation && presentation.not_ready?.sentences?.length ? <PlanSentenceAttestation enabled={Boolean(canEdit && review && !busy)} jobId={jobId} key={`attest:${jobId}:${presentation.master_revision}:${notReady.language}`} language={notReady.language} languageName={requestedName} revision={presentation.master_revision} sentences={presentation.not_ready.sentences} lastAttestation={presentation.not_ready.last_attestation ?? null} /> : null}
            </div>
          </Alert>
          {/* The doctor's review record of this read, exactly when the server's review holds a
              decision: then the decision bar's blocker points at #plan-review-queue and the queue
              must be there (Astra C28 F1). A read whose only blocker is the language version
              (plan-review/1.2.0 presentation_not_ready_*: no decision) withholds the queue, as
              e2e/presentation-blocker-ownership states. The plan body is withheld either way. */}
          {review?.decision_queue.length ? <PlanSafetyBar title={workstationCopy.safetyBar} summary={safetySummary} total={review.counts.total} acute={currentAcute}>{reviewRecord}</PlanSafetyBar> : null}
          {decisionPanel}
        </div>
        <div className="sticky bottom-0 z-[var(--uz-z-sticky-content)] flex min-h-14 min-w-0 flex-wrap items-center gap-x-3 gap-y-2 rounded-b-xl border-t border-line bg-surface-1 px-4 py-2 sm:px-5 print:hidden" data-plan-decision-bar="">
          <div className="min-w-0 flex-1">{statusLine}</div>
          <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">{decisionActions}</div>
        </div>
      </ComposerShell>
    );
  }

  return (
    <DocLangContext.Provider value={documentLangCode}>
      <ComposerShell
        aria-labelledby="plan-band-title"
        /* THE PRINTOUT IS THE HOME PROGRAMME: no controls, no fields, no
           decisions; every tab's content in one column, every section open. */
        className="print:block print:h-auto print:[&_[data-composer-rail]]:hidden print:[&_button:not([data-section-toggle])]:hidden print:[&_fieldset]:hidden print:[&_input]:hidden print:[&_select]:hidden print:[&_textarea]:hidden"
        compact
        current="plan"
        data-plan-workstation=""
        data-plan-language={documentLangCode ?? undefined}
        data-plan-layout="document"
        data-screen="plan"
        data-testid="plan-workspace"
        lang={lang}
      >
        {editable && !presentation ? (
          <div className="border-b border-line bg-surface-1 p-4 print:hidden" data-initial-edit-language="">
            <label className="grid gap-2 text-label-sm">
              {t("planInitialEditLanguage", "Language of your edited text")}
              <select className="max-w-sm rounded-lg border border-line bg-surface-1 p-2" value={declaredEditLanguage} disabled={busy} required onChange={(event) => setInitialEditLanguage({ jobId, language: event.target.value })}>
                <option value="">{t("planInitialEditLanguageChoose", "Choose a language")}</option>
                {languageChoices.map(([code, key, fallback]) => <option key={code} value={code}>{t(key, fallback)}</option>)}
              </select>
            </label>
            <p className="mt-2 text-paragraph-sm text-muted-foreground">{t("planInitialEditLanguageHelp", "Choose the language you are writing in for this first save. This does not translate or replace your text.")}</p>
          </div>
        ) : null}

        {/* ========================================================== HEAD ==
            Whose plan, what it treats, its own figures, and what waits. */}
        <header className="grid gap-1.5 px-5 pt-4 pb-3 sm:px-6" data-plan-identity="" id="plan-identity">
          <div className="plan-identity-grid">
            <p className="m-0 flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-paragraph-xs text-muted-foreground">
              <span className="text-label-xs">{approvedRecord ? c.heroLabelApproved : c.heroLabel}</span>
              {patientIdentity}
              {aiDisclosure?.ai_generated === true ? (
                <span className="inline-flex items-center gap-1" data-head-fact="origin">
                  <RiIcon className="text-sm" name="cpu-line" />
                  {aiDisclosure.requires_clinician_review === true && !approvedRecord ? t("escAiReviewRequired", "AI-generated: clinician review required") : t("planAiGenerated", "AI-generated plan")}
                </span>
              ) : null}
              {escalated ? <StatusBadge icon="error-warning-fill" status="warning">{t("planEscalated", "Escalated")}</StatusBadge> : null}
              {reviewingDoctor ? (
                <span className="inline-flex items-center gap-1" data-head-fact="reviewer">
                  <RiIcon className="text-sm" name="stethoscope-line" />
                  <span translate="no">{reviewingDoctor}</span>
                </span>
              ) : null}
            </p>
            <div className="flex flex-wrap items-center gap-1 print:hidden" data-plan-tools="">
              <Button aria-label={t("planPrint", "Print")} className="size-10" disabled={openEditors.size > 0} onClick={() => window.print()} size="icon" title={openEditors.size > 0 ? t("planPrintBlockedEditing", "Save or cancel the open prescription edit before printing.") : t("planPrint", "Print")} variant="ghost">
                <RiIcon className="text-lg" name="printer-line" />
              </Button>
              <Button aria-label={t("planSaveCopy", "Save a copy")} className="size-10" disabled={openEditors.size > 0} onClick={saveCopy} size="icon" title={openEditors.size > 0 ? t("planCopyBlockedEditing", "Save or cancel the open edit before saving a copy.") : t("planSaveCopy", "Save a copy")} variant="ghost">
                <RiIcon className="text-lg" name="download-2-line" />
              </Button>
            </div>
          </div>
          <div className="flex min-w-0 items-start gap-2">
          <h2 className="m-0 max-w-5xl! text-title-h6! text-foreground [overflow-wrap:anywhere]" data-plan-head-field="diagnosis_short" id="plan-band-title">
            {diagnosis ? <Clin held={heldAt("plan_metadata.diagnosis_short")}>{diagnosis}</Clin> : <span className="sr-only">{t("planRegionLabel", "Rehabilitation plan")}</span>}
          </h2>
          {scaffoldEditable ? <Button aria-label={workstationCopy.editDiagnosis} title={workstationCopy.editDiagnosis} data-plan-edit-diagnosis="" variant="ghost" size="icon" className="size-8 shrink-0" disabled={busy || diagnosisEditor.drafting} onClick={() => diagnosisEditor.startEdit(0)}><RiIcon aria-hidden="true" name="pencil-line" /></Button> : null}
          </div>
          {diagnosisEditor.drafting ? diagnosisEditor.body : null}
          <div className="flex min-w-0 flex-wrap items-center justify-between gap-x-4 gap-y-1">
            <dl className="m-0 flex min-w-0 flex-wrap items-center gap-x-4 gap-y-1 text-paragraph-sm text-muted-foreground" data-plan-stats="">
              {headStats.map((stat) => <div className="contents" data-plan-stat={stat.id} key={stat.id}><dd className="m-0">{stat.node}</dd></div>)}
            </dl>
            {/* THE DECISION COUNT IS SAID ONCE (owner: no duplication): in Doctor
                attention, with the approve bar naming what blocks. FINAL_v2's
                head link "n review items" and its tab badge said it twice more;
                both are dropped here, the tab itself still leads to the review. */}
          </div>
          {timelineField && editable && timelineOpen ? (
            <div className="rounded-[10px] bg-surface-1 p-3 ring-1 ring-line ring-inset print:hidden" data-plan-timeline-editor="" id="plan-timeline-review">
              <TimelineConfirm busy={busy} metadata={meta} onConfirm={async (mutate) => { const saved = await commitPlan(mutate); if (saved) setTimelineOpen(false); return saved; }} phases={phases} planLanguage={documentLangCode || lang} />
            </div>
          ) : null}
          {presentation ? (
            <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1 text-paragraph-xs text-muted-foreground print:hidden" data-plan-presentation="" data-plan-displayed-language={presentation.displayed_language} data-plan-master-revision={presentation.master_revision} role="status">
              <span aria-label={t("planIdentityLanguage", "Plan language")} className="flex flex-wrap items-center gap-1" data-plan-presentation-choices="" role="group">
                <RiIcon className="text-sm" name="translate-2" />
                {readingChoices.map(([code, key, fallback]) => (
                  <Button aria-pressed={presentation.displayed_language === code} className="h-8 min-h-8 px-2 text-label-xs aria-pressed:bg-weak aria-pressed:text-primary" data-presentation-language={code} data-presentation-state={presentation.locale_states?.[code]} disabled={presentationSwitchDisabled || !jobId || openEditors.size > 0 || busy} key={code} onClick={() => { if (!presentationSwitchDisabled && jobId && !openEditors.size && !busy) router.push(`?job_id=${encodeURIComponent(jobId)}&presentation_language=${code}`, { scroll: false }); }} size="sm" variant="ghost">{t(key, fallback)}</Button>
                ))}
              </span>
              {presentationNote ? <span className="min-w-[16rem] flex-1">{presentationNote}</span> : null}
              {jobId ? <PlanPresentationRefresh key={`${jobId}:${presentation.master_revision}`} jobId={jobId} patientId={patientId} readyView rewrite={rewriteSentences} onPanel={setRewritePanel} revision={presentation.master_revision} enabled={Boolean(canEdit && review && !busy && !openEditors.size)} offer={presentationRefreshOffer(presentation)} /> : null}
            </div>
          ) : documentLanguage ? (
            <p className="m-0 text-paragraph-xs text-muted-foreground" data-head-fact="language">{t("planIdentityLanguage", "Plan language")}: {displayedLanguage ?? documentLanguage}</p>
          ) : null}
          {/* Outside the role="status" row above: a screen reader must not read the whole panel out when it appears. */}
          {presentation && rewriteSentences && rewritePanel ? <PlanUnconfirmedSentences key={`${presentation.master_revision}:${rewriteSentences.sentences.map((row) => row.language ?? "").join(",")}`} enabled={Boolean(canEdit && review && !busy && !openEditors.size)} language={rewriteSentences.language} languageName={rewriteSentences.languageName} onSave={rewriteSentences.onSave} sentences={rewriteSentences.sentences} unconfirmed={rewritePanel.unconfirmed} /> : null}
          {/* PRINT ONLY. An export says what it is: a draft, an approved plan, a
              rejected one, with its revision and the moment it was printed. */}
          <p className="m-0 hidden w-full text-paragraph-sm print:block" data-print-status="">
            {t("planPrintStatus", "Status")}: {lifecycleLabel}
            {typeof revision === "number" ? ` · ${fill(t("planPrintRevision", "revision {n}"), { n: revision })}` : ""}
            {" · "}
            {fill(t("planPrintedAt", "printed {when}"), { when: formatDateTime(lang, new Date().toISOString()) })}
          </p>
        </header>

        <nav aria-label={c.navLabel} className="plan-section-nav print:hidden" data-plan-strip="" data-plan-navigation="">
          <PlanReviewRailToggle count={railTasks.length} label={railCopy.title} onToggle={setRailOpen} open={railOpen} />
          {workspaceNav.map(({ id, label }, index) => <a href={"#" + id} aria-current={activeNavigation === index ? "location" : undefined} data-plan-nav={id} key={id} onClick={(event) => { event.preventDefault(); window.history.replaceState(null, "", "#" + id); jumpToSection(id); }}>{label}</a>)}
        </nav>

        {/* ========================================================== BODY == */}
        <div className="@container flex min-w-0 flex-1 flex-col gap-5 px-5 py-5 sm:px-6 print:overflow-visible [&>*]:shrink-0" data-plan-main="">
          {/* The review panel precedes the plan in the DOM so the keyboard reaches it right after the strip (Astra K-2); the grid places it beside the plan. */}
          <PlanReviewRail
            approvable={review ? review.readiness.approvable : null}
            stateLabels={presentationStateLabels}
            blockers={railBlockers}
            copy={railCopy}
            decided={review ? review.counts.decided : null}
            evidence={{ claims: claimItems.length, references: references.length }}
            languages={presentation ? readingChoices.map(([code, key, fallback]) => ({ code, label: t(key, fallback), state: String(presentation.locale_states?.[code] ?? "UNAVAILABLE") })) : null}
            onBlocker={railJumpTo}
            onJump={railJump}
            onResolve={railResolve}
            onToggle={setRailOpen}
            open={railOpen}
            revisionLabel={typeof revision === "number" ? `${t("planIdentityRevision", "Revision")} ${revision}` : null}
            saveState={railSaveState}
            stateBadge={<StatusBadge data-plan-rail-state={stateKey} icon={stateIcon} status={stateStatus}>{stateLabel}</StatusBadge>}
            tasks={railTasks}
            total={review ? review.counts.total : null}
          />
          <div className="contents" data-plan-column="">
          {/* The glance line and the safety bar head the plan column (the workstation's 70 %), under the sticky strip. */}
          <PlanGlance cells={glanceCells} label={glanceCopy.label} showAll={glanceCopy.showAll} showLess={glanceCopy.showLess} />
          <PlanSafetyBar title={workstationCopy.safetyBar} summary={safetySummary} total={review?.counts.total} acute={currentAcute}>{safetyContent}</PlanSafetyBar>
          {/* Decision 2 (2026-10-16): a delivered language may hold sentences the independent check did not
              confirm. They are shown as held, by sentence, and the doctor attests or edits them. */}
          {jobId && presentation && !notReady && presentation.held_sentences?.length ? (
            <Alert data-plan-held-sentences={presentation.displayed_language} role="status" size="large" status="warning" title={<span id="plan-held-title">{t("planHeldSentencesTitle", "Sentences awaiting your confirmation")}</span>} variant="lighter">
              <div className="flex min-w-0 flex-col gap-3">
                <p className="m-0 text-paragraph-sm text-muted-foreground">{t("planHeldSentencesBody", "The independent check did not confirm these sentences in this language. The plan is shown with them marked; confirm or rewrite each one before approval.")}</p>
                <PlanSentenceAttestation enabled={Boolean(canEdit && review && !busy && !presentation.attestation_pending)} jobId={jobId} key={`held:${jobId}:${presentation.master_revision}:${presentation.displayed_language}`} language={presentation.displayed_language} languageName={heldLanguageName} revision={presentation.master_revision} sentences={presentation.held_sentences} lastAttestation={presentation.last_attestation ?? null} />
              </div>
            </Alert>
          ) : null}
          {unrecognizedPlanFields > 0 && !noPlanGenerated ? <p className="m-0 rounded-md border border-line p-3 text-paragraph-sm text-warning-soft-foreground" data-plan-unrecognized-content="" role="status">{t("planUnrecognizedContent")}</p> : null}
          {/* A fail-closed verdict produces NO plan body; its reason leads. */}
          {abstention ? (
            <Alert data-plan-abstention="" role="alert" size="large" status="error" title={t("planAbstained", "No plan was generated for this case")} variant="lighter">
              <Clin held={heldAt("abstention_reason")}>{abstention}</Clin>
            </Alert>
          ) : null}
          {editProvenance}
          {failure ? (
            <Alert role="alert" size="large" status="error" variant="lighter">
              {typeof failure === "string" ? <p className="m-0">{failure}</p> : <RefusalText refusal={failure} showDiagnostics={false} />}
            </Alert>
          ) : null}
          <p aria-live="polite" className="sr-only" data-plan-saved="" role="status">
            {savedNote}
          </p>
          {workspaceDocument}
          </div>
        </div>

        {/* ========================================================== FOOT ==
            The plan's state and revision, the first thing that still blocks
            the decision, and the decision's own actions, pinned at the foot. */}
        <div
          className="sticky bottom-0 z-[var(--uz-z-sticky-content)] flex min-h-14 min-w-0 flex-wrap items-center gap-x-3 gap-y-2 rounded-b-xl border-t border-line bg-surface-1 px-4 py-2 @container/bar sm:px-5 print:hidden"
          data-plan-decision-bar=""
        >
          <div className="min-w-0 flex-1">{statusLine}</div>
          <div className="flex min-w-0 flex-wrap items-center justify-end gap-2">
            {/* The owner's reference plan screen (FINAL_v2) carries "Patient preview": what the patient
                will receive, before approval. f2d8d5d1 dropped it from the compact bar (unreachable since). */}
            {jobId && phases.length ? <PatientPreviewButton jobId={jobId} key={`${jobId}:${revision ?? "unknown"}`} patientName={patientDisplayName} /> : null}
            {decisionActions}
          </div>
        </div>
      </ComposerShell>
    </DocLangContext.Provider>
  );
}
