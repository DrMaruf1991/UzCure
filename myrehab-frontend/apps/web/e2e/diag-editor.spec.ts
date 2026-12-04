/* Diagnostic only: the height chain, and which boxes change when a doctor types. */
import { test } from "@playwright/test";
import { PATIENT_ID, mockRehabApi } from "./fixtures/rehab-generation";

const CHAIN = [
  "main#uz-main",
  "main#uz-main > div",
  '[data-screen="input"]',
  "[data-composer-patient]",
  '[data-screen="input"] > div:has(> [data-composer-editor])',
  "[data-composer-editor]",
  "textarea",
  "[data-composer-rail]",
  "[data-composer-readiness]",
  "[data-composer-action]",
  "[data-rail-history]",
];

for (const [w, h, dpr] of [
  [1366, 657, 1],
  [1280, 646, 1.5],
] as const) {
  test(`height chain ${w}x${h}@${dpr}`, async ({ browser }) => {
    const context = await browser.newContext({ viewport: { width: w, height: h }, deviceScaleFactor: dpr });
    const page = await context.newPage();
    await mockRehabApi(page);
    await page.goto(`/dashboard/composer?patient_id=${PATIENT_ID}`, { waitUntil: "domcontentloaded" });
    await page.locator('[data-screen="input"]').waitFor();
    await page.waitForTimeout(2500);

    const chain = (label: string) =>
      page.evaluate(
        ({ sels, label }) => {
          const out = [label];
          for (const sel of sels) {
            const el = document.querySelector(sel) as HTMLElement | null;
            if (!el) {
              out.push(`${sel}: absent`);
              continue;
            }
            const r = el.getBoundingClientRect();
            out.push(`${sel}: h=${Math.round(r.height)} scrollH=${el.scrollHeight} clientH=${el.clientHeight} over=${Math.max(0, el.scrollHeight - el.clientHeight)}`);
          }
          return out;
        },
        { sels: CHAIN, label },
      );

    console.log("CHAIN-BEFORE\n" + (await chain("before")).join("\n"));
    const ta = page.locator("#composer-history");
    await ta.click();
    for (let i = 0; i < 12; i += 1) {
      await ta.type(`Line ${i + 1}: knee flexion improving, pain controlled, walking with crutches.\n`, { delay: 0 });
    }
    await page.waitForTimeout(300);
    console.log("CHAIN-AFTER\n" + (await chain("after")).join("\n"));
    await context.close();
  });
}
