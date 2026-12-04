import { expect, test } from '@playwright/test';
import { mockRehabApi, PATIENT_ID } from './fixtures/rehab-generation';

// Live RED: outputs/staging/premium-pass2/input-composition-live-red.json.
// globals.css marketing footer flex made the sole action grid shrink to content.
//
// Migrated to the rebuilt intake (2026-09-28, 8c863cd1). The action card is
// `[data-composer-action]`: the footer pinned to the panel's foot (and to the
// viewport's foot below xl) as one row at every width, Generate at its right
// edge sized to its label, whom it is for beside it. (The earlier note here -
// "from xl a column in the rail where Generate spans the card" - described a
// layout that commit never built.) Generate sits on the card's padding line,
// never shrunk into a corner, and the readiness section is whole and never
// under the card: from xl it stands in the rail beside the panel, below xl the
// rail follows the panel, so the pinned card rests above it at the scroll end.
for (const size of [{ width:1440, height:900 }, { width:1180, height:720 }]) {
 test(`clinical input action occupies its workspace ${size.width}`, async ({page}, testInfo) => {
  await page.setViewportSize(size);
  await mockRehabApi(page);
  await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`);
  await expect(page.locator('[data-testid="composer-generate"]')).toBeVisible();
  await expect(page.locator('[data-testid="composer-generate"]')).toBeInViewport({ ratio: 1 });
  // Below xl the page is one scrolling column; at its end the pinned card is
  // back in its own place, under the readiness card, and must not cover it.
  if(size.width<1280) await page.evaluate(()=>{
   window.scrollTo(0,document.documentElement.scrollHeight);
   // The workflow box is the scroller inside the desktop shell.
   for(let el=document.querySelector('[data-screen="input"]')?.parentElement;el;el=el.parentElement){
    const oy=getComputedStyle(el).overflowY; if(oy==='auto'||oy==='scroll') el.scrollTop=el.scrollHeight;
   }
  });
  await expect(page.locator('[data-testid="composer-generate"]')).toBeInViewport({ ratio: 1 });
  const measure=await page.locator('[data-composer-action]').evaluate(card=>{
   const f=card.getBoundingClientRect(), c=card.querySelector('[data-testid="composer-generate"]')!.getBoundingClientRect();
   const t=card.querySelector('#composer-generate-target')!.getBoundingClientRect();
   // The card carries its own padding (the rebuilt footer); its border adds at most 1px.
   const pad=parseFloat(getComputedStyle(card).paddingRight);
   const readinessEl=document.querySelector('[data-composer-readiness]') as HTMLElement;
   const readiness=readinessEl.getBoundingClientRect();
   const overlap=readiness.left<f.right&&readiness.right>f.left&&readiness.top<f.bottom&&readiness.bottom>f.top;
   return { rightGap:f.right-c.right, leftGap:c.left-f.left, pad, height:c.height,
     targetBeside: t.right<=c.left+0.5 && t.top<c.bottom && t.bottom>c.top,
     readinessClipped: readinessEl.scrollHeight>readinessEl.clientHeight+1,
     readinessCovered: overlap };
  });
  const detail=JSON.stringify(measure);
  // Generate ends on the card's padding line (the card's border adds at most 1px).
  expect(Math.abs(measure.rightGap-measure.pad),detail).toBeLessThanOrEqual(1.5);
  expect(measure.height,detail).toBeGreaterThanOrEqual(40);
  // One row: whom Generate is for stands beside it, on its left, at every width.
  expect(measure.targetBeside,detail).toBe(true);
  expect(measure.readinessClipped,detail).toBe(false);
  expect(measure.readinessCovered,detail).toBe(false);
  await page.screenshot({path:testInfo.outputPath('input-composition.png')});
 });
}
