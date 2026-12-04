/**
 * The terminology glossary: one clinical/product concept -> the corpus keys
 * that name it.
 *
 * THE DEFECT THIS CLOSES (ux_audit_p2 finding at "today, patients, monitoring,
 * inbox (terminology)"). The same concept — the doctor's own assigned-patient
 * cohort — had three different Russian nouns live in one session
 * ("Назначенные" on the Today tile and Patients, "Прикреплённые" on the Today
 * table, "Закреплённые" on Monitoring) and two different Uzbek ones
 * ("Tayinlangan" vs "Biriktirilgan"), because each screen's corpus entry was
 * translated independently with no registry saying they name the same thing.
 * A doctor reading three different words has no way to tell whether they are
 * three different cohorts.
 *
 * This file is the registry `scripts/check-i18n-glossary.mjs` enforces: every
 * key in a group must render the SAME root term, per locale. It is data, not
 * behaviour, so the runtime app does not need to import it — only the CI gate
 * does — but it lives beside the corpus rather than only inside the script so
 * the next person adding a synonym-risk key has one obvious place to look
 * and to extend.
 */
import raw from "./glossary.json";

export type GlossaryGroup = {
  /** Why these keys name one concept, and what they are deliberately NOT grouped with. */
  readonly description: string;
  /** Corpus keys (src/locales/*.json) that must share one root term per locale. */
  readonly keys: readonly string[];
};

export const GLOSSARY: Readonly<Record<string, GlossaryGroup>> = raw as Record<string, GlossaryGroup>;
