import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { contentSecurityPolicy } from './content-security-policy.mjs';
const read = path => readFileSync(new URL(path, import.meta.url), 'utf8');
for (const base of ['/api', 'https://api-staging.uzcure.com/api']) {
  const policy = contentSecurityPolicy(base);
  assert.ok(!policy.includes('blob.core.windows.net'));
  assert.ok(policy.includes("media-src 'self' blob:"));
}
assert.ok(!read('../../../.github/workflows/ci.yml').match(/Azure\//i));
assert.ok(read('../../../.github/workflows/ci.yml').includes('sha256sum --check artifact-manifest.sha256'));
assert.ok(read('../../../.github/workflows/ci.yml').includes('needs: [react-web, rehab-fixture-gates, export-identity]'));
assert.ok(read('../next.config.ts').includes('NEXT_DEPLOY_TARGET === "static-export"'));
assert.ok(!read('../instrumentation-client.ts').includes('/azurestaticapps'));
console.log('provider retirement: CSP, CI and static export passed');
