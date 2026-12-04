/**
 * THE PLAN SCREEN STATES ITS OWN CONDITION.
 *
 * Every earlier loss of plan content (abstention_reason, the deferred
 * sections, the review records stripped from the artifact, 30 Sep 2026) was
 * found by someone happening to look. The payload coverage gate only proves
 * that a field NAME occurs somewhere in the source. It cannot see a field
 * whose content never reaches the screen.
 *
 * This measures the screen itself. Each prose string the generator wrote
 * into a field the review claims to render (plan-rendered-fields.json, the
 * same list the static gate reads) is looked for in the text the doctor can
 * reach in the workspace, closed disclosures included. Whatever is not there
 * is named, with its payload path, on the workspace root
 * (data-plan-condition, data-plan-lost) and in the console. Specs and the
 * live capture assert on that statement instead of on a reviewer's eye.
 *
 * "Prose" is a string with whitespace in it: codes, identifiers, URLs,
 * language tags and enum values are structure, not content the doctor reads
 * verbatim, and the renderer legitimately words them through the locale
 * files. A renderer may also split one string into items (sentences, list
 * entries), so a string counts as shown when each of its segments is.
 */
import type { PlanReview } from "./plan-review-contract";
import { reviewQueuePresentation } from "./plan-review-queue";
import type { PlanReviewQueueLanguage } from "./plan-review-queue-copy";
import RENDERED from "./plan-rendered-fields.json";
import NOT_FOR_DISPLAY from "./plan-not-for-display-fields.json";
import { isRetiredOmission, isRetiredPlanPath, RETIRED_PLAN_FIELDS } from "./retired-plan-fields";

export const PLAN_RENDERED_FIELDS: readonly string[] = RENDERED;

/* A loss is named by WHERE it is, never by WHAT it says: this statement is
   written to DOM attributes and the console, where clinical prose must not
   go (R9, auditor 2026-10-09). The path finds the text in the payload. */
export type PlanLoss = { field: string; path: string };
export type PlanCondition = {
  /** Per field: [prose strings in the payload, of them shown]. */
  fields: Record<string, [number, number]>;
  /** Paths the renderer declares it words through the locale files instead
      of verbatim, each with the rendering that replaces it. Declared by the
      same function that decides it, never by a list kept here. */
  worded: string[];
  /** Sections not yet opened, whose content is mounted on first open. While
      any is listed the statement is incomplete: a string in one of them
      reads as lost until it is opened. */
  folded: string[];
  lost: PlanLoss[];
  /** Rows of a measured field that only concern a field the plan no longer
      has (lib/retired-plan-fields: a result stored before 2026-10-01): an
      evidence statement about one, an omission of one. The renderer does not
      draw them; they are named here, never counted as shown and never as
      lost. */
  retired: string[];
};

const MIN_SEGMENT = 6;

export function normalizeVisible(value: string): string {
  return value.normalize("NFC").replace(/[  \s]+/g, " ").trim().toLowerCase();
}

function segments(value: string): string[] {
  return normalizeVisible(value)
    .split(/(?<=[.;!?])\s+|\s*[\n•]\s*|\s+[-–—]\s+/)
    .map((part) => part.replace(/^[\s,:;.\-–—]+|[\s,:;.]+$/g, ""))
    .filter((part) => part.length >= MIN_SEGMENT);
}

function isProse(value: string): boolean {
  const trimmed = value.trim();
  return /\s/.test(trimmed) && trimmed.length >= MIN_SEGMENT && !/^https?:\/\//.test(trimmed);
}

/* Payload keys that are structure, not text the doctor reads verbatim. Each
   has its reason; a key is added here only with one, as in the static gate. */
const STRUCTURE: ReadonlyArray<[RegExp, string]> = [
  [/^plan_metadata\.(?:patient_name|patient_id)$/, "Model-written identity: the screen names the patient from the patient record only (UI-R6, 2026-10-11: \"Not provided\" on 4/4 staging plans)."],
  [/^case_facts\.\d+\.category$/, "Extraction label (a code on most plans): facts are grouped under localized headings; the fact is its source quote."],
];

/* A string that is itself a JSON record (claim_provenance.claim_text quotes
   the claimed plan item) is drawn field by field (plan-evidence.tsx), so its
   fields are measured, not its serialization. */
function decoded(value: string): unknown {
  if (!/^\s*[[{]/.test(value)) return undefined;
  try { return JSON.parse(value); } catch { return undefined; }
}

export function proseLeaves(value: unknown, path: string, out: Array<{ path: string; text: string }> = []) {
  if (STRUCTURE.some(([pattern]) => pattern.test(path))) return out;
  if (typeof value === "string") {
    const record = decoded(value);
    if (record !== undefined && typeof record === "object" && record !== null) proseLeaves(record, path, out);
    else if (isProse(value)) out.push({ path, text: value });
  } else if (Array.isArray(value)) {
    value.forEach((item, index) => proseLeaves(item, `${path}.${index}`, out));
  } else if (value && typeof value === "object") {
    for (const [key, item] of Object.entries(value)) {
      /* The engine's own records ride inside the plan under __meta; they are
         classified separately (not for display) and never counted here. */
      if (key.startsWith("_")) continue;
      proseLeaves(item, `${path}.${key}`, out);
    }
  }
  return out;
}

type PreparedLeaf = { field: string; path: string; text: string; parts: string[] };
type PreparedPlan = { leaves: PreparedLeaf[]; counts: Map<string, number>; retired: string[] };

/* The payload side of the measure: every rendered field's prose leaves and
   their segments. It depends on the plan alone, so it is walked once per plan
   (FE-4), never per DOM mutation. */
function preparePlan(result: Record<string, unknown>): PreparedPlan {
  const leaves: PreparedLeaf[] = [];
  const counts = new Map<string, number>();
  const retired: string[] = [];
  for (const field of PLAN_RENDERED_FIELDS) {
    /* The evidence section skips a statement about a retired field
       (plan-evidence planEvidenceOf) and the omissions list an omission of
       one (plan-workspace); the measure skips the same rows. */
    const rows = (field === "claim_provenance" || field === "omitted_sections") && Array.isArray(result[field]) ? (result[field] as unknown[]) : [];
    const retiredRow = (row: unknown) =>
      field === "omitted_sections"
        ? isRetiredOmission(row)
        : Boolean(row && typeof row === "object" && isRetiredPlanPath((row as Record<string, unknown>).claim_path));
    const retiredRows = rows.flatMap((row, index) => (retiredRow(row) ? [`${field}.${index}`] : []));
    retired.push(...retiredRows);
    const fieldLeaves = proseLeaves(result[field], field).filter((leaf) => !retiredRows.some((row) => leaf.path.startsWith(`${row}.`)));
    for (const leaf of fieldLeaves) leaves.push({ field, path: leaf.path, text: leaf.text, parts: segments(leaf.text) });
    if (fieldLeaves.length) counts.set(field, fieldLeaves.length);
  }
  return { leaves, counts, retired };
}

function measurePrepared(prepared: PreparedPlan, screen: string, worded: ReadonlySet<string>, folded: string[]): PlanCondition {
  const fields: PlanCondition["fields"] = {};
  const lost: PlanLoss[] = [];
  const shown = new Map<string, number>();
  /* A field whose tab or section is not mounted (folded) is not on screen by
     the doctor's choice, not lost: it is measured when it is opened. */
  const foldedFields = new Set(folded);
  const isFolded = (leaf: PreparedLeaf) => foldedFields.has(leaf.field) || folded.some((path) => leaf.path.startsWith(`${path}.`));
  for (const leaf of prepared.leaves) {
    if (worded.has(leaf.path) || leaf.parts.every((part) => screen.includes(part))) shown.set(leaf.field, (shown.get(leaf.field) ?? 0) + 1);
    else if (!isFolded(leaf)) lost.push({ field: leaf.field, path: leaf.path });
  }
  for (const [field, total] of prepared.counts) fields[field] = [total, shown.get(field) ?? 0];
  return { fields, worded: [...worded], folded, lost, retired: [...prepared.retired] };
}

export function measurePlanCondition(
  result: Record<string, unknown>,
  visibleText: string,
  worded: ReadonlySet<string> = new Set(),
  folded: string[] = [],
): PlanCondition {
  return measurePrepared(preparePlan(result), normalizeVisible(visibleText), worded, folded);
}

/**
 * THE SELF-CHECK, PAID FOR ONCE PER PLAN AND ONCE PER CHANGE ON SCREEN (FE-4).
 *
 * The workspace re-ran measurePlanCondition on every animation frame that
 * followed a DOM mutation: the whole payload walked, every segment re-split,
 * the whole screen text normalised, while the doctor typed in an editor. The
 * meter walks the plan once; a measure of the same screen text, the same
 * worded paths and the same folded sections returns the previous statement
 * without measuring.
 */
export type PlanConditionMeter = {
  measure: (visibleText: string, worded?: ReadonlySet<string>, folded?: string[]) => PlanCondition;
  /** How often the payload was walked and the screen actually measured. */
  readonly stats: { prepared: number; measured: number };
};

export function createPlanConditionMeter(result: Record<string, unknown>): PlanConditionMeter {
  const stats = { prepared: 0, measured: 0 };
  let prepared: PreparedPlan | null = null;
  let lastKey = "";
  let last: PlanCondition | null = null;
  return {
    stats,
    measure(visibleText, worded = new Set(), folded = []) {
      const key = `${visibleText}\u0000${[...worded].join("\u0001")}\u0000${folded.join("\u0001")}`;
      if (last && key === lastKey) return last;
      if (!prepared) {
        prepared = preparePlan(result);
        stats.prepared += 1;
      }
      stats.measured += 1;
      last = measurePrepared(prepared, normalizeVisible(visibleText), worded, folded);
      lastKey = key;
      return last;
    },
  };
}

/** Separate from verbatim result prose: review is a localized server projection.
 * Each assertion is bound to its task id, so a duplicate sentence elsewhere on
 * the page cannot hide a missing decision or invalidation notice. This measure
 * deliberately makes no claim about raw operator metadata or unknown details. */
export type ReviewCondition = {
  scope: 'localized_decision_queue';
  contract_version: string;
  revision: number;
  checked: number;
  lost: Array<{ path: string; task_id: string }>;
  /** Decisions not measured because their tab is not in view (UI-R4: only the tab in view is mounted). */
  folded?: number;
};
export function measureReviewCondition(
  review: PlanReview,
  lang: PlanReviewQueueLanguage,
  renderedTasks: ReadonlyMap<string, string>,
  /** False while the tab that holds the decisions is not mounted: they are folded, not lost. */
  mounted = true,
): ReviewCondition {
  if (!mounted) return { scope: 'localized_decision_queue', contract_version: review.contract_version, revision: review.revision, checked: 0, lost: [], folded: review.decision_queue.length };
  const lost: ReviewCondition['lost'] = [];
  let checked = 0;
  reviewQueuePresentation(review, lang).rows.forEach((row, index) => {
    const visible = normalizeVisible(renderedTasks.get(row.task.id) ?? '');
    /* The record names its targets by the items themselves (an exercise's
       name, a finding's subject and place), so the queue's positional context
       line is not a projection the record must repeat (UI-R1, 2026-10-11). */
    /* Only a safety decision prints its severity, decision and blocking on its
       row (plan-review-tasks TaskHead; Astra F-2): an editable_field task is its
       title, completed in the plan. The measure counts what the row must print,
       never what it deliberately omits (Astra C28 F4: data-review-lost="3" on a
       screen whose rail stated those very facts). */
    const decides = row.task.gate === 'safety_decision';
    const projected = {
      kind: row.title,
      ...(decides ? { severity: row.severity, blocks_approval: row.blocking, current_decision: row.decision } : {}),
      ...(row.invalidation ? { 'details.invalidated': row.invalidation } : {}),
    };
    for (const [field, text] of Object.entries(projected)) {
      checked += 1;
      if (!visible.includes(normalizeVisible(text))) lost.push({ path: `review.decision_queue.${index}.${field}`, task_id: row.task.id });
    }
  });
  return { scope: 'localized_decision_queue', contract_version: review.contract_version, revision: review.revision, checked, lost };
}

/** Explicitly classified envelope fields; unknown values and even unknown key
 * names are never copied into the DOM, logs or a patient export. A safe generic
 * renderer requires a server-declared doctor-facing section schema. */
const CLASSIFIED_PLAN_FIELDS = new Set([
  /* The same lists the payload coverage gate classifies the engine's served
     keys against (contracts/served-result-keys.json): a key the engine adds
     fails that gate and test-served-result-keys until it is in one of them. */
  ...PLAN_RENDERED_FIELDS, ...RETIRED_PLAN_FIELDS, ...Object.keys(NOT_FOR_DISPLAY),
  /* Section names of plans stored before the current contract. */
  'assessments', 'recommended_assessments', 'references',
]);
export function countUnrecognizedPlanFields(result: Record<string, unknown>): number {
  return Object.keys(result).filter(key => !CLASSIFIED_PLAN_FIELDS.has(key) && !key.startsWith('_')).length;
}
