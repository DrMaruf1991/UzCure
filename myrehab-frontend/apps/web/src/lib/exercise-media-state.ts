/**
 * ONE MEDIA STATE PER EXERCISE, AS THE DOCTOR READS IT (owner's permanent
 * media rules, outputs/REQ-VIDEO-LARGE-DOCTOR-VIEWER.md, 2026-10-11):
 *
 *   INTERNAL VIDEO FIRST → DOCTOR-PROVIDED URL IF MISSING → VALIDATE →
 *   PREVIEW → CONFIRM → APPROVED PATIENT DELIVERY
 *
 * The server owns the lifecycle: plan-review/1.2.0 serves it as
 * `review.exercises[i].media.status` (engine domain/media_lifecycle.py), with
 * `quarantine_reason` a code. This reads it unchanged; it never derives a
 * state of its own when the server stated one. Only a plan with no review
 * contract (an approved record read through the legacy path) falls back to
 * the exercise's own fields. No engine process or permission vocabulary
 * reaches the doctor: a library video that cannot be delivered is "no library
 * video", never "blocked".
 */
import type { ReviewExerciseMedia } from "./plan-review-contract";

export type DoctorMediaState = ReviewExerciseMedia["status"];

export const OWNER_MEDIA_STATES: readonly DoctorMediaState[] = [
  "library_bound", "not_required", "none", "doctor_url_pending_validation", "doctor_url_quarantined",
  "doctor_url_previewable", "doctor_url_confirmed_awaiting_approval", "delivered",
];

/** The state, and for a quarantined URL the server's reason code (never prose). */
export function doctorMediaState(input: {
  media?: ReviewExerciseMedia | null;
  /** The exercise's own fields (legacy plans with no review contract). */
  exercise: Record<string, unknown>;
  /** The plan was approved (and so its bound media delivered with it). */
  approved: boolean;
}): { state: DoctorMediaState; reason: string | null } {
  const { media, exercise, approved } = input;
  if (media) return { state: media.status, reason: media.status === "doctor_url_quarantined" ? media.quarantine_reason : null };
  const url = typeof exercise.video_url === "string" ? exercise.video_url.trim() : "";
  const doctorAdded = exercise.video_source === "doctor_confirmed" || typeof exercise.media_asset_id === "string";
  const legacy = typeof exercise.media_state === "string" ? exercise.media_state : "";
  if (url && legacy !== "unavailable") return { state: approved ? "delivered" : doctorAdded ? "doctor_url_confirmed_awaiting_approval" : "library_bound", reason: null };
  if (legacy === "not_required") return { state: "not_required", reason: null };
  return { state: "none", reason: null };
}
