/* EACH VERIFICATION FINDING NAMES ITS OWN ITEM (2026-09-26).
 * Staging job e7df28f5 showed three identical cards ("the quotation from the
 * case was aligned to the exact wording…"), one per realigned fact, and the
 * doctor had to decide each without being able to tell which fact it was about.
 * The backend now sends the item's own words with each finding (`subject`,
 * candidate_runner.c4_findings) and whose words they are (`subject_source`):
 * the doctor's case text, the plan's language, or an English search. The rows
 * below are what that backend emits for the e7df28f5 shape. */
import { expect, test } from '@playwright/test';

import { jobRecord, serveJobRecord } from './fixtures/job-records';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const row = (finding_id: string, code: string, claim_path: string, subject: string, subject_source: 'case' | 'plan' | 'evidence') =>
  ({ finding_id, code, claim_path, message_key: `finding.${code}`, subject, subject_source,
    detail: '2 quotation(s) realigned to their own source span without a provider call; no number changed.' });

const FINDINGS = [
  row('fa1', 'FACT_SOURCE_QUOTE_ALIGNED', 'facts[1].source_quote', 'Ўнг оёқ панжаси юришда ерга илинади ва бемор тез-тез қоқилади.', 'case'),
  row('fa2', 'FACT_SOURCE_QUOTE_ALIGNED', 'facts[2].source_quote', 'Уйда бир марта ҳаммомдан чиқаётганда йиқилган, жароҳат олмаган.', 'case'),
  row('fa3', 'FACT_SOURCE_QUOTE_ALIGNED', 'facts[3].source_quote', 'Кардиолог машқ пайтида юрак уриш тезлиги 120 дан ошмаслигини ёзган.', 'case'),
  row('fe1', 'UNVERIFIED_CLAIMS_WITHHELD', 'phases.0.exercises.1', 'Kiyinish mashqi', 'plan'),
  row('fq1', 'EVIDENCE_QUERIES_CAPPED', 'q7', 'balance training — ischemic stroke', 'evidence'),
];

for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl'] as const) {
  test(`every finding card names its item and no two look alike (${lang})`, async ({ page }) => {
    const job = jobRecord('succeeded');
    job.output_language = 'uz';
    job.result = { ...job.result!, output_language: 'uz', findings: FINDINGS };
    await serveJobRecord(page, job, undefined, lang);
    await page.goto(`${basePath}/dashboard/composer?job_id=${job.job_id}`, { waitUntil: 'domcontentloaded' });
    await page.locator('[data-screen="plan"]').waitFor({ state: 'visible', timeout: 90_000 });
    const cards = page.locator('[data-verification-findings] li[data-finding]');
    await expect(cards).toHaveCount(FINDINGS.length);
    for (const f of FINDINGS) {
      const subject = page.locator(`[data-verification-findings] li[data-finding="${f.finding_id}"] [data-finding-subject]`);
      await expect(subject).toHaveText(f.subject);
      await expect(subject).toBeVisible();
      // Whose words: the plan's language, English for a literature search, and
      // the doctor's own case text keeps the language they wrote it in.
      if (f.subject_source === 'plan') await expect(subject).toHaveAttribute('lang', 'uz');
      if (f.subject_source === 'evidence') await expect(subject).toHaveAttribute('lang', 'en');
      if (f.subject_source === 'case') await expect(subject).toHaveAttribute('lang', '');
    }
    // What the doctor reads on each card is different from every other card.
    const shown = await cards.evaluateAll((items) => items.map((item) => [...item.children]
      .filter((c) => !c.hasAttribute('data-finding-decide')).map((c) => c.textContent?.trim()).join(' | ')));
    expect(new Set(shown).size, shown.join('\n')).toBe(shown.length);
    // Each decision is announced with its item, so a screen reader can tell them apart too.
    const legends = await cards.locator('[data-finding-decide] [data-finding-decide-for]').allTextContents();
    if (legends.length) expect(new Set(legends).size, legends.join('\n')).toBe(legends.length);
    // Read aloud as words: a sentence's full stop never runs into a separator.
    for (const legend of legends) expect(legend, legend).not.toMatch(/[.!?]\s*[:—]/);
  });
}
