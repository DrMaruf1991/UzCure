#!/usr/bin/env node
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

const page = readFileSync(resolve(process.cwd(), "src", "app", "dashboard", "settings", "page.tsx"), "utf8");
const failures = [];

if (/doctor-settings-gate/.test(page) || /DoctorSettingsGate/.test(page)) {
  failures.push("the shared settings route directly renders doctor-only settings");
}
if (/title="Doctor account settings"/.test(page)) {
  failures.push("the shared settings route exposes a doctor-only title");
}
if (!/RoleSettingsGate/.test(page)) {
  failures.push("the shared settings route does not resolve its content from the authenticated role");
}

if (failures.length) {
  console.error("Shared settings routing FAILED:");
  for (const failure of failures) console.error(`- ${failure}`);
  process.exit(1);
}

console.log("Shared settings routing passed: content is selected from the authenticated workspace role.");
