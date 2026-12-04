/* Execute the real component's capability effect and click callback. No network/provider calls. */
const assert = require('node:assert/strict');
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const { createLoader, runner } = require('./support/tsx-harness.cjs');
const { checkAsync, finish } = runner('administrator workspace server capability');
function setup(config, options = {}) {
  let cursor = 0;
  const values = [], effects = [], calls = [], destinations = [];
  let cleanup;
  const loader = createLoader({
    react: { ...React,
      useState: initial => { const i = cursor++; if (!(i in values)) values[i] = initial; return [values[i], v => { values[i] = v; }]; },
      useRef: initial => { const i = cursor++; if (!(i in values)) values[i] = { current: initial }; return values[i]; },
      useEffect: effect => { effects.push(effect); },
    },
    'next/navigation': { useRouter: () => ({ replace: path => destinations.push(path) }) },
    '@/lib/i18n': { useLanguage: () => ({ lang: options.lang || 'en' }) },
    '@/lib/preview-demo-accounts': { configuredPreviewDemoAccounts: options.preview ? [{}] : [] },
    '@/lib/api': { apiUrl: p => '/api'+p, apiHeaders: h => h, rememberClinicSlug() {}, rememberCsrfToken() {} },
  }, {
    fetch: async (url, init) => {
      calls.push({ url, init });
      if (url.endsWith('/client-config')) {
        if (options.failure) throw Error('offline');
        return { ok: !options.httpError, json: async () => config };
      }
      return { ok: true, json: async () => ({ role: 'system_admin', workspace_read_only: true }) };
    },
  });
  const { WorkspaceRoleAccess } = loader.load('src/components/uzcure/login/workspace-role-access.tsx');
  function render() { cursor = 0; return WorkspaceRoleAccess(); }
  const initial = render();
  const effect = effects[0];
  async function settle() { if (effect) cleanup = effect(); await new Promise(resolve => setImmediate(resolve)); }
  function buttons(tree) {
    const found = [];
    function visit(n) { if (!React.isValidElement(n)) return; if (n.type === 'button') found.push(n); React.Children.forEach(n.props.children, visit); }
    visit(tree); return found;
  }
  return { initial, render, buttons, settle, cancel: () => cleanup?.(), calls, destinations };
}
(async () => {
  await checkAsync('explicit true exposes seventh entry and actual click posts system_admin then routes to admin', async () => {
    const h = setup({ workspace_system_admin_access_enabled: true });
    assert.equal(h.buttons(h.initial).length, 6);
    await h.settle();
    const tree = h.render(), buttons = h.buttons(tree);
    assert.equal(buttons.length, 7);
    const admin = buttons.find(b => b.props['data-workspace-role'] === 'system_admin');
    assert.ok(admin);
    admin.props.onClick(); await new Promise(resolve => setImmediate(resolve));
    assert.equal(h.calls[1].init.body, JSON.stringify({ role: 'system_admin' }));
    assert.deepEqual(h.destinations, ['/dashboard/admin']);
    assert.match(renderToStaticMarkup(tree), /Explore available workspaces/);
  });
  for (const config of [{}, {workspace_system_admin_access_enabled:false}, {workspace_system_admin_access_enabled:'true'}, {workspace_system_admin_access_enabled:1}]) {
    await checkAsync('missing, false or malformed capability stays disabled: '+JSON.stringify(config), async () => {
      const h=setup(config); await h.settle();
      assert.equal(h.buttons(h.render()).length,6);
      assert.ok(!h.buttons(h.render()).some(b=>b.props['data-workspace-role']==='system_admin'));
      assert.equal(h.calls.length,1);
    });
  }
  for (const options of [{failure:true},{httpError:true}]) await checkAsync('configuration unavailable fails closed '+JSON.stringify(options),async()=>{
    const h=setup({workspace_system_admin_access_enabled:true},options); await h.settle(); assert.equal(h.buttons(h.render()).length,6);
  });
  await checkAsync('preview password accounts keep workspace endpoint hidden and do not fetch',async()=>{
    const h=setup({workspace_system_admin_access_enabled:true},{preview:true}); await h.settle(); assert.equal(h.render(),null); assert.equal(h.calls.length,0);
  });
  for(const lang of ['en','ru','uz','uz-Cyrl'])await checkAsync('enabled workspace group has localized capability label '+lang,async()=>{
    const h=setup({workspace_system_admin_access_enabled:true},{lang}); await h.settle(); const html=renderToStaticMarkup(h.render());
    assert.equal(h.buttons(h.render()).length,7); assert.ok(!html.includes('undefined')); if(lang!=='en')assert.ok(!html.includes('Explore available workspaces'));
  });
  finish();
})();
