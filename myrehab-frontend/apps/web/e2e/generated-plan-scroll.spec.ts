import { expect, test } from '@playwright/test';
import { openReviewContractWorkstation } from './fixtures/review-contract';

for (const viewport of [{ width: 820, height: 1180 }, { width: 1365, height: 768 }]) {
  test(`workstation scroll ancestry ${viewport.width}x${viewport.height}`, async ({ page }, testInfo) => {
    await page.setViewportSize(viewport);
    await page.emulateMedia({ reducedMotion: 'reduce' });
    const fixture = await openReviewContractWorkstation(page, { locale: 'ru', scenario: 'short' });
    expect(fixture.review.revision).toBe(fixture.job.edit_count);
    await expect(page.locator('[data-bar-action="approve"]')).toBeEnabled();
    const bar = page.locator('[data-plan-decision-bar]');
    await expect(bar).toBeVisible();
    await page.evaluate(() => document.fonts.ready);
    const measure = () => page.evaluate(() => {
      const rect = (element: Element | null) => {
        if (!element) return null;
        const b = element.getBoundingClientRect();
        return { x: b.x, y: b.y, width: b.width, height: b.height, bottom: b.bottom };
      };
      const ancestors = [];
      let element = document.querySelector<HTMLElement>('[data-plan-decision-bar]');
      while (element) {
        const css = getComputedStyle(element);
        ancestors.push({ tag: element.tagName, id: element.id, class: element.className, attrs: [...element.attributes].filter(a => a.name.startsWith('data-')).map(a => a.name), rect: rect(element), overflowX: css.overflowX, overflowY: css.overflowY, position: css.position, bottom: css.bottom, display: css.display, height: css.height, minHeight: css.minHeight, scrollHeight: element.scrollHeight, clientHeight: element.clientHeight, scrollTop: element.scrollTop });
        element = element.parentElement;
      }
      return { ancestors, scrollingElement: document.scrollingElement?.tagName, viewport: { width: innerWidth, height: innerHeight }, row: rect(document.querySelector('[data-exercise-row]')), phase: rect(document.querySelector('#phases')), bar: rect(document.querySelector('[data-plan-decision-bar]')), strip: rect(document.querySelector('[data-plan-strip]')), appbar: rect(document.querySelector('[data-workspace-topbar]')) };
    });
    const initial = await measure();
    const workflow = initial.ancestors.find(a => a.attrs.includes('data-rehab-workflow'))!;
    expect(initial.ancestors[0].position).toBe('sticky');
    if (viewport.width < 1024) {
      expect(workflow.overflowY).toBe('visible');
      expect(workflow.scrollHeight).toBe(workflow.clientHeight);
    } else {
      expect(workflow.overflowY).toBe('auto');
      expect(workflow.scrollHeight).toBeGreaterThan(workflow.clientHeight);
    }
    await expect(bar).toBeInViewport();
    if (viewport.width < 1024) {
      // Reverse proof: restore the measured legacy overflow ancestor in this
      // test page only; the unchanged sticky footer must disappear again.
      const legacy = await page.addStyleTag({ content: '.uz-app .rehab-workflow:has([data-plan-workstation]) { overflow: auto; }' });
      await expect(bar).not.toBeInViewport();
      await legacy.evaluate(element => element.parentNode?.removeChild(element));
      await expect(bar).toBeInViewport();
    }
    await page.locator('[data-plan-navigation] [data-plan-nav="phases"]').click();
    await expect(page.locator('#phases')).toBeFocused();
    const afterJump = await measure();
    const actualScroller = afterJump.ancestors.find(a => viewport.width < 1024 ? a.tag === 'HTML' : a.attrs.includes('data-rehab-workflow'))!;
    expect(actualScroller.scrollTop).toBeGreaterThan(0);
    expect(afterJump.strip!.y).toBeGreaterThanOrEqual(afterJump.appbar!.bottom);
    expect(afterJump.row!.height).toBeLessThanOrEqual(viewport.width >= 1180 ? 240 : 360);
    if (viewport.width < 1024) {
      // Reverse proof that the row-height bound can fail: e1498120 rows are one compact grid
      // (cell padding py-0.5); giving the measured row's cells the old card spacing breaks the
      // bound, and restoring their own style restores the measured height exactly. Only that
      // row changes, so nothing else on the page (scrollbar, container width) moves.
      const firstRow = page.locator('[data-exercise-row]').first();
      await firstRow.evaluate(row => row.querySelectorAll<HTMLElement>(':scope > td').forEach(cell => { cell.style.paddingBlock = '48px'; }));
      await expect.poll(async () => (await measure()).row!.height).toBeGreaterThan(360);
      await firstRow.evaluate(row => row.querySelectorAll<HTMLElement>(':scope > td').forEach(cell => { cell.style.removeProperty('padding-block'); cell.style.removeProperty('padding-top'); cell.style.removeProperty('padding-bottom'); }));
      await expect.poll(async () => (await measure()).row!.height).toBe(afterJump.row!.height);
    }
    await expect(page.locator('[data-exercise-row]').first()).toBeInViewport({ ratio: 0.25 });
    await testInfo.attach('scroll-ancestry', { body: JSON.stringify({ initial, afterJump }, null, 2), contentType: 'application/json' });
    console.log(JSON.stringify({ viewport, initial: { bar: initial.bar, row: initial.row, scrollAncestor: initial.ancestors.find(a => a.attrs.includes('data-rehab-workflow')) }, afterJump: { bar: afterJump.bar, row: afterJump.row, phase: afterJump.phase, strip: afterJump.strip, appbar: afterJump.appbar } }));
    await testInfo.attach('scroll-probe', { body: await page.screenshot(), contentType: 'image/png' });
    await expect(bar).toBeInViewport();
    expect(fixture.mutations).toEqual([]);
    expect(fixture.runtimeErrors).toEqual([]);
  });
}
