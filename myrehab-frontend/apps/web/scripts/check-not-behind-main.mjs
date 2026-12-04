/**
 * THE DEPLOY MAY NOT SHIP A TREE THAT IS BEHIND `origin/main`.
 *
 * WHY THIS EXISTS
 *
 * On 2026-09-08 this branch was deployed directly to Azure while it sat five
 * commits ahead of `origin/main` and TWO COMMITS BEHIND it. Those two commits
 * were another engineer's: the three Play Store legal pages under public/legal/
 * and the gate that reads them. A static build ships `public/` verbatim, so the
 * deploy silently replaced production with a tree that did not contain them and
 * https://uzcure.com/legal/privacy-policy.html returned 404 — the URL Google
 * reads for consent.
 *
 * Nothing noticed. The build was green, every one of the 27 gates passed, the
 * live contract verified and the smoke test passed, because each of them asks
 * "is what I deployed correct?" and none asks "is what I deployed everything?".
 *
 * Two lineages push to one Azure app. A deploy from a branch behind main is not
 * a deploy, it is a revert of whatever main has that the branch does not.
 *
 *   node scripts/check-not-behind-main.mjs
 */
import { spawnSync } from "node:child_process";

const git = (...args) => spawnSync("git", args, { encoding: "utf8" });

/* Fetch so the comparison is against the remote as it is now, not as it was
   the last time somebody happened to fetch. A failure here is not fatal — the
   check still runs against the last known ref and says that it did. */
const fetched = git("fetch", "origin", "main", "--quiet").status === 0;
if (!fetched) console.log("  note: could not reach origin; comparing against the last fetched ref");

const ref = git("rev-parse", "--verify", "--quiet", "origin/main").stdout.trim();
if (!ref) {
  console.error("FAIL  no origin/main to compare against.");
  process.exit(1);
}

const counts = git("rev-list", "--left-right", "--count", "origin/main...HEAD").stdout.trim().split(/\s+/);
const behind = Number(counts[0] || 0);
const ahead = Number(counts[1] || 0);

if (behind > 0) {
  const missing = git("log", "--oneline", "--format=  %h %an  %s", "HEAD..origin/main").stdout.trimEnd();
  console.error(
    `FAIL  HEAD is ${behind} commit(s) BEHIND origin/main (and ${ahead} ahead).\n` +
      `Deploying this tree would remove work that is already on main:\n${missing}\n\n` +
      `Merge origin/main first. Do not deploy around it.`,
  );
  process.exit(1);
}

console.log(`  HEAD is ${ahead} ahead, 0 behind origin/main${fetched ? "" : " (last fetched ref)"}`);
