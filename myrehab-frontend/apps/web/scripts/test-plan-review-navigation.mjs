import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import * as navigation from '../src/lib/plan-review-navigation.ts';
const { primaryPlanSection, primaryPlanSections, sectionAtReadingLine } = navigation;

const document = ['overview', 'context', 'goals', 'phases', 'meds', 'interactions', 'assessments', 'diet', 'safety', 'findings', 'claims', 'references', 'history'];
assert.deepEqual(primaryPlanSections(document), ['overview', 'phases', 'meds', 'safety', 'findings', 'claims']);
assert.equal(primaryPlanSection('context'), 'overview');
assert.equal(primaryPlanSection('interactions'), 'meds');
assert.deepEqual(primaryPlanSections(['overview', 'interactions', 'references']), ['overview', 'meds', 'claims']);
/* The Evidence link targets the evidence reading group; following it opens the per-statement evidence. */
assert.equal(primaryPlanSection('plan-evidence-section'), 'claims', 'the Evidence link opens the evidence it names');

/* UI-R1 (staging 2026-10-11, stroke: 30 queue tasks drawn beside 40 rows of a
   client-built findings list, with radios of their own). The client grouping
   of findings was a second implementation of the server's decision_queue; it
   pinned the duplicate list and is deleted. Guard: it must not return. */
assert.equal(navigation.groupReviewFindings, undefined, 'findings are grouped by the server (decision_queue), never by the client');
assert.equal(navigation.uniqueFindingLocations, undefined, 'no second findings list to deduplicate');

/* WHICH SECTION IS BEING READ (scroll spy). Geometry measured LIVE on preview
   (plan 5eebc013, 1440x1000, 2026-10-09). Navigation order is overview,
   phases, meds, safety, findings, claims; the review sections are rendered
   ABOVE the prescription. Reading line at 0.4 of the pane = 396 px. */
const NAV = ['overview', 'phases', 'meds', 'safety', 'findings', 'claims'];
const at = (tops) => NAV[sectionAtReadingLine(tops, 396)];
// All open, "Phases and exercises" clicked: phases at the top; the review sections far above.
assert.equal(at([-3524, 200, 4186, -25059, -23265, -18243]), 'phases', 'the section at the reading line, not the last id above it');
// All open, "Medications" clicked.
assert.equal(at([-7510, -3786, 200, -29045, -27251, -22229]), 'meds');
// All open, "Plan overview" clicked.
assert.equal(at([200, 3924, 7910, -21335, -19541, -14519]), 'overview');
// Review layer closed (its sections not rendered, stale boxes), "Medications" clicked.
assert.equal(at([-3843, -3786, 200, null, null, null]), 'meds', 'a section inside a closed disclosure is never current');
// Even when the stale box of an unrendered section sits above the line.
assert.equal(at([-3843, -3786, 200, -663, null, null].map((top, index) => (index >= 3 ? null : top))), 'meds');
// Fresh load: nothing has passed the line yet -> the nearest to the top.
assert.equal(at([805, 862, 4848, null, null, null]), 'overview');
// Nothing rendered -> the first.
assert.equal(sectionAtReadingLine([null, null], 396), 0);
// Reading the review layer itself (safety open above the prescription).
assert.equal(at([25521, 29245, 33231, 200, 1994, 7016]), 'safety');

/* RECURRENCE GUARD: the spy decides with sectionAtReadingLine, never by the
   order of its id list. */
const spy = readFileSync(new URL('../src/components/uz/plan-review-parts.tsx', import.meta.url), 'utf8');
const hook = spy.slice(spy.indexOf('export function useScrollSpy'), spy.indexOf('/* ------------------------------------------------------------- section --'));
assert.ok(hook.includes('sectionAtReadingLine('), 'useScrollSpy must decide with sectionAtReadingLine');
assert.ok(!/forEach\(\(node, index\) => \{\s*if \(node\.getBoundingClientRect\(\)\.top <= line\) current = index;/.test(hook), 'useScrollSpy must not pick the last id in list order');
assert.ok(hook.includes('isRendered('), 'useScrollSpy must exclude unrendered sections');

console.log('Plan navigation, no client finding grouping and reading-line section: passed.');
