import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const files = [
  "src/app/page.tsx",
  "src/app/doctor-preview/page.tsx",
  "src/app/doctor-preview/settings/page.tsx",
  "src/app/doctor-preview/session/page.tsx",
  "src/components/doctor-session-boundary.tsx",
  "e2e/foundation.spec.ts",
];
const forbiddenPatterns = [
  /https:\/\/uzcure\.com/,
  /Open current workflow/,
  /Current sign in/,
  /current production flow/,
  /screen-[a-z0-9-]+\.html/,
  /patient-chart\.html/,
  /#patient-chart/,
];
const failures = [];
for (const file of files) {
  const text = readFileSync(resolve(process.cwd(), file), "utf8");
  for (const pattern of forbiddenPatterns) {
    const matches = text.match(new RegExp(pattern.source, "g")) ?? [];
    if (!matches.length) continue;
    for (const match of matches) {
      failures.push(`${file}: forbidden legacy handoff marker ${match}`);
    }
  }
}
if (failures.length) {
  console.error("Legacy handoff check failed:");
  for (const failure of failures) console.error("- " + failure);
  process.exit(1);
}
console.log("Legacy handoff check passed: no native route links back to the archived application.");
