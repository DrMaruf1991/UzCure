/* N4 / EX-1: an unsent case history survived sign-out into another account.
   The intake draft (sessionStorage, uzcure.intakeDraft) was keyed by patient
   id alone and read back for whoever bound that patient id next in the tab;
   sign-out cleared nothing, so a second doctor (or another clinic, whose
   patient ids overlap) was handed the first doctor's clinical text. Plan-editor
   drafts were keyed by page alone, the same way.
   Now every clinical draft is bound to the account and clinic that wrote it,
   and a successful sign-out removes every clinical draft from the tab. An
   expired session (401) keeps the doctor's own draft for their own return.
   Run: node scripts/test-draft-account-scope.cjs */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, runner } = require('./support/tsx-harness.cjs');

function memoryStorage() {
  const map = new Map();
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => map.set(key, String(value)),
    removeItem: (key) => map.delete(key),
    key: (index) => [...map.keys()][index] ?? null,
    get length() { return map.size; },
    keys: () => [...map.keys()],
  };
}
const sessionStorage = memoryStorage();
const listeners = new Map();
const window = {
  sessionStorage, localStorage: memoryStorage(), location: { pathname: '/dashboard/composer', search: '?job_id=j1', hash: '' },
  setTimeout, clearTimeout,
  addEventListener: (name, fn) => listeners.set(name, [...(listeners.get(name) ?? []), fn]),
  removeEventListener: () => undefined,
  dispatchEvent: (event) => { for (const fn of listeners.get(event.type) ?? []) fn(event); return true; },
};
let answer = { status: 200, body: {} };
const fetch = async () => new Response(JSON.stringify(answer.body), { status: answer.status, headers: { 'Content-Type': 'application/json' } });
const state = { lang: 'en' };
const loader = createLoader({ '@/lib/i18n': i18nOverride(state) }, { window, sessionStorage, document: { cookie: '', documentElement: { lang: 'en' } }, fetch, Response, Headers, Event: class { constructor(type) { this.type = type; } } });
const draft = loader.load('src/components/uz/intake-draft.ts');
const api = loader.load('src/lib/api.ts');
const { check, checkAsync, finish } = runner('clinical drafts never cross accounts');

const A = '11:clinic-a';
const B = '22:clinic-b';
const seed = () => {
  draft.writeDraft({ patientId: 7, scope: A, history: 'Doctor A: left hemiparesis after stroke, walks 10 m.', gender: 'female', language: 'en' });
  sessionStorage.setItem('uzcure.caseRecoveryBackup', JSON.stringify({ scope: A, job: 'j1', draft: { patientId: 7, history: 'backup', gender: '', language: '' } }));
  sessionStorage.setItem(`uz.plan-draft:${A}:/dashboard/composer?job_id=j1:goals`, JSON.stringify({ index: 0, values: { value: 'typed goal' } }));
  sessionStorage.setItem(`uzcure.generationIntent:${encodeURIComponent(A)}:abc`, JSON.stringify({ scope: A, fingerprint: 'abc', key: 'intent-key-1' }));
};

check('a draft written by one account is not read by another for the same patient id', () => {
  seed();
  assert.equal(draft.readDraft(7, B), null);
  assert.equal(draft.readDraft(7, A)?.history, 'Doctor A: left hemiparesis after stroke, walks 10 m.');
});
check('a draft with no account (written before the scope existed) is never restored', () => {
  sessionStorage.setItem('uzcure.intakeDraft', JSON.stringify({ patientId: 7, history: 'legacy unscoped text', gender: '', language: '' }));
  assert.equal(draft.readDraft(7, A), null);
  assert.equal(draft.readDraft(7, B), null);
});
checkAsync('a successful sign-out removes every clinical draft from the tab', async () => {
  seed();
  answer = { status: 200, body: {} };
  await api.apiFetch('/auth/logout', { method: 'POST' });
  assert.deepEqual(sessionStorage.keys().filter((key) => /intakeDraft|caseRecoveryBackup|plan-draft|generationIntent/.test(key)), []);
}).then(() => checkAsync('an expired session (401) keeps the doctor\'s own draft for their return', async () => {
  seed();
  answer = { status: 401, body: {} };
  await api.apiFetch('/doctor/today');
  assert.equal(draft.readDraft(7, A)?.history, 'Doctor A: left hemiparesis after stroke, walks 10 m.');
})).then(() => {
  check('a plan-editor draft is restored only for the account that wrote it', () => {
    const editor = loader.load('src/components/uz/plan-section-editor.tsx');
    const session = loader.load('src/components/uz/session.tsx');
    sessionStorage.setItem(`uz.plan-draft:${A}:/dashboard/composer?job_id=j1:goals`, JSON.stringify({ index: null, values: { value: 'Doctor A typed this goal' } }));
    const Probe = () => {
      const result = editor.useSectionEditor({ id: 'goals', sectionName: 'Goals', items: [], scalar: true, fields: [{ key: 'value', label: 'Goal', kind: 'textarea' }], blank: () => ({}), itemName: () => '', renderItem: () => null, canEdit: true, busy: false, save: async () => true, emptyText: 'none' });
      return React.createElement('div', null, result.body);
    };
    const as = (scope) => {
      const [userId, clinicSlug] = scope.split(':');
      const value = { status: 'ready', role: 'doctor', userId: Number(userId), displayName: null, clinicSlug, readOnly: false };
      return renderToStaticMarkup(React.createElement(session.SessionContext.Provider, { value }, React.createElement(Probe)));
    };
    assert.ok(as(A).includes('Doctor A typed this goal'), 'the author gets the draft back');
    assert.ok(!as(B).includes('Doctor A typed this goal'), 'another account does not');
  });
  finish();
});
