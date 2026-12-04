import { test, expect } from '@playwright/test';
import { RUN_JOB, PATIENT_ID, mockRehabApi } from './fixtures/rehab-generation';
import cap from './fixtures/recorded-progress-cap.json';

const prohibited = /technical failure|processing limit|model call|provider call|\bbackend\b|\bJSON\b|\bLLM\b|техническ|техник|texnik|ishlov berish chegar|обработки.*лимит/i;
for (const language of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  test(`recorded failure explains next action without implementation jargon in ${language}`, async ({ page }) => {
    await page.addInitScript(l => localStorage.setItem('myrehab_lang', l), language);
    await mockRehabApi(page, { job: { ...cap, job_id: RUN_JOB, patient_id: PATIENT_ID } });
    await page.goto(`/dashboard/composer?job_id=${RUN_JOB}`);
    const screen = page.locator('[data-screen="progress"]');
    await expect(screen).toBeVisible();
    await expect(screen).not.toContainText(prohibited);
    await expect(screen.locator('[data-progression-outcome]')).toBeVisible();
    // One action a person can reach. The run controls that no longer apply
    // keep their box (no reflow) but are hidden from sight, assistive
    // technology and the keyboard, so they are not counted.
    const tree = await screen.ariaSnapshot();
    expect([...tree.matchAll(/- button\b/g)].length, tree).toBe(1);
    await expect(page.getByTestId('plan-workspace')).toHaveCount(0);
  });
}
