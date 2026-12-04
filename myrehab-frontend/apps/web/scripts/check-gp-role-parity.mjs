import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { createRequire } from "node:module";

const { assertGPParity, observeGPRole } = createRequire(import.meta.url)("./lib/gp-role-parity.cjs");

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const read = (relativePath) => fs.readFileSync(path.join(root, relativePath), "utf8");
const sources = {
  // The landing BODY, not the route file. src/app/page.tsx is a thin server
  // component that exists only to own the page's metadata — a client component
  // cannot export `metadata`, and that is why the public landing page inherited
  // the app-wide noindex and could not be found. The markup this guard asserts
  // on moved here unchanged.
  landing: read("src/app/landing-view.tsx"),
  login: read("src/app/login/page.tsx"),
  publicCopy: read("src/lib/public-copy.ts"),
  // The public surface was rebuilt from the approved UzCure redesign
  // (uzcure-static/, ported in components/uzcure/**), and its copy lives in one
  // four-language table. The role list is no longer assembled in the page; the
  // sign-in panel lists all seven, and the FAQ answers "which roles can sign
  // in?" with the same seven. The guard follows the copy.
  uzcureCopy: read("src/lib/uzcure-copy.ts"),
  routes: read("src/lib/role-route.ts"),
  // The live navigation source. This used to read
  // src/components/dashboard-navigation.tsx, which no route renders -- proven by
  // an import-graph walk from every Next.js entrypoint and by the absence of its
  // strings from a production build. So this guard was checking GP parity
  // against dead code and would have passed even if the real navigation lost the
  // GP route entirely.
  nav: read("src/components/uz/nav.ts"),
};

const required = [
  // The seven role workspaces, named on the public surface in all four
  // languages. `asideRoles` is the panel beside the sign-in form; the FAQ entry
  // is the landing page's answer to which roles may enter.
  ["uzcureCopy", "'General practitioner',"],
  ["uzcureCopy", "'Umumiy amaliyot shifokori',"],
  ["uzcureCopy", "'Врач общей практики',"],
  ["uzcureCopy", "'Умумий амалиёт шифокори',"],
  ["uzcureCopy", "general practitioner, clinic administrator"],
  ["uzcureCopy", "umumiy amaliyot shifokori, klinika administratori"],
  ["uzcureCopy", "врач общей практики, администратор клиники"],
  ["uzcureCopy", "умумий амалиёт шифокори, клиника администратори"],
  // The landing mounts its FAQ. The sign-in parent/child is rendered below
  // against the actual authUiCopy and session-role routing owners.
  ["landing", "<Faq c={c} />"],
  ["publicCopy", 'roles: ["Doctor", "General practitioner", "Clinic administrator", "Patronage nurse", "Patient", "Caregiver", "System administrator"]'],
  ["publicCopy", 'sevenRoles: "Doctor, General practitioner, Clinic administrator, Patronage nurse, Patient, Caregiver, and System administrator"'],
  ["publicCopy", 'General practitioner'],
  ["routes", 'gp: "/dashboard/gp-today"'],
  ["nav", 'href: "/dashboard/gp-today"'],
];

const missing = required.filter(([source, fragment]) => !sources[source].includes(fragment));
if (missing.length) {
  throw new Error(`GP role parity is incomplete: ${missing.map(([source, fragment]) => `${source}:${fragment}`).join(", ")}`);
}

for (const locale of ["en", "ru", "uz", "uz-Cyrl"]) assertGPParity(observeGPRole(locale));

console.log("✓ GP role parity covers the public surface, secure entry, routing, and workspace navigation");
