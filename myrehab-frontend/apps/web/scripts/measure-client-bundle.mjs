/**
 * Measured client-bundle cost — section 14 of the visual-transformation mandate
 * requires bundle impact to be REPORTED per wave, and "a chart library that
 * lands 300 KB on the patient bundle is a failure even if the charts are
 * beautiful". That cannot be asserted from a website's size badge: a tree-shaken
 * production build is the only number that means anything.
 *
 * `@next/bundle-analyzer` was NOT added for this. It is a build-time plugin that
 * wraps next.config and pulls in webpack-bundle-analyzer purely to draw a
 * treemap; every number it draws is already on disk in `.next` after a normal
 * `npm run build`. Adding a dependency to read files we already have would fail
 * the mandate's own bar for adding anything ("prove the existing stack cannot do
 * it"). This script reads the same artefacts.
 *
 * What it measures, per route:
 *   eager   the JS the browser must download before the route is interactive
 *           (build-manifest rootMainFiles + the route's own entry chunks)
 *   async   the JS reachable only through a dynamic import from that route
 *           (everything in .next/static/chunks not claimed by any eager set)
 * Both raw and gzip, because gzip is what crosses the wire.
 *
 * Usage:
 *   node scripts/measure-client-bundle.mjs                  print the report
 *   node scripts/measure-client-bundle.mjs --json out.json  also write it
 *   node scripts/measure-client-bundle.mjs --baseline a.json compare with a.json
 */
import { gzipSync } from "node:zlib";
import { readFileSync, existsSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const next = join(root, ".next");
if (!existsSync(next)) {
  console.error("No .next directory — run `npm run build` first.");
  process.exit(2);
}

const sizeCache = new Map();
function sizes(file) {
  if (sizeCache.has(file)) return sizeCache.get(file);
  const path = join(next, file.startsWith("static/") ? "" : "", file);
  const abs = existsSync(join(next, file)) ? join(next, file) : path;
  let value = { raw: 0, gzip: 0 };
  try {
    const buf = readFileSync(abs);
    value = { raw: buf.length, gzip: gzipSync(buf, { level: 9 }).length };
  } catch {
    /* a manifest may name a file that is not emitted (css placeholders) */
  }
  sizeCache.set(file, value);
  return value;
}

const add = (acc, s) => ({ raw: acc.raw + s.raw, gzip: acc.gzip + s.gzip });
const ZERO = { raw: 0, gzip: 0 };

function walk(dir) {
  if (!existsSync(dir)) return [];
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });
}

const buildManifest = JSON.parse(readFileSync(join(next, "build-manifest.json"), "utf8"));
const appManifestPath = join(next, "app-build-manifest.json");
const appManifest = existsSync(appManifestPath)
  ? JSON.parse(readFileSync(appManifestPath, "utf8"))
  : { pages: {} };

const rootMain = buildManifest.rootMainFiles ?? [];
const eagerEverywhere = new Set(rootMain);

const routes = {};
for (const [page, files] of Object.entries(appManifest.pages ?? {})) {
  const js = files.filter((f) => f.endsWith(".js"));
  for (const f of js) eagerEverywhere.add(f);
  const all = [...new Set([...rootMain, ...js])];
  routes[page] = { files: all.length, ...all.reduce((acc, f) => add(acc, sizes(f)), ZERO) };
}

/* Everything emitted into static/chunks that no route loads eagerly is only
   reachable through a dynamic import — that is where a lazily-loaded chart
   library lands, and it is the number that must be reported separately rather
   than hidden because "first load did not move". */
const emitted = walk(join(next, "static", "chunks"))
  .map((p) => relative(next, p).replaceAll("\\", "/"))
  .filter((p) => p.endsWith(".js"));
const asyncOnly = emitted.filter((f) => !eagerEverywhere.has(f));

const report = {
  generatedAt: new Date().toISOString(),
  shared: { files: rootMain.length, ...rootMain.reduce((acc, f) => add(acc, sizes(f)), ZERO) },
  allEmittedChunks: { files: emitted.length, ...emitted.reduce((acc, f) => add(acc, sizes(f)), ZERO) },
  asyncOnlyChunks: {
    files: asyncOnly.length,
    ...asyncOnly.reduce((acc, f) => add(acc, sizes(f)), ZERO),
    largest: asyncOnly
      .map((f) => ({ file: f, ...sizes(f) }))
      .sort((a, b) => b.gzip - a.gzip)
      .slice(0, 10),
  },
  routes,
};

const kb = (n) => `${(n / 1024).toFixed(1)} KB`;
const line = (label, s) => `${label.padEnd(46)} ${kb(s.raw).padStart(10)} raw  ${kb(s.gzip).padStart(10)} gzip`;

const argv = process.argv.slice(2);
const jsonAt = argv.indexOf("--json");
if (jsonAt >= 0 && argv[jsonAt + 1]) writeFileSync(argv[jsonAt + 1], `${JSON.stringify(report, null, 2)}\n`);

console.log(line("shared (rootMainFiles)", report.shared));
console.log(line("all emitted static/chunks", report.allEmittedChunks));
console.log(line("async-only chunks (dynamic import)", report.asyncOnlyChunks));
const interesting = Object.keys(routes)
  .filter((p) => /patient-progress|patient-today|patient-plan|\/dashboard\/page|audit/.test(p))
  .sort();
for (const page of interesting) console.log(line(`eager: ${page}`, routes[page]));

const baseAt = argv.indexOf("--baseline");
if (baseAt >= 0 && argv[baseAt + 1]) {
  const base = JSON.parse(readFileSync(argv[baseAt + 1], "utf8"));
  const delta = (now, was) => `${now.gzip - was.gzip >= 0 ? "+" : ""}${((now.gzip - was.gzip) / 1024).toFixed(1)} KB gzip`;
  console.log("\n--- delta against baseline ---");
  console.log(`shared                              ${delta(report.shared, base.shared)}`);
  console.log(`all emitted chunks                  ${delta(report.allEmittedChunks, base.allEmittedChunks)}`);
  console.log(`async-only chunks                   ${delta(report.asyncOnlyChunks, base.asyncOnlyChunks)}`);
  for (const page of interesting) {
    if (base.routes[page]) console.log(`eager ${page.padEnd(40)} ${delta(report.routes[page], base.routes[page])}`);
  }
}
