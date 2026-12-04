/* A Playwright run builds or drives the app against an API. Pointed at
 * production it signs in and reads real patients' jobs (review-frontend §8.1).
 * The config now has NO API default and no production allow flag: the
 * production network barrier (e2e/support/production-barrier.ts, its own
 * recurrence spec production-network-barrier.spec.ts) refuses a missing or
 * production API base when the config loads. */
import { spawnSync } from 'node:child_process';
import { readFileSync } from 'node:fs';

import { expect, test } from '@playwright/test';

import config from '../playwright.config';
import { BARRIER_MESSAGE } from './support/production-barrier';

test('the build talks to the API base it was given, never to a default', () => {
  const server = config.webServer as { env?: Record<string, string> } | undefined;
  test.skip(!server, 'PLAYWRIGHT_BASE_URL drives a running build; no webServer is configured');
  expect(server?.env?.NEXT_PUBLIC_API_BASE_URL).toBe(process.env.NEXT_PUBLIC_API_BASE_URL?.trim().replace(/\/$/, ''));
});

test('a build aimed at a non-loopback API refuses to start, even with the retired allow flag', () => {
  // `npx` is `npx.cmd` on Windows, which execFileSync cannot spawn (ENOENT):
  // the child never ran and this guard could only fail for the wrong reason.
  // Run the Playwright CLI with this Node directly.
  const result = spawnSync(process.execPath, ['node_modules/@playwright/test/cli.js', 'test', '--list', 'e2e/playwright-config-guard.spec.ts'], {
    cwd: process.cwd(),
    env: { ...process.env, NEXT_PUBLIC_API_BASE_URL: 'https://192.0.2.1/api', PLAYWRIGHT_BASE_URL: '', PLAYWRIGHT_ALLOW_PRODUCTION: '1', UZCURE_LIVE_READ: '' },
    encoding: 'utf8',
  });
  expect(`${result.stdout}${result.stderr}`).toContain(BARRIER_MESSAGE);
  expect(result.status).not.toBe(0);
});

/* The P3 live gates sign in and read /plans/jobs. Named with production URLs
 * in package.json, `npm run` pointed them at uzcure.com and any hosts passed
 * after it were ignored (final review I4). They are told where to run. */
test('the live gates are told where to run, and none of them defaults to production', () => {
  const scripts = (JSON.parse(readFileSync('package.json', 'utf8')) as { scripts: Record<string, string> }).scripts;
  for (const name of ['test:stage-budget', 'test:design-ledger', 'test:held-run']) {
    expect(scripts[name], name).toBeTruthy();
    expect(scripts[name], name).not.toMatch(/uzcure\.com/);
  }
  // Read before it is run: with a production default, running it would sign in there.
  expect(readFileSync('scripts/check-held-run-live.mjs', 'utf8')).not.toMatch(/["']https:\/\/(api\.)?uzcure\.com/);
  const held = spawnSync('node', ['scripts/check-held-run-live.mjs'], { encoding: 'utf8', timeout: 20_000 });
  expect(held.status).toBe(2);
  expect(held.stdout).toContain('usage: node scripts/check-held-run-live.mjs <app> <api>');
});

/* The same failure mode, in five older live probes the re-review found still
 * named production in package.json. Each one needs its hosts. */
const OLDER_LIVE_PROBES = {
  'test:plan-screen-matrix': 'scripts/check-plan-screen-matrix.mjs',
  'test:progression-live': 'scripts/check-progression-live.mjs',
  'test:screen-fit': 'scripts/check-screen-fit.mjs',
  'test:plan-content-on-screen': 'scripts/check-plan-content-reaches-the-screen.mjs',
  'test:three-screens-live': 'scripts/check-three-screens-live.mjs',
} as const;

for (const [name, file] of Object.entries(OLDER_LIVE_PROBES)) {
  test(`${name} is told where to run and refuses to start without its hosts`, () => {
    const scripts = (JSON.parse(readFileSync('package.json', 'utf8')) as { scripts: Record<string, string> }).scripts;
    expect(scripts[name]).toBe(`node ${file}`);
    // Read before it is run, as above.
    expect(readFileSync(file, 'utf8')).not.toMatch(/["']https:\/\/(api\.)?uzcure\.com/);
    const run = spawnSync('node', [file], { encoding: 'utf8', timeout: 20_000 });
    expect(run.status).toBe(2);
    expect(run.stdout).toContain(`usage: node ${file} <app`);
  });
}

/* FINAL ledger F11 / PRES-002: the named desktop projects (1440x1000, 1024x820)
 * are not the acceptance profiles, so every ledger profile must exist as its own
 * real-Chrome project at the exact CSS viewport — or a "P0" run is a label. */
test('every ledger desktop profile is a real-Chrome project at its exact viewport', () => {
  const ledger: Array<[string, number, number]> = [
    ['p0-office-1440x900', 1440, 900],
    ['p0-common-1366x768', 1366, 768],
    ['p0-laptop-1280x800', 1280, 800],
    ['p0-chromebook-1365x768', 1365, 768],
    ['p0-compact-1180x720', 1180, 720],
    ['p0-wide-1920x1080', 1920, 1080],
    ['p1-medium-1536x864', 1536, 864],
    ['p1-medium-1600x900', 1600, 900],
    ['p1-tablet-web-1024x768', 1024, 768],
  ];
  const projects = config.projects ?? [];
  for (const [name, width, height] of ledger) {
    const project = projects.find((p) => p.name === name);
    expect(project, `project ${name}`).toBeTruthy();
    expect(project?.use?.viewport, name).toEqual({ width, height });
    expect(project?.use?.channel, name).toBe('chrome');
  }
});
