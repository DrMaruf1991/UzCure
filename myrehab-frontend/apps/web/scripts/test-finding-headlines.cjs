/* FE-HDR (FIX-LEDGER follow-up): the plan screen heads each verification
   finding with `finding.<CODE>` (plan-workspace.tsx verificationFindings) and
   falls back to the generic "Verification recorded a finding" when the key is
   missing. Codes the v2 engine raises had no key, so the doctor read the
   generic headline over the backend's detail. Each code now has its own
   headline in four languages, and the real screen renders it.
   Run: node scripts/test-finding-headlines.cjs */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, dictionaries, html$, root, runner } = require('./support/tsx-harness.cjs');

const state = { lang: 'en' };
/* The plan screen opens the tab its address names (#overview, #rehab, #safety, #meds, #review). */
const PLAN_LOCATION = { hash: '#review', pathname: '/', search: '' };
const loader = createLoader({
  '@/lib/i18n': i18nOverride(state),
  'next/navigation': { useRouter: () => ({ push() {}, replace() {}, refresh() {} }), useSearchParams: () => new URLSearchParams(), usePathname: () => '/' },
}, { window: { location: PLAN_LOCATION, matchMedia: () => ({ matches: false }) } });
const fixtures = loader.load('e2e/fixtures/rehab-generation.ts');
const { PlanWorkspace } = loader.load('src/components/uz/plan-workspace.tsx');
const { check, finish } = runner('every finding code the engine raises has its own headline');

/* The six the FIX-LEDGER names (new in the v2 engine) and three that were
   already missing. */
const CODES = [
  'REQUIRED_EVIDENCE_COVERAGE_GAP', 'REQUIRED_EVIDENCE_NOT_SEARCHED', 'UNRESOLVED_INTAKE_COVERAGE',
  'EXERCISE_DOSE_AWAITING_DOCTOR', 'AI_EXERCISE_REGISTRY_REVIEW', 'VERIFICATION_DISSENT',
  'ACUTE_RISK_UNRESOLVED', 'SOURCE_QUOTE_MISMATCH', 'SOURCE_PREPARATION_REDACTION',
];

/* The engine still raises each of them, so the list is not a list of retired
   codes: every one is named in the v2 engine's plan_generation source. Read
   when that checkout sits beside this one. */
const ENGINE = path.resolve(root, '../../../rehab-generation-engine-v2/app/features/plan_generation');
if (fs.existsSync(ENGINE)) {
  const sources = [];
  const walk = (dir) => { for (const entry of fs.readdirSync(dir, { withFileTypes: true })) { const full = path.join(dir, entry.name); if (entry.isDirectory()) walk(full); else if (entry.name.endsWith('.py')) sources.push(fs.readFileSync(full, 'utf8')); } };
  walk(ENGINE);
  const engine = sources.join('\n');
  check('the v2 engine names every one of these codes (they are live)', () => {
    assert.deepEqual(CODES.filter((code) => !engine.includes(code)), []);
  });
  /* ROOT: the list above was hand-picked, so 53 of the 72 codes the engine
     localizes a finding's detail for (application/review_localization.py
     _TEXT) still read "Verification recorded a finding on this plan". Every
     code the engine words is now a code this screen must head, read from the
     engine by Python's own parser. */
  const { execFileSync } = require('node:child_process');
  const script = [
    'import ast, json, sys',
    "tree = ast.parse(open(sys.argv[1], encoding='utf-8').read())",
    'for node in tree.body:',
    '    targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []',
    "    if any(isinstance(t, ast.Name) and t.id == '_TEXT' for t in targets):",
    '        print(json.dumps(sorted(ast.literal_eval(node.value)))); sys.exit(0)',
    "sys.exit('_TEXT not declared')",
  ].join('\n');
  const localized = JSON.parse(execFileSync('python', ['-c', script, path.join(ENGINE, 'application/review_localization.py')], { encoding: 'utf8' }));
  check('the engine localizes many finding codes (the source moved if not)', () => assert.ok(localized.length > 50, String(localized.length)));
  for (const code of localized) if (!CODES.includes(code)) CODES.push(code);

  /* The same root for the plan's escalation reasons: every code the engine
     writes as an escalation row ({"code": X, "count": n}) is worded by
     lib/plan-escalations.ts, never "Flagged for review: <code>". */
  const runtime = ['application/candidate_runner.py', 'application/doctor_draft.py', 'jobs/worker.py'].map((file) => fs.readFileSync(path.join(ENGINE, file), 'utf8')).join('\n');
  const constants = Object.fromEntries([...runtime.matchAll(/^([A-Z_]+)\s*=\s*"([a-z_]+)"\s*$/gm)].map((m) => [m[1], m[2]]));
  const escalations = [...new Set([...runtime.matchAll(/\{\s*"code":\s*(?:"([a-z_]+)"|([A-Z_]+)),\s*"count"/g)].map((m) => m[1] ?? constants[m[2]]))];
  check('the engine writes escalation rows (the source moved if not)', () => {
    assert.ok(escalations.length >= 5, JSON.stringify(escalations));
    assert.ok(!escalations.includes(undefined), JSON.stringify(escalations));
  });
  const { formatPlanEscalations } = loader.load('src/lib/plan-escalations.ts');
  for (const lang of Object.keys(dictionaries)) {
    state.lang = lang;
    const words = dictionaries[lang];
    const used = [];
    const t = (key, fallback) => { used.push(key); return words[key] ?? fallback; };
    check(`${lang}: every escalation code the engine writes has its own words`, () => {
      const unworded = escalations.filter((code) => {
        used.length = 0;
        const [line] = formatPlanEscalations([{ code, count: 1 }], t, lang);
        /* A counted message reads its categories; a category the language does not have is not a missing word. */
        return !line || line.includes(code) || used.includes('escUnknownReason') || used.some((key) => !words[key] && !/\.(?:one|few|many|other)$/.test(key));
      });
      assert.deepEqual(unworded, []);
    });
  }
  state.lang = 'en';
}

/* UI-R1 (be877815): a finding is drawn inside its server task record only, so
   the screen is rendered with the review contract that names it (one
   finding_group task per finding, plan-review/1.2.0 shape). */
const taskReview = (findings) => {
  const review = structuredClone(require('../contracts/plan-review/1.2.0/fixtures/jobs/decisions_only.json').review);
  review.decision_queue = findings.map((row) => ({ id: `finding_group:${row.finding_id}`, kind: 'finding_group', gate: 'safety_decision', code: row.code, severity: 'attention', outcome: 'DOCTOR_ATTENTION', blocks_approval: true, blocking_reason: 'FINDING_DISPOSITION_MISSING', targets: [], finding_ids: [row.finding_id], allowed_actions: ['acknowledged', 'amended', 'stopped'], current_decision: null, revision: 0, details: {} }));
  review.revision = 0; review.readiness.revision = 0;
  return review;
};

for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const words = dictionaries[lang];
  check(`${lang}: each code has its own worded headline, distinct from the generic one`, () => {
    for (const code of CODES) {
      const key = `finding.${code}`;
      assert.ok(words[key] && words[key].trim(), `${lang} ${key}`);
      assert.notEqual(words[key], words['finding.generic'], key);
      if (lang !== 'en') assert.notEqual(words[key], dictionaries.en[key], `${lang} ${key} is the English text`);
    }
  });
  const findings = CODES.map((code, index) => ({ finding_id: `f-${index}`, code, detail: 'Backend detail.', detail_language: 'en', claim_path: '' }));
  const html = renderToStaticMarkup(React.createElement(PlanWorkspace, { result: { ...fixtures.PLAN_RESULT, findings }, review: taskReview(findings), revision: 0, canEdit: false }));
  check(`${lang}: the plan screen heads each finding with its own headline`, () => {
    const missing = CODES.filter((code) => !html.includes(html$(words[`finding.${code}`] || `finding.${code}`)));
    assert.deepEqual(missing, []);
  });
}
state.lang = 'en';

/* Assessment explanations are generated upstream and may fail the plan's
   language check. Until their actual language is recorded, do not pronounce
   a retained Russian explanation as English (staging stroke audit). */
const { findingSubjectLang } = loader.load('src/components/uz/plan-review/model.ts');
check('assessment origin has unknown language instead of inheriting the plan language', () => {
  assert.equal(findingSubjectLang('assessment', 'en'), '');
  assert.equal(findingSubjectLang('case', 'en'), '');
  assert.equal(findingSubjectLang('evidence', 'ru'), 'en');
  assert.equal(findingSubjectLang('plan', 'ru'), 'ru');
});
check('the actual English plan reader retains an assessment subject with unknown language', () => {
  const subject = 'Для этой области требуется клиническая оценка.';
  const result = { ...fixtures.PLAN_RESULT, findings: [{
    finding_id: 'assessment-language', code: 'SAFETY_DOMAIN_QUESTION_MISSING',
    message_key: 'finding.SAFETY_DOMAIN_QUESTION_MISSING',
    detail: 'A relevant safety domain needs review.',
    subject, subject_source: 'assessment', claim_path: 'diet',
  }] };
  const html = renderToStaticMarkup(React.createElement(PlanWorkspace, {
    result, review: taskReview(result.findings), revision: 0, canEdit: false, documentLangCode: 'en',
  }));
  const subjectNode = html.match(/data-review-task-subject=""[^>]*><q\b[^>]*>[\s\S]*?<\/q>/);
  assert.ok(subjectNode, 'assessment explanation must remain visible');
  assert.ok(subjectNode[0].includes(html$(subject)), 'clinical words must remain unchanged');
  assert.match(subjectNode[0], /\blang=""/, 'unknown origin language must not inherit English');
});

/* One code may describe distinct server-owned scopes. Supporting statements
   were omitted; this must not claim that retained clinical content was removed. */
for (const lang of Object.keys(dictionaries)) {
  state.lang = lang;
  const words = dictionaries[lang];
  const statementKey = 'finding.UNVERIFIED_STATEMENTS_WITHHELD';
  const contentKey = 'finding.UNVERIFIED_CLAIMS_WITHHELD';
  check(`${lang}: supporting-statement disclosure has its own localized headline`, () => {
    assert.ok(words[statementKey]?.trim(), statementKey);
    assert.notEqual(words[statementKey], words[contentKey]);
    assert.notEqual(words[statementKey], words['finding.generic']);
    if (lang !== 'en') assert.notEqual(words[statementKey], dictionaries.en[statementKey]);
  });
  const findings = [
    { finding_id: 'statement-scope', code: 'UNVERIFIED_CLAIMS_WITHHELD', message_key: statementKey, detail: 'Synthetic statement disclosure.', claim_path: '' },
    { finding_id: 'content-scope', code: 'UNVERIFIED_CLAIMS_WITHHELD', message_key: contentKey, detail: 'Synthetic clinical content disclosure.', claim_path: 'phases.0.goal' },
  ];
  const html = renderToStaticMarkup(React.createElement(PlanWorkspace, {
    result: { ...fixtures.PLAN_RESULT, findings }, review: taskReview(findings), revision: 0, canEdit: false,
  }));
  const record = id => html.split(`data-review-task="finding_group:${id}"`)[1]?.split('</li>')[0] ?? '';
  check(`${lang}: the real reader keeps mixed scopes distinct despite their shared finding code`, () => {
    assert.ok(record('statement-scope').includes(html$(words[statementKey])));
    assert.ok(!record('statement-scope').includes(html$(words[contentKey])));
    assert.ok(record('content-scope').includes(html$(words[contentKey])));
    assert.ok(!record('content-scope').includes(html$(words[statementKey])));
  });
}
finish();
