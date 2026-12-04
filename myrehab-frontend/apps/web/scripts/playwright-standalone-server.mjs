import { cpSync, existsSync, mkdirSync, rmSync } from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { getBuildDirectory } from "./build-profile.mjs";

const root = process.cwd();
const buildDirectory = getBuildDirectory(process.env.NEXT_PUBLIC_BASE_PATH ?? "");
const buildRoot = path.join(root, buildDirectory);
const standaloneRoot = path.join(buildRoot, "standalone");
const sourceStatic = path.join(buildRoot, "static");
const targetStatic = path.join(standaloneRoot, buildDirectory, "static");
const sourcePublic = path.join(root, "public");
const targetPublic = path.join(standaloneRoot, "public");

if (!existsSync(path.join(standaloneRoot, "server.js"))) {
  throw new Error("Standalone server artifact is missing. Run next build before starting Playwright.");
}

if (!existsSync(sourceStatic)) {
  throw new Error("Next static assets are missing. Hydrated browser tests require .next/static.");
}

mkdirSync(path.dirname(targetStatic), { recursive: true });
rmSync(targetStatic, { recursive: true, force: true });
cpSync(sourceStatic, targetStatic, { recursive: true });

if (existsSync(sourcePublic)) {
  rmSync(targetPublic, { recursive: true, force: true });
  cpSync(sourcePublic, targetPublic, { recursive: true });
}

process.env.HOSTNAME = process.env.HOSTNAME || "127.0.0.1";
process.env.PORT = process.env.PORT || "3100";

await import(pathToFileURL(path.join(standaloneRoot, "server.js")).href);
