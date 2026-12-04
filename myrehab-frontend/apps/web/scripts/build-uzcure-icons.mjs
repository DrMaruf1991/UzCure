/**
 * Builds the UzCure browser and PWA icon set from the one source of truth:
 * `public/uzcure/logo.svg`, the mark shipped with the approved redesign.
 *
 * WHY A GENERATOR AND NOT HAND-EXPORTED FILES. The icon set is six rasters at
 * five sizes with three different treatments. Exported by hand they drift: the
 * asset this replaces was declared `293x278` in components/uz/brand-logo.tsx
 * against a file that is `293x222`, so the mark sat letterboxed inside a square
 * 38px box on every workspace screen. Deriving every size from the vector, in
 * one script, is how that stops happening.
 *
 * THE MARK IS THE FIRST FOUR PATHS. logo.svg is the full lockup — a 98.102px
 * square mark at the origin followed by the "UzCure" wordmark. An icon is the
 * mark alone: the wordmark is illegible below about 96px and the square is what
 * every icon slot wants.
 *
 * THE THREE TREATMENTS.
 *   any        transparent, mark at 88% — browser tabs and the PWA icon slot,
 *              where the platform draws its own background.
 *   apple      white ground, mark at 72% — iOS composites a transparent icon
 *              onto black and then rounds the corners, so the ground is ours.
 *   maskable   white ground, mark at 60% — the platform may crop this to any
 *              shape; everything must sit inside the central 80% safe circle.
 *
 * Rasterisation goes through the Chromium that Playwright already provides, so
 * this adds no dependency. It is a build-time tool: nothing imports it, and the
 * committed PNGs are what ships.
 *
 * Usage: node scripts/build-uzcure-icons.mjs [--check]
 *   --check re-renders into memory and fails if a committed file differs, so CI
 *   can prove the icons still match the vector they claim to come from.
 */
import { createHash } from 'node:crypto';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { chromium } from 'playwright';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const SOURCE = join(root, 'public', 'uzcure', 'logo.svg');
const MARK_SVG = join(root, 'public', 'uzcure', 'mark.svg');
const OG_IMAGE = join(root, 'public', 'uzcure', 'og-image.png');
const ICONS = join(root, 'public', 'icons');
/** The mark's own bounding box in logo.svg, measured with getBBox(). */
const MARK_BOX = 98.102;
const check = process.argv.includes('--check');

const TARGETS = [
  { file: 'favicon-16.png', size: 16, scale: 1, background: null },
  { file: 'favicon-32.png', size: 32, scale: 1, background: null },
  { file: 'icon-192.png', size: 192, scale: 0.88, background: null },
  { file: 'icon-512.png', size: 512, scale: 0.88, background: null },
  { file: 'apple-touch-icon.png', size: 180, scale: 0.72, background: '#FFFFFF' },
  { file: 'icon-maskable-192.png', size: 192, scale: 0.6, background: '#FFFFFF' },
  { file: 'icon-maskable-512.png', size: 512, scale: 0.6, background: '#FFFFFF' },
];

/** The lockup minus its wordmark, as a square vector. */
function markSvg() {
  const source = readFileSync(SOURCE, 'utf8').replace(/<metadata>[\s\S]*?<\/metadata>/, '');
  const paths = source.match(/<path\b[^>]*\/?>(?:<\/path>)?/g) ?? [];
  if (paths.length < 4) throw new Error(`Expected the lockup to start with 4 mark paths, found ${paths.length}`);
  // Self-close every path. logo.svg writes them as `<path …></path>`; dropping
  // the closing tag without adding `/>` makes the HTML parser nest each path
  // inside the previous one as foreign content, and a path inside a path does
  // not render — which silently reduced the four-part mark to one quadrant.
  const mark = paths
    .slice(0, 4)
    .map((p) => `  ${p.replace(/<\/path>$/, '').replace(/\s*\/?>$/, ' />')}`)
    .join('\n');
  return [
    `<svg xmlns="http://www.w3.org/2000/svg" width="${MARK_BOX}" height="${MARK_BOX}" viewBox="0 0 ${MARK_BOX} ${MARK_BOX}" fill="none" role="img" aria-label="UzCure">`,
    mark,
    '</svg>',
    '',
  ].join('\n');
}

/**
 * The Open Graph card, 1200x630 — what a link to uzcure.com renders as in a
 * chat, a post or a search preview. Without one, every share of the landing
 * page is a bare URL.
 *
 * It is drawn in the redesign's own hero: the navy ground, the blue radial
 * behind the lockup, the white wordmark. The line under it is English because
 * that is the language the server renders and therefore the language a crawler
 * and a link preview actually see.
 */
async function renderOgImage(browser) {
  const lockup = readFileSync(SOURCE, 'utf8').replace(/<metadata>[\s\S]*?<\/metadata>/, '');
  const white = lockup.replace(/fill="#0F1D38"/g, 'fill="#FFFFFF"');
  const page = await browser.newPage({ viewport: { width: 1200, height: 630 }, deviceScaleFactor: 1 });
  await page.setContent(
    `<!doctype html><html><body style="margin:0;width:1200px;height:630px;background:#0B1A33;` +
      `display:flex;flex-direction:column;justify-content:center;gap:34px;padding:0 96px;box-sizing:border-box;` +
      `font-family:system-ui,-apple-system,'Segoe UI',sans-serif;position:relative;overflow:hidden">` +
      `<div style="position:absolute;top:-18%;right:-10%;width:70%;height:140%;` +
      `background:radial-gradient(50% 50% at 55% 50%,rgba(51,92,255,.40),rgba(51,92,255,0) 70%)"></div>` +
      `<div style="position:relative;width:420px">${white.replace(/width="\d+" height="\d+"/, 'width="100%" height="auto"')}</div>` +
      `<div style="position:relative;color:#FFFFFF;font-size:52px;line-height:1.12;letter-spacing:-.02em;font-weight:600;max-width:20ch">` +
      `Medical rehabilitation, coordinated.</div>` +
      `<div style="position:relative;color:rgba(255,255,255,.72);font-size:26px;line-height:1.4;max-width:34ch">` +
      `One plan for the doctor, the nurse, the caregiver, the clinic and the patient.</div>` +
      `</body></html>`,
  );
  const buffer = await page.screenshot({ type: 'png' });
  await page.close();
  return buffer;
}

async function render(browser, svg, { size, scale, background }) {
  const page = await browser.newPage({
    viewport: { width: size, height: size },
    deviceScaleFactor: 1,
  });
  const inset = (size * (1 - scale)) / 2;
  await page.setContent(
    `<!doctype html><html><body style="margin:0;width:${size}px;height:${size}px;${
      background ? `background:${background};` : ''
    }display:grid;place-items:center">` +
      `<div style="width:${size - inset * 2}px;height:${size - inset * 2}px">${svg.replace(
        /width="[\d.]+" height="[\d.]+"/,
        'width="100%" height="100%"',
      )}</div></body></html>`,
  );
  const buffer = await page.screenshot({ omitBackground: !background, type: 'png' });
  await page.close();
  return buffer;
}

const svg = markSvg();
const browser = await chromium.launch();
const problems = [];

if (check) {
  const current = readFileSync(MARK_SVG, 'utf8');
  if (current !== svg) problems.push('public/uzcure/mark.svg does not match public/uzcure/logo.svg');
} else {
  writeFileSync(MARK_SVG, svg, 'utf8');
}

mkdirSync(ICONS, { recursive: true });
for (const target of TARGETS) {
  const buffer = await render(browser, svg, target);
  const path = join(ICONS, target.file);
  if (check) {
    const committed = readFileSync(path);
    if (createHash('sha256').update(committed).digest('hex') !== createHash('sha256').update(buffer).digest('hex')) {
      problems.push(`public/icons/${target.file} does not match the mark it is generated from`);
    }
  } else {
    writeFileSync(path, buffer);
    console.log(`  ${target.file.padEnd(24)} ${target.size}x${target.size}  mark ${Math.round(target.scale * 100)}%  ${target.background ?? 'transparent'}`);
  }
}

const og = await renderOgImage(browser);
if (check) {
  const committed = readFileSync(OG_IMAGE);
  if (createHash('sha256').update(committed).digest('hex') !== createHash('sha256').update(og).digest('hex')) {
    problems.push('public/uzcure/og-image.png does not match the lockup it is generated from');
  }
} else {
  writeFileSync(OG_IMAGE, og);
  console.log(`  ${'og-image.png'.padEnd(24)} 1200x630  share card`);
}

await browser.close();

if (problems.length) {
  console.error('UzCure icon set is out of date:');
  for (const problem of problems) console.error(`- ${problem}`);
  console.error('Run: node scripts/build-uzcure-icons.mjs');
  process.exit(1);
}
console.log(check ? '✓ UzCure icon set matches public/uzcure/logo.svg' : '✓ UzCure icon set rebuilt from public/uzcure/logo.svg');
