const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride } = require('./support/tsx-harness.cjs');
const roles = ['doctor', 'gp', 'clinic_admin', 'nurse', 'patient', 'caregiver', 'admin'];
const accounts = roles.map((role, i) => ({ role, phone: '+99890123450' + i, password: 'synthetic-preview-only-' + i }));
const state = { lang: 'en' };
const globals = { process: { env: { NEXT_PUBLIC_API_BASE_URL: 'https://preview.uzcure.com/api', NEXT_PUBLIC_PREVIEW_DEMO_ACCOUNTS: JSON.stringify(accounts) } } };
const loader = createLoader({ '@/lib/i18n': i18nOverride(state), 'next/navigation': { useRouter: () => ({ replace() {} }) } }, globals);
const { SignInCard } = loader.load('src/components/uzcure/login/sign-in-card.tsx');
const { uzcureCopy } = loader.load('src/lib/uzcure-copy.ts');
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  state.lang = lang;
  const html = renderToStaticMarkup(React.createElement(SignInCard, { c: uzcureCopy[lang].login }));
  assert.equal((html.match(/data-demo-account=/g) || []).length, 7, 'all seven credential rows must exist');
  for (const account of accounts) {
    assert.ok(html.includes(account.phone), 'configured account phone visible');
    assert.ok(html.includes(account.password), 'configured demo password visible');
    assert.ok(html.includes('data-demo-account="' + account.role + '"'), 'exact role identity retained');
  }
  console.log('PASS seven configured preview credentials ' + lang);
}
const { previewDemoAccounts } = loader.load('src/lib/preview-demo-accounts.ts');
const { WorkspaceRoleAccess } = loader.load('src/components/uzcure/login/workspace-role-access.tsx');
assert.equal(renderToStaticMarkup(React.createElement(WorkspaceRoleAccess)), '', 'configured preview must not advertise its disabled passwordless workspace contract');
const ordinaryLoader = createLoader({ '@/lib/i18n': i18nOverride(state), 'next/navigation': { useRouter: () => ({ replace() {} }) } }, { process: { env: { NEXT_PUBLIC_API_BASE_URL: '/api' } } });
const ordinaryWorkspace = ordinaryLoader.load('src/components/uzcure/login/workspace-role-access.tsx').WorkspaceRoleAccess;
const ordinaryHtml = renderToStaticMarkup(React.createElement(ordinaryWorkspace));
assert.equal((ordinaryHtml.match(/data-workspace-role=/g) || []).length, 6, 'existing separately configured passwordless deployment retains its six-role contract');
assert.equal(previewDemoAccounts('https://uzcure.com/api', JSON.stringify(accounts)).length, 0, 'never expose on production API');
assert.equal(previewDemoAccounts('https://other.example/api', JSON.stringify(accounts)).length, 0, 'unknown destination denied');
assert.equal(previewDemoAccounts('https://preview.uzcure.com/api', '{').length, 0, 'malformed config denied');
assert.equal(previewDemoAccounts('https://preview.uzcure.com/api', JSON.stringify([...accounts, accounts[0]])).length, 0, 'duplicate role config denied');
assert.equal(previewDemoAccounts('https://preview.uzcure.com/api', JSON.stringify(accounts.slice(0, 6))).length, 0, 'incomplete seven-account configuration denied');
console.log('PASS production, malformed, duplicate and partial configuration fences');
