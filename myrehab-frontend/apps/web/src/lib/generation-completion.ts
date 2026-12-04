/** Server-owned readiness of the four presentations of the current master.
 * A durable job result is useful even when this contract says incomplete.
 * Neither job.status nor an English fallback certifies all four languages.
 */
export type GenerationCompletion = {
  contract_version: 'generation-completion/1.0.0';
  state: 'complete' | 'incomplete' | 'unavailable';
  draft_available: boolean;
  master_revision: string | null;
  required_languages: string[];
  ready_languages: string[];
  locale_states: Record<string, string>;
  reasons: string[];
  /** Decision 2 (2026-10-16): per delivered language, the sentences held because the independent check did not confirm them. */
  held_sentences?: Record<string, number>;
  initial_generation_complete: boolean | null;
};

const LANGUAGES = ['en', 'ru', 'uz', 'uz-cyrl'];

/** Require the complete attestation, not just its optimistic state label. */
export function hasCompleteGeneration(value: unknown, result?: Record<string, unknown> | null): boolean {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  const meta = result?.__meta;
  if (meta && typeof meta === 'object' && !Array.isArray(meta) && 'presentation' in meta) {
    const presentation = (meta as Record<string, unknown>).presentation;
    if (!presentation || typeof presentation !== 'object' || Array.isArray(presentation)
        || (presentation as Record<string, unknown>).master_revision !== record.master_revision) return false;
  }
  if (record.contract_version !== 'generation-completion/1.0.0' || record.state !== 'complete'
      || record.draft_available !== true || typeof record.master_revision !== 'string' || !record.master_revision.trim()) return false;
  const required = record.required_languages;
  const ready = record.ready_languages;
  const states = record.locale_states;
  if (!Array.isArray(required) || required.length !== LANGUAGES.length || new Set(required).size !== LANGUAGES.length
      || !Array.isArray(ready) || !states || typeof states !== 'object' || Array.isArray(states)) return false;
  return LANGUAGES.every(language => required.includes(language) && ready.includes(language)
    && (states as Record<string, unknown>)[language] === 'READY');
}
