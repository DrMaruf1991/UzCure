import { expect, test, type Locator, type Page } from "@playwright/test";
import { requireApiBase } from "./support/production-barrier";

/**
 * Recurrence barrier for the shared enum/plural i18n primitive (SR-I18N-FE,
 * SR-MYHUB-FE frontend part).
 *
 * Every case here reproduces a defect trace_rows_p1.json recorded against
 * the untouched code, on the SAME page, in ru/uz/uz-Cyrl: the raw backend
 * token that was visible before this unit's fix, and the translated label
 * lib/i18n/enum.ts and lib/i18n/plural.ts now produce instead.
 *
 * ROOT-TRUTH review (round 1) found this file vacuous for every case except
 * MyHub: the `aria-busy` wait clears before the roster/list fetch settles,
 * so every assertion below could run against an EMPTY `<main>` and pass for
 * a reason that has nothing to do with translation. It also found the plural
 * regexes unfalsifiable by construction — `^` anchors at the start of
 * `<main>`'s ENTIRE text (never at the start of a sentence inside it), and
 * ASCII `\b` is not a word boundary after a Cyrillic character, so
 * `/^\d+\s+назначение\b/` can never match ANY real page.
 *
 * Fixing that surfaced a SECOND, unrelated matcher bug during this round's
 * own live verification: `expect(locator).toContainText(regExpWithLookaround)`
 * silently fails to find a real, present match when the pattern uses `(?<!…)`
 * lookbehind + `\p{L}` Unicode-property escapes together — confirmed live,
 * repeatedly, against https://uzcure.com: `regex.test(text)` on the exact
 * string returned `true`, but `expect(locator).toContainText(regex)` on the
 * same locator/page reported no match. Plain `RegExp.prototype.test()` against
 * `locator.innerText()` (no Playwright text-matcher involved) was verified to
 * give the correct, stable answer every time, so every assertion here goes
 * through `expect.poll()` + manual `.test()` instead of `toContainText`,
 * sidestepping that matcher entirely rather than depending on it.
 */

const apiBase = requireApiBase();

async function openWorkspace(page: Page, route: string, lang: string) {
  await page.addInitScript((code) => localStorage.setItem("myrehab_lang", code), lang);
  await page.goto("/login", { waitUntil: "domcontentloaded" });
  await page.evaluate(async (endpoint) => {
    const response = await fetch(`${endpoint}/auth/workspace-access`, {
      method: "POST",
      credentials: "include",
      headers: { "Content-Type": "application/json", Accept: "application/json" },
      body: JSON.stringify({ role: "doctor" }),
    });
    if (!response.ok) throw new Error(`workspace access failed: ${response.status}`);
  }, apiBase);
  await page.goto(route, { waitUntil: "domcontentloaded" });
  await expect(page.locator("html")).toHaveAttribute("lang", lang);
  await page.waitForFunction(
    () => !document.querySelector('main [aria-busy="true"], main[aria-busy="true"]'),
    undefined,
    { timeout: 30_000 },
  );
}

/**
 * Blocks until the page's actual data rows/cards have mounted (count > 0),
 * not merely until the busy flag clears — `aria-busy` going away is a
 * necessary but not sufficient condition for the fetch's result to be in the
 * DOM (this is exactly the race the ROOT-TRUTH review reproduced). Fails
 * loudly, distinctly from a translation assertion, when the live account
 * genuinely has nothing to show, so a future empty-state change reads as a
 * data-availability failure rather than a silently-vacuous pass.
 */
async function waitForRows(rows: Locator, page: Page, label: string) {
  try {
    await expect(rows).not.toHaveCount(0, { timeout: 20_000 });
  } catch {
    throw new Error(
      `${label}: no data rows/cards appeared within 20s — this barrier cannot discriminate a raw-enum ` +
        `regression against an empty page. Verify the shared doctor account has data for this page before ` +
        `trusting a pass here. (url: ${page.url()})`,
    );
  }
}

/**
 * A Unicode-aware, ASCII-`\b`-free word match.
 *
 * `element.textContent`/`innerText` inserts NO whitespace between adjacent
 * DOM nodes beyond what the source markup itself contains — two table cells
 * rendered back-to-back with no text node between them (`</td><td>`) leave
 * their contents directly abutting in the flattened string. That broke
 * ASCII `\b` in this file's first draft: `\bprimary\b` failed to match a
 * page where the Role cell's raw "primary" abutted the Assigned cell's
 * leading digit with textContent's normal element-boundary spacing removed
 * — `\b` needs a transition between a `\w` char and a non-`\w` char, and
 * digit-after-letter is `\w`-`\w`, no transition, so the boundary silently
 * never fired. (The plural regexes had the SAME root cause on the Cyrillic
 * side, per the ROOT-TRUTH review — `\b` is not a boundary after a Cyrillic
 * letter either, since ASCII `\w` does not include it.) `wordToken` replaces
 * every boundary with an explicit lookaround against the Unicode
 * letter/number/underscore classes instead, so it holds at a DOM-node seam
 * regardless of what character (digit, Cyrillic letter, or nothing) sits on
 * the other side. Verified directly (`RegExp.prototype.test()`, not through
 * any Playwright matcher) against the live pre-fix build.
 */
function wordToken(word: string): RegExp {
  const boundary = String.raw`(?<![\p{L}\p{N}_])`;
  const trailingBoundary = String.raw`(?![\p{L}\p{N}_])`;
  return new RegExp(`${boundary}${word}${trailingBoundary}`, "iu");
}

/** `assignment_role` raw values (Patients roster). */
const ASSIGNMENT_ROLE_TOKENS = [wordToken("primary"), wordToken("secondary"), wordToken("consulting")];

/**
 * `specialty` raw values. Page-wide substring search is accepted here (MyHub,
 * where these are checked against the whole card) with a known, narrow risk:
 * a specialty word could coincidentally also appear as part of an unrelated
 * proper noun in server content (verified this actually happens for
 * "neurology" via an institution name on MDT — see that test's own scoped
 * check below, which is the version to prefer wherever the DOM lets a check
 * be scoped to the specific field).
 */
const SPECIALTY_TOKENS = [wordToken("neurology"), wordToken("internal_medicine"), wordToken("emergency_medicine")];

const RAW_ENUM_TOKENS = [...ASSIGNMENT_ROLE_TOKENS, ...SPECIALTY_TOKENS];

/**
 * Unicode-aware "count followed by a bare noun with no CLDR plural form" —
 * same `wordToken` boundary fix, with a leading `\d+\s+` for the count.
 * Unanchored (no `^`), since the count-noun phrase is never the very first
 * thing in `<main>`.
 */
function boundedCount(word: string): RegExp {
  return new RegExp(String.raw`\d+\s+${word}(?![\p{L}\p{N}_])`, "iu");
}

/**
 * Polls `main`'s rendered text and asserts NONE of `patterns` ever matches,
 * settling once the text is stable. Deliberately bypasses
 * `expect(locator).toContainText(pattern)` — see the file header: that
 * matcher was found, live, to miss a real match when a pattern combines
 * lookbehind with `\p{L}`, even though the identical `RegExp.test()` call
 * against the identical string is correct. `main.innerText()` plus a plain
 * `.test()` call has no such indirection to go wrong.
 */
async function assertNoneMatch(main: Locator, patterns: RegExp[], timeout = 15_000) {
  await expect
    .poll(
      async () => {
        const text = await main.innerText();
        const hit = patterns.find((p) => p.test(text));
        return hit ? hit.source : null;
      },
      { timeout },
    )
    .toBeNull();
}

for (const lang of ["ru", "uz", "uz-Cyrl"] as const) {
  test.describe(`${lang}: no raw enum / no stray English on the enum-primitive pages`, () => {
    test(`Patients roster: role pill and roster count are localized (${lang})`, async ({ page }) => {
      await openWorkspace(page, "/dashboard/patients", lang);
      const rows = page.locator("main [data-patient-row]");
      await waitForRows(rows, page, "Patients roster");
      const main = page.locator("main");
      // trace i18n:patients-roster / i18n:raw-server-enum: this used to be
      // the raw token "primary" in every language.
      await assertNoneMatch(main, RAW_ENUM_TOKENS);
      // trace i18n:plural: this used to read "6 assignment" — a number with
      // no agreeing noun, in the wrong noun besides.
      await assertNoneMatch(main, [boundedCount("assignment"), boundedCount("назначение"), boundedCount("назначения")]);
    });

    test(`MDT invite list: doctor specialty is translated, not the backend key (${lang})`, async ({ page }) => {
      await openWorkspace(page, "/dashboard/mdt", lang);
      const candidates = page.locator('main button[aria-pressed]');
      await waitForRows(candidates, page, "MDT invite list");
      /*
       * Each candidate button renders "<specialty> · <clinic name>" in ONE
       * span (doctor-mdt-gate.tsx). A blanket word-search of the whole page
       * for "neurology" is unsound here: the live account's own clinic_name
       * data legitimately contains the English institution name "…,
       * Department of Neurology" — a proper noun that is correctly NEVER
       * translated — so a page-wide scan for that word produces a false
       * positive on both the fixed and the unfixed build alike (confirmed:
       * it fired even after the specialtyLabel() fix landed). Scoping to the
       * text BEFORE each candidate's own " · " separator checks only the
       * specialty segment this fix actually touches.
       */
      const spans = page.locator('main button[aria-pressed] [data-candidate-meta]');
      await expect
        .poll(
          async () => {
            const texts = await spans.allTextContents();
            const specialties = texts.map((t) => t.split(" · ")[0]);
            const hit = specialties.find((s) => SPECIALTY_TOKENS.some((p) => p.test(s)));
            return hit ?? null;
          },
          { timeout: 15_000 },
        )
        .toBeNull();
    });

    test(`MyHub cards: specialty eyebrow is translated, not the backend key (${lang})`, async ({ page }) => {
      await openWorkspace(page, "/dashboard/news", lang);
      const cards = page.locator("main [data-myhub-item]");
      await waitForRows(cards, page, "MyHub cards");
      await assertNoneMatch(page.locator("main"), RAW_ENUM_TOKENS);
    });

    test(`Inbox: severity/source/category resolve through the shared vocabulary (${lang})`, async ({ page }) => {
      await openWorkspace(page, "/dashboard/inbox?view=alerts", lang);
      const cards = page.locator("main article[data-alert-row]");
      await waitForRows(cards, page, "Inbox");
      // The raw backend values this screen's SEVERITY/SOURCE/CATEGORY
      // vocabularies exist to translate.
      await assertNoneMatch(page.locator("main"), [
        wordToken("critical"),
        wordToken("alert"),
        wordToken("notification"),
        wordToken("drug_interaction"),
      ]);
    });

    test(`Audit: job status and action_type are translated, not de-snaked English (${lang})`, async ({ page }) => {
      await openWorkspace(page, "/dashboard/audit", lang);
      const rows = page.locator('main [data-table-id="doctor-audit-activity"] [data-row]');
      await waitForRows(rows, page, "Audit");
      await assertNoneMatch(page.locator("main"), [
        wordToken("succeeded"),
        wordToken("failed"),
        wordToken("queued"),
        wordToken("plan generation"),
        wordToken("phase progression"),
        wordToken("plan approval"),
      ]);
    });
  });
}

test("en baseline: the same pages still read correctly in English (no regression from the primitive)", async ({ page }) => {
  await openWorkspace(page, "/dashboard/patients", "en");
  const rows = page.locator("main [data-patient-row]");
  await waitForRows(rows, page, "Patients roster (en baseline)");
  await assertNoneMatch(page.locator("main"), [boundedCount("assignment")]);
});
