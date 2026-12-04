/* THE PANEL HOLDS THE DECISIONS, NOTHING ELSE (UI-R9, plan-review/1.2.0,
   engine a38225d). Staging stroke bdd24020 listed 30 review rows, 22 blocking,
   7 of them per-exercise video questions; the engine now serves
   decision_queue = decisions only and every other record in review.notes.
   On the four stored staging jobs read through a38225d
   (e2e/fixtures/release-b-2026-10-11) the screen:
   - counts and lists only the server's decisions (head count, Doctor
     attention, the panel): one each, the acute review;
   - draws panel rows == decision_queue length, zero media rows, zero
     editable or record rows;
   - draws the record notes as ONE collapsed "Evidence notes (n)" line, with
     no control inside;
   - marks each editable note on its exercise row or phase (never a row).
   Fails on e1498120 (the 1.1.0 panel listed every gate). Four languages.
   Run: node scripts/test-review-gates.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner, root } = require('./support/tsx-harness.cjs');
const { check, finish } = runner('the panel holds the decisions; notes are read or marked in place');
const location = { hash: '#overview', pathname: '/', search: '' };
const state = { lang: 'en' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location, matchMedia: () => ({ matches: false }) } });
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const folder = path.join(root, 'e2e/fixtures/release-b-2026-10-11');
const render = (job, tab) => { location.hash = `#${tab}`; return renderToStaticMarkup(React.createElement(PlanWorkspace, { result: job.result, review: job.review, jobId: job.job_id, revision: job.edit_count, canEdit: true, lifecycleStatus: job.status, documentLangCode: 'en', patientId: job.patient_id })); };

for (const name of ['hip', 'tka', 'stroke', 'ards']) {
  /* The stored plan read in English (LANG-2: hip, tka and stroke were requested
     in uz, ru and uz-Cyrl and are not ready there, so their own read has no
     body; the English read is the one the server serves on an explicit
     ?presentation_language=en). These checks are about the review panel. */
  const job = JSON.parse(fs.readFileSync(path.join(folder, `${name}.json`), 'utf8'));
  Object.assign(job.result.__meta.presentation, { requested_language: 'en', requested_view_language: 'en', displayed_language: 'en', requested_state: 'READY', view_state: 'READY', fallback: null, not_ready: null });
  const safety = job.review.decision_queue.filter((task) => task.gate === 'safety_decision');
  for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
    state.lang = lang;
    check(`${name} ${lang}: exactly the server's safety decisions are blocking on the first screen`, () => {
      assert.equal(job.review.counts.by_gate.safety_decision, 1, 'the release reprojection: one safety decision');
      assert.deepEqual(safety.map((task) => task.kind), ['acute_review']);
      const overview = render(job, 'overview');
      /* The one decision is counted once, in Doctor attention (no head link, no tab badge). */
      assert.doesNotMatch(overview, /data-plan-review-count=|data-plan-tab-count=/);
      assert.match(overview, /data-plan-attention-count="1"/);
      assert.equal((overview.match(/data-plan-safety-bar=""/g) ?? []).length, 1);
      assert.deepEqual([...overview.matchAll(/data-review-task="([^"]*)"/g)].map((m) => m[1]), job.review.decision_queue.map((task) => task.id));
    });
    check(`${name} ${lang}: panel rows == decisions; no media, editable or record row; records in one collapsed line`, () => {
      const review = render(job, 'review');
      const panel = review.slice(review.indexOf('id="plan-review-queue"'));
      const rows = [...panel.matchAll(/data-review-task="([^"]*)"/g)].map((m) => m[1]);
      assert.deepEqual(rows, job.review.decision_queue.map((task) => task.id), 'panel rows are exactly the decisions');
      assert.doesNotMatch(panel, /data-review-media-group|data-media-accept-without|data-review-task-kind="media"/, 'no media rows');
      for (const note of job.review.notes) assert.ok(!rows.includes(note.id), `${note.id}: a note is never a row`);
      const records = job.review.notes.filter((note) => note.gate === 'record');
      const collapsed = [...panel.matchAll(/<details[^>]*data-review-notes="(\d+)"/g)];
      assert.equal(collapsed.length, records.length ? 1 : 0, 'records sit in ONE collapsed element');
      if (records.length) {
        const body = panel.split('data-review-notes=')[1].split('</details>')[0];
        assert.doesNotMatch(body.split('</summary>')[1], /<(?:button|input|textarea|select|a)\b/, 'a note line has no control');
        assert.ok(Number(collapsed[0][1]) <= records.length + job.review.notes.length);
      }
      assert.doesNotMatch(panel, /data-review-gate-count|data-review-gate-decided/, 'no gate counts, no "decided x of y"');
    });
    check(`${name} ${lang}: each editable note is marked at its place in the plan`, () => {
      const rehab = render(job, 'rehab');
      /* The Rehabilitation tab mounts the phase in view; every row it draws
         that an editable note names carries the marker. */
      let marked = 0;
      for (const note of job.review.notes.filter((item) => item.gate === 'editable_field' && item.kind === 'finding_group')) {
        for (const target of note.targets.filter((path) => /^phases\.\d+\.exercises\.\d+$/.test(path) && rehab.includes(`data-exercise-path="${path}"`))) {
          const row = rehab.split(`data-exercise-path="${target}"`)[1]?.split('data-exercise-path=')[0] ?? '';
          assert.ok(row.includes('data-plan-field-marker="note"'), `${note.id} at ${target}`);
          marked++;
        }
      }
      assert.equal((rehab.match(/data-plan-field-marker="note"/g) || []).length >= marked, true);
      /* A missing video is never a question: no row offers "accept without video". */
      assert.doesNotMatch(rehab, /data-media-accept-without|data-media-answer-pending/);
    });
  }
}
finish();
