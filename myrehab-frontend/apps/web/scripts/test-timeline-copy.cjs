/* Owner rule (2026-10-11): approving the plan confirms the programme length; it
   is never a blocker. The timeline finding must say what approval does, not
   tell the doctor to confirm before approving.
   Run: node scripts/test-timeline-copy.cjs */
const assert = require('node:assert/strict');
const { dictionaries, runner } = require('./support/tsx-harness.cjs');

const { check, finish } = runner('the programme-length note says what approval does');
const BLOCKER = /before approv|перед утвержд|tasdiqlashdan oldin|тасдиқлашдан олдин/i;
const KEYS = ['finding.TIMELINE_AWAITING_DOCTOR', 'planTimelineAwaitingBody', 'planDecisionTimelineDetail'];
for (const lang of ['en', 'ru', 'uz', 'uz-Cyrl']) {
  for (const key of KEYS) {
    check(`${lang}: ${key} is not a before-approval blocker`, () => {
      const text = dictionaries[lang][key];
      assert.ok(text, 'key present');
      assert.doesNotMatch(text, BLOCKER);
    });
  }
}
finish();
