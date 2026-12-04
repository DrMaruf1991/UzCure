/**
 * Every static gate, run as one command, before anything is deployed.
 *
 * WHY THIS EXISTS
 *
 * The gates were never the problem. On 2026-09-08 the Generated Plan screen was
 * live in four languages with seventeen keys — the whole "Plan in numbers"
 * strip, both medication table headers, every drug-interaction column and the
 * entire decision inspector — present in NO locale file. A Russian, Uzbek or
 * Uzbek-Cyrillic doctor read them in English.
 *
 * `check-translation-keys-exist.mjs` catches exactly that, and catches it
 * instantly: reverted to the shipped state it names all 21 call sites and exits
 * 1. It was written for this, it was registered in package.json, and it was
 * green in principle for the entire session.
 *
 * NOBODY RAN IT. `.probe/deploy-verify.sh` commits, builds, deploys to Azure,
 * attests /build.json, runs the live contract and the live smoke — and never
 * once invokes a local gate. A guard that the deploy path does not call is a
 * guard that only fires when someone remembers it, which on the day it mattered
 * nobody did.
 *
 * So the deploy path calls this, and this fails the deploy. The same run also
 * caught 161 Uzbek entries spelling oʻ/gʻ with a quotation mark and three
 * components formatting dates and numbers through their own Intl call — both
 * from gates that existed and had not been run either.
 *
 * SCOPE: static checks only. No network, no browser, no credentials, so it is
 * safe and fast enough to be mandatory. The live gates (plan-screen matrix,
 * progression, system contract) need a deployed origin and run after.
 *
 *   node scripts/preflight.mjs [--list]
 */
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));

/** Each entry is a script in this directory that exits non-zero on failure. */
const GATES = [
  /* FIRST, because it is the only one that asks whether the tree is COMPLETE
     rather than whether it is correct. Everything below can be green on a tree
     that is missing another engineer's work entirely. */
  ["not behind origin/main", "check-not-behind-main.mjs"],
  ["translation keys exist", "check-translation-keys-exist.mjs"],
  ["locale integrity", "check-locale-integrity.mjs"],
  ["locale formatting", "check-locale-formatting.mjs"],
  ["uzbek orthography", "check-uzbek-orthography.mjs"],
  ["route eyebrow i18n", "check-route-eyebrow-i18n.mjs"],
  ["hardcoded copy", "check-hardcoded-copy.mjs"],
  ["source text integrity", "check-source-text-integrity.mjs"],
  ["brand term integrity", "check-brand-term-integrity.mjs"],
  ["brand asset integrity", "check-brand-asset-integrity.mjs"],
  ["retired brand", "check-retired-brand.mjs"],
  ["controlled vocabulary", "check-controlled-vocabulary.mjs"],
  ["rendered vocabulary", "check-rendered-vocabulary.mjs"],
  ["count agreement", "check-count-agreement.mjs"],
  ["distinct measurement labels", "check-distinct-measurement-labels.mjs"],
  ["plan payload coverage", "check-plan-payload-coverage.mjs"],
  ["plan leaf coverage", "check-plan-leaf-coverage.mjs"],
  ["plan field readers", "check-plan-field-readers.mjs"],
  ["theme tokens", "check-theme-tokens.mjs"],
  /* Fifty milliseconds, and it names the file. `next build` catches an
     unbalanced stylesheet three minutes in and blames globals.css:1 whatever
     the real file was, because Tailwind reports the entry of the import tree. */
  ["css syntax", "check-css-syntax.mjs"],
  ["route semantics", "check-route-semantics.mjs"],
  ["route manifest parity", "check-route-manifest-parity.mjs"],
  ["no visibility gate", "check-no-visibility-gate.mjs"],
  ["unreachable components", "check-unreachable-components.mjs"],
  ["legacy handoffs", "check-legacy-handoffs.mjs"],
  ["legacy deletable", "check-legacy-deletable.mjs"],
  ["gp role parity", "check-gp-role-parity.mjs"],
  ["landing integrity", "check-landing-integrity.mjs"],
  /* Another engineer's gate, written for the three Play Store legal pages and
     registered in package.json — and never run by the deploy path, exactly as
     mine were not. public/legal/ is the one part of this app no other gate
     sees. */
  /* ADVISORY, and only because of what it currently reports: the pages pass
     every structural check and fail on six unfilled business facts — the
     company's legal name, registered address, rights holder and support number,
     in all three languages. That is the owner's information and no engineer may
     invent it. Blocking on it would hold production at 404 for those three URLs
     over data nobody here can supply, which is worse than shipping the pages as
     they already were. It prints in full on every deploy. */
  ["legal pages", "check-legal-pages.mjs", [], "advisory"],
  /* ESLint is a gate like any other and belongs here for the same reason the
     others do: on 2026-09-08 it stood at 6,366 problems and 88 errors, six of
     them a real React violation (a ref mutated during render, so a discarded
     render left a milestone the record never reported) and one a real stale
     closure (a memo that read two finding lists it did not depend on, so a
     doctor acknowledging a safety finding saw a stale count). None of that was
     caught by a build — `next build` was green throughout. Warnings are pinned
     at today's count so they can only go down. */
  ["eslint", "node_modules/eslint/bin/eslint.js", [".", "--max-warnings", "30"]],
];

if (process.argv.includes("--list")) {
  for (const [name, script] of GATES) console.log(`${name.padEnd(30)} ${script}`);
  process.exit(0);
}

const failed = [];
/** An advisory gate reports in full and does not stop the deploy. */
const reported = [];
const started = Date.now();
for (const [name, script, args = [], advisory] of GATES) {
  const at = Date.now();
  /* A gate is a node script: either one of ours in this directory, or a tool's
     own bin resolved from the app root. Both run under this node, so there is
     no shell and no PATH to differ between a laptop and the deploy path. */
  const entry = script.includes("/") ? join(here, "..", script) : join(here, script);
  const run = spawnSync(process.execPath, [entry, ...args], {
    cwd: join(here, ".."),
    encoding: "utf8",
  });
  const ms = Date.now() - at;
  const ok = run.status === 0;
  const output = `${run.stderr || ""}${run.stdout || ""}`;
  if (!ok && advisory) reported.push([name, script, output]);
  else if (!ok) failed.push([name, script, output]);
  console.log(`  ${ok ? "PASS" : advisory ? "REPT" : "FAIL"}  ${name.padEnd(30)} ${String(ms).padStart(6)}ms`);
}

console.log(
  `\n${GATES.length} static gates, ${failed.length} failing, ${reported.length} reported, ` +
    `${((Date.now() - started) / 1000).toFixed(1)}s`,
);

for (const [name, script, output] of reported) {
  console.log(`\n──── REPORTED (does not stop the deploy): ${name}  (scripts/${script}) ────`);
  console.log(output.split("\n").slice(0, 40).join("\n"));
}

if (failed.length) {
  for (const [name, script, output] of failed) {
    console.error(`\n──── ${name}  (scripts/${script}) ────`);
    console.error(output.split("\n").slice(0, 30).join("\n"));
  }
  console.error("\nPreflight failed. The deploy does not proceed.");
  process.exit(1);
}
process.exit(0);
