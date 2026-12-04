import { existsSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { relative, resolve } from "node:path";
import { execFileSync } from "node:child_process";

const root = resolve(process.cwd());
const repoRoot = resolve(root, "..", "..");
const fixtureMode = process.argv.includes("--self-test");
const sourceRoots = ["src", "e2e", "scripts"].map((entry) => resolve(root, entry));
sourceRoots.push(resolve(repoRoot, ".github"));
const rootFiles = ["package.json", "package-lock.json", "next.config.ts", "eslint.config.mjs", "postcss.config.mjs", "tsconfig.json", "playwright.config.ts"];
const checkedExtensions = new Set([".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".css", ".json", ".yml", ".yaml", ".md"]);
const badBytes = [
  [0xc3, 0x83],
  [0xc3, 0x82],
  [0xc3, 0xa2, 0xe2, 0x82, 0xac],
  [0xd0, 0xb2, 0xd0, 0x82],
  [0xd0, 0xb2, 0xd0, 0x82, 0xc2, 0xa6],
  [0xd0, 0x92, 0xc2, 0xb7],
  [0xd0, 0x92, 0xc2, 0xa0],
  [0xc3, 0x90],
  [0xc3, 0x91],
  [0xd0, 0xa0, 0xd0, 0x86],
  [0xd0, 0xa0, 0xd0, 0x92],
  [0xd0, 0xa0, 0xc2, 0xa0, 0xd0, 0xa0],
  [0xc3, 0xaf, 0xc2, 0xbf, 0xc2, 0xbd],
  [0xef, 0xbf, 0xbd],
];
const mojibakePatterns = badBytes.map((bytes) => Buffer.from(bytes).toString("utf8"));
const failures = [];
const ignoredDirectories = new Set(["node_modules", ".next", ".next-next-pilot", "test-results", "playwright-report"]);
const prefixBytes = [0x63, 0x6f, 0x6e, 0x73, 0x74, 0x20, 0x78, 0x20, 0x3d, 0x20, 0x27];
const suffixBytes = [0x27, 0x3b, 0x0a];

function extensionOf(path) {
  const index = path.lastIndexOf(".");
  return index === -1 ? "" : path.slice(index);
}

function corruptFixture(bytes) {
  return Buffer.concat([Buffer.from(prefixBytes), Buffer.from(bytes), Buffer.from(suffixBytes)]);
}

function checkFile(path, base = repoRoot) {
  const stats = statSync(path);
  if (!stats.isFile() || !checkedExtensions.has(extensionOf(path))) return;

  const bytes = readFileSync(path);
  const text = bytes.toString("utf8");
  const relativePath = relative(base, path).replaceAll("\\", "/");

  if (bytes.length >= 3 && bytes[0] === 0xef && bytes[1] === 0xbb && bytes[2] === 0xbf) failures.push(`${relativePath}: UTF-8 BOM is not allowed`);
  for (const pattern of mojibakePatterns) if (text.includes(pattern)) failures.push(`${relativePath}: visible mojibake marker ${JSON.stringify(pattern)}`);
  if (/\?{3,}/.test(text)) failures.push(`${relativePath}: suspicious repeated question-mark corruption`);
  if (/\r?\n[ \t]*\r?\n$/.test(text)) failures.push(`${relativePath}: blank line at end of file`);
  if (/[ \t]+$/m.test(text)) failures.push(`${relativePath}: trailing whitespace`);
  if (process.platform !== "win32" && text.includes("\r\n")) {
    // Provenance fixtures deliberately use -text: their hashes bind exact bytes.
    // Respect that repository contract for EOLs; every content check still applies.
    let preserveBytes = false;
    try {
      const attribute = execFileSync("git", ["-C", base, "check-attr", "text", "--", relativePath], { encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] }).trim();
      preserveBytes = attribute.endsWith(": text: unset");
    } catch { /* Without an explicit attribute, retain the strict source policy. */ }
    if (!preserveBytes) failures.push(`${relativePath}: CRLF line endings are not allowed`);
  }
  if (bytes.length > 0 && bytes[bytes.length - 1] !== 0x0a) failures.push(`${relativePath}: missing final newline`);
}

function walk(path, base = repoRoot) {
  let stats;
  try {
    stats = statSync(path);
  } catch {
    return;
  }
  if (stats.isDirectory()) {
    const name = path.split(/[\\/]/).pop();
    if (ignoredDirectories.has(name ?? "")) return;
    for (const child of readdirSync(path)) walk(resolve(path, child), base);
    return;
  }
  checkFile(path, base);
}

if (fixtureMode) {
  const tmp = mkdtempSync(resolve(tmpdir(), "newmyrehab-text-integrity-"));
  try {
    execFileSync("git", ["-C", tmp, "init", "--quiet"]);
    writeFileSync(resolve(tmp, ".gitattributes"), "preserved.json -text\npreserved-bom.json -text\n");
    writeFileSync(resolve(tmp, "preserved.json"), "{\"captured\":true}\r\n");
    writeFileSync(resolve(tmp, "preserved-bom.json"), Buffer.concat([Buffer.from([0xef, 0xbb, 0xbf]), Buffer.from("{}\r\n")]));
    writeFileSync(resolve(tmp, "clean.ts"), "const message = 'clean';\n");
    const fixtures = [
      ["bom.ts", Buffer.from([0xef, 0xbb, 0xbf, 0x63, 0x6f, 0x6e, 0x73, 0x74, 0x20, 0x78, 0x3d, 0x31, 0x3b, 0x0a])],
      ["ellipsis.ts", corruptFixture([0xd0, 0xb2, 0xd0, 0x82, 0xc2, 0xa6])],
      ["ellipsis-visible.ts", corruptFixture([0xd0, 0xb2, 0xd0, 0x82, 0xc2, 0xa6])],
      ["middle-dot.ts", corruptFixture([0xd0, 0x92, 0xc2, 0xb7])],
      ["capital-d.ts", corruptFixture([0xc3, 0x90])],
      ["capital-n.ts", corruptFixture([0xc3, 0x91])],
      ["r-family-r-zh.ts", corruptFixture([0xd0, 0xa0, 0xd0, 0x86])],
      ["r-family-r-v.ts", corruptFixture([0xd0, 0xa0, 0xd0, 0x92])],
      ["r-family-nbsp.ts", corruptFixture([0xd0, 0xa0, 0xc2, 0xa0, 0xd0, 0xa0])],
      ["replacement.ts", corruptFixture([0xef, 0xbf, 0xbd])],
      ["blank-eof.ts", "const x = 1;\n\n"],
      ["blank-eof-crlf.ts", "const x = 1;\r\n\r\n"],
      ["trailing-space.ts", "const x = 1; \n"],
      ["ordinary-crlf.ts", "const x = 1;\r\n"],
      ["missing-final-newline.ts", "const x = 1;"],
      ["question-marks.ts", "const message = 'Today" + ["?", "?", "?"].join("") + "s plan';\n"],
    ];
    for (const [name, content] of fixtures) writeFileSync(resolve(tmp, name), content);
    walk(tmp, tmp);
  } finally {
    rmSync(tmp, { recursive: true, force: true });
  }
} else {
  for (const sourceRoot of sourceRoots) walk(sourceRoot);
  for (const file of rootFiles) {
    const path = resolve(root, file);
    if (existsSync(path)) walk(path);
  }
}

if (failures.length) {
  console.error("Source text integrity check failed:");
  for (const failure of failures) console.error(`- ${failure}`);
  if (!fixtureMode) process.exit(1);
}

if (fixtureMode) {
  const required = ["bom.ts", "ellipsis.ts", "ellipsis-visible.ts", "middle-dot.ts", "capital-d.ts", "capital-n.ts", "r-family-r-zh.ts", "r-family-r-v.ts", "r-family-nbsp.ts", "replacement.ts", "blank-eof.ts", "trailing-space.ts", "missing-final-newline.ts", "question-marks.ts"];
  const missing = required.filter((fixture) => !failures.some((failure) => failure.startsWith(`${fixture}:`)));
  if (!failures.includes("blank-eof-crlf.ts: blank line at end of file")) missing.push("blank-eof-crlf.ts blank-line detection");
  const cleanFailed = failures.some((failure) => failure.startsWith("clean.ts:"));
  if (failures.some(failure => failure.startsWith("preserved.json:"))) missing.push("preserved provenance bytes must be accepted");
  if (!failures.includes("preserved-bom.json: UTF-8 BOM is not allowed")) missing.push("preserved bytes still require content-integrity checks");
  if (process.platform !== "win32" && !failures.includes("ordinary-crlf.ts: CRLF line endings are not allowed")) missing.push("ordinary source CRLF must still be rejected");
  if (missing.length || cleanFailed) {
    console.error("Source text integrity self-test failed:");
    if (missing.length) console.error(`- Missing fixture detections: ${missing.join(", ")}`);
    if (cleanFailed) console.error("- Clean fixture was rejected");
    process.exit(1);
  }
}

console.log("Source text integrity check passed.");
