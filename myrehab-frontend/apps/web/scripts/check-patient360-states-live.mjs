#!/usr/bin/env node
/**
 * Patient 360 read contract, proved against a running stack and a real browser.
 *
 * The static register (check-patient360-field-coverage.mjs) proves that every
 * field the API can produce has a disposition and that a rendered claim names a
 * reader that exists in the source. It cannot prove the last step: that the
 * value actually reaches the screen, in every language, saying what the server
 * said about it.
 *
 * This does. It signs in as a real doctor, opens a real patient, and reads the
 * DOM against the API response for the same patient, in all four languages.
 *
 * The assertions are about agreement between two independent observations —
 * what the server said, and what the doctor can see — because that is the only
 * pair that can disagree:
 *
 *   1. Every context field the server sent appears on the screen. A field the
 *      screen omits is the original defect: 37 clinical concepts arrived and
 *      none was rendered, and no screenshot showed a hole.
 *   2. Every rendered row carries the state the server stated for it, not one
 *      the client inferred from the value's shape.
 *   3. A field the server called `not_recorded` never renders as a value. This
 *      is the rule that stops missing data becoming "none", "normal" or 0.
 *   4. A field the server called `present` renders its value rather than an
 *      absence marker — the same error in the opposite direction.
 *   5. No state label falls back to the unrecognised-code string in any of the
 *      four languages, which is how a missing translation would surface.
 *
 * Usage: node scripts/check-patient360-states-live.mjs <app> <api> <patientId>
 */

import { chromium } from '@playwright/test';

const [app, api, patientArg] = process.argv.slice(2);
if (!app || !api) {
  console.log('usage: node scripts/check-patient360-states-live.mjs <app> <api> [patientId]');
  process.exit(2);
}
const PATIENT_ID = Number(patientArg ?? 2);
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'];
const DOCTOR = { phone: process.env.UZCURE_TEST_DOCTOR_PHONE ?? '', password: process.env.UZCURE_TEST_DOCTOR_PASSWORD ?? '' };

if (!DOCTOR.phone || !DOCTOR.password) {
  throw new Error('Set UZCURE_TEST_DOCTOR_PHONE and UZCURE_TEST_DOCTOR_PASSWORD before running this live check.');
}

const failures = [];
const fail = (message) => failures.push(message);

// The corpus strings the screen should never show for a state label.
const UNRECOGNISED = /Unrecognised value|Неизвестное значение|Nomaʼlum qiymat|Номаълум қиймат/;

const login = await fetch(`${api}/api/auth/login`, {
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(DOCTOR),
});
if (!login.ok) {
  console.error(`login failed: HTTP ${login.status}`);
  process.exit(1);
}
const { access_token: token } = await login.json();

const browser = await chromium.launch({ channel: 'chrome' });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
const page = await context.newPage();

/*
 * The session must be established INSIDE the browser. Fetching a token in Node
 * proves only that the API will talk to a doctor; it leaves the page signed
 * out, the gate renders its signed-out state, and every field then "fails to
 * render" for a reason that has nothing to do with the contract under test.
 * The login runs as an in-page fetch with credentials included so the cookie
 * lands in this context, which is how the rest of the suite does it.
 */
await page.goto(`${app}/login`, { waitUntil: 'domcontentloaded' });
const signIn = await page.evaluate(
  async ({ base, creds }) => {
    const r = await fetch(`${base}/api/auth/login`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify(creds),
    });
    return r.status;
  },
  { base: api, creds: DOCTOR }
);
if (signIn !== 200) {
  console.error(`in-browser sign-in failed: HTTP ${signIn}`);
  await browser.close();
  process.exit(1);
}

const consoleErrors = [];
page.on('console', (m) => {
  if (m.type() !== 'error') return;
  const text = m.text();
  if (/session-context/.test(text) || /status of 401/.test(text)) return;
  consoleErrors.push(text.slice(0, 160));
});

console.log(`Patient 360 live state contract — patient ${PATIENT_ID}\n`);

for (const lang of LANGS) {
  // The server's own statement, in this language, is the reference.
  const response = await fetch(
    `${api}/api/doctor-patient/patient/${PATIENT_ID}/chart?lang=${encodeURIComponent(lang)}`,
    { headers: { Authorization: `Bearer ${token}` } }
  );
  if (!response.ok) {
    fail(`[${lang}] chart endpoint returned HTTP ${response.status}`);
    continue;
  }
  const chart = await response.json();
  const sent = [...(chart.clinical_context ?? []), ...(chart.rehabilitation_context ?? [])];
  if (!sent.length) {
    fail(`[${lang}] the API sent no context entries at all, so nothing can be proved about the screen`);
    continue;
  }

  await page.goto(`${app}/dashboard/patient-chart?patient_id=${PATIENT_ID}`, {
    waitUntil: 'domcontentloaded',
  });
  await page.evaluate((l) => {
    try {
      localStorage.setItem('uzcure.lang', l);
      localStorage.setItem('myrehab_lang', l);
    } catch { /* private mode */ }
  }, lang);
  consoleErrors.length = 0;
  await page.reload({ waitUntil: 'domcontentloaded' });
  const drew = await page
    .waitForSelector('[data-uz-field]', { timeout: 45000 })
    .then(() => true)
    .catch(() => false);
  if (!drew) {
    fail(`[${lang}] no clinical-record row rendered; the screen shows none of the fields the API sent`);
    continue;
  }

  const rows = await page.$$eval('[data-uz-field]', (nodes) =>
    nodes.map((node) => ({
      field: node.getAttribute('data-uz-field'),
      state: node.getAttribute('data-uz-state'),
      // The value cell, and the state badge, as a doctor reads them.
      valueText: (node.children[1]?.textContent ?? '').trim(),
      stateText: (node.children[2]?.textContent ?? '').trim(),
      // Absent renders an em dash for the eye and words for assistive tech.
      valueIsAbsent: Boolean(node.children[1]?.querySelector('.sr-only')),
    }))
  );

  const onScreen = new Map(rows.map((row) => [row.field, row]));

  for (const entry of sent) {
    const row = onScreen.get(entry.field);
    if (!row) {
      fail(`[${lang}] ${entry.field}: the API sent it (${entry.field_state}) and the screen does not show it`);
      continue;
    }
    if (row.state !== entry.field_state) {
      fail(
        `[${lang}] ${entry.field}: server said "${entry.field_state}", screen shows "${row.state}" — ` +
          'the client is stating a condition the server did not'
      );
    }
    if (entry.field_state === 'not_recorded' && !row.valueIsAbsent) {
      fail(
        `[${lang}] ${entry.field}: server said not_recorded, screen rendered "${row.valueText}" as a value. ` +
          'Missing data must never become a clinical claim.'
      );
    }
    if (entry.field_state === 'present' && row.valueIsAbsent) {
      fail(
        `[${lang}] ${entry.field}: server sent a recorded value and the screen shows an absence marker`
      );
    }
    if (UNRECOGNISED.test(row.stateText)) {
      fail(`[${lang}] ${entry.field}: state label fell back to the unrecognised-code string ("${row.stateText}")`);
    }
    if (!row.stateText) {
      fail(`[${lang}] ${entry.field}: no state label rendered at all`);
    }
  }

  if (consoleErrors.length) {
    fail(`[${lang}] console errors on the patient chart: ${consoleErrors.join(' | ')}`);
  }

  const states = rows.reduce((acc, row) => {
    acc[row.state] = (acc[row.state] ?? 0) + 1;
    return acc;
  }, {});
  console.log(
    `  ${lang.padEnd(8)} ${String(sent.length).padStart(3)} sent · ${String(rows.length).padStart(3)} rendered · ` +
      Object.entries(states)
        .map(([state, n]) => `${state} ${n}`)
        .join(' · ')
  );
}

await browser.close();

if (failures.length) {
  console.error(`\n${failures.length} live-contract failure(s):\n`);
  for (const failure of failures) console.error(`  ${failure}`);
  process.exit(1);
}
console.log('\nEvery field the server stated reached the screen, with the state the server stated, in four languages.');
