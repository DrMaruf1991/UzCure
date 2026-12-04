import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, test, type Page, type Route } from '@playwright/test';
import AxeBuilder from '@axe-core/playwright';
import { mockRehabApi, planJob, PLAN_JOB, SESSION } from './fixtures/rehab-generation';
import { workstationResult, WORKSTATION_LOCALES, WORKSTATION_VIEWPORTS } from './fixtures/generated-plan-workstation';
import { syntheticPlanReview } from './fixtures/review-contract';

const media = readFileSync(resolve('e2e/fixtures/media/demonstration-160x120.webm'));
const source = 'https://media.example.invalid/selected-exercise.webm#t=0.2,0.7';
async function serveVideo(route: Route) {
  const range = route.request().headers().range?.match(/^bytes=(\d+)-(\d*)$/);
  if (range) {
    const start = Number(range[1]);
    const end = range[2] ? Math.min(Number(range[2]), media.length - 1) : media.length - 1;
    return route.fulfill({ status: 206, contentType: 'video/webm', headers: { 'Accept-Ranges': 'bytes', 'Content-Range': `bytes ${start}-${end}/${media.length}` }, body: media.subarray(start, end + 1) });
  }
  return route.fulfill({ status: 200, contentType: 'video/webm', headers: { 'Accept-Ranges': 'bytes' }, body: media });
}

async function openVideoPlan(page: Page, locale: string, bound = true) {
  const result = workstationResult('short');
  const exercise = (result.phases as Array<{ exercises: Array<Record<string, unknown>> }>)[0].exercises[0];
  Object.assign(exercise, { video_url: bound ? source : '', has_video: bound, video_source: 'registry', media_state: bound ? 'available' : 'unavailable' });
  const review = syntheticPlanReview(result, { scenario: 'short' });
  review.exercises[0].media = { state: bound ? 'bound' : 'unavailable', status: bound ? 'library_bound' : 'none', quarantine_reason: null, candidate_url: null, delivery_reason: null, label: null, accepted_without_video: false };
  const job = planJob({ result, review });
  const writes: string[] = [];
  page.on('request', request => { if (request.method() !== 'GET' && request.method() !== 'OPTIONS') writes.push(request.url()); });
  await page.addInitScript(language => localStorage.setItem('myrehab_lang', language), locale);
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await mockRehabApi(page, { job });
  await page.route('**/auth/me', route => route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ id: SESSION.user_id, role: 'doctor', full_name: 'Synthetic media reviewer' }) }));
  await page.route('https://media.example.invalid/**', serveVideo);
  await page.goto(`/dashboard/composer?job_id=${PLAN_JOB}`);
  await page.locator('[data-plan-nav="phases"]').click();
  return { writes, job, result, review, exercise };
}

for (const viewport of WORKSTATION_VIEWPORTS) {
  for (const locale of WORKSTATION_LOCALES) {
    test(`large media viewer ${viewport.name} ${locale}`, async ({ page }, testInfo) => {
      await page.setViewportSize(viewport);
      const { writes } = await openVideoPlan(page, locale);
      const row = page.locator('[data-exercise-row]').first();
      const trigger = row.locator('[data-media-watch]');
      await trigger.scrollIntoViewIfNeeded();
      await trigger.focus();
      const before = await page.evaluate(() => ({
        page: scrollY,
        scrollers: [...document.querySelectorAll<HTMLElement>('*')].filter(e => e.scrollTop > 0).map(e => ({ tag: e.tagName, cls: e.className, top: e.scrollTop })),
        width: document.documentElement.clientWidth,
      }));
      await trigger.press('Enter');
      const dialog = page.locator('[data-media-viewer]');
      await expect(dialog).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.clientWidth), 'opening the viewer must not change the document width').toBe(before.width);
      await expect(dialog).toContainText('Synthetic prescription 1');
      const player = dialog.locator('[data-media-viewer-player]');
      await expect(player).toHaveAttribute('src', source);
      await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.readyState)).toBeGreaterThanOrEqual(2);
      const mediaTiming = await player.evaluate((node: HTMLVideoElement) => ({ duration: node.duration, currentTime: node.currentTime, readyState: node.readyState, seekable: Array.from({ length: node.seekable.length }, (_, i) => [node.seekable.start(i), node.seekable.end(i)]), buffered: Array.from({ length: node.buffered.length }, (_, i) => [node.buffered.start(i), node.buffered.end(i)]) }));
      await testInfo.attach('media-timing', { body: JSON.stringify(mediaTiming), contentType: 'application/json' });
      if (process.env.UZCURE_MEDIA_PROBE) console.log('MEDIA_TIMING', JSON.stringify(mediaTiming));
      await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.currentTime)).toBeGreaterThanOrEqual(0.19);
      const bounds = await dialog.boundingBox();
      expect(bounds!.width).toBeGreaterThan(viewport.width * 0.85);
      expect(bounds!.height).toBeGreaterThan(viewport.height * 0.7);
      expect(bounds!.x).toBeGreaterThanOrEqual(0);
      expect(bounds!.y).toBeGreaterThanOrEqual(0);
      expect(bounds!.x + bounds!.width).toBeLessThanOrEqual(viewport.width + 1);
      expect(bounds!.y + bounds!.height).toBeLessThanOrEqual(viewport.height + 1);
      await expect(dialog.locator('[data-media-play]')).toBeVisible();
      await expect(dialog.locator('[data-media-fullscreen]')).toBeVisible();
      // e1498120: the viewer's footer holds one centred Play action; it never spreads actions apart.
      expect(await dialog.locator('[data-dialog-footer]').evaluate(node => getComputedStyle(node).justifyContent), 'viewer actions stay together rather than inherit public-page footer spacing').toBe('center');
      await expect(dialog.locator('[data-dialog-footer] button')).toHaveCount(1);
      if (viewport.name === 'common-laptop') {
        const accessibility = await new AxeBuilder({ page }).include('[data-media-viewer]').withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze();
        expect(accessibility.violations.filter(issue => issue.impact === 'critical' || issue.impact === 'serious')).toEqual([]);
      }
      if (viewport.name === 'wide-desktop' && locale === 'en') {
        await dialog.locator('[data-media-play]').click();
        await expect.poll(() => player.evaluate((node: HTMLVideoElement) => ({ paused: node.paused, atEnd: Math.abs(node.currentTime - 0.7) < 0.05 }))).toEqual({ paused: true, atEnd: true });
        await player.evaluate((node: HTMLVideoElement) => { node.currentTime = 0; });
        await expect.poll(() => player.evaluate((node: HTMLVideoElement) => node.currentTime)).toBeGreaterThanOrEqual(0.19);
        await dialog.locator('[data-media-fullscreen]').click();
        await expect.poll(() => page.evaluate(() => Boolean(document.fullscreenElement))).toBe(true);
        await page.keyboard.press('Escape');
        await expect.poll(() => page.evaluate(() => Boolean(document.fullscreenElement))).toBe(false);
        await expect(dialog).not.toBeVisible();
        await expect(trigger).toBeFocused();
        await trigger.press('Enter');
        await expect(dialog).toBeVisible();
      }
      for (let i = 0; i < 12; i++) {
        await page.keyboard.press('Tab');
        const focus = await dialog.evaluate(node => ({ contained: node.contains(document.activeElement), tag: document.activeElement?.tagName, role: document.activeElement?.getAttribute('role') }));
        expect(focus.contained, `keyboard focus stays in the viewer (Tab ${i + 1}: ${JSON.stringify(focus)})`).toBe(true);
      }
      await testInfo.attach('large-media-viewer', { body: await page.screenshot(), contentType: 'image/png' });
      await page.keyboard.press('Escape');
      await expect(dialog).not.toBeVisible();
      await expect(trigger).toBeFocused();
      const after = await page.evaluate(() => ({
        page: scrollY,
        scrollers: [...document.querySelectorAll<HTMLElement>('*')].filter(e => e.scrollTop > 0).map(e => ({ tag: e.tagName, cls: e.className, top: e.scrollTop })),
        width: document.documentElement.clientWidth,
      }));
      expect(after).toEqual(before);
      expect(writes).toEqual([]);
    });
  }
}

test('doctor preview and confirmed association share the large viewer', async ({ page }) => {
  await page.setViewportSize({ width: 1366, height: 768 });
  const fixture = await openVideoPlan(page, 'en', false);
  const path = 'phases.0.exercises.0';
  const asset = 'synthetic-asset';
  const contentPath = `/plans/jobs/${PLAN_JOB}/media/${asset}/content`;
  const confirmedSource = `http://127.0.0.1:8000/api${contentPath}`;
  const playbackPath = `/plans/media/playback/${'p'.repeat(160)}`;
  const submissions: Array<{ path: string; body: Record<string, unknown> | null }> = [];
  const contentReads: string[] = [];
  await page.route('**/media/**', async route => {
    const request = route.request();
    const requestPath = new URL(request.url()).pathname;
    if (request.method() === 'GET' && requestPath === `/api${playbackPath}`) return serveVideo(route);
    if (request.method() === 'GET' && requestPath.endsWith('/content')) {
      contentReads.push(requestPath);
      return serveVideo(route);
    }
    let body: Record<string, unknown> | null = null;
    try { body = request.postDataJSON(); } catch { body = null; }
    submissions.push({ path: requestPath, body });
    if (requestPath.endsWith('/playback')) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({ playback_path: playbackPath, expires_at: '2099-01-01T00:00:00+00:00' }) });
    }
    if (requestPath.endsWith('/preview')) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        asset_id: asset, preview_token: 'synthetic-preview', preview_path: contentPath, exercise_path: path,
        patient_id: 42, edit_count: 0, content_type: 'video/webm', content_size: media.length, expires_at: '2099-01-01T00:00:00Z',
      }) });
    }
    if (requestPath.endsWith('/inspect')) {
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        job_id: PLAN_JOB, asset_id: asset, exercise_path: path, edit_count: 0, previewed_at: '2026-10-08T12:00:00+00:00' }) });
    }
    if (requestPath.endsWith('/confirm')) {
      Object.assign(fixture.exercise, { video_url: confirmedSource, has_video: true, video_source: 'doctor_confirmed', media_state: 'available' });
      fixture.review.revision = fixture.review.readiness.revision = 1;
      // The server's confirmed association: contract state bound, lifecycle status awaiting approval.
      Object.assign(fixture.review.exercises[0].media, { state: 'bound', status: 'doctor_url_confirmed_awaiting_approval' });
      Object.assign(fixture.job, { edit_count: 1, review: fixture.review, result: fixture.result });
      return route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify({
        job_id: PLAN_JOB, patient_id: 42, edit_count: 1, asset_id: asset, exercise_path: path,
        video_url: confirmedSource, status: 'confirmed', replayed: false,
      }) });
    }
    return route.fulfill({ status: 404, body: '{}' });
  });
  const kinds = () => submissions.map(entry => entry.path.split('/').at(-1));
  const row = page.locator('[data-exercise-row]').first();
  await row.locator('[data-media-add]').click();
  await row.locator('[data-media-url-input]').fill('https://media.example.invalid/doctor-choice.webm');
  await row.getByRole('button', { name: 'Preview', exact: true }).click();
  const viewer = page.locator('[data-media-viewer]');
  await expect.poll(() => row.locator('[data-media-frame]').evaluate((node: HTMLVideoElement) => node.readyState)).toBeGreaterThanOrEqual(2);
  await expect(viewer.locator('[data-media-viewer-player]')).toHaveAttribute('src', new RegExp(`/api${playbackPath}$`));
  const use = row.getByRole('button', { name: 'Use this demonstration', exact: true });
  await expect(use, 'a decoded preview the doctor has not played is not inspected').toBeDisabled();
  await viewer.locator('[data-media-play]').click();
  await expect.poll(kinds).toEqual(['preview', 'playback', 'inspect']);
  await page.keyboard.press('Escape');
  await row.locator('[data-media-expand]').click();
  await expect(viewer).toBeVisible();
  await expect(viewer).toContainText('Synthetic prescription 1');
  await expect(viewer.locator('[data-media-viewer-player]')).toHaveAttribute('src', new RegExp(`/api${playbackPath}$`));
  await page.keyboard.press('Escape');
  await expect(use).toBeEnabled();
  await use.click();
  await expect(row.locator('[data-media-watch]')).toBeVisible();
  await row.locator('[data-media-watch]').click();
  await expect(viewer).toBeVisible();
  await expect(viewer.locator('[data-media-viewer-player]')).toHaveAttribute('src', new RegExp(`/api${playbackPath}$`));
  await expect(viewer).toContainText('Synthetic prescription 1');
  expect(kinds()).toEqual(['preview', 'playback', 'inspect', 'playback', 'confirm', 'playback']);
  expect(contentReads, 'protected bytes are never fetched whole by script').toEqual([]);
  expect(submissions[0].body).toMatchObject({ exercise_path: path, expected_patient_id: 42, expected_edit_count: 0 });
  expect(submissions[2].body).toEqual({ preview_token: 'synthetic-preview', exercise_path: path, expected_patient_id: 42, expected_edit_count: 0 });
  expect(submissions[4].body).toMatchObject({ exercise_path: path, expected_patient_id: 42, expected_edit_count: 0, preview_token: 'synthetic-preview' });
  await page.keyboard.press('Escape');
});

test('HTTP 200 media either plays the supplied segment within bounds or explicitly refuses it', async ({ page }) => {
  await openVideoPlan(page, 'en');
  await page.route('https://media.example.invalid/**', route => route.fulfill({ status: 200, contentType: 'video/webm', body: media }));
  await page.locator('[data-media-watch]').first().click();
  const viewer = page.locator('[data-media-viewer]');
  const refusal = viewer.locator('[data-media-error]');
  const play = viewer.locator('[data-media-play]');
  // HTTP status does not determine the browser's buffered seek capability.
  // Readiness alone is not success: attempt playback and verify its outcome.
  await expect.poll(async () => await refusal.isVisible() || await play.isEnabled()).toBe(true);
  if (!(await refusal.isVisible())) {
    const player = await viewer.locator('[data-media-viewer-player]').elementHandle();
    expect(player).not.toBeNull();
    await play.click();
    await expect.poll(async () => await refusal.isVisible() || await player!.evaluate(node => { const video = node as HTMLVideoElement; return video.paused && Math.abs(video.currentTime - 0.7) < 0.05; })).toBe(true);
    expect(await player!.evaluate(node => (node as HTMLVideoElement).paused)).toBe(true);
    if (!(await refusal.isVisible())) expect(await player!.evaluate(node => (node as HTMLVideoElement).currentTime)).toBeLessThanOrEqual(0.75);
  }
  if (await refusal.isVisible()) await expect(play).toBeDisabled();
  await page.keyboard.press('Escape');
  await expect(viewer).not.toBeVisible();
});

for (const control of ['custom', 'native'] as const) test(`${control} playback refuses a segment that cannot seek without attempting a seek`, async ({ page }) => {
  const fixture = await openVideoPlan(page, 'en');
  await page.locator('[data-media-watch]').first().click();
  const viewer = page.locator('[data-media-viewer]');
  await expect(viewer.locator('[data-media-play]')).toBeEnabled();
  const player = await viewer.locator('[data-media-viewer-player]').elementHandle();
  expect(player).not.toBeNull();
  // Deterministic capability loss after real decode. The media and native
  // playback events remain real; only the unavailable seek capability is injected.
  await player!.evaluate((element, whichControl) => {
    const node = element as HTMLVideoElement;
    const time = Object.getOwnPropertyDescriptor(HTMLMediaElement.prototype, 'currentTime')!;
    let attempts = 0;
    Object.defineProperty(node, 'seekable', { configurable: true, get: () => ({ length: 0, start() { throw new DOMException('No range', 'IndexSizeError'); }, end() { throw new DOMException('No range', 'IndexSizeError'); } }) });
    Object.defineProperty(node, 'currentTime', { configurable: true, get() { return time.get!.call(node); }, set(value) { attempts++; time.set!.call(node, value); } });
    Object.defineProperty(node, '__attemptedSeeks', { get: () => attempts });
    // Apply capability loss and the attempted action in the same browser task,
    // so an intervening progress event cannot remove the player before the test acts.
    if (whichControl === 'custom') (node.closest('[data-media-viewer]')!.querySelector('[data-media-play]') as HTMLButtonElement).click();
    else void node.play().catch(() => {});
  }, control);
  await expect(viewer.locator('[data-media-error]')).toBeVisible();
  await expect(viewer.locator('[data-media-play]')).toBeDisabled();
  expect(await player!.evaluate(node => { const video = node as HTMLVideoElement & { __attemptedSeeks: number }; return { paused: video.paused, attemptedSeeks: video.__attemptedSeeks }; })).toEqual({ paused: true, attemptedSeeks: 0 });
  expect(fixture.writes).toEqual([]);
  await page.keyboard.press('Escape');
  await expect(viewer).not.toBeVisible();
});

test('retry recovers a failed video while keeping keyboard focus in the viewer', async ({ page }) => {
  await openVideoPlan(page, 'en');
  let failed = false;
  await page.route('https://media.example.invalid/**', route => {
    if (!failed) { failed = true; return route.fulfill({ status: 503, body: '' }); }
    return serveVideo(route);
  });
  await page.locator('[data-media-watch]').first().click();
  const viewer = page.locator('[data-media-viewer]');
  await expect(viewer.locator('[data-media-error]')).toBeVisible();
  await viewer.locator('[data-media-viewer-retry]').click();
  await expect.poll(() => viewer.locator('[data-media-viewer-player]').evaluate((node: HTMLVideoElement) => node.readyState)).toBeGreaterThanOrEqual(2);
  expect(await viewer.evaluate(node => node.contains(document.activeElement)), 'retry must not strand keyboard focus on the inert document').toBe(true);
  await page.keyboard.press('Escape');
  await expect(viewer).not.toBeVisible();
});
