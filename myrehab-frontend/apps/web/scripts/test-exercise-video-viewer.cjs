const assert = require('node:assert/strict');
const React = require('react');
const { createLoader, i18nOverride, dictionaries, runner } = require('./support/tsx-harness.cjs');
const state = { lang: 'en' };
const { check, checkAsync, finish } = runner('large exercise video viewer');
const plain = createLoader();
const { videoFragmentSegment, videoSourceLabel, rememberVideoFocus } = plain.load('src/lib/exercise-video-viewer.ts');
const nodes = node => !node || typeof node !== 'object' ? [] : [node, ...React.Children.toArray(node.props?.children).flatMap(nodes)];
const find = (tree, attr) => nodes(tree).find(node => node.props?.[attr] === '');
const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
function harness(overrides = {}, globals = {}) {
  let cursor = 0;
  const values = [];
  const effects = [];
  const loader = createLoader({
    react: { ...React, useId: () => 'viewer-test', useEffect(fn) { effects.push(fn); },
      useRef(initial) { const at = cursor++; if (!(at in values)) values[at] = { current: initial }; return values[at]; },
      useState(initial) { const at = cursor++; if (!(at in values)) values[at] = initial; return [values[at], value => { values[at] = typeof value === 'function' ? value(values[at]) : value; }]; },
    },
    '@/lib/i18n': i18nOverride(state), ...overrides,
  }, globals);
  return { loader, effects, render(fn, props) { cursor = 0; return fn(props); } };
}

check('segments come only from valid supplied fragments, including decimal and clock ranges', () => {
  assert.deepEqual(JSON.parse(JSON.stringify(videoFragmentSegment('https://example.test/a?token=unchanged#t=0.2,0.7'))), { startSeconds: 0.2, endSeconds: 0.7 });
  assert.deepEqual(JSON.parse(JSON.stringify(videoFragmentSegment('https://example.test/a#t=npt:00:01:02.5,00:02:00'))), { startSeconds: 62.5, endSeconds: 120 });
  for (const fragment of ['', '#t=-1,4', '#t=5,4', '#t=foo', '#t=1,2,3']) assert.equal(videoFragmentSegment(`https://example.test/a${fragment}`), undefined);
});
check('return focus preserves every scroller and uses preventScroll', () => {
  const ancestor = { scrollTop: 200, scrollLeft: 3, isConnected: true, parentElement: null };
  let focus;
  const opener = { scrollTop: 0, scrollLeft: 0, isConnected: true, parentElement: ancestor, focus(options) { focus = options; } };
  const restore = rememberVideoFocus(opener);
  ancestor.scrollTop = 500;
  restore();
  assert.equal(ancestor.scrollTop, 200);
  assert.equal(focus.preventScroll, true);
});
check('displayed source hides credentials while retaining ordinary parameters and segment', () => {
  const label = videoSourceLabel('https://user:synthetic-password@example.test/video?token=synthetic-token&keep=1#t=2,5');
  assert.ok(!label.includes('synthetic-password'));
  assert.ok(!label.includes('synthetic-token'));
  assert.ok(label.includes('keep=1'));
  assert.ok(label.endsWith('#t=2,5'));
});

(async () => {
  for (const lang of Object.keys(dictionaries)) {
    state.lang = lang;
    await checkAsync(`${lang}: native large viewer controls play/pause, supplied bounds, fullscreen and Escape`, async () => {
      const h = harness();
      const { ExerciseVideoViewer } = h.loader.load('src/components/uz/exercise-video-viewer.tsx');
      const { EXERCISE_VIDEO_VIEWER_COPY } = h.loader.load('src/lib/exercise-video-viewer-copy.ts');
      let closed = 0;
      let decoded;
      let failed = 0;
      const props = { open: true, source: 'blob:fixture', sourceUrl: 'https://example.test/a?keep=1#t=2,5', exerciseName: 'Exact exercise', provenance: 'registry', loading: false, error: '', decoded: true,
        onClose() { closed++; }, onRetry() {}, onDecoded(value) { decoded = value; }, onPlaybackError() { failed++; },
      };
      let tree = h.render(ExerciseVideoViewer, props);
      assert.equal(tree.type, 'dialog');
      assert.match(tree.props.className, /100dvh/);
      assert.match(tree.props.className, /100vw/);
      assert.ok(nodes(tree).some(node => node.type === 'h2' && node.props.children === 'Exact exercise'));
      const player = find(tree, 'data-media-viewer-player');
      const video = { paused: true, currentTime: 0, duration: 10, videoWidth: 160, readyState: 2, seeking: false, seekable: { length: 1, start: () => 0, end: () => 10 }, fullscreen: 0,
        async play() { this.paused = false; player.props.onPlay({ currentTarget: this }); },
        pause() { this.paused = true; player.props.onPause(); },
        async requestFullscreen() { this.fullscreen++; },
      };
      player.props.ref.current = video;
      assert.equal(player.props.src, 'blob:fixture');
      assert.equal(player.props.controls, true);
      player.props.onLoadedMetadata({ currentTarget: video });
      assert.equal(video.currentTime, 0, 'metadata alone is not proof that the source is seekable');
      player.props.onLoadedData({ currentTarget: video });
      assert.equal(video.currentTime, 2);
      assert.equal(decoded, true);
      find(tree, 'data-media-play').props.onClick();
      await flush();
      tree = h.render(ExerciseVideoViewer, props);
      assert.equal(find(tree, 'data-media-play').props.children, EXERCISE_VIDEO_VIEWER_COPY[lang].pause);
      find(tree, 'data-media-play').props.onClick();
      assert.equal(video.paused, true);
      video.currentTime = 7;
      player.props.onTimeUpdate({ currentTarget: video });
      assert.equal(video.currentTime, 5);
      assert.equal(video.paused, true);
      find(tree, 'data-media-play').props.onClick();
      assert.equal(video.currentTime, 2);
      video.currentTime = 0;
      player.props.onTimeUpdate({ currentTarget: video });
      assert.equal(video.currentTime, 2);
      find(tree, 'data-media-fullscreen').props.onClick();
      await flush();
      assert.equal(video.fullscreen, 1);
      let prevented = false;
      tree.props.onCancel({ preventDefault() { prevented = true; } });
      assert.equal(prevented, true);
      assert.equal(closed, 1);
      assert.equal(video.paused, true);
      assert.equal(failed, 0);
    });
  }

  check('unseekable supplied segment fails once without assigning currentTime; plain unseekable media can decode', () => {
    for (const withSegment of [false, true]) {
      const h = harness();
      const { ExerciseVideoViewer } = h.loader.load('src/components/uz/exercise-video-viewer.tsx');
      const failures = [];
      let decoded = false;
      let seeks = 0;
      const tree = h.render(ExerciseVideoViewer, { open: true, source: 'https://example.test/a', sourceUrl: `https://example.test/a${withSegment ? '#t=0.2,0.7' : ''}`, loading: false, error: '', decoded: false,
        onClose() {}, onRetry() {}, onDecoded(value) { decoded = value; }, onPlaybackError(reason) { failures.push(reason); },
      });
      const player = find(tree, 'data-media-viewer-player');
      const video = { duration: 1.45, videoWidth: 160, readyState: 2, seeking: false, seekable: { length: 1, start: () => 0, end: () => 0 }, pause() {}, get currentTime() { return 0; }, set currentTime(_) { seeks++; } };
      player.props.onLoadedMetadata({ currentTarget: video });
      player.props.onLoadedData({ currentTarget: video });
      for (let i = 0; i < 10; i++) player.props.onTimeUpdate({ currentTarget: video });
      assert.equal(seeks, 0);
      assert.equal(decoded, !withSegment);
      assert.deepEqual(failures, withSegment ? ['segment_unavailable'] : []);
    }
  });
  check('timeupdate while seeking does not launch another seek, and focus guards wrap without scrolling', () => {
    const h = harness();
    const { ExerciseVideoViewer } = h.loader.load('src/components/uz/exercise-video-viewer.tsx');
    let seeks = 0;
    const tree = h.render(ExerciseVideoViewer, { open: true, source: 'blob:fixture', sourceUrl: 'https://example.test/a#t=0.2,0.7', loading: false, error: '', decoded: false, onClose() {}, onRetry() {}, onDecoded() {}, onPlaybackError() { throw new Error('still seeking'); } });
    find(tree, 'data-media-viewer-player').props.onTimeUpdate({ currentTarget: { seeking: true, get currentTime() { return 0; }, set currentTime(_) { seeks++; } } });
    assert.equal(seeks, 0);
    const focused = [];
    const controls = ['video', 'summary', 'close'].map(name => ({ getClientRects: () => [1], focus: options => focused.push({ name, preventScroll: options.preventScroll }) }));
    tree.props.ref.current = { querySelectorAll: () => controls };
    nodes(tree).find(node => node.props?.['data-media-focus-guard'] === 'start').props.onFocus();
    nodes(tree).find(node => node.props?.['data-media-focus-guard'] === 'end').props.onFocus();
    assert.deepEqual(focused, [{ name: 'close', preventScroll: true }, { name: 'video', preventScroll: true }]);
  });

  check('segment readiness is revalidated when buffered seek capability disappears after decoding', () => {
    const h = harness();
    const { ExerciseVideoViewer } = h.loader.load('src/components/uz/exercise-video-viewer.tsx');
    const failures = [];
    let decoded = false;
    let rangeEnd = 1.45;
    const tree = h.render(ExerciseVideoViewer, { open: true, source: 'blob:fixture', sourceUrl: 'https://example.test/a#t=0.2,0.7', loading: false, error: '', decoded: false,
      onClose() {}, onRetry() {}, onDecoded(value) { decoded = value; }, onPlaybackError(reason) { decoded = false; failures.push(reason); },
    });
    const player = find(tree, 'data-media-viewer-player');
    const video = { duration: 1.45, videoWidth: 160, readyState: 4, seeking: false, currentTime: 0.2, seekable: { length: 1, start: () => 0, end: () => rangeEnd }, pause() {} };
    player.props.onLoadedData({ currentTarget: video });
    assert.equal(decoded, true);
    rangeEnd = 0;
    player.props.onCanPlayThrough?.({ currentTarget: video });
    assert.equal(decoded, false, 'a vanished seek range must not leave the configured segment marked playable');
    assert.deepEqual(failures, ['segment_unavailable']);
  });

  for (const control of ['custom', 'native', 'timeupdate']) check(`${control} playback rechecks current segment capability even at its configured start`, () => {
    const h = harness();
    const { ExerciseVideoViewer } = h.loader.load('src/components/uz/exercise-video-viewer.tsx');
    const failures = [];
    let plays = 0;
    const tree = h.render(ExerciseVideoViewer, { open: true, source: 'blob:fixture', sourceUrl: 'https://example.test/a#t=0.2,0.7', loading: false, error: '', decoded: true,
      onClose() {}, onRetry() {}, onDecoded() {}, onPlaybackError(reason) { failures.push(reason); },
    });
    const player = find(tree, 'data-media-viewer-player');
    const video = { paused: true, currentTime: 0.2, readyState: 4, seeking: false, seekable: { length: 1, start: () => 0, end: () => 0 }, pause() { this.paused = true; }, async play() { plays++; this.paused = false; } };
    player.props.ref.current = video;
    if (control === 'custom') find(tree, 'data-media-play').props.onClick();
    else { video.paused = false; player.props[control === 'native' ? 'onPlay' : 'onTimeUpdate']({ currentTarget: video }); }
    assert.equal(video.paused, true);
    assert.equal(plays, 0);
    assert.deepEqual(failures, ['segment_unavailable']);
  });

  await checkAsync('authenticated source keeps its segment, streams through a playback handle and aborts the request signal', async () => {
    const calls = [];
    const created = [];
    const handle = `/plans/media/playback/${'h'.repeat(160)}`;
    class Element { constructor() { this.isConnected = true; this.scrollTop = 0; this.scrollLeft = 0; this.parentElement = null; } focus() {} }
    class FakeURL extends URL { static createObjectURL(value) { created.push(value); return 'blob:unexpected'; } static revokeObjectURL() {} }
    const h = harness({ '@/lib/api': { apiUrl: path => `/api${path}`, async apiFetch(path, options) { calls.push({ path, options }); return { ok: true, async json() { return { playback_path: handle }; } }; } } },
      { URL: FakeURL, HTMLElement: Element, document: { activeElement: new Element() }, window: { location: { origin: 'https://example.test' } }, requestAnimationFrame: callback => callback() });
    const { ExerciseVideo } = h.loader.load('src/components/uz/exercise-video.tsx');
    const session = ExerciseVideo({ source: 'https://example.test/api/plans/jobs/fixture/media/asset/content?keep=1#t=2,5', mediaState: 'available' });
    const render = () => h.render(session.type, session.props);
    let tree = render();
    find(tree, 'data-media-watch').props.onClick();
    await flush();
    tree = render();
    let viewer = nodes(tree).find(node => node.type?.name === 'ExerciseVideoViewer');
    assert.equal(viewer.props.open, true);
    assert.equal(viewer.props.source, `/api${handle}`);
    assert.equal(viewer.props.sourceUrl, session.props.source, 'the supplied segment travels with the source address');
    assert.deepEqual(calls.map(call => [call.path, call.options.method]), [['/plans/jobs/fixture/media/asset/playback', 'POST']]);
    assert.deepEqual(created, [], 'protected bytes are never downloaded into a blob');
    viewer.props.onClose();
    viewer = nodes(render()).find(node => node.type?.name === 'ExerciseVideoViewer');
    assert.equal(viewer, undefined, 'a closed viewer mounts nothing (UI-R4)');
    assert.equal(calls[0].options.signal.aborted, true);
  });

  await checkAsync('preview opens large; a closed viewer mounts nothing; Expand reloads bytes without reimport or confirmation', async () => {
    const calls = [];
    class Element { constructor() { this.isConnected = true; this.scrollTop = 0; this.scrollLeft = 0; this.parentElement = null; } focus() {} }
    class FakeURL extends URL { static createObjectURL() { return 'blob:preview'; } static revokeObjectURL() {} }
    const scope = { jobId: 'fixture', patientId: 1, revision: 2, exercisePath: 'phases.0.exercises.0' };
    const source = 'https://example.test/preview.webm#t=2,5';
    const handle = `/plans/media/playback/${'p'.repeat(160)}`;
    const h = harness({ '@/lib/api': { apiUrl: path => `/api${path}`, async apiFetch(path, options) { calls.push({ path, options }); return { ok: true,
      async json() { return path.endsWith('/playback') ? { playback_path: handle } : { asset_id: 'asset', preview_token: 'synthetic-token', preview_path: '/plans/jobs/fixture/media/asset/content', patient_id: 1, edit_count: 2, exercise_path: scope.exercisePath }; },
    }; } } }, { URL: FakeURL, HTMLElement: Element, document: { activeElement: new Element() }, window: { location: { origin: 'https://example.test' } }, requestAnimationFrame: callback => callback() });
    const { ExerciseVideo } = h.loader.load('src/components/uz/exercise-video.tsx');
    const session = ExerciseVideo({ source: '', mediaState: 'unavailable', scope, reviewCandidate: source });
    const render = () => h.render(session.type, session.props);
    find(render(), 'data-media-review-internal').props.onClick();
    await flush();
    let viewer = nodes(render()).find(node => node.type?.name === 'ExerciseVideoViewer');
    assert.equal(viewer.props.open, true);
    assert.equal(viewer.props.preview, true);
    assert.equal(viewer.props.sourceUrl, source);
    assert.equal(JSON.parse(calls[0].options.body).source_url, source);
    viewer.props.onDecoded(true);
    viewer = nodes(render()).find(node => node.type?.name === 'ExerciseVideoViewer');
    viewer.props.onClose();
    let tree = render();
    assert.equal(nodes(tree).find(node => node.type?.name === 'ExerciseVideoViewer'), undefined, 'a closed viewer mounts nothing (UI-R4)');
    find(tree, 'data-media-expand').props.onClick();
    await flush();
    viewer = nodes(render()).find(node => node.type?.name === 'ExerciseVideoViewer');
    assert.equal(viewer.props.open, true);
    assert.equal(viewer.props.source, `/api${handle}`);
    assert.equal(calls.filter(call => call.path.endsWith('/media/preview')).length, 1, 'Expand never re-imports');
    assert.equal(calls.filter(call => call.path.endsWith('/playback')).length, 2, 'each opening asks for a fresh playback handle');
    assert.equal(calls.filter(call => call.path.endsWith('/confirm') || call.path.endsWith('/inspect')).length, 0, 'decoding is neither inspection nor confirmation');
  });
  check('replace is offered only with existing scope and moves focus into the existing editor without restoration stealing it', () => {
    for (const authorized of [false, true]) {
      let restored = 0;
      let inputFocus;
      const h = harness({}, { document: { activeElement: null }, HTMLElement: class {}, requestAnimationFrame() { restored++; }, window: { location: { origin: 'https://example.test' } } });
      const { ExerciseVideo } = h.loader.load('src/components/uz/exercise-video.tsx');
      const session = ExerciseVideo({ source: 'https://example.test/video.webm', mediaState: 'available', ...(authorized ? { scope: { jobId: 'fixture', patientId: 1, revision: 0, exercisePath: 'phases.0.exercises.0' } } : {}) });
      let tree = h.render(session.type, session.props);
      /* The viewer is mounted only while open (UI-R4): open it first. */
      find(tree, 'data-media-watch').props.onClick();
      tree = h.render(session.type, session.props);
      let viewer = nodes(tree).find(node => node.type?.name === 'ExerciseVideoViewer');
      if (!authorized) { assert.equal(viewer.props.onReplace, undefined); continue; }
      viewer.props.onReplace();
      tree = h.render(session.type, session.props);
      viewer = nodes(tree).find(node => node.type?.name === 'ExerciseVideoViewer');
      assert.equal(viewer, undefined);
      const input = find(tree, 'data-media-url-input');
      assert.ok(input);
      input.props.ref.current = { focus(options) { inputFocus = options; } };
      h.effects.slice(-2).forEach(effect => effect());
      assert.equal(inputFocus.preventScroll, true);
      assert.equal(restored, 0);
    }
  });
  finish();
})();
