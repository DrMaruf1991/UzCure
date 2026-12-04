export type EducationCard = {
  id: number; content_hash: string; delivery_authorized: boolean;
  content: Record<string, unknown>;
  latest_review: { review_id: number; valid_until: string; revoked_at: string | null } | null;
};
export type EducationEvidence = { evidence_id: string; title: string; passage: string;
  url?: string | null; source?: string | null; journal?: string | null; year?: number | string | null;
  publication_types?: string[] | null; retraction_status?: string | null };
export type EducationContext = { card_id: number; content_hash: string; plan_id: number;
  plan_revision: string; evidence: EducationEvidence[] };
const object = (value: unknown): value is Record<string, unknown> => !!value && typeof value === 'object' && !Array.isArray(value);
const positiveId = (value: unknown): value is number => Number.isInteger(value) && Number(value) > 0;
const hash = (value: unknown): value is string => typeof value === 'string' && /^[0-9a-f]{64}$/.test(value);
export function readEducationCards(value: unknown, patientId: number): { cards: EducationCard[]; offset: number; limit: number } | null {
  if (!object(value) || !Array.isArray(value.cards) || !Number.isInteger(value.offset) || Number(value.offset) < 0 || !positiveId(value.limit)) return null;
  const ids = new Set<number>();
  for (const row of value.cards) {
    if (!object(row) || !positiveId(row.id) || ids.has(row.id) || !hash(row.content_hash)
      || typeof row.delivery_authorized !== 'boolean' || !object(row.content) || row.content.patient_id !== patientId) return null;
    ids.add(row.id);
    if (row.latest_review !== null && (!object(row.latest_review) || !positiveId(row.latest_review.review_id)
      || typeof row.latest_review.valid_until !== 'string' || !Number.isFinite(Date.parse(row.latest_review.valid_until))
      || !(row.latest_review.revoked_at === null || typeof row.latest_review.revoked_at === 'string'))) return null;
  }
  return value as { cards: EducationCard[]; offset: number; limit: number };
}
export function readEducationContext(value: unknown, card: Pick<EducationCard, 'id' | 'content_hash'>, planId: number): EducationContext | null {
  if (!object(value) || value.card_id !== card.id || value.content_hash !== card.content_hash || value.plan_id !== planId
    || !hash(value.plan_revision) || !Array.isArray(value.evidence) || !value.evidence.length) return null;
  const ids = new Set<string>();
  for (const item of value.evidence) {
    if (!object(item) || typeof item.evidence_id !== 'string' || !item.evidence_id.trim() || ids.has(item.evidence_id)
      || typeof item.title !== 'string' || !item.title.trim() || typeof item.passage !== 'string' || !item.passage.trim()) return null;
    for (const field of ['url', 'source', 'journal', 'retraction_status']) if (item[field] != null && typeof item[field] !== 'string') return null;
    if (item.year != null && typeof item.year !== 'string' && typeof item.year !== 'number') return null;
    if (item.publication_types != null && (!Array.isArray(item.publication_types) || item.publication_types.some(value => typeof value !== 'string'))) return null;
    ids.add(item.evidence_id);
  }
  return value as EducationContext;
}
/** No default source selections, consent or review period. The server rechecks all bindings. */
export function educationReviewRequest(context: EducationContext, selected: string[], acknowledged: boolean, expires: string) {
  const expiry = new Date(expires);
  if (!acknowledged || !selected.length || !expires || !Number.isFinite(expiry.getTime()) || expiry.getTime() <= Date.now()
    || selected.some(id => !context.evidence.some(item => item.evidence_id === id))) return null;
  return { plan_id: context.plan_id, expected_content_hash: context.content_hash,
    expected_plan_revision: context.plan_revision, evidence_ids: [...new Set(selected)],
    valid_until: expiry.toISOString(), reviewed_content_and_evidence: true as const };
}
export function educationSourceLink(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  try { const url = new URL(value); return ['http:', 'https:'].includes(url.protocol) && !url.username && !url.password ? url.href : null; }
  catch { return null; }
}
