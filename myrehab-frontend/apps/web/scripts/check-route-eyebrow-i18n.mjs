/**
 * Every workspace page's eyebrow must be translatable.
 *
 * WHY THIS EXISTS
 *
 * WorkspaceShell renders three pieces of page chrome: an eyebrow, an h1, and the
 * content. The h1 resolves through the route's i18n key, so it translates. The
 * eyebrow is passed as a plain `eyebrow="..."` prop and does not — unless the
 * page ALSO passes `eyebrowI18nKey` or `eyebrowByLanguage`.
 *
 * Thirty-one pages passed one of those. Twenty-nine did not, and rendered
 * English above a fully translated page. Observed on production with
 * <html lang="uz">:
 *
 *     /dashboard/mdt     CASE CONFERENCE CENTER
 *                        Kutayotgan konsilium ishi yo'q.
 *
 *     /dashboard/inbox   CLINICAL ALERTS AND NOTIFICATIONS
 *                        Ko'rib chiqilishi kerak bo'lgan ogohlantirishlar
 *
 * The first line of every one of those pages was in a language the reader did
 * not choose — including the patient's own plan, progress, messages and
 * MyDisease pages.
 *
 * check-translation-keys-exist.mjs cannot see this: there is no key to be
 * missing. check-hardcoded-copy.mjs cannot either: `eyebrow=` is a prop on a
 * component, not a text node, and src/app is outside its scope. So the gap was
 * invisible to every existing gate, which is why it survived.
 *
 * A page may omit the eyebrow entirely. What it may not do is render one that
 * only ever speaks English.
 */
import { readFileSync, readdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join, relative, resolve } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const appDir = resolve(join(here, "..", "src", "app"));

const EYEBROW = /eyebrow\s*=\s*"([^"]+)"/;
const TRANSLATED = /eyebrowI18nKey\s*=|eyebrowByLanguage\s*=/;

function walk(dir, out = []) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    if (entry.name === "node_modules" || entry.name.startsWith(".")) continue;
    const full = join(dir, entry.name);
    if (entry.isDirectory()) walk(full, out);
    else if (entry.name === "page.tsx") out.push(full);
  }
  return out;
}

const offenders = [];
let checked = 0;

for (const file of walk(appDir)) {
  const source = readFileSync(file, "utf8");
  const match = source.match(EYEBROW);
  if (!match) continue;
  checked += 1;
  if (TRANSLATED.test(source)) continue;
  offenders.push({
    file: relative(join(here, ".."), file).replace(/\\/g, "/"),
    eyebrow: match[1],
  });
}

if (offenders.length) {
  console.error(
    `Workspace pages whose eyebrow can only ever render English (${offenders.length}):`,
  );
  console.error("");
  for (const o of offenders) {
    console.error(`  ${o.file}`);
    console.error(`      eyebrow="${o.eyebrow}"`);
  }
  console.error("");
  console.error("Add eyebrowI18nKey (preferred) or eyebrowByLanguage to each page.");
  console.error("An eyebrow is the first line of the page — it must speak the reader's language.");
  process.exit(1);
}

console.log(
  `Route eyebrow check passed: ${checked} page(s) render an eyebrow, every one translatable.`,
);
process.exit(0);
