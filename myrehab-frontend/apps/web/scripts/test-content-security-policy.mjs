/**
 * The web Content-Security-Policy admits every origin this client loads from.
 *
 * THE DEFECT THIS GUARDS. A protected plan demonstration is streamed by a media
 * element from the API origin (lib/media-playback.ts: playbackUrl() returns
 * apiUrl(playback_path), i.e. NEXT_PUBLIC_API_BASE_URL + path). Production
 * serves the web app from uzcure.com and the API from api.uzcure.com with a
 * policy whose connect-src named the API but whose media-src did not
 * ("media-src 'self' blob: https://myrehabvideos.blob.core.windows.net",
 * read-only from the live production edge config, 2026-10-08), so every
 * playback would be blocked in production while preview, which sent no CSP,
 * could not see it.
 *
 * THE INVARIANT. For any API base a build targets: media-src and connect-src
 * contain that API's origin. The policy has one source,
 * scripts/content-security-policy.mjs; public/static-export.config.json carries
 * exactly its production value, and every server that serves the static export
 * (production and staging edge, the preview container) is given the same
 * function's value for its own API base.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const PRODUCTION_API_BASE = "https://api.uzcure.com/api";

function directives(policy) {
  return Object.fromEntries(
    policy.split(";").map((part) => part.trim()).filter(Boolean).map((part) => {
      const [name, ...sources] = part.split(/\s+/);
      return [name, sources];
    }),
  );
}

let failures = 0;
function check(name, fn) {
  try {
    fn();
    console.log(`PASS  ${name}`);
  } catch (error) {
    failures += 1;
    console.log(`FAIL  ${name}\n      ${error.message.split("\n").join("\n      ")}`);
  }
}

const shipped = JSON.parse(readFileSync(new URL("../public/static-export.config.json", import.meta.url), "utf8"))
  .globalHeaders["Content-Security-Policy"];

check("the shipped production policy admits media and requests from the production API origin", () => {
  const csp = directives(shipped);
  const api = new URL(PRODUCTION_API_BASE).origin;
  assert.ok(csp["connect-src"]?.includes(api), `connect-src lacks ${api}: ${csp["connect-src"]?.join(" ")}`);
  assert.ok(csp["media-src"]?.includes(api), `media-src lacks ${api}: ${csp["media-src"]?.join(" ")}`);
});

let generator = null;
try {
  generator = await import("./content-security-policy.mjs");
} catch (error) {
  failures += 1;
  console.log(`FAIL  the policy has one source (scripts/content-security-policy.mjs)\n      ${error.message}`);
}

if (generator) {
  const { contentSecurityPolicy } = generator;
  check("the shipped production policy is exactly the single source's production value", () => {
    assert.equal(shipped, contentSecurityPolicy(PRODUCTION_API_BASE));
  });
  check("every API base a build may target is admitted by media-src and connect-src", () => {
    for (const base of [PRODUCTION_API_BASE, "https://api-staging.uzcure.com/api", "https://preview.uzcure.com/api", "https://api-preview.uzcure.com/api"]) {
      const csp = directives(contentSecurityPolicy(base));
      const origin = new URL(base).origin;
      assert.ok(csp["media-src"].includes(origin), `${base}: media-src ${csp["media-src"].join(" ")}`);
      assert.ok(csp["connect-src"].includes(origin), `${base}: connect-src ${csp["connect-src"].join(" ")}`);
    }
  });
  check("same-origin API and protected media work without a baked environment host", () => {
    const policy = contentSecurityPolicy("/api");
    const csp = directives(policy);
    assert.ok(csp["connect-src"].includes("'self'"));
    assert.ok(csp["media-src"].includes("'self'"));
    assert.ok(!/preview\.uzcure|api-staging\.uzcure|same-origin\.invalid/.test(policy));
    assert.equal(policy, contentSecurityPolicy(PRODUCTION_API_BASE).replaceAll(" https://api.uzcure.com", ""));
  });
  check("environments differ only by their API origin", () => {
    const preview = contentSecurityPolicy("https://preview.uzcure.com/api");
    assert.equal(preview.replaceAll("https://preview.uzcure.com", "https://api.uzcure.com"), contentSecurityPolicy(PRODUCTION_API_BASE));
  });
  check("the rest of the production policy is unchanged", () => {
    const csp = directives(contentSecurityPolicy(PRODUCTION_API_BASE));
    assert.deepEqual(csp["default-src"], ["'self'"]);
    assert.deepEqual(csp["script-src"], ["'self'", "'unsafe-inline'"]);
    assert.deepEqual(csp["frame-ancestors"], ["'none'"]);
    assert.deepEqual(csp["object-src"], ["'none'"]);
    assert.deepEqual(csp["base-uri"], ["'self'"]);
    assert.deepEqual(csp["form-action"], ["'self'"]);
    assert.deepEqual(csp["img-src"], ["'self'", "data:", "blob:"]);
  });
  check("a base that is not an HTTPS origin is refused, never silently admitted", () => {
    for (const base of ["http://api.uzcure.com/api", "/other", "//api.uzcure.com/api", "https://user:pass@api.uzcure.com/api", "https://api.uzcure.com;script-src *"]) {
      assert.throws(() => contentSecurityPolicy(base), /HTTPS API origin/, base);
    }
  });
}

console.log(`content security policy: ${failures === 0 ? "all passed" : `${failures} failed`}`);
process.exit(failures === 0 ? 0 : 1);
