import { expect, test } from "@playwright/test";

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";

/**
 * A returning user must not lose the language they chose.
 *
 * The product is UzCure, and the storage keys carried the retired brand:
 * myrehab_lang, myrehab.theme, myrehab.fontsize, newmyrehab.currentClinicSlug.
 *
 * Renaming them outright is not a rename at all from the reader's side -- the new
 * key reads EMPTY on their next visit, so their saved language, theme and text
 * size are silently discarded. A Russian-reading clinician would open the app in
 * English one morning with nothing to explain it.
 *
 * lib/storage-keys.ts migrates instead: read the new key, else read the legacy
 * key and copy it across, then retire the legacy entry. This proves that
 * behaviour the way a returning user meets it -- a value already in localStorage
 * under the old name before the app boots.
 *
 * Both directions are asserted. The migration must ALSO leave a fresh visitor
 * alone, and must not resurrect the legacy key once it has been retired.
 */
test.describe("storage keys migrate off the retired brand without losing preferences", () => {
  test("a language saved under the legacy key survives and is carried across", async ({ page }) => {
    // A returning user: the value is already there before any script runs.
    await page.addInitScript(() => {
      window.localStorage.setItem("myrehab_lang", "ru");
    });

    await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
    await expect(page.locator("html")).toHaveAttribute("lang", "ru");

    const keys = await page.evaluate(() => ({
      canonical: window.localStorage.getItem("uzcure.lang"),
      legacy: window.localStorage.getItem("myrehab_lang"),
    }));

    // Carried across...
    expect(keys.canonical, "the choice must move to the canonical key").toBe("ru");
    // ...and the retired entry retired, so the migration runs once.
    expect(keys.legacy, "the legacy key must be removed after migrating").toBeNull();
  });

  test("a write to the legacy key AFTER migrating is honoured, not discarded", async ({ page }) => {
    /* This reproduces the exact sequence myhub-specialty-contract.spec.ts:49
     * performs, and it is the case the first version of the shim got wrong.
     *
     * Migrating REMOVES the legacy entry. So if the legacy key is present, it
     * cannot be a leftover -- something wrote it since the last read, and its
     * value is the most recent intent. Preferring the canonical key discards
     * that write.
     *
     * With the wrong precedence this test fails with Expected "uz" / Received
     * "ru": the first load migrates "ru" across, and every later write to the
     * legacy key is ignored because the canonical value wins.
     *
     * This is not only a test concern. A browser tab still running the previous
     * build writes the legacy key, so a user switching language there would be
     * ignored by any tab already on the new build.
     */
    // Guarded, exactly like myhub-specialty-contract.spec.ts:14. addInitScript
    // re-runs on EVERY navigation, so an unguarded write would clobber the value
    // the test sets below and prove nothing about the shim.
    await page.addInitScript(() => {
      if (!window.localStorage.getItem("myrehab_lang")) {
        window.localStorage.setItem("myrehab_lang", "ru");
      }
    });
    await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });
    await expect(page.locator("html")).toHaveAttribute("lang", "ru");

    // Now change it the way the legacy client does, after migration has run.
    await page.evaluate(() => window.localStorage.setItem("myrehab_lang", "uz"));
    await page.reload({ waitUntil: "domcontentloaded" });

    await expect(page.locator("html")).toHaveAttribute("lang", "uz");

    const keys = await page.evaluate(() => ({
      canonical: window.localStorage.getItem("uzcure.lang"),
      legacy: window.localStorage.getItem("myrehab_lang"),
    }));
    expect(keys.canonical, "the newer value must be adopted").toBe("uz");
    expect(keys.legacy, "and the legacy entry retired again").toBeNull();
  });

  test("a fresh visitor is unaffected and no legacy key is created", async ({ page }) => {
    await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });

    const keys = await page.evaluate(() => ({
      legacyLang: window.localStorage.getItem("myrehab_lang"),
      legacyTheme: window.localStorage.getItem("myrehab.theme"),
      legacyFont: window.localStorage.getItem("myrehab.fontsize"),
      legacyClinic: window.localStorage.getItem("newmyrehab.currentClinicSlug"),
    }));

    // Nothing may write the retired names again.
    expect(keys.legacyLang).toBeNull();
    expect(keys.legacyTheme).toBeNull();
    expect(keys.legacyFont).toBeNull();
    expect(keys.legacyClinic).toBeNull();
  });

  test("choosing a language writes only the canonical key", async ({ page }) => {
    await page.goto(`${basePath}/login`, { waitUntil: "domcontentloaded" });

    await page.evaluate(() => {
      window.localStorage.setItem("uzcure.lang", "uz-Cyrl");
    });
    await page.reload({ waitUntil: "domcontentloaded" });

    await expect(page.locator("html")).toHaveAttribute("lang", "uz-Cyrl");
    const legacy = await page.evaluate(() => window.localStorage.getItem("myrehab_lang"));
    expect(legacy, "writing must never touch the retired key").toBeNull();
  });
});
