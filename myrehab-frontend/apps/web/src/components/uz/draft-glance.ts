import type { LanguageCode } from '@/lib/i18n';

/** What a watching doctor glances at while the written plan is checked (owner,
 * 2026-10-25; engine draft_glance.py): counts and phase names, never the plan. */
export type DraftGlance = { phases: number; weeks: number | null; exercises: number; names: string[] };

const NAME_KEY: Record<LanguageCode, string> = { en: 'en', ru: 'ru', uz: 'uz', 'uz-Cyrl': 'uz_cyrl' };

/** The job read's `draft_glance` in the reader's language, or null when there is none.
 * Phase names show only when every phase has them in that language: never English
 * on a Russian or Uzbek screen, never half a list. */
export function readDraftGlance(value: unknown, lang: LanguageCode): DraftGlance | null {
  if (!value || typeof value !== 'object') return null;
  const glance = value as Record<string, unknown>;
  if (typeof glance.phases !== 'number' || glance.phases < 1 || typeof glance.exercises !== 'number') return null;
  const names = (Array.isArray(glance.phase_names) ? glance.phase_names : []).map((name) =>
    name && typeof name === 'object' ? (name as Record<string, unknown>)[NAME_KEY[lang]] : null,
  );
  return {
    phases: glance.phases,
    weeks: typeof glance.weeks === 'number' && glance.weeks > 0 ? glance.weeks : null,
    exercises: glance.exercises,
    names: names.length && names.every((name) => typeof name === 'string' && name.trim()) ? (names as string[]) : [],
  };
}
