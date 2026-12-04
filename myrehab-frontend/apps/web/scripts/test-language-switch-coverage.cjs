/* THE LIVE LANGUAGE-SWITCH SPEC PASSES ONLY WHEN IT EXERCISED THE SWITCH.

   THE DEFECT THIS GUARDS (independent audit ASTRA-R4-02, 2026-10-09).
   e2e/live-language-switch-no-calls.spec.ts passed with an empty job list:
   zero writes and zero failed reads are trivially true with zero cases, and
   the composer visits were conditional. Astra reproduced the pass with the
   actual test body, a synthetic sign-in and {items: []} (run4-e2e-empty.cjs).

   Runs the ACTUAL spec body (transpiled with TypeScript, executed in a VM) with
   a scripted page: no browser, no network, nothing live. Asserts:
   - an empty job list fails (NO COVERAGE), as does a list with no plan that
     has two ready presentations;
   - with a real-shaped workload, the body clicks the real presentation
     controls ([data-presentation-language]) and passes only after every ready
     language was displayed, all of the same canonical master revision;
   - a wrong-language fallback, a different master revision, or any
     generation/refresh POST during the run fails it.
   Run: node scripts/test-language-switch-coverage.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const ts = require('typescript');
const { runner } = require('./support/tsx-harness.cjs');

const { checkAsync, finish } = runner('the live language-switch spec passes only when it exercised the switch');
const SPEC = path.join(__dirname, '../e2e/live-language-switch-no-calls.spec.ts');
const API = 'https://api-staging.uzcure.com/api';
const REVISION = 'c'.repeat(64);

function loadBody() {
  let body = null;
  const skipped = [];
  const test = (_name, fn) => { body = fn; };
  test.skip = (condition, why) => { if (condition) skipped.push(why); };
  test.setTimeout = () => {};
  const expect = (actual, message) => ({
    toBe(expected) { assert.equal(actual, expected, message); },
    toEqual(expected) { assert.deepEqual(actual, expected, message); },
  });
  const source = ts.transpileModule(fs.readFileSync(SPEC, 'utf8'), { compilerOptions: { module: ts.ModuleKind.CommonJS, target: ts.ScriptTarget.ES2022 } }).outputText;
  const context = {
    exports: {}, URL, console: { log() {} },
    process: { env: { PLAYWRIGHT_BASE_URL: 'https://staging.uzcure.com', NEXT_PUBLIC_API_BASE_URL: API } },
    require: (name) => name === '@playwright/test' ? { test, expect }
      : name === './support/workspace-menu' ? { credentialsFor: () => ({ phone: 'synthetic', password: 'synthetic-unused' }) }
        : name === 'node:fs' ? { writeFileSync() {} } : require(name),
  };
  vm.runInNewContext(source, context, { filename: SPEC });
  assert.deepEqual(skipped, [], 'the spec skipped itself under the staging environment');
  assert.equal(typeof body, 'function', 'the spec defines no test body');
  return body;
}

/* A scripted page: the composer's presentation panel shows `displayed`. */
function scriptedPage({ jobs, ready = ['en', 'ru', 'uz', 'uz-cyrl'], onClick = (language) => ({ displayed: language, revision: REVISION }) }) {
  const actions = [];
  const view = { displayed: 'en', revision: REVISION };
  let requestHandler = () => {};
  const matches = (selector) => {
    if (selector === '[data-plan-presentation]') return true;
    const shown = /^\[data-plan-presentation\]\[data-plan-displayed-language="([^"]+)"\]$/.exec(selector);
    if (shown) return view.displayed === shown[1];
    return /^\[data-presentation-language="([^"]+)"\]$/.test(selector);
  };
  const page = {
    on(event, handler) { if (event === 'request') requestHandler = handler; },
    async goto(url) { actions.push(['navigate', url]); },
    async evaluate() { actions.push(['sign-in']); return 200; },
    async waitForTimeout() {},
    request: {
      async get(url) {
        actions.push(['read', url]);
        if (url.includes('/plans/jobs?')) return { status: () => 200, json: async () => ({ items: jobs }) };
        return { status: () => 200, json: async () => ({ result: { __meta: { presentation: { displayed_language: 'en', master_revision: REVISION, available_languages: ready } } } }) };
      },
    },
    locator(selector) {
      return {
        async waitFor() { if (!matches(selector)) throw new Error(`timeout waiting for ${selector}`); },
        async click() {
          const language = /^\[data-presentation-language="([^"]+)"\]$/.exec(selector)?.[1];
          assert.ok(language, `clicked a non-control: ${selector}`);
          actions.push(['click', language]);
          const next = onClick(language, (method, url) => requestHandler({ method: () => method, url: () => url }));
          view.displayed = next.displayed;
          view.revision = next.revision;
        },
        async getAttribute(name) {
          assert.equal(selector, '[data-plan-presentation]');
          return name === 'data-plan-displayed-language' ? view.displayed : name === 'data-plan-master-revision' ? view.revision : null;
        },
      };
    },
  };
  return { page, actions };
}

const run = async (scenario) => {
  const { page, actions } = scriptedPage(scenario);
  try {
    await loadBody()({ page });
    return { passed: true, actions };
  } catch (error) {
    return { passed: false, error: String(error && error.message), actions };
  }
};
const SUCCEEDED = [{ job_id: 'synthetic-job-0001', status: 'succeeded' }];

(async () => {
  await checkAsync('ASTRA-R4-02 reproduction: an empty job list is NOT a pass', async () => {
    const outcome = await run({ jobs: [] });
    assert.equal(outcome.passed, false, 'the spec passed with zero jobs');
    assert.match(outcome.error, /NO COVERAGE/);
    assert.ok(!outcome.actions.some(([kind]) => kind === 'click'));
  });
  await checkAsync('no succeeded plan with two ready presentations is NOT a pass', async () => {
    assert.equal((await run({ jobs: [{ job_id: 'synthetic-job-0002', status: 'failed' }] })).passed, false);
    const single = await run({ jobs: SUCCEEDED, ready: ['en'] });
    assert.equal(single.passed, false);
    assert.match(single.error, /NO COVERAGE/);
  });
  await checkAsync('a real-shaped workload passes only after clicking every ready language control', async () => {
    const outcome = await run({ jobs: SUCCEEDED });
    assert.equal(outcome.passed, true, outcome.error);
    assert.deepEqual(outcome.actions.filter(([kind]) => kind === 'click').map(([, language]) => language), ['en', 'ru', 'uz', 'uz-cyrl']);
    assert.ok(outcome.actions.some(([kind, url]) => kind === 'navigate' && /\/dashboard\/composer\?job_id=synthetic-job-0001$/.test(url)));
  });
  await checkAsync('a wrong-language fallback fails the run', async () => {
    const outcome = await run({ jobs: SUCCEEDED, onClick: () => ({ displayed: 'en', revision: REVISION }) });
    assert.equal(outcome.passed, false);
  });
  await checkAsync('a presentation of another master revision fails the run', async () => {
    const outcome = await run({ jobs: SUCCEEDED, onClick: (language) => ({ displayed: language, revision: language === 'uz' ? 'd'.repeat(64) : REVISION }) });
    assert.equal(outcome.passed, false);
    assert.match(outcome.error, /canonical master/);
  });
  for (const pathname of ['/plans/jobs/synthetic-job-0001/presentations/refresh', '/plans/generate', '/plans/jobs/synthetic-job-0001/edit']) {
    await checkAsync(`a POST ${pathname} during the switch fails the run`, async () => {
      const outcome = await run({ jobs: SUCCEEDED, onClick: (language, request) => { if (language === 'ru') request('POST', `${API}${pathname}`); return { displayed: language, revision: REVISION }; } });
      assert.equal(outcome.passed, false);
      assert.match(outcome.error, /sent a write/);
    });
  }
  await checkAsync('the selectors the spec clicks exist on the real presentation controls', async () => {
    const workspace = fs.readFileSync(path.join(__dirname, '../src/components/uz/plan-workspace.tsx'), 'utf8');
    /* The live spec reads these attributes; element type and attribute order are the screen's. */
    assert.match(workspace, /data-plan-presentation="" data-plan-displayed-language=\{presentation\.displayed_language\} data-plan-master-revision=\{presentation\.master_revision\}/);
    assert.match(workspace, /<Button [^>]*data-presentation-language=\{code\}/);
  });
  finish();
})();
