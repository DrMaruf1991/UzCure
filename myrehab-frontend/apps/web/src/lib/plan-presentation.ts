export type PlanPresentation = {
  contract_version: 'clinical_master/1'; scope: 'plan_body';
  master_revision: string; presentation_revision: string;
  requested_language: string; displayed_language: string; requested_state: string;
  requested_view_language?: string; view_state?: string;
  /** Legacy substitution metadata. Any non-null value withholds the public body. */
  fallback?: { requested_language: string; displayed_language: string; state: string; reason?: string | null } | null;
  /** Any selected language that is not ready carries this refusal and no plan body. */
  not_ready?: { state: 'NOT_READY'; language: string; view_state: string; reason: string | null;
    /** B2: the sentences this language could not present, with their English source (engine c635379). */
    sentences?: { path: string; en: string | null; text: string | null; problem: string | null }[];
    attestation_pending?: boolean;
    last_attestation?: { outcome?: string; sentences?: Record<string, { text?: string; verified?: boolean }> } | null } | null;
  /** Decision 2 (2026-10-16): the sentences this delivered language holds because the independent check
   *  did not confirm them. Shown as held, never as verified; approval refuses PRESENTATION_TEXT_HELD. */
  held_sentences?: { path: string; en: string | null; text: string | null; problem: string | null }[];
  /** Server-owned state of the most recent sentence check for this displayed language. */
  attestation_pending?: boolean;
  last_attestation?: { outcome?: string; sentences?: Record<string, { text?: string; verified?: boolean }> } | null;
  locale_states?: Record<string, string>;
  authority: 'generated' | 'doctor_edit'; editable: boolean; available_languages: string[];
  /* False when the job generated no plan (a technical-stop draft): every locale
     is MISSING (no_plan_generated) and the body is the doctor's authoring draft
     ("write the plan yourself"), never a translation that is not ready yet
     (engine presentation_authority; one rule with generation_completion). */
  plan_available?: boolean; no_plan_reason?: string;
  /* A doctor's edit made in a presentation, saved in its language and awaiting
     its English master and other languages (engine localized_edit.py). */
  pending_localized_edit?: { language: string; paths: string[]; sentences?: { path: string; text: string; language?: string }[] };
  /* Whether the server would admit a translation refresh of this master, from
     the function its admission calls (engine application/
     presentation_refresh_eligibility.refresh_eligibility). */
  refresh?: PresentationRefreshEligibility;
};
export const REFRESH_REFUSAL_REASONS = ['NOT_CURRENT_DRAFT', 'NO_MASTER', 'PRESENTATIONS_CURRENT', 'GENERATED_MASTER'] as const;
export type PresentationRefreshEligibility =
  | { eligible: true; reason: null }
  | { eligible: false; reason: (typeof REFRESH_REFUSAL_REASONS)[number] };
/** The server's refresh statement, or null when it is absent or not the contract. */
export function readRefreshEligibility(value: unknown): PresentationRefreshEligibility | null {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return null;
  const row = value as Record<string, unknown>;
  if (row.eligible === true && row.reason === null) return { eligible: true, reason: null };
  if (row.eligible === false && typeof row.reason === 'string' && (REFRESH_REFUSAL_REASONS as readonly string[]).includes(row.reason)) {
    return { eligible: false, reason: row.reason as (typeof REFRESH_REFUSAL_REASONS)[number] };
  }
  return null;
}
const object = (value: unknown): value is Record<string, unknown> => Boolean(value && typeof value === 'object' && !Array.isArray(value));
export function planPresentation(result: Record<string, unknown>): PlanPresentation | null {
  const meta = result.__meta;
  const value = object(meta) ? meta.presentation : null;
  if (!object(value) || value.contract_version !== 'clinical_master/1' || value.scope !== 'plan_body'
    || typeof value.master_revision !== 'string' || !/^[a-f0-9]{64}$/.test(value.master_revision)
    || typeof value.presentation_revision !== 'string' || !/^[a-f0-9]{64}$/.test(value.presentation_revision)
    || !['en', 'ru', 'uz', 'uz-cyrl'].includes(String(value.displayed_language))
    || !['en', 'ru', 'uz', 'uz-cyrl'].includes(String(value.requested_language))
    || !['READY', 'MISSING', 'UNVERIFIED', 'BUDGET_EXHAUSTED', 'STALE', 'INVALID'].includes(String(value.requested_state))
    || !['generated', 'doctor_edit'].includes(String(value.authority))
    || typeof value.editable !== 'boolean' || !Array.isArray(value.available_languages)) return null;
  return value as PlanPresentation;
}
export function masterEditFields(result: Record<string, unknown>, declaredLanguage?: string | null) {
  const presentation = planPresentation(result);
  if (presentation) return { edited_language: presentation.displayed_language, expected_master_revision: presentation.master_revision };
  // A missing master has no trustworthy body-language provenance. Only an
  // explicit doctor declaration may name the first edit; never infer English
  // from a missing value or use the requested/interface language.
  return typeof declaredLanguage === 'string' && ['en', 'ru', 'uz', 'uz-cyrl'].includes(declaredLanguage)
    ? { edited_language: declaredLanguage } : {};
}
/* A doctor edits in the language they read (requirement 1). The server says
   which view is editable: a current presentation in its own language, the
   English master, or the doctor's own pending edit. masterEditFields names the
   displayed language, so the server turns the edit into an English-master edit. */
export function presentationAllowsEdit(result: Record<string, unknown>) {
  const meta = result.__meta;
  if (!object(meta) || !Object.hasOwn(meta, 'presentation')) return true;
  const presentation = planPresentation(result);
  return Boolean(presentation?.editable);
}
export function normalizePlanLanguage(value: unknown): string | null {
  if (typeof value !== 'string') return null;
  const language = value.toLowerCase();
  if (language === 'uz-latn') return 'uz';
  return ['en', 'ru', 'uz', 'uz-cyrl'].includes(language) ? language : null;
}
/** The route owns explicit intent; the response cannot rewrite it. Without a
 * selection the initial language remains authoritative, including on older
 * servers that silently returned their internal English body. */
export function presentationNotReady(presentation: PlanPresentation | null, requestedLanguage: string | null = null): { language: string; viewState: string } | null {
  if (!presentation) return null;
  const selected = normalizePlanLanguage(requestedLanguage);
  const pending = presentation.pending_localized_edit;
  const ownPending = pending && presentation.authority === 'doctor_edit' && presentation.editable
    && pending.language === presentation.displayed_language;
  const asked = selected ?? (ownPending ? pending.language : presentation.requested_language);
  if (requestedLanguage !== null && !selected) return { language: asked, viewState: 'INVALID' };
  const notReady = presentation.not_ready;
  if (notReady && notReady.state === 'NOT_READY') return { language: asked, viewState: notReady.view_state };
  const state = presentation.view_state ?? (asked === presentation.requested_language
    ? presentation.requested_state : presentation.locale_states?.[asked]);
  if (presentation.fallback || presentation.displayed_language !== asked
    || (selected && presentation.requested_view_language !== undefined
      && normalizePlanLanguage(presentation.requested_view_language) !== selected)) return { language: asked, viewState: state && state !== 'READY' ? state : 'INVALID' };
  // The doctor's own unverified saved draft remains visible for correction,
  // never as another language or as a verified/approvable presentation.
  if (ownPending) return null;
  // NO PLAN: the server's notice in the asked language is the doctor's
  // authoring draft, not a withheld translation (staging 706f/61b8). Approval
  // stays blocked server-side (DRAFT_HAS_NO_PLAN); only the editor is shown.
  if (presentation.plan_available === false && presentation.editable) return null;
  if (state !== 'READY') return { language: asked, viewState: state || 'INVALID' };
  const localeState = presentation.locale_states?.[asked];
  if (localeState && localeState !== 'READY') return { language: asked, viewState: localeState };
  if (!presentation.available_languages.includes(asked)) return { language: asked, viewState: 'INVALID' };
  return null;
}
/** A malformed declared presentation must not become a legacy body. Nullable
 * revision INVALID refusals are withheld here, without inventing usable hashes. */
export function presentationReadProblem(result: Record<string, unknown>, requestedLanguage: string | null = null, declaredOutputLanguage?: string | null): { language: string; viewState: string } | null {
  const presentation = planPresentation(result);
  if (presentation) {
    // Parallel language labels describe the same public body. A contradictory
    // receipt cannot authorize rendering through whichever label looks ready.
    if ((Object.hasOwn(result, 'output_language') && normalizePlanLanguage(result.output_language) !== presentation.displayed_language)
      || (declaredOutputLanguage !== undefined && normalizePlanLanguage(declaredOutputLanguage) !== presentation.displayed_language)) {
      return { language: normalizePlanLanguage(requestedLanguage) ?? presentation.requested_language, viewState: 'INVALID' };
    }
    return presentationNotReady(presentation, requestedLanguage);
  }
  const meta = result.__meta;
  if (requestedLanguage !== null || (object(meta) && Object.hasOwn(meta, 'presentation'))) {
    const raw = object(meta) && object(meta.presentation) ? meta.presentation : null;
    return { language: normalizePlanLanguage(requestedLanguage) ?? normalizePlanLanguage(raw?.requested_language) ?? '', viewState: 'INVALID' };
  }
  return null;
}
export function localizedEditPending(result: Record<string, unknown>) {
  const presentation = planPresentation(result);
  const pending = presentation?.pending_localized_edit;
  return Boolean(pending && typeof pending.language === 'string' && pending.language === presentation?.displayed_language);
}
/* WHEN A TRANSLATION REFRESH MAY BE OFFERED (independent audit ASTRA-03).
   ONLY THE SERVER'S ADMISSION RULE, NEVER A SECOND ONE HERE. This used to
   decide from `authority`, a provenance label: after a doctor changed a
   sentence and restored it, `authority` stayed `doctor_edit` while the master
   was again the generation's own, so the screen offered a refresh the server
   refused (PRESENTATION_REFRESH_NOT_ALLOWED). The read now carries `refresh`,
   computed by the very function admission calls; this only renders it:
     'offer'  eligible: the server would admit a refresh;
     'held'   GENERATED_MASTER: languages are missing and the master is the
              generation's own, which is never translated again, so the state
              is said instead of a control;
     'none'   every other reason, and an absent or malformed statement: no
              control (admission re-checks anyway; a stale read never admits). */
export type PresentationRefreshOffer = 'offer' | 'held' | 'none';
export function presentationRefreshOffer(presentation: PlanPresentation): PresentationRefreshOffer {
  const refresh = readRefreshEligibility(presentation.refresh);
  if (!refresh) return 'none';
  if (refresh.eligible) return 'offer';
  return refresh.reason === 'GENERATED_MASTER' ? 'held' : 'none';
}

/* The doctor's own words that still wait for the English master (engine pending_localized_edit.sentences),
   exactly as served. Anything that is not a { path, text } pair of strings is dropped, never shown. */
export function pendingSentences(presentation: PlanPresentation | null): { path: string; text: string; language?: string }[] {
  const rows = presentation?.pending_localized_edit?.sentences;
  if (!Array.isArray(rows)) return [];
  return rows.slice(0, 200).filter(row => object(row) && typeof row.path === 'string' && row.path && typeof row.text === 'string')
    .map(row => ({ path: row.path, text: row.text, ...(typeof row.language === 'string' && DECLARABLE.includes(row.language) ? { language: row.language } : {}) }));
}
/** The languages a doctor may say a sentence is written in (engine DeclarableLanguage): never English. */
export const DECLARABLE = ['ru', 'uz', 'uz-cyrl'];
/** Move declared-language keys from the coordinates the panel shows to the coordinates of the plan AFTER the
 *  given list rows are removed (the engine reads them post-edit): a key inside a removed row is dropped, and a
 *  key under a later sibling of a removed row moves up by one for each removed earlier sibling. */
export function remapSentenceLanguages(languages: Record<string, string>, removals: string[]): Record<string, string> {
  const rows = removals.map(row => { const parts = row.split('.'); return { parent: parts.slice(0, -1).join('.'), index: Number(parts[parts.length - 1]), row }; });
  const out: Record<string, string> = {};
  for (const [path, language] of Object.entries(languages)) {
    if (removals.some(row => path === row || path.startsWith(`${row}.`))) continue;
    const parts = path.split('.');
    const moved = parts.map((part, depth) => {
      if (!/^\d+$/.test(part)) return part;
      const parent = parts.slice(0, depth).join('.');
      return String(Number(part) - rows.filter(r => r.parent === parent && r.index < Number(part)).length);
    });
    out[moved.join('.')] = language;
  }
  return out;
}
/** The list row that holds a sentence ("drug_interactions.0.title" -> "drug_interactions.0"), or null when the
 *  sentence is not inside a list row (a top-level string or plan_metadata field) or only inside a whole phase: those can only be rewritten. */
export function listRowOf(path: string): string | null {
  const parts = path.split('.');
  for (let i = parts.length - 1; i > 0; i -= 1) if (/^\d+$/.test(parts[i])) {
    const row = parts.slice(0, i + 1).join('.');
    return /^phases\.\d+$/.test(row) ? null : row; // a whole phase is never removed from here: rewrite only
  }
  return null;
}
const walk = (draft: Record<string, unknown>, parts: string[]) => parts.reduce<unknown>((node, part) => object(node) ? node[part] : Array.isArray(node) ? node[Number(part)] : undefined, draft);
/** Rewrite one sentence of the draft in place; false when the path does not exist (nothing is invented). */
export function setAtPath(draft: Record<string, unknown>, path: string, text: string): boolean {
  const parts = path.split('.');
  const holder = walk(draft, parts.slice(0, -1));
  const key = parts[parts.length - 1];
  if (Array.isArray(holder) && /^\d+$/.test(key) && Number(key) < holder.length) { holder[Number(key)] = text; return true; }
  if (object(holder) && typeof holder[key] === 'string') { holder[key] = text; return true; }
  return false;
}
/** Remove the whole list row that holds `path` from the draft; false when there is none. */
export function spliceRowAt(draft: Record<string, unknown>, path: string): boolean {
  const row = listRowOf(path);
  if (!row) return false;
  const parts = row.split('.');
  const list = walk(draft, parts.slice(0, -1));
  const index = Number(parts[parts.length - 1]);
  if (!Array.isArray(list) || index >= list.length) return false;
  list.splice(index, 1);
  return true;
}
