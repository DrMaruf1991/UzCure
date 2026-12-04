const assert = require('node:assert/strict');
const { createLoader } = require('./support/tsx-harness.cjs');
let response = { playback_path: `/plans/media/playback/${'h'.repeat(160)}`, segment: { start_seconds: 2, end_seconds: 5 } };
const { playbackHandle } = createLoader({ '@/lib/api': {
  apiUrl: path => `/api${path}`, apiFetch: async () => ({ ok: true, json: async () => response }),
} }).load('src/lib/media-playback.ts');
(async () => {
  const path = '/plans/jobs/job1/media/asset1/content';
  const handle = await playbackHandle(path);
  assert.equal(handle.source, `/api${response.playback_path}`);
  assert.deepEqual(JSON.parse(JSON.stringify(handle.segment)), { startSeconds: 2, endSeconds: 5 });
  for (const segment of [{ start_seconds: -1, end_seconds: 5 }, { start_seconds: 2, end_seconds: 2 }, { start_seconds: 2 }, 'invalid']) {
    response = { ...response, segment };
    await assert.rejects(() => playbackHandle(path), 'a malformed persisted segment must refuse playback rather than silently play the full source');
  }
  response = { ...response, segment: null };
  assert.equal((await playbackHandle(path)).segment, undefined);
  delete response.segment;
  assert.equal((await playbackHandle(path)).segment, undefined, 'historical handles without a configured segment remain compatible');
  console.log('PASS persisted playback segments and malformed-segment refusal');
})().catch(error => { console.error(error); process.exitCode = 1; });
