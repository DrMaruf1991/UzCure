const assert = require('node:assert/strict');
const { test } = require('node:test');
const { assertGPParity, observeGPRole } = require('./lib/gp-role-parity.cjs');

for (const locale of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  test(`${locale}: actual parent mounts GP from the live copy and route owners`, () => assertGPParity(observeGPRole(locale)));
  test(`${locale}: genuinely missing GP copy fails even if another table still names it`, () => {
    const observation = observeGPRole(locale, {
      '@/lib/auth-ui-copy': real => ({ authUiCopy: { ...real.authUiCopy, [locale]: { ...real.authUiCopy[locale], gp: undefined } } }),
    });
    assert.throws(() => assertGPParity(observation), /owning locale/);
  });
}
test('removing the GP control cannot be rescued by an orphan GP label', () => {
  const observation = observeGPRole('en');
  observation.markup = observation.markup.replace(/<button\b[^>]*data-workspace-role="gp"[^>]*>[\s\S]*?<\/button>/, '') + '<span>General practitioner</span>';
  assert.throws(() => assertGPParity(observation), /mounted GP control/);
});
test('unmounting the role owner fails while all translated role data remains', () => {
  assert.throws(() => assertGPParity(observeGPRole('en', { './workspace-role-access': { WorkspaceRoleAccess: () => null } })), /mounted sign-in panel/);
});
test('a wrong GP route fails with correct copy and control', () => {
  const observation = observeGPRole('en');
  // Model the exact bad routing fact at the pure validator boundary.
  observation.route = '/dashboard/patient-today';
  assert.throws(() => assertGPParity(observation), /canonical GP session/);
});
