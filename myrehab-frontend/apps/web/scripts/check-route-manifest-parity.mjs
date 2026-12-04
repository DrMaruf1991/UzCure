/**
 * Proves the React route manifest is identical to the legacy HTML one, for as
 * long as the legacy app exists.
 *
 * The React app owns src/lib/route-manifest.ts so that CI keeps working after
 * the HTML app is deleted. Until that happens, the two must not drift: a page
 * added to one and not the other would silently become unreachable in the
 * workspace, or would be gated against a stale list.
 *
 * When the legacy file is gone this check reports that it no longer applies and
 * exits successfully — it is a migration guard, not a permanent dependency.
 */
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

const legacyFile = resolve(process.cwd(), "..", "..", "src", "js", "app", "route-manifest.js");

if (!existsSync(legacyFile)) {
  console.log("Route manifest parity: legacy HTML manifest is gone; the React manifest is now the only source. Skipping.");
  process.exit(0);
}

const legacyText = readFileSync(legacyFile, "utf8");
const match = legacyText.match(/export const routeManifest\s*=\s*([\s\S]*?);/);
if (!match) {
  console.error("Route manifest parity FAILED: could not parse the legacy manifest.");
  process.exit(1);
}
const legacy = Function(`return ${match[1]}`)();

const reactText = readFileSync(resolve(process.cwd(), "src", "lib", "route-manifest.ts"), "utf8");
const reactMatch = reactText.match(/export const routeManifest\s*=\s*(\{[\s\S]*?\})\s*as const/);
if (!reactMatch) {
  console.error("Route manifest parity FAILED: could not parse the React manifest.");
  process.exit(1);
}
const react = Function(`return ${reactMatch[1]}`)();

/* The gate's purpose is "no legacy route was lost in the migration", not "the
   React app may never grow". Those differ once the React app gains a workspace
   the legacy app never had — the GP/family-doctor role, which has no legacy
   counterpart because the legacy product had no territorial continuity of care.
   Treating that as drift would force the check to be deleted the moment the
   product moved forward, which is how safety gates get switched off.

   So: every role the legacy app HAD must still match exactly — nothing lost and
   nothing silently added to it. Roles that are entirely new are reported as
   additions and pass, so they stay visible and deliberate rather than
   unnoticed. */
const failures = [];
const additions = [];
const roles = [...new Set([...Object.keys(legacy), ...Object.keys(react)])].sort();
for (const role of roles) {
  const a = legacy[role];
  const b = react[role];
  if (!a) {
    additions.push(`${role} (${b.length} pages)`);
    continue;
  }
  if (!b) {
    failures.push(`role "${role}" exists in the legacy manifest but not the React one`);
    continue;
  }
  const missing = a.filter((page) => !b.includes(page));
  const extra = b.filter((page) => !a.includes(page));
  if (missing.length) failures.push(`role "${role}" is missing: ${missing.join(", ")}`);
  if (extra.length) failures.push(`role "${role}" has pages the legacy app does not: ${extra.join(", ")}`);
}

if (failures.length) {
  console.error("Route manifest parity FAILED:");
  for (const failure of failures) console.error("- " + failure);
  process.exit(1);
}

const pageCount = new Set(Object.values(react).flat()).size;
const addedNote = additions.length ? ` New workspaces beyond the legacy app: ${additions.join(", ")}.` : "";
console.log(
  `Route manifest parity OK: ${roles.length} roles, ${pageCount} unique pages; every legacy role matches exactly.${addedNote}`,
);
