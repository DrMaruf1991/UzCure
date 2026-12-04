/* THE PROGRESS SCREEN SHOWS THE SERVER'S GENERATION DEADLINE, HONESTLY.

   THE DEFECT THIS GUARDS (independent audit OBS-01, 2026-10-09). The job read
   carries generation_deadline_at, persisted at submission and never moved by a
   claim or a retry (rec-engine api/schemas.py, infrastructure/job_deadline.py),
   and server_time, the server's clock at the read. The progress screen showed
   only an elapsed clock.

   Asserts, against the real modules:
   - remaining time = the persisted deadline minus the SERVER's clock (the
     server_time anchor), so a wrong client clock, a delayed response or a
     reconnect cannot restart or stretch it, and a later read of the same job
     shows the same deadline;
   - with no server clock, only the deadline itself is shown (no countdown
     from the client clock alone);
   - past the deadline it says so and waits for the server's outcome; a run
     that ended shows no countdown; an absent value shows nothing; a malformed
     or zone-less value is said to be unreadable;
   - the rendered line, in en, ru, uz and uz-Cyrl, carries the time, says the
     limit is no promise of a plan, never reads as ready, and marks an
     unconfirmed reading;
   - the progress screen renders it from job.generation_deadline_at.
   Run: node scripts/test-generation-deadline.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
/* The page's monotonic clock (performance.now) is what the countdown runs on. */
const loader = createLoader({ '@/lib/i18n': i18nOverride(state) }, { performance });
const { check, finish } = runner('the generation deadline is the server one, shown honestly');
let deadlineModule = {};
let componentModule = {};
try { deadlineModule = loader.load('src/lib/generation-deadline.ts'); } catch (error) { deadlineModule = { loadError: error.message }; }
try { componentModule = loader.load('src/components/uz/generation-deadline.tsx'); } catch (error) { componentModule = { loadError: error.message }; }
const { generationDeadlineState } = deadlineModule;
const { GenerationDeadline } = componentModule;

const DEADLINE = '2026-10-09T08:04:00+00:00';
const SERVER_READ = '2026-10-09T08:01:30.250000+00:00';
/* monotonicMs: performance.now() when the request that carried the stamp was SENT (OBS-01). */
const at = (iso, monotonicMs) => ({ serverMs: Date.parse(iso), monotonicMs });
const job = (extra = {}) => ({ status: 'running', generation_deadline_at: DEADLINE, created_at: '2026-10-09T08:00:00+00:00', ...extra });

check('the deadline module exists', () => assert.equal(typeof generationDeadlineState, 'function', deadlineModule.loadError));
check('remaining = persisted deadline - server clock, whatever the monotonic origin is', () => {
  const local = 1_000;
  const view = generationDeadlineState(job(), at(SERVER_READ, local), local, { running: true, confirmed: true });
  assert.equal(view.kind, 'remaining');
  assert.equal(view.seconds, 150);
  assert.equal(view.deadline, DEADLINE);
  const skewed = Date.parse('2030-01-01T00:00:00Z');
  assert.equal(generationDeadlineState(job(), at(SERVER_READ, skewed), skewed, { running: true, confirmed: true }).seconds, 150, 'the monotonic origin changed it');
  assert.equal(generationDeadlineState(job(), at(SERVER_READ, local), local + 10_000, { running: true, confirmed: true }).seconds, 140, 'it counts down between reads');
});
check('a reconnect or a delayed response shows the same deadline and never restarts it', () => {
  const first = generationDeadlineState(job(), at(SERVER_READ, 5_000), 5_000, { running: true, confirmed: true });
  /* The page is reloaded a minute later: a new anchor, a new local clock, a later created_at copy. */
  const again = generationDeadlineState(job({ created_at: '2026-10-09T08:02:00+00:00' }), at('2026-10-09T08:02:30.250000+00:00', 900), 900, { running: true, confirmed: true });
  assert.equal(again.deadline, first.deadline);
  assert.equal(first.seconds - again.seconds, 60);
  /* A response that took 20 s to arrive: the stamp is anchored to the moment
     the request was SENT (0), so at its arrival (20 s later) 20 s have passed
     by the server's clock too. It shows 130 s, never the 150 s it showed when
     the stamp was paired with the arrival time (independent audit OBS-01). */
  const late = generationDeadlineState(job(), at(SERVER_READ, 0), 20_000, { running: true, confirmed: true });
  assert.equal(late.seconds, 130);
  /* No monotonic clock: nothing is counted, the deadline is stated. */
  assert.equal(generationDeadlineState(job(), at(SERVER_READ, 0), Number.NaN, { running: true, confirmed: true }).kind, 'unanchored');
});
check('without a server clock only the deadline is shown, never a client countdown', () => {
  const view = generationDeadlineState(job(), null, Date.now(), { running: true, confirmed: true });
  assert.equal(view.kind, 'unanchored');
  assert.equal(view.deadline, DEADLINE);
  assert.equal(view.seconds, undefined);
});
check('past the deadline it says so, waiting for the server, never success', () => {
  const view = generationDeadlineState(job(), at('2026-10-09T08:04:00.500000+00:00', 0), 0, { running: true, confirmed: true });
  assert.equal(view.kind, 'passed');
});
check('a run that ended shows no countdown; an absent value shows nothing', () => {
  assert.equal(generationDeadlineState(job({ status: 'failed' }), at(SERVER_READ, 0), 0, { running: false, confirmed: true }).kind, 'settled');
  assert.equal(generationDeadlineState(job({ generation_deadline_at: null }), at(SERVER_READ, 0), 0, { running: true, confirmed: true }).kind, 'absent');
  assert.equal(generationDeadlineState(job({ generation_deadline_at: undefined }), at(SERVER_READ, 0), 0, { running: true, confirmed: true }).kind, 'absent');
});
check('a malformed or zone-less deadline is unreadable, never guessed', () => {
  for (const value of ['not-a-date', '2026-10-09T08:04:00', '2026-13-40T08:04:00Z', 1760000000, {}]) {
    assert.equal(generationDeadlineState(job({ generation_deadline_at: value }), at(SERVER_READ, 0), 0, { running: true, confirmed: true }).kind, 'unreadable', JSON.stringify(value));
  }
});
check('an unconfirmed reading is marked as such', () => {
  assert.equal(generationDeadlineState(job(), at(SERVER_READ, 0), 0, { running: true, confirmed: false }).confirmed, false);
});

const render = (lang, props) => { state.lang = lang; return renderToStaticMarkup(React.createElement(GenerationDeadline, props)); };
for (const lang of Object.keys(dictionaries)) {
  const d = dictionaries[lang];
  check(`${lang}: the line carries the remaining time and says it is no promise of a plan`, () => {
    assert.equal(typeof GenerationDeadline, 'function', componentModule.loadError);
    const html = render(lang, { deadlineAt: DEADLINE, running: true, confirmed: true, anchor: { serverMs: Date.parse(DEADLINE) - 150_000, monotonicMs: performance.now() } });
    assert.match(html, /data-generation-deadline="remaining"/);
    assert.match(html, /2:(29|30)/);
    assert.ok(html.includes(html$(d['prog.deadline.note'])), 'the no-promise note is missing');
    assert.ok(!html.includes(html$(d['prog.state.planReady'])));
  });
  check(`${lang}: past the deadline it says so; unconfirmed and unanchored are marked`, () => {
    const passed = render(lang, { deadlineAt: DEADLINE, running: true, confirmed: false, anchor: { serverMs: Date.parse(DEADLINE) + 1_000, monotonicMs: performance.now() } });
    assert.match(passed, /data-generation-deadline="passed"/);
    assert.ok(passed.includes(html$(d['prog.deadline.passed'])));
    assert.ok(passed.includes(html$(d['prog.deadline.unconfirmed'])));
    assert.ok(!passed.includes(html$(d['prog.state.planReady'])));
    const unanchored = render(lang, { deadlineAt: DEADLINE, running: true, confirmed: true, anchor: null });
    assert.match(unanchored, /data-generation-deadline="unanchored"/);
    const until = d['prog.deadline.until'];
    assert.ok(until && until.includes('{time}'));
    assert.ok(unanchored.includes(html$(until.split('{time}')[0].trim())));
  });
  check(`${lang}: an unreadable deadline is said; an ended run and an absent value render nothing`, () => {
    assert.ok(render(lang, { deadlineAt: 'not-a-date', running: true, confirmed: true, anchor: null }).includes(html$(d['prog.deadline.unreadable'])));
    assert.equal(render(lang, { deadlineAt: DEADLINE, running: false, confirmed: true, anchor: null }), '');
    assert.equal(render(lang, { deadlineAt: null, running: true, confirmed: true, anchor: null }), '');
  });
}
check('the progress screen renders the server deadline with the server anchor', () => {
  const source = fs.readFileSync(path.join(__dirname, '../src/components/uz/plan-generation-progress.tsx'), 'utf8');
  assert.match(source, /<GenerationDeadline[^>]*deadlineAt=\{job\.generation_deadline_at\}/);
  assert.match(source, /<GenerationDeadline[^>]*anchor=\{anchor\}/);
  const contract = fs.readFileSync(path.join(__dirname, '../src/lib/job-contract.ts'), 'utf8');
  assert.match(contract, /generation_deadline_at\?: string \| null;/);
});
finish();
