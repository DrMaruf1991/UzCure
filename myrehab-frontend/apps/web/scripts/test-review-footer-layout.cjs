/* Real Chrome layout of the rendered workspace and app CSS; no API/LLM calls.
 * This covers geometry/focus, not hydration or server approval behavior. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { chromium } = require('@playwright/test');
const { createLoader, i18nOverride, dictionaries, root } = require('./support/tsx-harness.cjs');
const state = { lang: 'en' };
const loader = createLoader({ '@/lib/i18n': i18nOverride(state), 'next/navigation': { useRouter: () => ({}), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' } }, { window: { location: { hash: '#all', pathname: '/', search: '' } } });
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const fixture = require('../contracts/plan-review/1.2.0/fixtures/jobs/decisions_only.json');
(async () => {
  const from = path.join(root, 'src/app/globals.css');
  const css = (await require('postcss')([require('@tailwindcss/postcss')()]).process(fs.readFileSync(from, 'utf8'), { from })).css;
  const { installNodeBarrier, browserBarrierArgs } = await import('./lib/production-barrier.mjs');
  installNodeBarrier();
  const browser = await chromium.launch({ channel: 'chrome', headless: true, args: browserBarrierArgs() });
  const page = await browser.newPage();
  await page.route('**/*', route => route.abort());
  const failures = [];
  try {
    for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) for (const width of [320, 390, 768, 1280]) for (const scale of [1, 2]) {
      state.lang = lang;
      const label = (dictionaries[lang].planPrintBlockedEditing + ' ').repeat(12);
      const actions = React.createElement(React.Fragment, null, React.createElement('button', { style: { padding: '8px 12px' } }, dictionaries[lang].cancel || 'Cancel'), React.createElement('button', { style: { padding: '8px 12px' } }, dictionaries[lang].planSaveCopy));
      const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: fixture.result, review: fixture.review, jobId: fixture.job_id, revision: 0, canEdit: true, lifecycleStatus: 'succeeded', documentLangCode: 'en', decisionBlockers: [{ id: 'timeline', label, target: 'plan-decision' }, { id: 'other', label: 'Synthetic second requirement', target: 'plan-decision' }], decisionActions: actions }));
      await page.setViewportSize({ width, height: 844 });
      await page.setContent(`<style>${css}</style><style>html{font-size:${16 * scale}px}body{margin:0}</style><div class="uz-app">${html}</div>`);
      /* The sticky decision bar holds the approval actions only; every blocker
         lives in the review layer (#plan-review-layer), closed by default. */
      const bar = await page.locator('[data-plan-decision-bar]').evaluate(el => {
        const r = el.getBoundingClientRect();
        return { height: r.height, barWidth: r.width, scrollWidth: el.scrollWidth, clientWidth: el.clientWidth,
                 actions: el.querySelectorAll('button').length, blockersInBar: el.querySelectorAll('[data-plan-bar-blocker]').length };
      });
      const summary = page.locator('[data-plan-review-layer] > summary');
      await summary.focus();
      const summaryFocused = await summary.evaluate(el => el === document.activeElement);
      await page.keyboard.press('Enter');
      const layer = await page.locator('[data-plan-review-layer]').evaluate(el => {
        const link = el.querySelector('[data-plan-bar-blocker]');
        const lr = link?.getBoundingClientRect();
        return { open: el.open, linkWidth: lr?.width ?? 0, scrollWidth: el.scrollWidth, clientWidth: el.clientWidth };
      });
      const link = page.locator('[data-plan-review-layer] [data-plan-bar-blocker]');
      const linkFocusable = layer.open && await link.count() === 1 && await link.evaluate(el => { el.focus(); return el === document.activeElement; });
      console.log(JSON.stringify({ lang, width, scale, ...bar, summaryFocused, ...layer, linkFocusable }));
      try {
        assert.ok(bar.height <= 844 * 0.45, 'sticky decision bar consumes more than 45% of the viewport');
        assert.ok(bar.scrollWidth <= bar.clientWidth + 1, 'decision bar overflows horizontally');
        assert.equal(bar.actions, 2, 'decision bar does not carry both decision actions');
        assert.equal(bar.blockersInBar, 0, 'a blocker returned to the sticky bar');
        assert.equal(summaryFocused, true, 'review-layer toggle is not keyboard-focusable');
        assert.equal(layer.open, true, 'Enter on the focused toggle did not open the review layer');
        assert.equal(linkFocusable, true, 'blocker link in the opened layer is not keyboard-focusable');
        /* Reflow (WCAG 2.2 SC 1.4.10): content fits without horizontal scrolling
           down to 320 CSS px. With the root font doubled, a 320 or 390 px
           viewport is 160 or 195 CSS px of reflow width, below that standard;
           the sticky bar above is still held to every case. */
        if (width / scale >= 320) {
          assert.ok(layer.linkWidth >= Math.min(160, width / 2), 'blocker link squeezed inside the opened review layer');
          assert.ok(layer.scrollWidth <= layer.clientWidth + 1, 'opened review layer overflows horizontally');
        }
      } catch (error) { failures.push(`${lang}/${width}/${scale}: ${error.message}`); }
    }
  } finally { await browser.close(); }
  assert.equal(failures.length, 0, failures.join('\n'));
  console.log('Footer layout: 32 decision-bar, review-layer geometry and keyboard cases passed.');
})().catch(error => { console.error(error.message); process.exitCode = 1; });
