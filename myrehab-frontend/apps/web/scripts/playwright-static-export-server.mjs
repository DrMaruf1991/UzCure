/**
 * A minimal static file server that reproduces the ONE piece of Azure Static
 * Web Apps routing behaviour this shell depends on for same-document
 * navigation: an extensionless request is answered with the matching
 * `<route>.html` document (never a 404, never the literal missing file), and
 * a `.txt` request is answered with that literal file (the Next.js static
 * export's RSC flight payload) — both independent of any query string
 * (`?_rsc=...`).
 *
 * This is what a real `swa deploy` target does with the repo's
 * `public/static-export.config.json` (no custom navigationFallback, so SWA's
 * default static-asset routing applies) and is exactly the routing this
 * unit's ROOT-TRUTH review reproduced live with curl:
 *   curl https://uzcure.com/dashboard/patients?_rsc=abc  -> 200 text/html
 *   curl https://uzcure.com/dashboard/patients.txt       -> 200 text/x-component
 *
 * It is NOT a general SWA emulator (no auth rules, no globalHeaders, no
 * fallback config parsing) — only enough fidelity to catch the exact defect
 * class this unit's shell Links can reintroduce: a full `prefetch` making the
 * client router request an extensionless RSC URL that this target answers
 * with HTML instead of a flight payload, hanging the router until the
 * navigation watchdog forces a full reload four seconds later.
 */
import { createServer } from "node:http";
import { readFile, stat } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.join(path.dirname(fileURLToPath(import.meta.url)), "..", "out");
const port = Number(process.env.PORT ?? 3101);

const CONTENT_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".txt": "text/x-component",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".webmanifest": "application/manifest+json",
};

async function fileIfExists(candidate) {
  try {
    const info = await stat(candidate);
    return info.isFile() ? candidate : null;
  } catch {
    return null;
  }
}

/** SWA-equivalent resolution for a request path (query already stripped):
 *  an exact static asset first (this is what makes `<route>.txt` resolve to
 *  the literal RSC payload file), then the same path with `.html` appended
 *  (this is what makes an extensionless client-router request resolve to the
 *  HTML document instead of 404ing), then `<path>/index.html`. */
async function resolve(urlPath) {
  const decoded = decodeURIComponent(urlPath);
  const safe = path.normalize(decoded).replace(/^([.]{2}[/\\])+/, "");
  const asGiven = path.join(root, safe);
  return (
    (await fileIfExists(asGiven)) ??
    (await fileIfExists(`${asGiven}.html`)) ??
    (await fileIfExists(path.join(asGiven, "index.html")))
  );
}

const server = createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", "http://localhost");
  let match = await resolve(url.pathname === "/" ? "/index.html" : url.pathname);
  let status = 200;
  if (!match) {
    match = await fileIfExists(path.join(root, "404.html"));
    status = 404;
  }
  if (!match) {
    res.writeHead(404).end("not found");
    return;
  }
  const body = await readFile(match);
  const type = CONTENT_TYPES[path.extname(match)] ?? "application/octet-stream";
  res.writeHead(status, { "Content-Type": type, "Cache-Control": "no-store" }).end(body);
});

server.listen(port, "127.0.0.1", () => {
  console.log(`static-export server listening on http://127.0.0.1:${port} (root=${root})`);
});
