/**
 * The chart and table libraries are reachable through ONE layer each.
 *
 * Section 6 of the visual-transformation mandate: "One library, one wrapper
 * layer, one set of defaults. Seven hand-rolled SVGs is how you get seven
 * inconsistent charts." The wrapper only holds if nothing bypasses it, and a
 * wrapper is bypassed by one `import { LineChart } from "recharts"` in a hurry.
 *
 * So the boundary is a build failure, not a convention:
 *
 *   recharts                 importable only by components/uz/charts/observation-line.tsx
 *   @tanstack/react-table    importable only by components/uz/table/data-table.tsx
 *
 * Adding a second chart type means adding a module inside the layer and naming
 * it here in the same commit — which is exactly the review moment this guard
 * exists to force.
 *
 * It also asserts the two clinical rules that are properties of the SOURCE and
 * would otherwise only be caught by a browser run:
 *
 *   - no curved interpolation. `type="monotone"` / `"natural"` / `"basis"` /
 *     `"cardinal"` on a clinical series invents values between observations.
 *     Only `type="linear"` and `"step*"` are allowed inside the layer.
 *   - no `connectNulls` set true. A null is a measurement that does not exist;
 *     bridging it is the interpolation this product exists to refuse.
 */
import { readFileSync, readdirSync, statSync } from "node:fs";
import { dirname, join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");
const src = join(root, "src");

const OWNERS = {
  recharts: "src/components/uz/charts/observation-line.tsx",
  "@tanstack/react-table": "src/components/uz/table/data-table.tsx",
};

const CURVES = /type\s*=\s*\{?["'](monotone|monotoneX|monotoneY|natural|basis|basisClosed|basisOpen|cardinal|catmullRom)["']/g;
const CONNECT_NULLS_TRUE = /connectNulls\s*(?:=\s*\{\s*true\s*\}|(?![=:])\s*[/>])/g;

function walk(dir) {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? walk(path) : [path];
  });
}

const failures = [];
for (const file of walk(src)) {
  if (!/\.(tsx?|mjs)$/.test(file)) continue;
  const rel = relative(root, file).replaceAll("\\", "/");
  const text = readFileSync(file, "utf8");

  for (const [pkg, owner] of Object.entries(OWNERS)) {
    const imports = new RegExp(`from\\s+["']${pkg.replace("/", "\\/")}["']`).test(text);
    if (imports && rel !== owner) {
      failures.push(`${rel}: imports "${pkg}" directly. Only ${owner} may; go through the layer's public surface.`);
    }
  }

  if (rel.startsWith("src/components/uz/charts/")) {
    const curves = text.match(CURVES);
    if (curves) {
      failures.push(
        `${rel}: curved interpolation ${[...new Set(curves)].join(", ")}. A spline through clinical observations asserts values nobody measured. Use type="linear".`,
      );
    }
    const connect = text.match(CONNECT_NULLS_TRUE);
    if (connect) {
      failures.push(`${rel}: connectNulls is enabled. Missing observations must break the line, not be bridged.`);
    }
  }
}

if (failures.length) {
  console.error(`Chart/table layer boundary broken:\n  ${failures.join("\n  ")}`);
  process.exit(1);
}
console.log(`Chart/table layer boundary holds: recharts and @tanstack/react-table each have exactly one importer, no curved interpolation, no bridged nulls.`);
