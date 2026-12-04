/** Generated-plan redesign acceptance.
 * Run with ONE desktop Playwright project: this spec owns its CSS viewport
 * matrix. It exercises actual frontend routes against synthetic API responses;
 * it does not establish backend approval safety or clinical equivalence.
 */
import { expect, test } from '@playwright/test';
import {
  WORKSTATION_LOCALES,
  WORKSTATION_VIEWPORTS,
  type WorkstationScenario,
} from './fixtures/generated-plan-workstation';
import { openReviewContractWorkstation } from './fixtures/review-contract';
import en from '../src/locales/en.json';
import ru from '../src/locales/ru.json';
import uz from '../src/locales/uz.json';
import cyrl from '../src/locales/uz-Cyrl.json';
const copyByLocale = { en, ru, uz, 'uz-Cyrl': cyrl };

const scenarios: WorkstationScenario[] = ['short', 'long', 'partial-media', 'read-only', 'edit-error'];

for (const viewport of WORKSTATION_VIEWPORTS) {
  for (const locale of WORKSTATION_LOCALES) {
    for (const scenario of scenarios) {
      test(`generated workstation ${viewport.name} ${viewport.width}x${viewport.height} ${locale} ${scenario}`, async ({ page }, testInfo) => {
        await page.setViewportSize({ width: viewport.width, height: viewport.height });
        const fixture = await openReviewContractWorkstation(page, { locale, scenario });
        const screen = page.locator('[data-screen="plan"]');
        await expect(screen).toBeVisible();
        await page.evaluate(() => document.fonts.ready);

        // Clinical document language is independent from the interface locale.
        // Switching presentation must not manufacture a new translated plan.
        const expectedNames = (fixture.result.phases as Array<{ exercises: Array<{ name: string }> }>)[0].exercises.map((exercise) => exercise.name);
        const rows = screen.locator('[data-exercise-row]');
        await expect(rows).toHaveCount(expectedNames.length);
        const first = rows.filter({ has: page.locator('[data-exercise-name]', { hasText: new RegExp(`^\\s*${expectedNames[0]}\\s*$`) }) });
        await expect(first).toHaveCount(1);
        await expect(first.locator('[data-exercise-name]')).toContainText(expectedNames[0]);
        await expect(first.locator('[lang="en"]').first()).toBeVisible();
        // The fixture's server projection owns readiness. Legacy alerts remain
        // visible clinical content, but must not create a local checklist gate.
        expect(fixture.review.revision).toBe(fixture.job.edit_count);
        expect(fixture.review.readiness.approvable).toBe(true);
        const approve = screen.locator('[data-bar-action="approve"]');
        if (scenario !== 'read-only') await expect(approve).toBeEnabled();
        // e1498120: the closed row's media cell states the server's contract
        // state (data-media-contract-state) and the doctor-facing lifecycle
        // status (data-media-state = media.status); both are measured per row.
        for (const [index, exerciseReview] of fixture.review.exercises.entries()) {
          const mediaCell = rows.nth(index).locator('[data-exercise-video]');
          await expect(mediaCell).toBeVisible();
          await expect(mediaCell).toHaveAttribute('data-media-contract-state', exerciseReview.media.state);
          await expect(mediaCell.locator(`[data-media-state="${exerciseReview.media.status}"]`).first()).toBeVisible();
        }
        // e1498120 compact rows: the stated sets and reps are one dose line (data-dose-summary);
        // a stated field never renders as an input asking for it.
        await expect(first.locator('[data-dose-summary]')).toContainText('3 × 8');
        await expect(first.locator('[data-dose-input="sets"], [data-dose-input="reps"]')).toHaveCount(0);

        // Critical notices can legitimately lead the document. The navigation
        // and decision entry point must remain on the first fold, with the
        // prescription reachable in one action rather than screenfuls of scroll.
        await expect(page.locator('[data-plan-workstation]')).toBeVisible();
        if (scenario === 'short') await testInfo.attach('workstation-first-fold', {
          body: await page.screenshot({ fullPage: false }), contentType: 'image/png',
        });
        // f2d8d5d1 (FINAL_v2): the side rail is gone; the section navigation is one strip
        // inside the plan's document panel, across its width, above the plan body.
        const nav = page.locator('[data-plan-navigation]');
        await expect(nav).toBeInViewport();
        const navBox = await nav.boundingBox();
        const panelBox = await page.locator('[data-plan-document-panel]').boundingBox();
        const bodyBox = await screen.locator('[data-plan-reading-group="overview"]').boundingBox();
        expect(navBox).not.toBeNull();
        expect(panelBox).not.toBeNull();
        expect(bodyBox).not.toBeNull();
        expect(navBox!.y + navBox!.height, 'navigation belongs above the plan').toBeLessThanOrEqual(bodyBox!.y + 1);
        expect(navBox!.x, 'navigation lies inside the plan panel').toBeGreaterThanOrEqual(panelBox!.x - 1);
        expect(navBox!.x + navBox!.width).toBeLessThanOrEqual(panelBox!.x + panelBox!.width + 1);
        expect(navBox!.width, 'navigation spans the plan panel').toBeGreaterThanOrEqual(panelBox!.width - 4);
        // generated-plan-workstation.css .plan-section-nav a: 14 px, the reference tab size.
        expect(await nav.locator('[data-plan-nav="phases"]').evaluate(node => parseFloat(getComputedStyle(node).fontSize))).toBeGreaterThanOrEqual(14);
        expect(await page.locator('[data-plan-frame]').evaluate(node => parseFloat(getComputedStyle(node).rowGap))).toBeLessThanOrEqual(10);
        await expect(nav.locator('[data-plan-nav="phases"]')).toBeInViewport();
        await expect(screen.locator('[data-plan-decision-bar]')).toBeInViewport();
        // The prescription is one action away, never screenfuls of scroll.
        await nav.locator('[data-plan-nav="phases"]').click();
        await expect(first).toBeInViewport({ ratio: 0.25 });
        await expect(screen.locator('[data-plan-decision-bar]')).toBeInViewport();

        const geometry = await screen.evaluate((element) => {
          const firstRow = element.querySelector<HTMLElement>('[data-exercise-row]');
          const bar = element.querySelector<HTMLElement>('[data-plan-decision-bar]');
          const review = element.querySelector<HTMLElement>('#plan-review-queue');
          const bounds = (node: HTMLElement | null) => {
            if (!node) return null;
            const box = node.getBoundingClientRect();
            return { x: box.x, y: box.y, width: box.width, height: box.height, right: box.right, bottom: box.bottom };
          };
          return {
            viewport: { width: innerWidth, height: innerHeight },
            documentWidth: document.documentElement.scrollWidth,
            documentClientWidth: document.documentElement.clientWidth,
            paneWidth: element.clientWidth,
            paneScrollWidth: element.scrollWidth,
            row: bounds(firstRow), bar: bounds(bar), review: bounds(review),
          };
        });
        await testInfo.attach('workstation-geometry', { body: JSON.stringify(geometry, null, 2), contentType: 'application/json' });
        expect(geometry.documentWidth, 'the document must not scroll sideways').toBeLessThanOrEqual(geometry.documentClientWidth + 1);
        expect(geometry.paneScrollWidth, 'clinical content must fit the workspace').toBeLessThanOrEqual(geometry.paneWidth + 1);
        expect(geometry.row).not.toBeNull();
        // Baseline rows exceeded 400px. Compact labels and progressive guidance
        // should retain the prescription without repeating full prose in-cell.
        expect(geometry.row!.height).toBeLessThanOrEqual(viewport.width >= 1180 ? 240 : 360);
        expect(geometry.bar!.height, 'the decision bar must not consume a quarter of a laptop').toBeLessThanOrEqual(112);

        if (scenario === 'partial-media') {
          await expect(rows).toHaveCount(3);
          await expect(rows.nth(0).locator('[data-exercise-video]')).toHaveAttribute('data-media-contract-state', 'unavailable');
          await expect(rows.nth(0).locator('[data-exercise-video] [data-media-state="none"]')).toBeVisible();
          // A reviewable internal candidate has its own action, not a claim
          // that it is already a clinically approved video.
          await expect(rows.nth(1).locator('[data-exercise-video]')).toHaveAttribute('data-media-contract-state', 'awaiting_confirmation');
          await expect(rows.nth(1).locator('[data-media-watch]')).toHaveCount(0);
          await expect(rows.nth(2).locator('[data-exercise-video]')).toHaveAttribute('data-media-contract-state', 'not_required');
          await expect(rows.nth(2).locator('[data-exercise-video] [data-media-state="not_required"]')).toBeVisible();
          // e1498120: the closed row's one media action opens the candidate review under the row.
          await rows.nth(1).locator('[data-exercise-video] [data-media-add]').click();
          await expect(rows.nth(1).locator('[data-media-review-internal]')).toBeVisible();
          await expect(rows.nth(1).locator('[data-media-watch]')).toHaveCount(0);
        }

        if (scenario === 'read-only') {
          // e1498120: every row edit (dose, video, move, remove) lives in the row's one action menu.
          await expect(screen.locator('[data-exercise-menu]')).toHaveCount(0);
          await expect(screen.locator('[data-media-add]')).toHaveCount(0);
          for (const action of await screen.locator('[data-bar-action]').all()) {
            await expect(action).toBeDisabled();
          }
        }

        if (scenario === 'edit-error') {
          const alertsBefore = await screen.locator('[role="alert"]').allTextContents();
          // b74f85c0: this masterless fixture plan is English; the first edit names its language.
          await page.getByRole('combobox', { name: copyByLocale[locale].planInitialEditLanguage, exact: true }).selectOption('en');
          await first.locator('[data-exercise-menu]').click();
          await page.getByRole('menuitem', { name: copyByLocale[locale].planEditExercise, exact: true }).click();
          const editor = first.locator('[data-dose-form]');
          await expect(editor).toBeVisible();
          await editor.locator('[name="sets"]').fill('4');
          await editor.locator('[type="submit"]').click();
          await expect.poll(() => fixture.mutations.length).toBe(1);
          expect(fixture.mutations[0].path).toMatch(/\/plans\/jobs\/[^/]+\/edit$/);
          const submitted = fixture.mutations[0].body as {
            expected_edit_count: number;
            edited_result: { phases: Array<{ exercises: Array<{ sets: number }> }>; safety_alerts: unknown[] };
          };
          expect(submitted.expected_edit_count).toBe(0);
          expect(submitted.edited_result.phases[0].exercises[0].sets).toBe(4);
          expect(submitted.edited_result.phases[0].exercises).toHaveLength(expectedNames.length);
          expect(submitted.edited_result.safety_alerts).toEqual(fixture.result.safety_alerts);
          // Failure leaves an explicitly unsaved editor and a visible error;
          // it must not advance the review revision or enable approval.
          await expect(editor).toBeVisible();
          await expect(editor.locator('[name="sets"]')).toHaveValue('4');
          await expect.poll(async () => (await screen.locator('[role="alert"]').filter({ visible: true }).allTextContents())
            .filter((message) => message.trim() && !alertsBefore.includes(message)).length,
          { message: 'the failed save must add a visible error, not rely on a pre-existing clinical alert' }).toBeGreaterThan(0);
          await expect(screen.locator('[data-bar-action="approve"]')).toBeDisabled();
        } else {
          expect(fixture.mutations, 'viewing a plan must not generate, edit or approve it').toEqual([]);
        }

        expect(fixture.runtimeErrors).toEqual([]);
        await testInfo.attach('generated-workstation', {
          body: await page.screenshot({ fullPage: false }), contentType: 'image/png',
        });
      });
    }
  }
}
