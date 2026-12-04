"use client";

/**
 * GENERATE BROADLY, WARN PRECISELY — the review state on top of the plan.
 *
 * The server generates the complete clinician-facing plan for every clinical
 * case and signs a review record beside it (`__meta.artifact.safety_review`,
 * backend safety_review.py):
 *
 * - ACUTE_ACTIVATION_REVIEW: the first call judged a current, unresolved acute
 *   condition present. A dominant red warning leads the plan; the plan cannot
 *   be approved for the patient until the doctor records that activation is
 *   permitted, with a note (`plan_metadata.acute_review_decision`, consumed by
 *   the edit use case into `__meta.acute_review`).
 * - DOCTOR_ATTENTION: something uncertain or conflicting; a quiet notice, no gate.
 * - NORMAL: nothing is shown.
 *
 * The warning is never removed by the decision: after it, the same record is
 * shown with who permitted activation, when, and why.
 */
import { useState } from "react";

import { Button } from "@/components/uz/primitives";
import { Callout } from "@/components/uz/plan-review-parts";
import { Clin, type HeldSentenceMarker } from "@/components/uz/plan-doc-lang";
import { alertTone, safetyReviewSeverity, type AlertSeverity } from "@/lib/alert-severity";
import { useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import type { PlanReview, ReviewDecisionItem } from "@/lib/plan-review-contract";
import { PLAN_REVIEW_QUEUE_COPY } from "@/lib/plan-review-queue-copy";
import { queueTaskDecision } from "@/lib/plan-review-queue";

type Dict = Record<string, unknown>;

export const ACUTE = "ACUTE_ACTIVATION_REVIEW";
export const ATTENTION = "DOCTOR_ATTENTION";
const PERMITTED = "ACTIVATION_PERMITTED";

const dict = (value: unknown): Dict => (value && typeof value === "object" && !Array.isArray(value) ? (value as Dict) : {});
const str = (value: unknown): string => (typeof value === "string" ? value.trim() : "");
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
const CONTENT_UNAVAILABLE = {
  en: 'The server listed this review task but did not provide its clinical detail here. Check the source record before making a decision.',
  ru: 'Сервер указал эту задачу проверки, но не предоставил здесь клинические подробности. Перед решением проверьте исходную запись.',
  uz: 'Server bu tekshiruv vazifasini koʻrsatdi, ammo bu yerda klinik tafsilotlarni taqdim etmadi. Qaror qabul qilishdan oldin asl yozuvni tekshiring.',
  'uz-Cyrl': 'Сервер бу текширув вазифасини кўрсатди, аммо бу ерда клиник тафсилотларни тақдим этмади. Қарор қабул қилишдан олдин асл ёзувни текширинг.',
} as const;

function MissingReviewContent() {
  const { lang } = useLanguage();
  return <p className="m-0 text-paragraph-sm text-muted-foreground" data-review-content-unavailable="">{CONTENT_UNAVAILABLE[lang]}</p>;
}

/** Status and actions come only from a validated, revision-bound projection.
 * Legacy clinical material remains readable without inventing a pending task. */
function ReviewTaskStatus({ task, informational = false, editable }: { task?: ReviewDecisionItem; informational?: boolean; editable: boolean }) {
  const { lang } = useLanguage();
  const copy = PLAN_REVIEW_QUEUE_COPY[lang];
  return <p className="m-0 text-paragraph-xs text-muted-foreground" data-safety-task-status={task ? (informational ? "informational" : task.current_decision === null ? "unrecorded" : "recorded") : "unavailable"}>
    {task ? `${informational ? copy.gates[task.gate] : queueTaskDecision(task, lang)} · ${copy.severity[task.severity]}${editable ? ` · ${task.blocks_approval ? copy.blocks : copy.doesNotBlock}` : ""}` : copy.unavailable}
  </p>;
}

function textAtPath(result: Dict, path: string): string {
  let current: unknown = result;
  for (const key of path.replace(/\[(\d+)\]/g, ".$1").split(".")) {
    if (!current || typeof current !== "object" || !Object.hasOwn(current, key) || ["__proto__", "prototype", "constructor"].includes(key)) return "";
    current = (current as Dict)[key];
  }
  return str(current);
}

export type SafetyReview = {
  state: string;
  /** How loudly the record is shown (lib/alert-severity): an acute concern, certain or not, is critical (red). */
  severity: AlertSeverity;
  reason: string;
  /* A-04: the review's prose is shown only in the reader's language; NOT_READY means it is not yet
     presented in this language (the engine never substitutes English). */
  languageNotReady: boolean;
  languageHeld: boolean;
  heldPathsBySource: Record<string, string>;
  integrityCodes: string[];
  concerns: Array<{ rule_id: string; state: string; currency: string; concern: string; citation: string; urgency: string; required_action: string; reassessment: string[]; reassessmentIndices: number[]; quotes: string[]; missing: string[]; missingIndices: number[] }>;
  missingFacts: string[];
  missingFactIndices: number[];
  contradictions: string[];
  contradictionIndices: number[];
  decision: { decision: string; note: string; doctorName: string; at: string } | null;
};

/** The signed review record, or null for plans generated before it existed. */
export function safetyReviewOf(result: Dict): SafetyReview | null {
  const meta = dict(result.__meta);
  const record = dict(dict(meta.artifact).safety_review);
  const state = str(record.state);
  if (!state) return null;
  const decision = dict(meta.acute_review);
  return {
    state,
    severity: safetyReviewSeverity(record),
    reason: str(record.reason),
    languageNotReady: str(dict(record.localization).state) === "NOT_READY",
    /* Decision 2 (engine held_sentences): the review is shown in this language with a sentence the
       independent check did not confirm; it is presented as held, never as verified. */
    languageHeld: str(dict(record.localization).verification) === "held",
    heldPathsBySource: Object.fromEntries(list(dict(meta.artifact).disclosure_provenance).map(dict)
      .filter(row => row.source_kind === "assessment_safety_review" && row.verification === "held" && str(row.source_path) && str(row.disclosure_id))
      .map(row => [str(row.source_path), `disclosure.${str(row.disclosure_id)}`])),
    integrityCodes: list(record.integrity_codes).map(str).filter(Boolean),
    concerns: list(record.concerns).map((row) => {
      const c = dict(row);
      return {
        rule_id: str(c.rule_id),
        state: str(c.state),
        currency: str(c.currency),
        concern: str(c.concern),
        /* T4 (engine 11d99c7): "verified" when the concern's own quotation is
           in the source, "unverified" when the words are kept but their
           quotation is not (grounded only by supporting_evidence). */
        citation: str(c.concern_citation),
        /* v2 safety_review.py:208 (localized at safety_review_localization.py:25):
           the urgency the first call stated for this concern, from the case.
           No screen read it. */
        urgency: str(c.urgency),
        required_action: str(c.required_action),
        reassessment: list(c.reassessment_criteria).map(str).filter(Boolean),
        reassessmentIndices: list(c.reassessment_criteria).flatMap((value, index) => str(value) ? [index] : []),
        quotes: list(c.supporting_evidence).map((ev) => str(dict(ev).source_quote)).filter(Boolean),
        missing: list(c.missing_information).map(str).filter(Boolean),
        missingIndices: list(c.missing_information).flatMap((value, index) => str(value) ? [index] : []),
      };
    }),
    missingFacts: list(record.blocking_missing_facts).map(str).filter(Boolean),
    missingFactIndices: list(record.blocking_missing_facts).flatMap((value, index) => str(value) ? [index] : []),
    contradictions: list(record.contradictions).map(str).filter(Boolean),
    contradictionIndices: list(record.contradictions).flatMap((value, index) => str(value) ? [index] : []),
    decision: str(decision.decision)
      ? { decision: str(decision.decision), note: str(decision.note), doctorName: str(decision.doctor_name), at: str(decision.at) }
      : null,
  };
}

/** True while an acute-flagged plan still waits for the doctor's activation decision. */
export function acuteReviewAwaiting(result: Dict): boolean {
  const review = safetyReviewOf(result);
  return review?.state === ACUTE && review.decision?.decision !== PERMITTED;
}


/* Items the first call wrote as separate sentences stay separate: joined with
   "; " they read "vital signs.; ECG" (staging, 30 Sep 2026). One item is a line. */
function LabelledList({ items, label, marker }: { items: string[]; label: string; marker?: (index: number) => HeldSentenceMarker | undefined }) {
  if (!items.length) return null;
  if (items.length === 1)
    return (
      <p className="m-0 text-paragraph-sm">
        <span className="text-label-xs text-muted-foreground" data-field-label="">{label}: </span>
        <Clin held={marker?.(0)}>{items[0]}</Clin>
      </p>
    );
  return (
    <div className="grid gap-0.5 text-paragraph-sm">
      <span className="text-label-xs text-muted-foreground" data-field-label="">{label}</span>
      <ul className="m-0 grid list-disc gap-0.5 pl-5">
        {items.map((item, index) => (
          <li className="[overflow-wrap:anywhere]" data-safety-item="" key={index}>
            <Clin held={marker?.(index)}>{item}</Clin>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Concerns({ review }: { review: SafetyReview }) {
  const { t } = useLanguage();
  const heldAt = (sourcePath: string): HeldSentenceMarker | undefined => {
    const path = review.heldPathsBySource[sourcePath];
    return path ? { path, label: t("planHeldSentenceLabel", "Not verified — confirm or edit") } : undefined;
  };
  const stateLabel: Record<string, string> = {
    PRESENT: t("planSafetyStatePresent", "Appears current"),
    UNCERTAIN: t("planSafetyStateUncertain", "Uncertain — current or not is not established"),
    CONTRADICTED: t("planSafetyStateContradicted", "Contradicted by other information"),
  };
  /* Whether the concern is happening NOW is what decides the warning; how
     certain its diagnosis is (`state`) is secondary and shown only when the
     first call gave no currency (older plans). */
  const currencyLabel: Record<string, string> = {
    CURRENT_UNRESOLVED: t("planSafetyCurrent", "Current — not yet assessed or resolved"),
    UNCLEAR: t("planSafetyUnclear", "Unclear whether this is current"),
  };
  /* Said once when every concern shares it (each fact once). */
  const sharedCurrency = review.concerns.length > 1 && review.concerns.every((c) => c.currency && c.currency === review.concerns[0].currency) ? review.concerns[0].currency : "";
  return (
    <div className="grid gap-3">
      {sharedCurrency && currencyLabel[sharedCurrency] ? <p className="m-0 text-paragraph-xs text-muted-foreground" data-safety-currency={sharedCurrency}>{currencyLabel[sharedCurrency]}</p> : null}
      {review.languageNotReady ? (
        <p className="m-0 text-paragraph-sm text-warning-soft-foreground" data-safety-review-language="not-ready">
          {t("planSafetyReviewLanguageNotReady", "The written safety review is not yet confirmed in this language, so its sentences are not shown here. The concerns, their states and the quoted source stay visible.")}
        </p>
      ) : null}
      {review.languageHeld ? (
        <p className="m-0 text-paragraph-sm text-warning-soft-foreground" data-safety-review-language="held">
          {t("planSafetyReviewLanguageHeld", "A sentence of this written safety review was not confirmed by the independent check in this language. It is shown here as held; confirm or rewrite it in the list of sentences awaiting your confirmation before approval.")}
        </p>
      ) : null}
      {review.reason ? (
        <p className="m-0 [overflow-wrap:anywhere]">
          <Clin held={heldAt("reason")}>{review.reason}</Clin>
        </p>
      ) : null}
      {review.concerns.length ? (
        <ul className="m-0 grid list-none gap-2 p-0" data-safety-concerns="">
          {review.concerns.map((c, index) => (
            <li className="grid gap-1 rounded-[10px] bg-bg px-3 py-2 ring-1 ring-line ring-inset" data-safety-concern={c.rule_id} key={`${c.rule_id}-${index}`}>
              <p className="m-0 flex flex-wrap items-baseline gap-x-2 text-label-sm text-foreground">
                {/* A concern the assessment did not word is named in the interface's own
                    language; its rule id is a code, never shown as English words. */}
                {c.concern ? <Clin held={heldAt(`concerns.${index}.concern`)}>{c.concern}</Clin> : <span className="text-paragraph-xs text-muted-foreground" data-concern-unworded={c.rule_id}>{currencyLabel[c.currency] ?? stateLabel[c.state] ?? null}</span>}
                {c.concern && c.citation === "unverified" ? <span className="text-paragraph-xs font-normal text-warning-soft-foreground" data-concern-citation="unverified">{t("planSafetyConcernUnverified", "Quotation not found in the source: these words are the assessment's, grounded only by the evidence below.")}</span> : null}
                {sharedCurrency || !c.concern ? null : <span className="text-paragraph-xs text-muted-foreground">{currencyLabel[c.currency] ?? stateLabel[c.state] ?? null}</span>}
              </p>
              {c.quotes.map((quote, i) => (
                <blockquote className="m-0 border-l-2 border-line pl-2 text-paragraph-sm text-muted-foreground [overflow-wrap:anywhere]" key={i}>
                  “<Clin>{quote}</Clin>”
                </blockquote>
              ))}
              {c.urgency ? (
                <p className="m-0 text-paragraph-sm" data-safety-urgency="">
                  <span className="text-label-xs text-muted-foreground" data-field-label="">{t("planSafetyUrgency", "Urgency")}: </span>
                  <Clin held={heldAt(`concerns.${index}.urgency`)}>{c.urgency}</Clin>
                </p>
              ) : null}
              {c.required_action ? (
                <p className="m-0 text-paragraph-sm">
                  <span className="text-label-xs text-muted-foreground" data-field-label="">{t("planSafetyVerify", "What to verify")}: </span>
                  <Clin held={heldAt(`concerns.${index}.required_action`)}>{c.required_action}</Clin>
                </p>
              ) : null}
              <LabelledList items={c.missing} marker={item => heldAt(`concerns.${index}.missing_information.${c.missingIndices[item]}`)} label={t("planSafetyMissing", "Not stated in the record")} />
              <LabelledList items={c.reassessment} marker={item => heldAt(`concerns.${index}.reassessment_criteria.${c.reassessmentIndices[item]}`)} label={t("planSafetyReassess", "Reassess when")} />
            </li>
          ))}
        </ul>
      ) : null}
      <LabelledList items={review.missingFacts} marker={item => heldAt(`blocking_missing_facts.${review.missingFactIndices[item]}`)} label={t("planSafetyBlockingMissing", "Needed to decide whether it is safe to start")} />
      <LabelledList items={review.contradictions} marker={item => heldAt(`contradictions.${review.contradictionIndices[item]}`)} label={t("planSafetyConflicts", "Conflicting information")} />
    </div>
  );
}

/* BARE: the body only, for the one review-task record that owns this task
   (plan-review-tasks.tsx, UI-R1). The task's status line and frame are the
   record's; drawing them here as well was the second rendering. */
export function PlanSafetyReview({ result, review: contractReview, editable, busy, onDecide, bare = false }: {
  result: Dict;
  review?: PlanReview;
  editable: boolean;
  busy: boolean;
  onDecide: (mutate: (draft: Dict) => void) => Promise<boolean>;
  bare?: boolean;
}) {
  const { t, lang } = useLanguage();
  const record = safetyReviewOf(result);
  const task = contractReview?.decision_queue.find(item => item.kind === "acute_review");
  const copy = PLAN_REVIEW_QUEUE_COPY[lang];
  const [note, setNote] = useState("");
  if (!task && (!record || record.state === "NORMAL")) return null;
  const recorded = task?.current_decision !== null && task?.current_decision !== undefined;
  const mayPermit = editable && !!task?.allowed_actions.includes("permit_activation");
  const submit = async () => {
    const text = note.trim();
    if (!mayPermit || busy || !text) return;
    const ok = await onDecide((draft) => {
      const meta = dict(draft.plan_metadata);
      draft.plan_metadata = meta;
      meta.acute_review_decision = { decision: PERMITTED, note: text };
      // The server writes its review record; state changes only after readback.
    });
    if (ok) setNote("");
  };
  const body = (
      <div className="grid gap-3" id="plan-acute-review-title" data-safety-review={bare ? record?.state ?? ACUTE : undefined} data-acute-decided={bare ? (task ? String(recorded) : "unknown") : undefined}>
        {bare ? null : <ReviewTaskStatus editable={editable} task={task} />}
        {record?.integrityCodes.includes("ACUTE_FINDING_CONFLICTS_WITH_STATUS") ? <p className="m-0 text-paragraph-sm" data-acute-integrity-notice="conflicting-finding">{t("planAcuteFindingConflict", "The overall acute-status assessment conflicts with an individual finding. Review the concern and resolve the disagreement before permitting activation.")}</p> : null}
        {record?.integrityCodes.includes("CONCERN_WITHOUT_WORDS") ? <p className="m-0 text-paragraph-sm" data-acute-integrity-notice="concern-without-words">{t("planAcuteConcernWithoutWords", "The assessment marked a current acute concern without stating its words. Read the case source before permitting activation.")}</p> : null}
        {record?.integrityCodes.includes("ACUTE_STATUS_WITHOUT_FINDING") ? <p className="m-0 text-paragraph-sm" data-acute-integrity-notice="missing-finding">{t("planAcuteStatusWithoutFinding", "The overall assessment reports a current unresolved acute concern, but its supporting finding is missing. Review the source before permitting activation.")}</p> : null}
        {record ? <Concerns review={record} /> : null}
        {task && !record ? <MissingReviewContent /> : null}
        {record?.decision ? <div className="grid gap-1 rounded-[10px] bg-bg px-3 py-2 ring-1 ring-line ring-inset" data-acute-decision="">
          {record.decision.doctorName || record.decision.at ? <p className="m-0 text-paragraph-xs text-muted-foreground">
            {record.decision.doctorName}{record.decision.at ? ` · ${formatDateTime(lang, record.decision.at)}` : ""}
          </p> : null}
          {record.decision.note ? <p className="m-0 text-paragraph-sm [overflow-wrap:anywhere]"><Clin>{record.decision.note}</Clin></p> : null}
        </div> : null}
        {mayPermit ? <div className="grid gap-2" data-acute-decision-form="">
          <label className="grid gap-1 text-label-sm text-foreground" htmlFor="plan-acute-note">
            {t("planAcuteNoteLabel", "How was the concern assessed? (required)")}
            <textarea className="min-h-20 w-full resize-y rounded-[10px] bg-bg px-3 py-2 text-paragraph-sm text-foreground ring-1 ring-line ring-inset focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              data-acute-note="" disabled={busy} id="plan-acute-note" maxLength={2000} onChange={event => setNote(event.target.value)} value={note} />
          </label>
          <div className="flex flex-wrap justify-end gap-2">
            <Button data-acute-permit="" disabled={busy || !note.trim()} onClick={submit} size="sm" variant="primary">{t("planAcutePermit", "Record: activation permitted")}</Button>
          </div>
        </div> : null}
      </div>
  );
  if (bare) return body;
  return (
    <Callout
      data-alert-severity={task?.severity ?? "unknown"}
      data-safety-review={record?.state ?? ACUTE}
      data-acute-decided={task ? String(recorded) : "unknown"}
      label={task ? copy.kinds.acute_review : copy.sections.safety}
      role={task?.severity === "critical" ? "alert" : undefined}
      tone={task ? alertTone(task.severity) : "neutral"}
    >
      {body}
    </Callout>
  );
}

/* REQUIRED DISCLOSURES CARRIED BY THE SERVER'S OWN SENTENCE
   (`__meta.artifact.disclosure_provenance` rows with verification
   "server_source_sentence"). Approval refuses until the doctor confirms them
   (approval_use_case.disclosures_awaiting_doctor); the confirmation is an
   ordinary revision-bound edit carrying `plan_metadata.disclosures_confirmed`,
   recorded by the server in `__meta.disclosure_confirmation`. Until 30 Sep 2026
   no screen offered this, so such a plan could not be approved at all. */
export function disclosuresAwaiting(result: Dict): string[] {
  const meta = dict(result.__meta);
  if (str(dict(meta.disclosure_confirmation).state) === "CONFIRMED") return [];
  return list(dict(meta.artifact).disclosure_provenance)
    .map(dict)
    .filter((row) => str(row.verification) === "server_source_sentence")
    .map((row) => str(row.text))
    .filter(Boolean);
}

/* WORDS WITHHELD FROM THE MODEL CALLS (`__meta.safety.source_preparation_notices`,
   code SOURCE_PREPARATION_REDACTION). Potentially identifying source text
   was withheld at the privacy boundary (backend
   app/core/phi_deid.py), so the plan was prepared without them and cannot
   appear fully assessed. The current server contract carries this warning
   as a read-only informational note. A control is offered only if the server
   explicitly supplies a decision with that action. Only the server's
   localized detail is shown; the withheld words are never stored. */
function sourcePreparationNotices(result: Dict): Dict[] {
  return list(dict(dict(result.__meta).safety).source_preparation_notices)
    .map(dict)
    .filter((row) => str(row.code) === "SOURCE_PREPARATION_REDACTION");
}

export function sourcePreparationAwaiting(result: Dict): boolean {
  if (str(dict(dict(result.__meta).source_preparation_review).state) === "REVIEWED") return false;
  return sourcePreparationNotices(result).length > 0;
}

export function SourcePreparationReview({
  result,
  review,
  editable,
  busy,
  onConfirm,
  bare = false,
}: {
  result: Dict;
  review?: PlanReview;
  editable: boolean;
  busy: boolean;
  onConfirm: (mutate: (draft: Dict) => void) => Promise<boolean>;
  /** The body only, inside its one review-task record (plan-review-tasks.tsx). */
  bare?: boolean;
}) {
  const { t, lang } = useLanguage();
  const notices = sourcePreparationNotices(result).filter((row) => str(row.detail));
  const decision = review?.decision_queue.find(item => item.kind === "source_preparation");
  const task = decision ?? review?.notes.find(item => item.kind === "source_preparation");
  const informational = !!task && !decision;
  if (!notices.length && !task) return null;
  const canConfirm = editable && !!decision?.allowed_actions.includes("record_review");
  const body = (
      <div className="grid gap-2" data-source-preparation-notice={bare ? "" : undefined}>
        {bare ? null : <ReviewTaskStatus editable={editable} task={task} informational={informational} />}
        {task && !notices.length ? <MissingReviewContent /> : null}
        {notices.map((notice, index) => (
          <p className="m-0" key={index} lang={str(notice.detail_language) || undefined}>
            {str(notice.detail)}
          </p>
        ))}
        {canConfirm ? (
          <div className="flex flex-wrap justify-end gap-2">
            <Button
              data-source-preparation-review-submit=""
              disabled={busy}
              onClick={() => canConfirm && !busy &&
                onConfirm((draft) => {
                  const meta = dict(draft.plan_metadata);
                  draft.plan_metadata = meta;
                  meta.source_preparation_reviewed = true;
                })
              }
              size="sm"
              variant="primary"
            >
              {t("planSourcePreparationConfirm", "I have checked the original case text")}
            </Button>
          </div>
        ) : null}
      </div>
  );
  if (bare) return body;
  return (
    <Callout
      data-source-preparation-notice=""
      data-source-preparation-review={task ? (informational ? "informational" : task.current_decision === null ? "pending" : "recorded") : "unavailable"}
      data-alert-severity={task?.severity ?? "unknown"}
      label={PLAN_REVIEW_QUEUE_COPY[lang].kinds.source_preparation}
      role={task?.severity === "critical" ? "alert" : "note"}
      tone={task ? alertTone(task.severity) : "neutral"}
    >
      {body}
    </Callout>
  );
}


export function DisclosureConfirm({
  result,
  review,
  editable,
  busy,
  onConfirm,
  bare = false,
}: {
  result: Dict;
  review?: PlanReview;
  editable: boolean;
  busy: boolean;
  onConfirm: (mutate: (draft: Dict) => void) => Promise<boolean>;
  /** The body only, inside its one review-task record (plan-review-tasks.tsx). */
  bare?: boolean;
}) {
  const { t, lang } = useLanguage();
  const decision = review?.decision_queue.find(item => item.kind === "disclosure");
  const task = decision ?? review?.notes.find(item => item.kind === "disclosure");
  const informational = !!task && !decision;
  const provenance = list(dict(dict(result.__meta).artifact).disclosure_provenance).map(dict);
  const sentences = [...new Set([
    ...provenance.filter(row => str(row.verification) === "server_source_sentence").map(row => str(row.text) || textAtPath(result, str(row.claim_path))),
    ...(task?.targets ?? []).map(path => textAtPath(result, path)),
  ].filter(Boolean))];
  if (!sentences.length && !task) return null;
  const canConfirm = editable && !!decision?.allowed_actions.includes("confirm");
  const body = (
      <div className="grid gap-2">
        {bare ? null : <ReviewTaskStatus editable={editable} task={task} informational={informational} />}
        {task && !sentences.length ? <MissingReviewContent /> : null}
        <ul className="m-0 grid list-disc gap-1 pl-5">
          {sentences.map((text, index) => (
            <li className="[overflow-wrap:anywhere]" data-safety-item="" key={index}>
              <Clin>{text}</Clin>
            </li>
          ))}
        </ul>
        {canConfirm ? (
          <div className="flex flex-wrap justify-end gap-2">
            <Button
              data-disclosure-confirm-submit=""
              disabled={busy}
              onClick={() => canConfirm && !busy &&
                onConfirm((draft) => {
                  const meta = dict(draft.plan_metadata);
                  draft.plan_metadata = meta;
                  meta.disclosures_confirmed = true;
                })
              }
              size="sm"
              variant="primary"
            >
              {t("planDisclosuresConfirm", "Confirm these statements")}
            </Button>
          </div>
        ) : null}
      </div>
  );
  if (bare) return body;
  return (
    <Callout data-disclosure-confirm="" data-alert-severity={task?.severity ?? "unknown"} label={PLAN_REVIEW_QUEUE_COPY[lang].kinds.disclosure} tone={task ? alertTone(task.severity) : "neutral"}>
      {body}
    </Callout>
  );
}
