/* S12 (staging 2026-10-11, staging-probes/S12): every API GET of today,
   patients, inbox and the composer was preceded by its own CORS preflight,
   because the request-side cache mode `no-store` (or `no-cache`) makes Chrome
   bypass its preflight cache: 3 fetches of /auth/me cost 3 OPTIONS + 3 GET
   with no-store or no-cache, 0 OPTIONS + 3 GET with default. The server owns
   freshness (every API response states `private, no-store` or a validated
   `private, no-cache`), so the client never asks for no-store/no-cache.
   Run: node scripts/test-api-preflight-cache.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('the browser keeps its preflights: the server owns freshness');

const seen = [];
const loader = createLoader({}, {
  Headers, Response, window: { setTimeout, clearTimeout, location: { hash: '', pathname: '/', search: '', origin: 'https://staging.uzcure.com' }, localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, addEventListener() {}, dispatchEvent() {} },
  document: { cookie: '', documentElement: { lang: 'en' } },
  fetch: async (url, init) => { seen.push({ url: String(url), init }); return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } }); },
});
const { apiFetch } = loader.load('src/lib/api.ts');

(async () => {
await apiFetch('/auth/me');
await apiFetch('/plans/jobs/abc', { cache: 'reload' });
check('apiFetch sends the default cache mode unless a caller states one', () => {
  assert.equal(seen.length, 2);
  assert.equal(seen[0].init.cache, 'default');
  assert.equal(seen[1].init.cache, 'reload');
});

const walk = (dir) => fs.readdirSync(dir, { withFileTypes: true }).flatMap((e) => e.isDirectory() ? walk(path.join(dir, e.name)) : /\.(ts|tsx)$/.test(e.name) ? [path.join(dir, e.name)] : []);
check('no client request asks for no-store or no-cache (src/app/api route handlers are server responses)', () => {
  const root = path.join(__dirname, '../src');
  const offenders = walk(root).filter((file) => !file.includes(`${path.sep}app${path.sep}api${path.sep}`))
    .flatMap((file) => fs.readFileSync(file, 'utf8').split('\n').map((line, i) => [file, i + 1, line]))
    .filter(([, , line]) => /cache:\s*['"](no-store|no-cache)['"]/.test(line))
    .map(([file, n]) => `${path.relative(root, file)}:${n}`);
  assert.deepEqual(offenders, []);
});
finish();
})();
