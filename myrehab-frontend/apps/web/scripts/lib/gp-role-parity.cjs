const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, i18nOverride, html$ } = require('../support/tsx-harness.cjs');

function assertGPParity({ markup, label, route }) {
  assert.ok(typeof label === 'string' && label.trim(), 'The owning locale must name GP');
  const group = markup.match(/data-workspace-roles=""[^>]*>([\s\S]*?)<\/div>/)?.[1];
  assert.ok(group, 'The mounted sign-in panel must contain its workspace role owner');
  const button = group.match(/<button\b[^>]*data-workspace-role="gp"[^>]*>([\s\S]*?)<\/button>/)?.[1];
  assert.equal(button, html$(label), 'The mounted GP control must show the owning locale label');
  assert.equal(route, '/dashboard/gp-today', 'The canonical GP session must reach the GP workspace');
}

/** Render the actual parent and child; copy and routing come from their existing
 * runtime owners. No second role registry or authentication behavior is added. */
function observeGPRole(locale, overrides = {}) {
  const loader = createLoader({
    '@/lib/i18n': i18nOverride({ lang: locale }),
    'next/navigation': { useRouter: () => ({ replace() {} }) },
    '@/lib/preview-demo-accounts': { configuredPreviewDemoAccounts: [] },
    ...overrides,
  });
  const { BrandPanel } = loader.load('src/components/uzcure/login/brand-panel.tsx');
  const { uzcureCopy } = loader.load('src/lib/uzcure-copy.ts');
  const { authUiCopy } = loader.load('src/lib/auth-ui-copy.ts');
  const { routeForRole } = loader.load('src/lib/role-route.ts');
  return { markup: renderToStaticMarkup(React.createElement(BrandPanel, { c: uzcureCopy[locale].login })),
    label: authUiCopy[locale].gp, route: routeForRole('gp') };
}

module.exports = { assertGPParity, observeGPRole };
