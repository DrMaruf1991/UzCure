import { withoutRetiredPlanFields } from './retired-plan-fields';
import { planPresentation } from './plan-presentation';

/** A snapshot of the saved revision, not an activation receipt or a current
 * patient-delivery authorization. Never infer approval from actionable content. */
export function planCopyEnvelope(input: {
  result: Record<string, unknown>; jobId?: string | null; revision?: number | null;
  lifecycleStatus?: string | null; language?: string | null; exportedAt: string;
  notice?: string;
}) {
  const lifecycle = input.lifecycleStatus ?? null;
  const approval = lifecycle === 'approved' || lifecycle === 'delivered' ? 'approved'
    : lifecycle === 'succeeded' || lifecycle === 'rejected' || lifecycle === 'superseded' ? 'not_approved' : 'unknown';
  return {
    schema_version: 'uzcure-plan-copy/1.0.0' as const,
    job_id: input.jobId ?? null,
    revision: typeof input.revision === 'number' && Number.isSafeInteger(input.revision) && input.revision >= 0 ? input.revision : null,
    lifecycle_status: lifecycle,
    approval_status: approval,
    clinical_language: input.language ?? null,
    presentation: planPresentation(input.result),
    exported_at: input.exportedAt,
    delivery_notice: input.notice ?? (approval === 'approved' ? 'Saved record snapshot. Check current delivery authorization before use.' : 'Draft — not for patient delivery.'),
    plan: Object.fromEntries(Object.entries(withoutRetiredPlanFields(input.result)).filter(([key]) => key !== '__meta')),
  };
}
