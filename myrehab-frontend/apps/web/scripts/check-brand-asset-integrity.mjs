import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = (relative) => fs.readFileSync(path.join(root, relative), "utf8");
const failures = [];

// THE CANONICAL MARK. public/uzcure/logo.svg is the lockup that ships with the
// approved redesign; public/uzcure/mark.svg is its square mark, and every
// raster in public/icons/ is generated from it by
// scripts/build-uzcure-icons.mjs. One symbol, one source, every slot.
const canonical = ["public/uzcure/logo.svg", "public/uzcure/mark.svg"];
const rasters = [
  "public/icons/favicon-16.png",
  "public/icons/favicon-32.png",
  "public/icons/apple-touch-icon.png",
  "public/icons/icon-192.png",
  "public/icons/icon-512.png",
  "public/icons/icon-maskable-192.png",
  "public/icons/icon-maskable-512.png",
];
const missing = new Set();
for (const asset of [...canonical, ...rasters]) {
  if (!fs.existsSync(path.join(root, asset))) {
    missing.add(asset);
    failures.push(`The UzCure icon set is incomplete: ${asset} is missing.`);
  }
}

// Every raster must actually be the square the slot declares. The asset this
// set replaces was a single 293x222 PNG served to the favicon, the bookmark and
// the iOS home screen alike, which is how the mark ended up letterboxed in a
// square 38px box on every workspace screen.
const pngSize = (relative) => {
  const bytes = fs.readFileSync(path.join(root, relative));
  if (bytes.slice(1, 4).toString() !== "PNG") return null;
  return [bytes.readUInt32BE(16), bytes.readUInt32BE(20)];
};
for (const raster of rasters) {
  // Already reported as missing above; re-statting it would only repeat that.
  if (missing.has(raster)) continue;
  const declared = Number(raster.match(/(\d+)\.png$/)?.[1] ?? 0);
  const size = pngSize(raster);
  if (!size) {
    failures.push(`${raster} is not a PNG.`);
  } else if (size[0] !== size[1]) {
    failures.push(`${raster} is ${size[0]}x${size[1]}; every icon slot wants a square.`);
  } else if (declared && size[0] !== declared) {
    failures.push(`${raster} is ${size[0]}x${size[1]} but its name promises ${declared}x${declared}.`);
  }
}

// Next gives a file-convention icon precedence in the generated document head.
// A one-off src/app/icon.svg previously made the Chrome tab advertise an
// unrelated green symbol while every product surface used the verified mark.
// Browser metadata must reference the same canonical mark, at the size each
// slot asks for.
const layout = read("src/app/layout.tsx");
for (const required of [
  "{ url: '/uzcure/mark.svg', type: 'image/svg+xml' }",
  "{ url: '/icons/favicon-32.png', type: 'image/png', sizes: '32x32' }",
  "{ url: '/icons/favicon-16.png', type: 'image/png', sizes: '16x16' }",
  "shortcut: ['/icons/favicon-32.png']",
  "apple: [{ url: '/icons/apple-touch-icon.png', type: 'image/png', sizes: '180x180' }]",
]) {
  if (!layout.includes(required)) {
    failures.push(`Browser icon metadata must use the canonical UzCure mark: missing ${required}`);
  }
}

// The product header draws the same mark, at its true 1:1 ratio.
const brandLogo = read("src/components/uz/brand-logo.tsx");
if (!brandLogo.includes("/uzcure/mark.svg") || !brandLogo.includes("width={98}") || !brandLogo.includes("height={98}")) {
  failures.push("components/uz/brand-logo.tsx must draw the canonical square mark at its own 98x98 ratio.");
}

for (const conflictingIcon of ["src/app/icon.svg", "src/app/icon.png", "src/app/favicon.ico"]) {
  if (fs.existsSync(path.join(root, conflictingIcon))) {
    failures.push(`${conflictingIcon} overrides the canonical UzCure browser icon.`);
  }
}

// src/components/dashboard-navigation.tsx was in this list, but no route renders
// it -- proven by an import-graph walk from every entrypoint and by the absence
// of its strings from a production build. Checking it meant the substitute-logo
// rule was enforced on dead code. The live shell that actually draws the brand
// is components/uz/app-shell.tsx, so that is checked instead.
for (const relative of ["src/components/uz/app-shell.tsx", "src/app/dashboard/page.tsx"]) {
  if (read(relative).includes('<span className="brand-mark" aria-hidden="true"><span /><span /><span /></span>')) {
    failures.push(`${relative} still draws a substitute CSS logo instead of the verified asset.`);
  }
}

if (failures.length) {
  console.error("Brand asset integrity failed:");
  for (const failure of failures) console.error(`- ${failure}`);
  process.exit(1);
}

console.log("Brand asset integrity passed.");
