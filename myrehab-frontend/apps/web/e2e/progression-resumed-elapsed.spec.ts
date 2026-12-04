import { expect, test } from '@playwright/test';
import { RUN_JOB, mockRehabApi, runningJob } from './fixtures/rehab-generation';

// Live RED: staging job 9335ee... showed 0:40 for an 11:15-old job after resume.
// The worker's lease timestamp is deliberately newer than the durable submission.
for (const attempt of [1, 2]) {
  test(`elapsed includes queue time and survives reload (attempt ${attempt})`, async ({ page }) => {
    await page.addInitScript(() => localStorage.setItem('myrehab_lang', 'en'));
    await mockRehabApi(page, { job: runningJob('author_grounded_rehabilitation_plan', {
      created_at: '2026-09-21T08:00:00Z',
      started_at: '2026-09-21T08:10:45Z',
      server_time: '2026-09-21T08:11:15Z',
      attempt_count: attempt,
    }) });
    await page.goto(`${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer?job_id=${RUN_JOB}`);
    const clock = page.locator('[data-rg-clock] [data-elapsed]');
    for (let pass = 0; pass < 2; pass++) {
      await expect.poll(async () => {
        const [minutes, seconds] = (await clock.innerText()).split(':').map(Number);
        const elapsed = minutes * 60 + seconds;
        return elapsed >= 675 && elapsed < 705;
      }).toBe(true);
      if (!pass) await page.reload();
    }
  });
}
