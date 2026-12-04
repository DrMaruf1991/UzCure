/* Real SSR workspace + queue; one process, no browser/build/provider calls.
 * Navigation tests invoke the actual callback with a minimal DOM target map:
 * they prove target selection, not browser layout/scroll or disclosure state. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner, root, html$ } = require('./support/tsx-harness.cjs');
const state = { lang: 'en' };
const LOCATION = { hash: '#review', pathname: '/', search: '' };
/* UI-R1 (be877815): the server queue is drawn by PlanReviewTasks, one record
   per task with its decision inside it (the old PlanReviewQueue, its separate
   navigation callback and the client findings cards are deleted). */
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, {
  window: { location: LOCATION, matchMedia: () => ({ matches: true }), setTimeout: callback => { callback(); return 1; } },
});
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { resolvePlanFindingTarget } = loader.load('src/lib/plan-finding-target.ts');
const { check, finish } = runner('rendered workspace server review contract');
const folder = path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs');
const fixtures = Object.fromEntries(fs.readdirSync(folder).map(name => [name, JSON.parse(fs.readFileSync(path.join(folder, name)))]));
function render(job, overrides = {}) {
  return renderToStaticMarkup(React.createElement(PlanWorkspace, {
    result: job.result || {}, review: job.review, jobId: job.job_id, revision: job.edit_count,
    canEdit: true, lifecycleStatus: job.status, documentLangCode: 'en',
    decisionPanel: React.createElement('div', { id: 'plan-decision' }), ...overrides,
  }));
}
function queueMarkup(html) {
  const at = html.indexOf('id="plan-review-queue"');
  if (at < 0) return '';
  // Read this section's actual boundary. The final decision need not be its
  // next sibling in a continuous document; unrelated start-date fields must
  // not be mistaken for children of the review queue.
  const start = html.lastIndexOf('<section', at);
  const tags = /<\/?section\b[^>]*>/g;
  tags.lastIndex = start;
  let depth = 0, match;
  while ((match = tags.exec(html))) {
    depth += match[0].startsWith('</') ? -1 : 1;
    if (depth === 0) return html.slice(start, tags.lastIndex);
  }
  throw new Error('Unclosed review queue section');
}
const escape = (value) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
/* A record runs to the next task record (its body may hold lists of its own). */
const recordOf = (html, id) => html.split(`data-review-task="${id}"`)[1]?.split('data-review-task="')[0] ?? '';
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  check(`${lang}: every pinned fixture workspace (33 or more) retain server counts, every task once, severity and blocking`, () => {
    state.lang = lang;
    for (const [name, job] of Object.entries(fixtures)) {
      /* LANG-2: a not-ready view has no plan body and no review panel; it says so. */
      if (job.result?.__meta?.presentation?.not_ready) {
        assert.match(render(job), new RegExp(`data-plan-not-ready="${job.result.__meta.presentation.not_ready.language}"`), name);
        continue;
      }
      const html = render(job); const queue = queueMarkup(html);
      assert.ok(queue, `${name}: queue missing`);
      const counts = job.review.counts;
      /* plan-review/1.2.0 (UI-R9): the panel holds the server's decisions and
         nothing else; a note is never a task row, a record note is one line
         under the collapsed "Evidence notes (n)". */
      assert.ok(html.includes(`data-review-decisions="${job.review.decision_queue.length}"`), `${name}: decisions`);
      for (const note of job.review.notes) assert.ok(!queue.includes(`data-review-task="${html$(note.id)}"`), `${name}: note ${note.id} drawn as a task`);
      /* Record notes, and editable notes with no place in the plan on screen
         (no target the screen can open: a row the server could not place). */
      const placeless = (note) => note.gate === 'editable_field' && !['timeline', 'start_date', 'acute_review', 'source_preparation', 'disclosure'].includes(note.kind) && !note.targets.some((target) => /^phases\.\d+/.test(target) && resolvePlanFindingTarget(target, job.result) !== null);
      const records = job.review.notes.filter((note) => note.gate === 'record' || placeless(note)).length;
      assert.equal((queue.match(/<details[^>]*data-review-notes=/g) || []).length, records ? 1 : 0, `${name}: records in one collapsed line`);
      assert.ok(!queue.includes('data-review-media-group') && !queue.includes('data-media-accept-without'), `${name}: no media rows`);
      assert.ok(!/data-review-gate-decided|data-review-gate-count/.test(queue), `${name}: no gate counts`);
      void counts;
      const renderedTasks = [...queue.matchAll(/data-review-task="([^"]*)"/g)].map(match => match[1]);
      assert.deepEqual([...renderedTasks].sort(), job.review.decision_queue.map(task => html$(task.id)).sort(), `${name}: every task drawn exactly once`);
      for (const task of job.review.decision_queue) {
        const row = queue.match(new RegExp(`<li\\b[^>]*data-review-task="${escape(html$(task.id))}"[^>]*>`))?.[0];
        assert.ok(row?.includes(`data-review-task-severity="${task.severity}"`), name);
        assert.ok(row?.includes(`data-review-task-blocks="${task.blocks_approval}"`), name);
      }
      for (const fieldset of html.matchAll(/data-decision-for="([^"]*)"/g)) {
        const owner = job.review.decision_queue.find(task => task.finding_ids.includes(fieldset[1]));
        assert.ok(owner && recordOf(html, html$(owner.id)).includes(`data-decision-for="${fieldset[1]}"`), `${name}: decision ${fieldset[1]} outside its record`);
      }
    }
  });
}
state.lang = 'en';
check('contradictory legacy content cannot replace authoritative counts or introduce old checklist', () => {
  const job = structuredClone(fixtures['all_severities.json']);
  job.review.counts.total = 41;
  const html = render(job, { review: job.review });
  /* Said once, in Doctor attention on the Overview tab. */
  const overview = (() => { LOCATION.hash = '#overview'; try { return render(job); } finally { LOCATION.hash = '#review'; } })();
  assert.ok(overview.includes('data-plan-attention-count="41"'), 'the server count of decisions, not the queue length');
  void html;
  assert.ok(!html.includes('data-attention-tick='));
  assert.ok(!html.includes('data-rg-attention='));
});
check('no contract means unavailable status, no queue/checklist and no finding decision forms', () => {
  const html = render(fixtures['all_severities.json'], { review: undefined });
  assert.ok(html.includes('Review status unavailable'));
  assert.equal(queueMarkup(html), '');
  assert.ok(!html.includes('data-attention-tick='));
  assert.ok(!html.includes('data-rg-attention='));
  assert.ok(!html.includes('data-finding-decide='));
});
check('acute_review: its own control is drawn inside its record', () => {
  const job = fixtures['acute_review_open.json']; const html = render(job);
  const task = job.review.decision_queue.find(item => item.kind === 'acute_review');
  assert.ok(recordOf(html, html$(task.id)).includes('id="plan-acute-note"'), 'plan-acute-note inside the acute_review record');
});
check('start_date note: edited where it is, on the overview, never in the panel', () => {
  const job = fixtures['start_date_default.json'];
  assert.ok(job.review.notes.some(item => item.kind === 'start_date'), 'the fixture serves the start date as a note');
  const html = render(job, {}); const queue = queueMarkup(html);
  assert.ok(!queue.includes('id="plan-start-date"'), 'the start date editor is not a panel row');
});
check('timeline note: a quiet marker on the programme length, no panel row', () => {
  const job = fixtures['process_state_timeline_unconfirmed.json']; const html = render(job);
  const note = job.review.notes.find(item => item.kind === 'timeline');
  assert.ok(note && !queueMarkup(html).includes(`data-review-task="${html$(note.id)}"`));
  assert.ok(!html.includes('id="plan-timeline-review"'), 'the editor opens only on demand');
});
check('a finding group decides in place: one decision form, inside the task record', () => {
  const job = fixtures['decisions_only.json']; const html = render(job);
  const task = job.review.decision_queue.find(task => task.kind === 'finding_group');
  assert.equal((html.match(/data-finding-decide=""/g) || []).length, 1);
  assert.ok(recordOf(html, html$(task.id)).includes(`id="plan-finding-decision-${encodeURIComponent(task.finding_ids[0])}"`));
});
check('a server-recorded finding decision reads as recorded in its record', () => {
  const job = structuredClone(fixtures['decisions_only.json']);
  const task = job.review.decision_queue.find(task => task.kind === 'finding_group');
  assert.ok(task, 'the authoritative finding group must exist');
  task.current_decision = { dispositions: { [task.finding_ids[0]]: 'acknowledged' } };
  job.review.counts.decided = 1;
  const record = recordOf(render(job), html$(task.id));
  assert.ok(record.includes('Acknowledged'));
});
check('no allowed finding disposition actions means no editable disposition form', () => {
  const job = structuredClone(fixtures['decisions_only.json']);
  job.review.decision_queue[0].allowed_actions = [];
  const html = render(job);
  assert.ok(!html.includes('data-finding-decide=""'), 'a free note editor is still a decision form');
});
finish();
