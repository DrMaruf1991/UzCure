import { primaryPlanSection } from './plan-review-navigation';
import { PLAN_FINDING_SECTION } from './plan-document-locations';

type RecordValue = Record<string, unknown>;

/** One canonical path vocabulary for labels and navigation.
 * Only dotted/bracketed numeric indices are accepted. A source query such as
 * drug_label:2 is deliberately not normalized into medication_schedule.2.
 */
export function canonicalPlanPath(path: string): string | null {
  const normalized = path.trim().replace(/\[(\d+)\]/g, '.$1');
  if (!/^[a-z][a-z_0-9]*(?:\.(?:[a-z][a-z_0-9]*|0|[1-9]\d*))*$/i.test(normalized)) return null;
  if (normalized.split('.').some(part => ['__proto__', 'prototype', 'constructor'].includes(part))) return null;
  return normalized;
}

/** Stable target ID; callers attach this to the corresponding displayed row.
 * No clinical content, patient identifier or array-position guess enters it. */
export function planItemAnchor(path: string): string | null {
  const canonical = canonicalPlanPath(path);
  return canonical ? `plan-item-${canonical.replaceAll('.', '-')}` : null;
}

const sectionByHead: Record<string, string> = {
  ...PLAN_FINDING_SECTION,
  verdict: 'overview', decision: 'overview', abstention_reason: 'overview',
  assessments: 'assessments',
  recommended_assessments: 'assessments',
  references: 'references',
};

function valueAt(record: RecordValue, path: string): unknown {
  let value: unknown = record;
  for (const part of path.split('.')) {
    if (value === null || typeof value !== 'object' || !Object.hasOwn(value, part)) return undefined;
    value = (value as RecordValue)[part];
  }
  return value;
}

export type PlanFindingTarget = {
  /** Actual document section, plus the navigation group that must also open. */
  sectionId: string;
  primarySectionId: string;
  anchorId: string;
  /** The row's current path in the plan on screen (the server's, never shifted here). */
  itemPath: string | null;
  exact: boolean;
  sourceOnly: boolean;
};

/** Resolve against the displayed payload, not the text of a translated label.
 * The workspace must additionally check that sectionId is in its rendered
 * inventory, open it and its primary parent, mount deferred content, then focus
 * anchorId. A missing anchor must not silently focus a different numbered row.
 */
/* THE SERVER PLACES EVERY ROW (plan-review/1.2.0, engine root 4.1): every
   path this receives (a task's targets, a finding's `row.path` with its field
   suffix) is the row's CURRENT path in the plan on screen. Nothing here shifts
   it by withheld rows: a second shift sent the doctor to the wrong row
   (staging stroke bdd24020). */
export function resolvePlanFindingTarget(
  claimPath: string,
  result: RecordValue,
): PlanFindingTarget | null {
  // Drug-label indices enumerate external lookup names, not the patient's
  // medications. Link only to the evidence section if the workspace has it.
  if (/^drug_label:\d+$/.test(claimPath) || claimPath.startsWith('drug_label_coverage:')) {
    return { sectionId: 'claims', primarySectionId: 'claims', anchorId: 'claims', itemPath: null, exact: false, sourceOnly: true };
  }
  const canonical = canonicalPlanPath(claimPath);
  if (!canonical) return null;
  const head = canonical.split('.')[0];
  const sectionId = sectionByHead[head];
  // Assessment facts/statements are not numbered plan rows. Retired and unknown
  // paths get no fictitious target, even if their prose happens to match a row.
  if (!sectionId || !Object.hasOwn(result, head)) return null;
  const parts = canonical.split('.');
  let itemPath: string | null = null;
  let anchorId = sectionId;

  if (head === 'phases' && /^\d+$/.test(parts[1] ?? '')) {
    const phasePath = `phases.${parts[1]}`;
    if (valueAt(result, phasePath) === undefined) return null;
    anchorId = `plan-phase-${parts[1]}`;
    if (parts[2] === 'exercises' && /^\d+$/.test(parts[3] ?? '')) {
      itemPath = `${phasePath}.exercises.${parts[3]}`;
    }
  } else if (['goals', 'medication_schedule', 'drug_interactions', 'diet_plan', 'safety_alerts', 'assessments'].includes(head)) {
    // The first list index identifies the rendered row. Nested fields such as
    // medication_schedule.1.dose_times.0 still belong to medication row 1.
    const rowIndex = parts.findIndex(part => /^\d+$/.test(part));
    if (rowIndex > 0) itemPath = parts.slice(0, rowIndex + 1).join('.');
  }
  // Context excerpts and evidence/references are grouped or deduplicated by
  // their readers. Their raw source indices are not rendered row identities.
  if (itemPath) {
    if (valueAt(result, itemPath) === undefined) return null;
    anchorId = planItemAnchor(itemPath)!;
  }
  return { sectionId, primarySectionId: primaryPlanSection(sectionId), anchorId, itemPath, exact: itemPath !== null, sourceOnly: false };
}
