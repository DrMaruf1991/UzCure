import type { PlanReview } from './plan-review-contract';

export type RegistrySafetyRecording = { registryId: string; fields: Array<'contraindications' | 'precautions'> };
type Dict = Record<string, unknown>;
const dict = (value: unknown): Dict => value && typeof value === 'object' && !Array.isArray(value) ? value as Dict : {};

/** The binding records registry coverage, not patient contraindications. Match
 * the served exercise path and registry identity; never infer missingness from
 * an empty prescription field or from an absent/unrecognized metadata state. */
export function registrySafetyRecordingByPath(result: Dict, review?: PlanReview | null): Map<string, RegistrySafetyRecording> {
  const safety = dict(dict(result.__meta).safety);
  const bindings = Array.isArray(safety.media_bindings) ? safety.media_bindings : [];
  const resultMap = new Map<string, RegistrySafetyRecording>();
  const seen = new Set<string>();
  const conflicts = new Set<string>();
  for (const raw of bindings) {
    const binding = dict(raw);
    const path = typeof binding.claim_path === 'string' ? binding.claim_path : '';
    if (!/^phases\.(0|[1-9]\d*)\.exercises\.(0|[1-9]\d*)$/.test(path)) continue;
    // Duplicate paths cannot be assigned to a single registry source reliably.
    if (seen.has(path)) { conflicts.add(path); resultMap.delete(path); continue; }
    seen.add(path);
    const registryId = typeof binding.registry_id === 'string' ? binding.registry_id : '';
    if (!registryId || conflicts.has(path)) continue;
    const parts = path.split('.');
    const phases = Array.isArray(result.phases) ? result.phases : [];
    const exercises = dict(phases[Number(parts[1])]).exercises;
    if (!Array.isArray(exercises) || !Object.keys(dict(exercises[Number(parts[3])])).length) continue;
    if (review && !review.exercises.some(item => item.path === path && item.registry_id === registryId)) continue;
    const recording = dict(binding.safety_metadata_recording);
    const fields = (['contraindications', 'precautions'] as const).filter(field => recording[field] === 'not_recorded');
    if (fields.length) resultMap.set(path, { registryId, fields });
  }
  return resultMap;
}
