/** Boundary for the pinned, server-owned review projection. This validates
 * transport shape and revision binding only. It never derives readiness,
 * severity, blocking, dose semantics or counts from the plan or queue. */
import schemaDocument from './generated/plan-review.schema.json';
import type { PlanReview, GenerationTiming, Readiness, DecisionItem } from './plan-review-contract-types';
export type { PlanReview, GenerationTiming, JsonValue } from './plan-review-contract-types';
export type {
  Counts as ReviewCounts, Readiness as ReviewReadiness, DecisionItem as ReviewDecisionItem,
  DoseField as ReviewDoseField, ExerciseSemantics as ReviewExercise,
  ExerciseMedia as ReviewExerciseMedia, PlanField as ReviewPlanField,
} from './plan-review-contract-types';
export type ReviewBlocker = Readiness['blockers'][number];
export type ReviewReason = ReviewBlocker['reason'];
export type ReviewResolution = ReviewBlocker['resolution'];
export type ReviewSeverity = DecisionItem['severity'];
export type ReviewKind = DecisionItem['kind'];
export const PLAN_REVIEW_VERSION = 'plan-review/1.2.0' as const;

type Schema = {
  $ref?: string; type?: string; const?: unknown; enum?: unknown[];
  anyOf?: Schema[]; oneOf?: Schema[]; items?: Schema;
  properties?: Record<string, Schema>; required?: string[];
  additionalProperties?: boolean | Schema; propertyNames?: Schema; minimum?: number;
};
const definitions = schemaDocument.$defs as Record<string, Schema>;
const object = (value: unknown): value is Record<string, unknown> => value !== null && typeof value === 'object' && !Array.isArray(value);

// JSON data only: do not coerce, insert schema defaults, run remote references,
// interpret messages, or silently strip unrecognized fields.
function jsonData(value: unknown, seen = new Set<unknown>(), depth = 0): boolean {
  if (depth > 64) return false;
  if (value === null || typeof value === 'string' || typeof value === 'boolean') return true;
  if (typeof value === 'number') return Number.isFinite(value);
  if (typeof value !== 'object' || seen.has(value)) return false;
  seen.add(value);
  const valid = Object.values(value).every(child => jsonData(child, seen, depth + 1));
  seen.delete(value);
  return valid;
}

/** Implements only the assertion vocabulary present in this pinned schema.
 * A test checks its vocabulary, so a future schema requires an explicit update. */
function matches(value: unknown, schema: Schema): boolean {
  if (schema.$ref) {
    if (!schema.$ref.startsWith('#/$defs/')) return false;
    const key = schema.$ref.slice('#/$defs/'.length);
    return Object.hasOwn(definitions, key) && matches(value, definitions[key]);
  }
  if (Object.hasOwn(schema, 'const') && value !== schema.const) return false;
  if (schema.enum && !schema.enum.includes(value)) return false;
  if (schema.anyOf && !schema.anyOf.some(branch => matches(value, branch))) return false;
  if (schema.oneOf && schema.oneOf.filter(branch => matches(value, branch)).length !== 1) return false;
  if (schema.type === 'null' && value !== null) return false;
  if (schema.type === 'string' && typeof value !== 'string') return false;
  if (schema.type === 'boolean' && typeof value !== 'boolean') return false;
  if (schema.type === 'number' && (typeof value !== 'number' || !Number.isFinite(value))) return false;
  if (schema.type === 'integer' && (typeof value !== 'number' || !Number.isSafeInteger(value))) return false;
  if (schema.minimum !== undefined && (typeof value !== 'number' || value < schema.minimum)) return false;
  if (schema.type === 'array') {
    if (!Array.isArray(value) || !schema.items) return false;
    if (!value.every(item => matches(item, schema.items!))) return false;
  }
  if (schema.type === 'object') {
    if (!object(value)) return false;
    if (schema.required?.some(key => !Object.hasOwn(value, key))) return false;
    for (const [key, entry] of Object.entries(value)) {
      if (schema.propertyNames && !matches(key, schema.propertyNames)) return false;
      if (Object.hasOwn(schema.properties ?? {}, key)) {
        if (!matches(entry, schema.properties![key])) return false;
      } else if (schema.additionalProperties === false) return false;
      else if (typeof schema.additionalProperties === 'object' && !matches(entry, schema.additionalProperties)) return false;
    }
  }
  return true;
}

export type PlanReviewAvailability =
  | { available: true; review: PlanReview }
  | { available: false; reason: 'missing' | 'unsupported_version' | 'invalid' | 'revision_mismatch' };

/** Missing old-backend data is unavailable, not an inferred approval decision.
 * A valid object is returned unchanged, preserving server order and values. */
export function readPlanReview(job: { review?: unknown; edit_count?: unknown } | null | undefined): PlanReviewAvailability {
  const review = job?.review;
  if (review === null || review === undefined) return { available: false, reason: 'missing' };
  if (!object(review)) return { available: false, reason: 'invalid' };
  if (typeof review.contract_version === 'string' && review.contract_version !== PLAN_REVIEW_VERSION) return { available: false, reason: 'unsupported_version' };
  if (!jsonData(review) || !matches(review, definitions.PlanReview)) return { available: false, reason: 'invalid' };
  const typed = review as PlanReview;
  const revision = job?.edit_count;
  if (typeof revision !== 'number' || !Number.isSafeInteger(revision) || revision < 0
      || typed.revision !== revision || typed.readiness.revision !== revision
      || typed.decision_queue.some(item => item.revision !== revision)) return { available: false, reason: 'revision_mismatch' };
  return { available: true, review: typed };
}

/** Independent observational timing; never interpreted as an approval gate. */
export function readGenerationTiming(value: unknown): GenerationTiming | null {
  if (!object(value) || value.contract_version !== 'generation-timing/1.0.0') return null;
  return jsonData(value) && matches(value, definitions.GenerationTiming) ? value as GenerationTiming : null;
}
