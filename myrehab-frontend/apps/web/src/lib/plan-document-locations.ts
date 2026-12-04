/** Rendering/navigation/coverage share the same clinical document locations.
 * These are UI locations, never inferred clinical identity or array joins. */
export type PlanReadingHome = 'overview' | 'rehab' | 'safety' | 'meds' | 'review' | 'attention';
type Location = { home: PlanReadingHome; body: string | null; target: string | null; disclosure?: string };
export const PLAN_DOCUMENT_LOCATIONS: Record<string, Location> = {
  plan_metadata: { home: 'overview', body: 'overview', target: 'overview' },
  reassessment: { home: 'safety', body: 'monitoring', target: 'monitoring' },
  red_flags: { home: 'safety', body: 'monitoring', target: 'monitoring' },
  uncertainty: { home: 'attention', body: null, target: 'plan-uncertainty', disclosure: 'plan-uncertainty' },
  omitted_sections: { home: 'attention', body: null, target: null },
  untranslated_terms: { home: 'attention', body: null, target: null },
  goals: { home: 'overview', body: 'goals', target: 'goals' },
  case_facts: { home: 'overview', body: 'context', target: 'context' },
  phases: { home: 'rehab', body: 'phases', target: 'phases' },
  medication_schedule: { home: 'meds', body: 'meds', target: 'meds' },
  drug_interactions: { home: 'attention', body: 'interactions', target: 'interactions' },
  diet_plan: { home: 'meds', body: 'diet', target: 'diet' },
  safety_alerts: { home: 'attention', body: 'safety', target: 'safety' },
  claim_provenance: { home: 'review', body: 'claims', target: 'claims' },
};
export const PLAN_FIELD_HOME = Object.fromEntries(Object.entries(PLAN_DOCUMENT_LOCATIONS).map(([head, location]) => [head, [location.home, location.body]])) as Record<string, [PlanReadingHome, string | null]>;
export const PLAN_FINDING_SECTION = Object.fromEntries(Object.entries(PLAN_DOCUMENT_LOCATIONS).filter(([, location]) => location.target).map(([head, location]) => [head, location.target!])) as Record<string, string>;
