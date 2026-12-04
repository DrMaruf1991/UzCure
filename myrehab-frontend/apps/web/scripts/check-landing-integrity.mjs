#!/usr/bin/env node
/**
 * Landing-page regression guard.
 *
 * The public plan cards are composed from a plan name, an optional qualifier,
 * and one authoritative price renderer. A card must not repeat its name in its
 * qualifier, and the renderer must be the sole `.price` element so typography
 * and loading state have one owner.
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const page = readFileSync(resolve(process.cwd(), "src", "app", "page.tsx"), "utf8");
const failures = [];

for (const match of page.matchAll(/\{ name: "([^"]+)", planId: "[^"]+", subtitle: "[^"]+", label: "([^"]*)"/g)) {
  const [, name, label] = match;
  if (name === label) failures.push(`plan "${name}" repeats its name as its visible qualifier`);
}

if (/<div className="price"><PlanPrice\s+planId=\{planId\}\s*\/><\/div>/.test(page)) {
  failures.push("PlanPrice is wrapped in a second .price element");
}

if (page.includes('className="trust-band"')) {
  failures.push("the redundant role-coverage trust band duplicates the role section");
}

/**
 * The public landing page must not send visitors into an internal route.
 *
 * Its footer linked to /doctor-preview under a label translated into all four
 * languages ("View doctor workspace" / "Shifokor ish maydonini ko'rish" /
 * "Посмотреть пространство врача" / "Шифокор иш майдонини кўриш"). That route is
 * an internal design proof whose copy is pinned by e2e/foundation.spec.ts, so it
 * is deliberately English-only and deliberately describes the migration.
 *
 * Probed on https://uzcure.com in each of the four languages, it returned an
 * identical 2051-character English page that is branded "NewMyRehab" rather
 * than UzCure, advertises "Zero PHI connected" and "without claiming workflow
 * parity", and states "The production HTML application remains authoritative
 * while session and API contracts are migrated" -- which is false, as
 * test:legacy-deletable reports the legacy HTML is already absent.
 *
 * The design proof is fine and stays. It must simply never be what the public
 * footer promises, so the localized landing page cannot invite a Russian reader,
 * in Russian, into an English migration notice under a retired brand.
 */
const INTERNAL_ROUTES = ["/doctor-preview"];
for (const route of INTERNAL_ROUTES) {
  if (new RegExp(`href=(?:"${route}"|\\{["'\`]${route}["'\`]\\})`).test(page)) {
    failures.push(
      `the public landing page links to ${route}, an internal design-proof route ` +
        "that is English-only and describes the migration",
    );
  }
}

if (failures.length) {
  console.error("Landing integrity FAILED:");
  for (const failure of failures) console.error(`- ${failure}`);
  process.exit(1);
}

console.log("Landing integrity passed: plan labels are distinct and price ownership is singular.");
