import type { PlanReviewAvailability } from '@/lib/plan-review-contract';

export type ReviewWorkflow = { openEditors: number; saving: boolean; readbackPending: boolean };

/** Transport readiness belongs to the server. These are only unsaved-work guards.
 * `approvable` can remain false while request-level answers are still to be sent. */
export function canSubmitPlanReview(state: PlanReviewAvailability, workflow: ReviewWorkflow): boolean {
  return state.available && state.review.readiness.ready_for_decision
    && workflow.openEditors === 0 && !workflow.saving && !workflow.readbackPending;
}
