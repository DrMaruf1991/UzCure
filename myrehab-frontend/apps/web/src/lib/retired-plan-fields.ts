/**
 * FIVE PLAN FIELDS THAT NO LONGER EXIST (owner decision, 2026-10-01).
 *
 * The home-monitoring prescription, the doctor's notes, the pre-start
 * clearance criteria, the emergency stop criteria and the emergency action
 * were removed from the plan contract. The server strips them, and every row
 * that only concerns them, from a stored result on every read and before an
 * edit is stored (backend retired_plan_fields.py). This list is the same five
 * names on this side, for a result an older server still serves: the screen
 * draws no evidence statement and no omission about one (plan-evidence,
 * plan-workspace), the condition statement names such rows as retired
 * (lib/plan-condition), and "Save a copy" carries none of it away. The
 * payload coverage gate reads the JSON beside this file and fails a contract
 * or a payload that still carries one.
 */
import RETIRED from "./retired-plan-fields.json";

export const RETIRED_PLAN_FIELDS: readonly string[] = RETIRED;

/** True for a dotted plan path inside a retired field (`emergency_action`,
    `monitoring_parameters.0.max_value`). */
export function isRetiredPlanPath(path: unknown): boolean {
  return typeof path === "string" && RETIRED_PLAN_FIELDS.includes(path.split(/[.[]/, 1)[0]);
}

/** True for an omission row about retired sections only. Identity is
    structural, never the localized label: `section_keys` when the row has
    them, otherwise a legacy row whose `section` is the key itself (the
    server's rule, retired_plan_fields._omissions_without_retired). */
export function isRetiredOmission(row: unknown): boolean {
  if (!row || typeof row !== "object") return false;
  const { section_keys: keys, section } = row as Record<string, unknown>;
  if (Array.isArray(keys) && keys.length) return keys.every((key) => RETIRED_PLAN_FIELDS.includes(String(key)));
  return typeof section === "string" && RETIRED_PLAN_FIELDS.includes(section.trim());
}

const aboutRetiredPath = (row: unknown) =>
  Boolean(row && typeof row === "object" && isRetiredPlanPath((row as Record<string, unknown>).claim_path));

/** A copy of the plan without the retired fields and without the rows that
    only concern them, the server's strip (retired_plan_fields._strip_plan):
    findings and evidence statements about a retired path, omissions of a
    retired section, and a retired key in a mixed omission's `section_keys`.
    Everything else as it was. */
export function withoutRetiredPlanFields<T extends Record<string, unknown>>(plan: T): T {
  const out: Record<string, unknown> = Object.fromEntries(Object.entries(plan).filter(([key]) => !RETIRED_PLAN_FIELDS.includes(key)));
  for (const field of ["findings", "claim_provenance"]) {
    if (Array.isArray(out[field])) out[field] = (out[field] as unknown[]).filter((row) => !aboutRetiredPath(row));
  }
  if (Array.isArray(out.omitted_sections)) {
    out.omitted_sections = (out.omitted_sections as unknown[])
      .filter((row) => !isRetiredOmission(row))
      .map((row) => {
        const keys = row && typeof row === "object" ? (row as Record<string, unknown>).section_keys : undefined;
        if (!Array.isArray(keys)) return row;
        const live = keys.filter((key) => !RETIRED_PLAN_FIELDS.includes(String(key)));
        return live.length === keys.length ? row : { ...(row as Record<string, unknown>), section_keys: live };
      });
  }
  return out as T;
}
