import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { installNodeBarrier } from "./lib/production-barrier.mjs";

// Production network barrier (scripts/lib/production-barrier.mjs): Node network
// calls and the Chrome launched below cannot reach uzcure.com outside UZCURE_LIVE_READ=1.
installNodeBarrier();

const appUrl = process.env.APP_URL;
const apiUrl = process.env.API_URL;
const expectedSha = process.env.EXPECTED_SHA;

assert(appUrl, "APP_URL is required");
assert(apiUrl, "API_URL is required");
assert(expectedSha, "EXPECTED_SHA is required");

async function json(path, init) {
  const response = await fetch(path, { ...init, signal: AbortSignal.timeout(20_000) });
  assert.equal(response.ok, true, `${path} returned ${response.status}`);
  return response.json();
}

const build = await json(`${appUrl}/build.json`);
assert.equal(build.commit, expectedSha, "deployed frontend commit differs from tested commit");

const ready = await json(`${apiUrl}/health/ready`);
assert.equal(ready.status, "ok", "backend or database is not ready");

const landing = await json(`${apiUrl}/api/public/landing-data`);
assert.equal(landing.schema_version, 1, "unsupported landing contract schema");
assert.equal(landing.performance?.api_status, "operational", "backend is not operational");
assert.equal(landing.performance?.governed_roles, 7, "backend does not govern all seven roles");
assert(Array.isArray(landing.subscription_plans), "subscription plan contract is absent");

const fingerprint = createHash("sha256")
  .update(JSON.stringify({
    frontendCommit: build.commit,
    apiUrl,
    landingSchema: landing.schema_version,
    governedRoles: landing.performance.governed_roles,
    planIds: landing.subscription_plans.map(({ id }) => id),
  }))
  .digest("hex");

console.log(JSON.stringify({
  status: "verified",
  frontendCommit: build.commit,
  backendReady: ready.status,
  governedRoles: landing.performance.governed_roles,
  contractFingerprint: fingerprint,
}));
