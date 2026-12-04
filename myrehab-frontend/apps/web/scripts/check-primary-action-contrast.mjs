import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const source = fs.readFileSync(path.join(root, "src", "components", "ui", "button.tsx"), "utf8");

if (!source.includes('primary: "marketing-primary-action bg-[var(--ink)]') || !fs.readFileSync(path.join(root, "src", "app", "globals.css"), "utf8").includes('.marketing-primary-action { color:var(--surface); }')) {
  console.error("Primary public button must explicitly use the surface foreground token.");
  process.exit(1);
}

console.log("Primary action contrast source guard passed.");
