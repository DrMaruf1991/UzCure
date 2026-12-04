/* A REFUSED LANGUAGE HAS A WAY OUT (B2; Astra A-01 CRITICAL on live dcc2b56). The independent check refused
   1-3 sentences of one language and the whole language stayed closed with no action but a paid regeneration.
   The not-ready screen now lists each refused sentence with its English source, and the doctor writes it in
   that language; one independent check (server) decides. This proves the control's contract in all four
   reader languages: one input per refused sentence, the English source marked as English, submit disabled
   until every sentence has text, and all copy from the locale files.
   Run: node scripts/test-sentence-attestation.cjs */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');
const { check, checkAsync, finish } = runner('a refused language has a way out');
const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: { hash: '', pathname: '/', search: '' }, matchMedia: () => ({ matches: false }) } });
const { PlanSentenceAttestation } = loader.load('src/components/uz/plan-sentence-attestation.tsx');
const sentences = [
  { path: 'phases.0.exercises.0.instructions', en: 'Stand up slowly with support.', text: 'Встаньте медленно.', problem: 'semantic_fidelity_not_verified' },
  { path: 'phases.0.goal', en: 'Walk ten metres.', text: null, problem: 'semantic_fidelity_not_verified' },
];
const render = (extra = {}) => renderToStaticMarkup(React.createElement(PlanSentenceAttestation, {
  jobId: 'job-1', revision: 'a'.repeat(64), language: 'ru', languageName: 'Русский', sentences, enabled: true, ...extra }));
for (const lang of Object.keys(dictionaries)) {
  check(`${lang}: one input per refused sentence, English source marked, copy localized`, () => {
    state.lang = lang;
    const html = render();
    assert.equal((html.match(/data-plan-attestation-input=/g) || []).length, 2);
    assert.equal((html.match(/<span data-clinical-text="" lang="en">/g) || []).length, 2);
    for (const key of ['planAttestTitle', 'planAttestBody', 'planAttestSource', 'planAttestSubmit'])
      assert.ok(html.includes(html$(dictionaries[lang][key])), key);
    assert.match(html, /data-plan-attestation-submit=""[^>]*disabled=""/, 'submit waits for every sentence');
  });
}
check('the refused text is offered as the starting point, never as the confirmed plan', () => {
  state.lang = 'ru';
  const html = render();
  assert.ok(html.includes('Встаньте медленно.'));
  assert.ok(!/data-plan-attestation-state="(?!checking)/.test(html), 'no state is claimed before a check');
});
check('after a check that did not confirm, the doctor sees their own text and the outcome', () => {
  state.lang = 'ru';
  const html = render({ lastAttestation: { outcome: 'not_confirmed', sentences: { 'phases.0.goal': { text: 'Пройти десять метров.', verified: false } } } });
  assert.ok(html.includes('Пройти десять метров.'));
  assert.ok(html.includes('data-plan-attestation-last="not-confirmed"'));
  assert.ok(html.includes(html$(dictionaries.ru.planAttestNotConfirmed)));
});
check('nothing renders when no sentence was refused', () => {
  assert.equal(render({ sentences: [] }), '');
});
for (const key of ['planAttestTitle', 'planAttestBody', 'planAttestSource', 'planAttestSubmit', 'planAttestChecking', 'planAttestNotConfirmed'])
  check(`${key}: four locales, translated`, () => {
    for (const lang of ['ru', 'uz', 'uz-Cyrl']) assert.notEqual(dictionaries[lang][key], dictionaries.en[key]);
  });

/* Exercise the real component's state machine with deterministic hooks/API/timers.
   No provider request or browser mutation occurs. */
function recoveryHarness(readOutcome) {
  let stateCursor = 0, refCursor = 0, effectCursor = 0;
  const values = [], refs = [], effects = [], pendingEffects = [], timers = new Map(), requests = [];
  let timerId = 0, reloads = 0;
  const hookReact = { ...React,
    useState(initial) { const index = stateCursor++; if (!(index in values)) values[index] = typeof initial === 'function' ? initial() : initial; return [values[index], next => { values[index] = typeof next === 'function' ? next(values[index]) : next; }]; },
    useRef(initial) { const index = refCursor++; return refs[index] ??= { current: initial }; },
    useCallback(fn) { return fn; },
    useEffect(fn, deps) { const index = effectCursor++; const prior = effects[index]; if (!prior || deps.some((dep, at) => !Object.is(dep, prior.deps[at]))) { prior?.cleanup?.(); effects[index] = { deps }; pendingEffects.push(() => { effects[index].cleanup = fn(); }); } },
  };
  const local = createLoader({ react: hookReact, '@/lib/i18n': i18nOverride({ lang: 'en' }), '@/lib/api': {
    async apiFetch(url, options) { const method = options?.method ?? 'GET'; requests.push(method); if (method === 'POST') throw new Error('synthetic response loss'); const value = typeof readOutcome === 'function' ? readOutcome() : readOutcome; if (value instanceof Error) throw value; return { ok: true, json: async () => value }; },
  } }, { crypto: { randomUUID: () => 'synthetic-key' }, window: { location: { reload() { reloads++; } } },
    setTimeout(fn) { const id = ++timerId; timers.set(id, fn); return id; }, clearTimeout(id) { timers.delete(id); },
  });
  const { PlanSentenceAttestation: Component } = local.load('src/components/uz/plan-sentence-attestation.tsx');
  const props = { jobId: 'job-1', revision: 'a'.repeat(64), language: 'ru', languageName: 'Russian', enabled: true,
    sentences: [{ path: 'phases.0.goal', en: 'Synthetic source.', text: 'Synthetic translation.', problem: 'semantic_fidelity_not_verified' }] };
  const renderTree = () => { stateCursor = refCursor = effectCursor = 0; const tree = Component(props); while (pendingEffects.length) pendingEffects.shift()(); return tree; };
  const nodes = node => !node || typeof node !== 'object' ? [] : [node, ...React.Children.toArray(node.props?.children).flatMap(nodes)];
  return { render: renderTree, find: (tree, attr) => nodes(tree).find(node => Object.hasOwn(node.props ?? {}, attr)), requests,
    async settle() { await new Promise(resolve => setImmediate(resolve)); }, async tick() { const queued = [...timers.values()]; timers.clear(); for (const fn of queued) await fn(); await new Promise(resolve => setImmediate(resolve)); }, get reloads() { return reloads; } };
}
const operation = status => ({ operation_id: 'synthetic-operation', job_id: 'job-1', master_revision: 'a'.repeat(64), status,
  calls_recorded: 0, max_calls: 1, deadline_at: '2026-10-17T00:00:00Z', cost_usd: null, cost_is_partial: true });
(async () => {
  await checkAsync('unknown admission blocks resubmission and recovers an accepted check by GET only', async () => {
    let outcome = operation('queued'); const h = recoveryHarness(() => outcome); let tree = h.render();
    h.find(tree, 'data-plan-attestation-submit').props.onClick(); await h.settle(); tree = h.render();
    assert.equal(h.find(tree, 'data-plan-attestation-submit').props.disabled, true);
    const recover = h.find(tree, 'data-plan-attestation-check-status'); assert.ok(recover, 'read-only status recovery exists'); recover.props.onClick(); h.render(); await h.tick(); tree = h.render();
    assert.deepEqual(h.requests, ['POST', 'GET']); assert.equal(h.find(tree, 'data-plan-attestation-state').props['data-plan-attestation-state'], 'checking');
    outcome = operation('succeeded'); await h.tick(); h.render(); assert.equal(h.reloads, 1); assert.equal(h.requests.filter(method => method === 'POST').length, 1);
  });
  await checkAsync('a confirmed absent operation permits a new submission after authoritative read', async () => {
    const h = recoveryHarness(null); let tree = h.render(); h.find(tree, 'data-plan-attestation-submit').props.onClick(); await h.settle(); tree = h.render();
    const recover = h.find(tree, 'data-plan-attestation-check-status'); assert.ok(recover); recover.props.onClick(); h.render(); await h.tick(); tree = h.render();
    assert.deepEqual(h.requests, ['POST', 'GET']); assert.equal(h.find(tree, 'data-plan-attestation-submit').props.disabled, false);
  });
  await checkAsync('a failed status read stays read-only until another GET resolves it', async () => {
    let outcome = new Error('synthetic read failure'); const h = recoveryHarness(() => outcome); let tree = h.render();
    h.find(tree, 'data-plan-attestation-submit').props.onClick(); await h.settle(); tree = h.render(); h.find(tree, 'data-plan-attestation-check-status').props.onClick(); h.render(); await h.tick(); tree = h.render();
    assert.equal(h.find(tree, 'data-plan-attestation-submit').props.disabled, true); assert.ok(h.find(tree, 'data-plan-attestation-check-status'));
    outcome = operation('failed'); h.find(tree, 'data-plan-attestation-check-status').props.onClick(); h.render(); await h.tick(); tree = h.render();
    assert.deepEqual(h.requests, ['POST', 'GET', 'GET']); assert.equal(h.find(tree, 'data-plan-attestation-submit').props.disabled, false);
  });
  finish();
})().catch(error => { console.error(error); process.exitCode = 1; });
