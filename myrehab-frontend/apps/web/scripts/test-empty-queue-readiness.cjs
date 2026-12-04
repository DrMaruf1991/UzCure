/* Actual gate and workspace: empty decisions never assert overall readiness. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner, root } = require('./support/tsx-harness.cjs');
const state = { lang: 'en', job: null };
let hook = 0, workspace;
const button = props => React.createElement('button', Object.fromEntries(Object.entries(props).filter(([k]) => !['children', 'size', 'variant'].includes(k))), props.children);
const session = { role: 'doctor', readOnly: false, userId: 7, clinicSlug: 'fixture', displayName: 'Fixture reviewer' };
const loader = createLoader({
  react: { ...React, useState: initial => { const index = hook++; return React.useState(index === 0 ? 'ready' : index === 2 ? state.job : initial); } },
  '@/lib/i18n': i18nOverride(state),
  '@/components/uz/session': { useSession: () => session, useOptionalSession: () => session },
  '@/lib/use-job-poll': { useJobPoll: () => ({ job: null }) },
  '@/lib/use-plan-revision-readback': { usePlanRevisionReadback: () => ({ pending: false, state: 'idle', retry() {}, begin() {} }) },
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams('job_id=fixture-test-job') },
  'next/dynamic': { __esModule: true, default: () => props => { workspace = props; return React.createElement(loader.load('src/components/uz/plan-workspace.tsx').PlanWorkspace, props); } },
  'next/link': { __esModule: true, default: props => React.createElement('a', { href: props.href }, props.children) },
  '@/components/uz/align': real => ({ ...real, FancyButton: button, RiIcon: () => null }),
  '@/components/uz/primitives': real => ({ ...real, Button: button }),
}, { window: { location: { hash: '#overview', pathname: '/', search: '', reload() {} }, matchMedia: () => ({ matches: false }) } });
const { DoctorPlanReviewGate } = loader.load('src/components/doctor-plan-review-gate.tsx');
const { check, finish } = runner('empty review queue and independent readiness');
const fixture = name => JSON.parse(fs.readFileSync(path.join(root, 'contracts/plan-review/1.2.0/fixtures/jobs', name + '.json'), 'utf8'));
const expected = { en: 'No review decisions are pending.', ru: 'Нет вопросов, ожидающих решения.', uz: 'Qaror kutilayotgan savollar yoʻq.', 'uz-Cyrl': 'Қарор кутилаётган саволлар йўқ.' };
for (const lang of Object.keys(expected)) {
  state.lang = lang;
  for (const held of [true, false]) check(`${lang}: empty queue describes decisions while server readiness=${!held}`, () => {
    const job = fixture('approvable');
    job.review.decision_queue = [];
    job.review.counts = { ...job.review.counts, total: 0, blocking: 0 };
    if (held) { job.outcome = 'draft_incomplete'; job.review.readiness = fixture('presentation_not_ready_ru').review.readiness; }
    job.result.__meta.presentation = { contract_version: 'clinical_master/1', scope: 'plan_body', master_revision: 'a'.repeat(64), presentation_revision: 'b'.repeat(64), requested_language: 'en', displayed_language: 'en', requested_state: 'READY', view_state: 'READY', requested_view_language: 'en', authority: 'generated', editable: true, available_languages: ['en'], refresh: { eligible: false, reason: 'GENERATED_MASTER' } };
    state.job = job; hook = 0; workspace = undefined;
    const html = renderToStaticMarkup(React.createElement(DoctorPlanReviewGate));
    const summary = html.match(/data-plan-attention-count="0"[^>]*>([^<]*)/)?.[1];
    const copy = loader.load('src/lib/plan-workstation-copy.ts').PLAN_WORKSTATION_COPY[lang];
    assert.equal(summary, copy.reviewSummary.replace('{decided}', String(job.review.counts.decided)).replace('{total}', '0').replace('{notes}', String(job.review.counts.notes)));
    const approve = html.match(/<button\b[^>]*data-bar-action="approve"[^>]*>/)?.[0];
    assert.ok(approve);
    assert.equal(/disabled/.test(approve), held);
    assert.equal(workspace.canEdit, true);
    if (held) assert.match(html, /data-presentation-refresh-held=/);
  });
}
finish();
