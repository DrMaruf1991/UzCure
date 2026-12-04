import { rmSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

import { BUILD_PROFILES, getBuildDirectory } from "./build-profile.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const directoryNames = process.argv.includes("--all")
  ? Object.values(BUILD_PROFILES)
  : [getBuildDirectory()];

for (const directoryName of directoryNames) {
  const target = path.resolve(root, directoryName);
  const relative = path.relative(root, target);
  if (!/^\.next(?:-[a-zA-Z0-9-]+)?$/.test(relative) || path.dirname(target) !== root) {
    throw new Error(`Refusing to clean unexpected Next build path: ${relative}`);
  }
  rmSync(target, { recursive: true, force: true });
}

// A static export is the deployable artifact, not merely a build cache. Leaving
// an old `out/` directory in place allowed a standalone build to pass and the
// deployment command to upload a previous commit's files. When this build is
// explicitly targeting Static Web Apps, remove exactly that generated output
// so a missing/failed export cannot degrade into a stale successful deploy.
if (process.env.NEXT_DEPLOY_TARGET === "static-export") {
  const exportTarget = path.resolve(root, "out");
  if (path.relative(root, exportTarget) !== "out" || path.dirname(exportTarget) !== root) {
    throw new Error("Refusing to clean unexpected static export path");
  }
  rmSync(exportTarget, { recursive: true, force: true });
}
