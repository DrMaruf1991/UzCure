import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test } from '@playwright/test';
import { mockRehabApi, PLAN_JOB, SESSION } from './fixtures/rehab-generation';

// One refused public view is one server approval blocker. Its link must reach
// the explanation present in this branch, where the review queue is withheld.
for (const name of ['presentation_not_ready_ru', 'presentation_not_ready_uz', 'presentation_not_ready_uz_cyrl']) {
  for (const locale of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    test(`${name} ${locale}: one blocker reaches the refused view`, async ({ page }) => {
      const fixture = JSON.parse(readFileSync(resolve(process.cwd(), 'contracts/plan-review/1.2.0/fixtures/jobs', `${name}.json`), 'utf8'));
      const job = { ...fixture, job_id: PLAN_JOB };
      await page.addInitScript(language => localStorage.setItem('myrehab_lang', language), locale);
      await page.emulateMedia({ reducedMotion: 'reduce' });
      await mockRehabApi(page, { job });
      await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json',
        body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic contract reviewer' }) }));
      await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${PLAN_JOB}`);
      const blocker = page.locator('[data-plan-bar-blocker]');
      await expect(blocker).toHaveCount(1);
      await expect(blocker).toHaveAttribute('data-plan-bar-blockers', '1');
      await expect(blocker).toHaveAttribute('href', '#plan-not-ready-title');
      await expect(page.locator('[data-plan-bar-blockers-more]')).toHaveCount(0);
      await expect(page.locator('#plan-review-queue')).toHaveCount(0);
      await expect(page.locator('[data-bar-action="approve"]')).toBeDisabled();
      await blocker.click();
      await expect(page.locator('#plan-not-ready-title')).toBeInViewport();
      await expect(page.locator('#plan-not-ready-title')).toBeFocused();
    });
  }
}
