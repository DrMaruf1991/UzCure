/**
 * E2E SELECTOR GATE: specs bind to contracts, never to the implementation.
 *
 * WHY. The Align UI rebuilds (8c863cd1, 9134b069) broke 139 fixture specs
 * without touching one clinical fact: 137 CSS-class selectors in 43 specs and
 * a handful of DOM-shape selectors (details[...], 'p', 'li button', an
 * unscoped getByRole('radio')) pinned the old markup, so every redesign
 * failed them silently and the suite went red on nothing.
 *
 * THE RULE. Inside every e2e spec, a selector may reach an element only by
 * what the product promises about it:
 *   - a data-* hook            [data-composer-action], [data-plan-nav="x"]
 *   - an id                     #composer-history
 *   - an attribute the product owns as a contract (aria-*, role, lang, href,
 *     type, name, hidden, open, form, value ...)
 *   - a role/label/text query WITH a name  getByRole('button', { name })
 *   - scoping through any of the above (descendants, :has(), :not(), :visible)
 * and never by
 *   - a class                   .composer-upload-list, .rg-outcome-detail
 *   - an element's tag          p, summary, li button, details[data-x], tr[data-y]
 *   - its position among siblings :first-child, :last-child, :nth-*, :only-*
 *   - a role query with no name  getByRole('radio')
 * This applies to Playwright locators AND to querySelector/closest/matches
 * inside page.evaluate, which are the same coupling with the same failure.
 *
 * No allowlist and no ratchet: the count is zero and stays zero.
 *
 * Usage: node scripts/check-e2e-selectors.mjs
 */
import { readdirSync, readFileSync } from "node:fs";
import { join, relative } from "node:path";

const here = new URL(".", import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1");
const root = join(here, "..");
const e2eDir = join(root, "e2e");

/* Every call whose first argument is a selector string. */
const CALL = /\b(?:locator|querySelector|querySelectorAll|closest|matches|waitForSelector|\$\$?)\(\s*(['"`])((?:\\.|(?!\1)[\s\S])*?)\1/g;
/* A role query: the role, then whether an options object with `name` follows. */
/* `{ name: x }` and the shorthand `{ name }` / `{ name, exact }` both name it. */
const ROLE = /\bgetByRole\(\s*(['"`])([a-z]+)\1\s*(,\s*\{[^}]*\b(?:name|level)\b\s*[:,}])?/g;
/* Comments are blanked so a selector quoted in prose is not reported. */
const BLOCK_COMMENT = /\/\*[\s\S]*?\*\//g;
const LINE_COMMENT = /(^|[^:'"`])\/\/[^\n]*/gm;
const NON_NEWLINE = /[^\n]/g;

/* The document and its one main landmark are not a shape a redesign can swap. */
const DOCUMENT_TAGS = new Set(["html", "body", "main"]);
/* An embedded document IS its element type: "the plan embeds no external
   document" (the frontend mandate: no iframe, no embedded HTML) can only be
   asserted by counting iframe/object/embed. The tag is the contract here. */
const EMBED_TAGS = new Set(["iframe", "object", "embed"]);
/* A heading's level IS the document outline, which is the contract an
   outline or hierarchy check asserts (one h1, no skipped levels). */
const HEADING_TAGS = new Set(["h1", "h2", "h3", "h4", "h5", "h6"]);
const SINGULAR_ROLES = new Set(["alert", "alertdialog", "dialog", "status", "log", "main", "banner", "contentinfo", "navigation", "complementary", "search", "form", "progressbar", "toolbar", "region", "table", "list", "tablist", "radiogroup", "group", "figure", "note", "article", "document"]);
const STRUCTURAL = /:(?:first-child|last-child|only-child|nth-child|nth-last-child|first-of-type|last-of-type|only-of-type|nth-of-type|nth-last-of-type)\b/;

/** Split a selector list into compounds, ignoring the insides of (...) and [...]. */
function compounds(selector) {
  const out = [];
  let depth = 0;
  let current = "";
  for (const ch of selector) {
    if (ch === "(" || ch === "[") depth += 1;
    if (ch === ")" || ch === "]") depth -= 1;
    if (depth === 0 && /[\s>+~,]/.test(ch)) {
      if (current.trim()) out.push(current.trim());
      current = "";
      continue;
    }
    current += ch;
  }
  if (current.trim()) out.push(current.trim());
  return out;
}

/* A PAGE-WIDE CONTROL AUDIT names the kinds of interactive control a rule
   applies to (WCAG 2.5.8 target size applies to exactly these), so there the
   control's type IS the contract. Accepted only as a flat list of bare
   control types or role attributes: no combinator, no nesting, no class. */
const CONTROL_TYPES = new Set(["a", "button", "input", "select", "textarea", "summary"]);
function isControlAudit(selector) {
  const items = selector.split(",").map((item) => item.trim()).filter(Boolean);
  return items.length > 1 && items.every((item) => {
    const control = /^([a-z]+)((?:\[[^\]]+\]|:not\([^()]*\))*)$/i.exec(item);
    return (control !== null && CONTROL_TYPES.has(control[1].toLowerCase()))
      || /^\[role(?:=["']?[a-z]+["']?)?\]$/.test(item)
      || /^\[data-[a-z0-9-]+(?:=["'][^"']*["'])?\]$/.test(item);
  });
}

/** What is wrong with one selector string, as a list of reasons. */
function faults(selector) {
  const reasons = [];
  if (isControlAudit(selector)) return reasons;
  /* Template interpolations stand for ids or hooks the spec computes. */
  const text = selector.replace(/\$\{[^}]*\}/g, "#interp");
  /* Attribute values and :has()/:not() arguments are checked recursively for
     classes and tags too, so `:has(> .x)` and `[data-a] li` cannot hide. */
  for (const compound of compounds(text)) {
    const bare = compound.replace(/\[[^\]]*\]/g, "").replace(/:(?:has|not|is|where)\((.*)\)/g, (m, inner) => {
      reasons.push(...faults(inner));
      return "";
    });
    if (/(^|[^\\])\.[a-zA-Z_-]/.test(bare)) reasons.push(`class selector in "${compound}"`);
    /* A bare tag: nothing but the element's kind (p, summary, li, button),
       or its kind plus a class. A tag qualified by a contract attribute
       (`input[type="file"]`, `a[href*="composer?job_id="]`) names a promise,
       not a shape, and passes. */
    const tag = /^([a-zA-Z][a-zA-Z0-9-]*)(?:\.[a-zA-Z0-9_-]+)*(?::(?:visible|hidden|checked|disabled|enabled|focus|hover))?$/.exec(bare);
    if (tag && !/\[/.test(compound) && !DOCUMENT_TAGS.has(tag[1].toLowerCase()) && !EMBED_TAGS.has(tag[1].toLowerCase()) && !HEADING_TAGS.has(tag[1].toLowerCase())) reasons.push(`bare element tag in "${compound}"`);
    if (STRUCTURAL.test(bare)) reasons.push(`sibling position in "${compound}"`);
    if (/\[class[~|^$*]?=/.test(compound)) reasons.push(`class attribute in "${compound}"`);
  }
  return reasons;
}

const files = readdirSync(e2eDir).filter((name) => name.endsWith(".spec.ts")).map((name) => join(e2eDir, name));
const failures = [];
for (const file of files) {
  const raw = readFileSync(file, "utf8");
  const source = raw
    .replace(BLOCK_COMMENT, (m) => m.replace(NON_NEWLINE, " "))
    .replace(LINE_COMMENT, (m, lead) => lead + " ".repeat(m.length - lead.length));
  const rel = relative(root, file).replace(/\\/g, "/");
  const lineAt = (index) => source.slice(0, index).split("\n").length;
  for (const match of source.matchAll(CALL)) {
    for (const reason of faults(match[2])) failures.push({ file: rel, line: lineAt(match.index), reason });
  }
  for (const match of source.matchAll(ROLE)) {
    /* A landmark, a live region or a dialog is one thing on a screen and is
       queried by its role alone; a repeated control (button, link, radio,
       row, option, heading ...) is one of many and must be named. */
    if (!match[3] && !SINGULAR_ROLES.has(match[2])) failures.push({ file: rel, line: lineAt(match.index), reason: `getByRole('${match[2]}') without a name` });
  }
}

if (failures.length) {
  const byFile = new Map();
  for (const f of failures) byFile.set(f.file, (byFile.get(f.file) ?? 0) + 1);
  console.error(`E2E selector gate: ${failures.length} implementation-coupled selector(s) in ${byFile.size} spec(s).`);
  for (const f of failures) console.error(`  ${f.file}:${f.line}  ${f.reason}`);
  console.error("Reach elements by data-* hooks, ids, contract attributes or a named role/label/text query (scripts/check-e2e-selectors.mjs).");
  process.exit(1);
}
console.log(`E2E selector gate: 0 implementation-coupled selectors in ${files.length} specs.`);
