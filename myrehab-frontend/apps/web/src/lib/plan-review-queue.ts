import type { PlanReview, ReviewDecisionItem } from './plan-review-contract';
import { PLAN_REVIEW_QUEUE_COPY, type PlanReviewQueueLanguage } from './plan-review-queue-copy';

const sectionByHead: Record<string, string> = {
  plan_metadata: 'overview', case_facts: 'context', goals: 'goals', phases: 'phases',
  medication_schedule: 'meds', drug_interactions: 'interactions', diet_plan: 'diet',
  safety_alerts: 'safety', findings: 'findings', assessments: 'assessments',
  claim_provenance: 'evidence', references: 'evidence',
};
const position = (value: string | undefined): number | null => value !== undefined && /^(0|[1-9]\d*)$/.test(value) && Number.isSafeInteger(Number(value) + 1) ? Number(value) + 1 : null;
export function queueText(template: string, values: Record<string, number>): string {
  return template.replace(/\{(\w+)\}/g, (token, key: string) => Object.hasOwn(values, key) ? String(values[key]) : token);
}

/** Controlled headings and actual supplied positions only. Never display an
 * untranslated diagnostic code, reason, arbitrary details or clinician note. */
export function queueTaskContext(task: ReviewDecisionItem, lang: PlanReviewQueueLanguage): string {
  const copy = PLAN_REVIEW_QUEUE_COPY[lang];
  const headings = task.targets.flatMap(path => {
    const parts = path.replace(/\[(\d+)\]/g, '.$1').split('.');
    const phaseNumber = position(parts[1]);
    const exerciseNumber = position(parts[3]);
    if (parts[0] === 'phases' && phaseNumber !== null) {
      const phase = queueText(copy.phase, { n: phaseNumber });
      return [parts[2] === 'exercises' && exerciseNumber !== null
        ? `${phase} · ${queueText(copy.exercise, { n: exerciseNumber })}` : phase];
    }
    const key = Object.hasOwn(sectionByHead, parts[0]) ? sectionByHead[parts[0]] : null;
    return key && copy.sections[key] ? [copy.sections[key]] : [];
  });
  return [...new Set(headings)].join(' · ') || copy.contextFallback;
}

export type RecordedFindingDisposition = { disposition: 'acknowledged' | 'amended' | 'stopped'; note: string };

/** The validated task belongs to the current projection. A preserved record
 * may have been written earlier: backend content binding decides if it holds.
 * A future/malformed recording revision cannot be a record of this task. */
function currentRecordedDecision(task: ReviewDecisionItem) {
  const decision = task.current_decision;
  if (!decision) return null;
  const revision = decision.revision;
  return revision === undefined || typeof revision === 'number' && Number.isSafeInteger(revision) && revision >= 0 && revision <= task.revision ? decision : null;
}

/** Read only this server task's finding IDs. Group decisions retain each
 * finding's disposition; missing/unknown entries never inherit a neighbor's. */
export function queueFindingDispositions(task: ReviewDecisionItem): Record<string, RecordedFindingDisposition> {
  const values: Record<string, RecordedFindingDisposition> = {};
  const decision = currentRecordedDecision(task);
  if (!decision) return values;
  const grouped = decision.dispositions;
  const hasGroup = Object.hasOwn(decision, 'dispositions');
  for (const id of task.finding_ids) {
    const disposition = hasGroup
      ? (grouped && typeof grouped === 'object' && !Array.isArray(grouped) && Object.hasOwn(grouped, id) ? grouped[id] : undefined)
      : decision.disposition ?? decision.decision;
    if (disposition === 'acknowledged' || disposition === 'amended' || disposition === 'stopped') {
      values[id] = { disposition, note: typeof decision.note === 'string' ? decision.note : '' };
    }
  }
  return values;
}

export function queueTaskDecision(task: ReviewDecisionItem, lang: PlanReviewQueueLanguage): string {
  const copy = PLAN_REVIEW_QUEUE_COPY[lang];
  const decision = currentRecordedDecision(task);
  if (!decision) return copy.noDecision;
  const dispositions = queueFindingDispositions(task);
  const groupValues = Object.values(dispositions).map(value => value.disposition);
  const recorded = Object.hasOwn(decision, 'dispositions')
    ? (groupValues.length === task.finding_ids.length && new Set(groupValues).size === 1 ? groupValues[0] : undefined)
    : decision.decision ?? decision.disposition;
  return typeof recorded === 'string' && Object.hasOwn(copy.decisions, recorded) ? copy.decisions[recorded] : copy.decisionRecorded;
}

/** The server projects invalidation history onto its own task. Do not join
 * metadata by guessed finding/kind identity or manufacture a queue item. */
export function queueTaskInvalidated(task: ReviewDecisionItem): boolean {
  return Array.isArray(task.details.invalidated) && task.details.invalidated.some(value =>
    value !== null && typeof value === 'object' && !Array.isArray(value)
    && typeof value.revision === 'number' && Number.isSafeInteger(value.revision)
    && value.revision >= 0 && value.revision <= task.revision);
}

/** Presentation only. Counts are the server's object; queue/task identity and
 * order are retained. No severity sorting, progress arithmetic or readiness. */
export type QueueSubject = { finding_id: string; subject: string; lang?: string };

export function reviewQueuePresentation(review: PlanReview, lang: PlanReviewQueueLanguage, subjects: readonly QueueSubject[] = []) {
  const copy = PLAN_REVIEW_QUEUE_COPY[lang];
  return {
    counts: review.counts,
    rows: review.decision_queue.map(task => ({
      task, title: copy.kinds[task.kind], context: queueTaskContext(task, lang),
      subjects: subjects.filter((item, index) => item.finding_id && item.subject.trim() && task.finding_ids.includes(item.finding_id)
        && subjects.findIndex(other => other.subject === item.subject && other.lang === item.lang && task.finding_ids.includes(other.finding_id)) === index),
      severity: copy.severity[task.severity],
      blocking: task.blocks_approval ? copy.blocks : copy.doesNotBlock,
      decision: queueTaskDecision(task, lang),
      invalidation: queueTaskInvalidated(task) ? (queueTaskDecision(task, lang) === copy.noDecision ? copy.invalidated : copy.invalidatedThenReviewed) : null,
    })),
  };
}
