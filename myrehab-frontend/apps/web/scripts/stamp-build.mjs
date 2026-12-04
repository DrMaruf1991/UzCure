/**
 * Stamp the build with the commit it was actually built from.
 *
 * `public/build.json` was a hand-edited file committed to the repository, so
 * it reported whatever commit someone last typed into it. A deploy built from
 * 461b6aa shipped a file claiming a578f42, which is worse than having no stamp
 * at all: verify-live-system-contract.mjs reads this file to decide whether the
 * running site is current, and a stale answer there reads as a successful
 * verification of the wrong build.
 *
 * Generating it from `git rev-parse HEAD` at build time means the stamp cannot
 * disagree with the code beside it. A build with no reachable git metadata
 * fails here rather than emitting a plausible-looking commit.
 *
 * Usage: node scripts/stamp-build.mjs   (runs from the `build` script)
 */
import { execFileSync } from "node:child_process";
import { writeFileSync, mkdirSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
const publicDir = join(here, "..", "public");

function git(...args) {
  return execFileSync("git", args, { cwd: here, encoding: "utf8" }).trim();
}

let commit;
try {
  commit = git("rev-parse", "HEAD");
} catch (error) {
  console.error(
    "stamp-build: cannot read the current commit, so the build cannot be stamped truthfully.",
  );
  console.error(String(error?.message ?? error));
  process.exit(1);
}

if (!/^[0-9a-f]{40}$/.test(commit)) {
  console.error(`stamp-build: "${commit}" is not a commit id.`);
  process.exit(1);
}

/* A build made on top of uncommitted edits is not the commit it names, and
   saying so here is cheaper than discovering it while comparing a deployed
   stamp against a local tree.

   This has to reach the DEPLOYED file, not just this console. Building before
   committing is the normal order — you build, you verify against the running
   site, then you commit what you verified — and it leaves the stamp naming the
   previous commit with nothing to say so. A live stamp was read as "the deploy
   is behind HEAD" when the deployed code was in fact ahead of the commit it
   named. `dirty` is what distinguishes the two. */
let dirty = false;
try {
  dirty = git("status", "--porcelain").length > 0;
} catch {
  dirty = false;
}

/* A static export has no server to proxy same-origin /api, and this site runs
   on a Free Static Web App, which cannot link a backend at all. So a
   deployable bundle built without an API base silently falls back to "/api",
   the static host answers POST with 405, and every sign-in on the live domain
   fails. That is not hypothetical: it shipped, and production auth was down
   until the bundle was rebuilt with the base baked in.

   The default build refuses rather than producing that bundle again. A static
   export served behind the verified nginx API proxy explicitly opts in with
   STATIC_SAME_ORIGIN_API_PROXY=1; the default Azure path remains guarded. */
if (process.env.NEXT_DEPLOY_TARGET === "static-export") {
  const base = process.env.NEXT_PUBLIC_API_BASE_URL;
  if (!base) {
    console.error(
      "stamp-build: NEXT_PUBLIC_API_BASE_URL is required for a static-export build.\n" +
        "  Without it the bundle calls same-origin /api, which this host answers with 405,\n" +
        "  and no one can sign in. Build with NEXT_PUBLIC_API_BASE_URL=https://api.uzcure.com/api",
    );
    process.exit(1);
  }
  const sameOriginProxy = base === "/api" && process.env.STATIC_SAME_ORIGIN_API_PROXY === "1";
  if (!sameOriginProxy && !/^https:\/\/[^/]+\/.+/.test(base)) {
    console.error(
      `stamp-build: NEXT_PUBLIC_API_BASE_URL="${base}" requires an absolute https API base, or exact /api with an explicitly configured same-origin proxy.`,
    );
    process.exit(1);
  }
}

mkdirSync(publicDir, { recursive: true });
writeFileSync(join(publicDir, "build.json"), JSON.stringify({ commit, dirty }) + "\n", "utf8");

console.log(`stamped build.json with ${commit}${dirty ? " (working tree has uncommitted changes)" : ""}`);
