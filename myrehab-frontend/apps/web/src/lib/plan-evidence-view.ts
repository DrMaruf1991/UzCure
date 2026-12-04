export type EvidenceViewItem = {
  text: string; claimPath: string; groundingSource: string;
  states: string[]; sourceIds: string[];
};
export type EvidenceFilter = { query: string; source: string; status: string };

/** Filter the recorded statement, never regenerate it from an edited plan. */
export function evidenceMatches(item: EvidenceViewItem, filter: EvidenceFilter): boolean {
  if (filter.source && item.groundingSource !== filter.source) return false;
  if (filter.status && !item.states.includes(filter.status)) return false;
  const terms = filter.query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const haystack = [item.text, item.claimPath, ...item.states, ...item.sourceIds].join(' ').toLowerCase();
  return terms.every(term => haystack.includes(term));
}

/** The historical evidence_pmids field also transports regulatory label IDs.
 * Preserve each recorded string. Only numeric PMIDs qualify for PubMed links. */
export function recordedEvidenceIds(value: unknown): string[] {
  return Array.isArray(value) ? [...new Set(value.filter((id): id is string => typeof id === 'string').map(id => id.trim()).filter(Boolean))] : [];
}

export const isPubMedId = (id: string) => /^\d{1,12}$/.test(id);
