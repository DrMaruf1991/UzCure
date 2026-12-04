/**
 * The one Content-Security-Policy of the static web export.
 *
 * Every server of the export sends this function's value for the API base it
 * was built against (NEXT_PUBLIC_API_BASE_URL): public/static-export.config.json
 * holds the production value (checked by scripts/test-content-security-policy.mjs),
 * the production and staging edge (backend deploy/hetzner/nginx/sites, `set $csp`)
 * mirror it, and the preview container is configured from it at build time.
 *
 * The API origin is in connect-src (apiFetch) and in media-src: a protected
 * plan demonstration is streamed by a media element from the API origin
 * (lib/media-playback.ts). Environments differ only by that origin.
 *
 * CLI: `node scripts/content-security-policy.mjs <api-base>` prints the policy.
 */
import { pathToFileURL } from "node:url";

export function contentSecurityPolicy(apiBase) {
  const sameOrigin = apiBase === "/api";
  let url;
  try {
    url = new URL(sameOrigin ? "https://same-origin.invalid/api" : apiBase);
  } catch {
    throw new Error(`An HTTPS API origin is required, got ${JSON.stringify(apiBase)}`);
  }
  if (url.protocol !== "https:" || url.username || url.password || !/^[a-z0-9.-]+$/.test(url.hostname) || /[;,\s'"]/.test(apiBase)) {
    throw new Error(`An HTTPS API origin is required, got ${JSON.stringify(apiBase)}`);
  }
  const api = sameOrigin ? "" : ` ${url.origin}`;
  return [
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline'",
    "style-src 'self' 'unsafe-inline'",
    "img-src 'self' data: blob:",
    `media-src 'self' blob:${api}`,
    "font-src 'self' data:",
    `connect-src 'self'${api} https://*.ingest.de.sentry.io https://*.ingest.sentry.io`,
    "frame-ancestors 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "object-src 'none'",
  ].join("; ");
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  process.stdout.write(`${contentSecurityPolicy(process.argv[2] ?? "")}\n`);
}
