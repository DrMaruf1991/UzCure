#!/usr/bin/env node
/**
 * A page may never hide itself until i18n is ready.
 *
 * THE DEFECT THIS PREVENTS. `app/login/page.tsx` and `app/landing-view.tsx` both
 * rendered `<main style={{ visibility: ready ? 'visible' : 'hidden' }}>`, where
 * `ready` comes from `useLanguage()`. That flag flips in exactly one place a
 * public page reaches — `restoreStoredLanguage()` in lib/i18n/index.ts — and
 * `LocaleBootstrap` (components/locale-bootstrap.tsx:14) calls it from a
 * `useEffect`, which cannot run until AFTER hydration.
 *
 * Measured against production on 2026-08-26, `https://uzcure.com/login` served:
 *
 *     <main aria-busy="true" class="auth-shell" style="visibility:hidden">
 *
 * The complete, correct markup — "Sign in to UzCure", "Phone number",
 * "Password" — was already in that 14.8 KB document. But 669 KB of JavaScript
 * had to download, parse and hydrate before any of it became visible. Every
 * visitor got a blank white screen on the sign-in page, and on the public
 * landing page, for the whole of that window. The slower the connection, the
 * longer the blank.
 *
 * WHY A LINT RULE RATHER THAN A CODE REVIEW NOTE. The pattern reads as
 * defensive — it looks like it is preventing a flash of untranslated copy — so
 * it is exactly the kind of thing that gets reintroduced by someone acting in
 * good faith. The default-language copy already matches the prerendered HTML,
 * so rendering it immediately is hydration-safe and no gate is needed.
 *
 * Exits non-zero and names the file and line if the pattern reappears.
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const here = fileURLToPath(new URL(".", import.meta.url));
const SRC = join(here, "..", "src");

/** Source files worth scanning. */
function walk(dir) {
  const out = [];
  for (const entry of readdirSync(dir)) {
    const full = join(dir, entry);
    const stat = statSync(full);
    if (stat.isDirectory()) {
      if (entry === "node_modules" || entry.startsWith(".")) continue;
      out.push(...walk(full));
    } else if (/\.(tsx|ts)$/.test(entry)) {
      out.push(full);
    }
  }
  return out;
}

/**
 * A visibility/display gate driven by an i18n-readiness flag.
 *
 * Deliberately narrow: it matches `visibility`/`display` being chosen by a
 * `ready`-style condition. A genuine loading state that renders a skeleton, or
 * hides one element on a user action, is untouched — only "hide the page until
 * a locale flag flips" is rejected.
 */
const GATE = /(visibility|display)\s*:\s*[^;\n]*\b(ready|isReady|langReady|localeReady)\b[^;\n]*(hidden|none)/;
/** The same idea written the other way round: `ready ? 'visible' : 'hidden'`. */
const GATE_TERNARY = /\b(ready|isReady|langReady|localeReady)\s*\?\s*['"](visible|block|flex)['"]\s*:\s*['"](hidden|none)['"]/;

const offences = [];
for (const file of walk(SRC)) {
  const text = readFileSync(file, "utf8");
  if (!/\b(ready|isReady|langReady|localeReady)\b/.test(text)) continue;
  text.split(/\r?\n/).forEach((line, index) => {
    // Skip comments — the two fixed pages document the defect in prose, and
    // that prose necessarily contains the pattern it is warning about.
    const trimmed = line.trim();
    if (trimmed.startsWith("*") || trimmed.startsWith("//") || trimmed.startsWith("/*")) return;
    if (GATE.test(line) || GATE_TERNARY.test(line)) {
      offences.push(`  ${relative(SRC, file).replace(/\\/g, "/")}:${index + 1}  ${trimmed.slice(0, 110)}`);
    }
  });
}

if (offences.length > 0) {
  console.error(
    `A page hides itself until an i18n readiness flag flips (${offences.length}):\n\n` +
      offences.join("\n") +
      `\n\n` +
      `\`ready\` cannot be true before hydration: it is set in restoreStoredLanguage(),\n` +
      `which LocaleBootstrap calls from a useEffect. Gating visibility on it ships a\n` +
      `blank page until the whole JS bundle has loaded — this is what put a white\n` +
      `screen on /login and / in production.\n\n` +
      `Render the default-language copy immediately instead. It matches the\n` +
      `prerendered HTML, so it is hydration-safe, and the stored language swaps in\n` +
      `on mount.\n`,
  );
  process.exit(1);
}

console.log("No i18n visibility gates: no page hides itself waiting for a locale flag.");
