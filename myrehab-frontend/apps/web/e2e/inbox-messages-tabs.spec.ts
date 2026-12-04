import { expect, test, type Page } from '@playwright/test';

/**
 * DD-11 Inbox rebuild barrier: human communication (Patients / Care Team /
 * GP-Patronage Nurse / MDT / Archived) is rendered as a distinct, tabbed
 * "Messages" section, separate from the automated notification/alert feed
 * DoctorInboxGate renders below it. Tabs the backend has no surface for yet
 * (Care Team, GP/Patronage Nurse, Archived) show an honest "not available"
 * panel rather than a fabricated empty list indistinguishable from "no data".
 */

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

async function mockInboxAndMessages(page: Page) {
  await page.route('**/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname.replace(/^\/api/, '');
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });

    if (path === '/auth/session-context')
      return json({ role: 'doctor', current_clinic_slug: 'qa', workspace_read_only: false });

    // Messages (human communication)
    if (path === '/messages/conversations') {
      return json([
        {
          patient_id: 42,
          patient_name: 'Aziz Yusupov',
          last_message: 'Knee pain increased after yesterday’s session.',
          last_message_at: '2026-09-14T08:00:00Z',
          unread_count: 2,
          patient_last_seen_at: '2026-09-14T07:50:00Z',
        },
      ]);
    }
    if (path === '/messages/patient/42') {
      return json([
        {
          id: 1,
          sender_role: 'patient',
          sender_name: 'Aziz Yusupov',
          content: 'Knee pain increased after yesterday’s session.',
          message_type: 'text',
          created_at: '2026-09-14T08:00:00Z',
          read_at: null,
          is_mine: false,
          is_deleted: false,
        },
      ]);
    }
    if (path === '/mdt/teams/my') {
      return json([{ id: 9, clinic_id: 1, patient_id: 42, team_name: 'MDT Team — 42', lead_doctor_id: 5, is_active: true, created_at: '2026-09-01T00:00:00Z', members: [] }]);
    }
    if (path === '/mdt/teams/9/chat/unread-count') return json({ unread_count: 3 });
    if (path === '/mdt/teams/9/chat/messages') {
      return json([
        {
          id: 1,
          team_id: 9,
          sender_id: 5,
          sender_name: 'Dr. Aliyeva',
          message_type: 'text',
          content: 'Let’s hold weight-bearing progression this week.',
          reply_to_message_id: null,
          created_at: '2026-09-14T09:00:00Z',
          is_edited: false,
          is_mine: false,
          is_read: true,
        },
      ]);
    }

    // Notification/alert feed underneath (must still load independently)
    if (path === '/inbox/summary')
      return json({ alerts: 0, notifications: 0, total: 0, scope: { role: 'doctor', clinic_id: 1 } });
    if (path === '/inbox/unread-count') return json({ unread_count: 0, unresolved_alert_count: 0, by_severity: {} });
    if (path === '/inbox/' && request.method() === 'GET')
      return json({ total: 0, unread_count: 0, unresolved_count: 0, page: 1, limit: 24, has_more: false, items: [] });
    if (path === '/plans/jobs') return json({ items: [], total: 0, limit: 24, has_next: false, next_cursor: null });

    return json({ detail: `Unhandled test endpoint: ${path}` }, 404);
  });
}

test('Inbox separates human messages (tabs) from the automated notification feed below', async ({ page }) => {
  await mockInboxAndMessages(page);
  await page.goto(`${basePath}/dashboard/inbox`, { waitUntil: 'domcontentloaded' });

  const tabs = page.getByRole('tablist', { name: 'Direct communication' });
  await expect(tabs.getByRole('tab', { name: 'Patients' })).toBeVisible();
  await expect(tabs.getByRole('tab', { name: 'Care Team' })).toBeVisible();
  await expect(tabs.getByRole('tab', { name: 'GP / Patronage Nurse' })).toBeVisible();
  await expect(tabs.getByRole('tab', { name: 'MDT' })).toBeVisible();
  await expect(tabs.getByRole('tab', { name: 'Archived' })).toBeVisible();

  // Patients tab is selected by default and lists the real conversation.
  await expect(page.getByText('Aziz Yusupov')).toBeVisible();
  await expect(page.getByText('2 unread')).toBeVisible();

  // The automated notification/alert feed is the Inbox's other view
  // (?view=alerts), one tab away, never mixed into the conversations.
  await page.getByRole('tab', { name: 'Alerts and plans' }).click();
  await expect(page).toHaveURL(/view=alerts/);
  await expect(page.getByRole('heading', { name: 'Alerts and plans requiring review' })).toBeVisible();
  await expect(page.getByText('No inbox items right now.', { exact: true })).toBeVisible();
});

test('Patients tab opens a thread with patient context and a deep link', async ({ page }) => {
  await mockInboxAndMessages(page);
  await page.goto(`${basePath}/dashboard/inbox`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Open conversation' }).first().click();
  await expect(page.getByRole('heading', { name: 'Aziz Yusupov' })).toBeVisible();
  // The list stays beside the open thread, so its preview repeats the text:
  // the message is read in the thread (the conversation's message list).
  await expect(page.locator('main [data-message-thread]').getByText('Knee pain increased after yesterday’s session.')).toBeVisible();
  await expect(page.getByRole('link', { name: 'Open patient' })).toHaveAttribute('href', '/dashboard/patient-chart?patient_id=42');
});

test('MDT tab lists team threads with unread counts and opens the discussion', async ({ page }) => {
  await mockInboxAndMessages(page);
  await page.goto(`${basePath}/dashboard/inbox`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('tab', { name: 'MDT' }).click();
  await expect(page.getByText('MDT Team — 42')).toBeVisible();
  await expect(page.getByText('3 unread')).toBeVisible();
  await page.getByRole('button', { name: 'Open conversation' }).click();
  await expect(page.getByText('Let’s hold weight-bearing progression this week.')).toBeVisible();
});

test('Care Team, GP/Patronage Nurse and Archived tabs are honest about missing backend surfaces', async ({ page }) => {
  await mockInboxAndMessages(page);
  await page.goto(`${basePath}/dashboard/inbox`, { waitUntil: 'domcontentloaded' });

  await page.getByRole('tab', { name: 'Care Team' }).click();
  await expect(page.getByText('Direct clinician-to-clinician messaging is not available', { exact: false })).toBeVisible();

  await page.getByRole('tab', { name: 'GP / Patronage Nurse' }).click();
  await expect(page.getByText('A dedicated GP / patronage nurse channel is not available', { exact: false })).toBeVisible();

  await page.getByRole('tab', { name: 'Archived' }).click();
  await expect(page.getByText('Archived conversations are not retrievable', { exact: false })).toBeVisible();
});

const locales = [
  { code: 'en', patients: 'Patients', gp: 'GP / Patronage Nurse' },
  { code: 'uz', patients: 'Bemorlar', gp: 'OTM / Patronaj hamshira' },
  { code: 'ru', patients: 'Пациенты', gp: 'ВОП / патронажная медсестра' },
  { code: 'uz-Cyrl', patients: 'Беморлар', gp: 'ОТМ / Патронаж ҳамшира' },
] as const;

for (const locale of locales) {
  test(`Messages tabs localize in ${locale.code}, MDT stays the English product name`, async ({ page }) => {
    await page.addInitScript((language) => localStorage.setItem('uzcure.lang', language), locale.code);
    await mockInboxAndMessages(page);
    await page.goto(`${basePath}/dashboard/inbox`, { waitUntil: 'domcontentloaded' });
    // The first tablist is the Inbox's view switcher; the channels are the second.
    const tabs = page.getByRole('tablist').nth(1);
    await expect(tabs.getByRole('tab', { name: locale.patients })).toBeVisible();
    await expect(tabs.getByRole('tab', { name: locale.gp })).toBeVisible();
    await expect(tabs.getByRole('tab', { name: 'MDT', exact: true })).toBeVisible();
  });
}

const viewports = [
  { name: '1366x768', width: 1366, height: 768, dpr: 1 },
  { name: '1920x1080', width: 1920, height: 1080, dpr: 1 },
  { name: '1536x864@1.25', width: 1229, height: 691, dpr: 1.25 },
] as const;

for (const viewport of viewports) {
  test(`Messages tabs have no horizontal overflow at ${viewport.name}`, async ({ browser }) => {
    const context = await browser.newContext({
      viewport: { width: viewport.width, height: viewport.height },
      deviceScaleFactor: viewport.dpr,
    });
    const page = await context.newPage();
    await mockInboxAndMessages(page);
    await page.goto(`${basePath}/dashboard/inbox`, { waitUntil: 'domcontentloaded' });
    await expect(page.getByRole('tab', { name: 'Patients' })).toBeVisible();
    const overflow = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
    }));
    expect(overflow.scrollWidth, JSON.stringify(overflow)).toBeLessThanOrEqual(overflow.clientWidth + 1);
    await context.close();
  });
}
