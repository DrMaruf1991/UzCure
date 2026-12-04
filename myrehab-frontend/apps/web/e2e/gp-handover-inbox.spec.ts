import { expect, test, type Page } from '@playwright/test';

/**
 * PAGE-029 / FLOW-006: the GP receives, reads and acknowledges a hospital-to-home handover
 * through the existing care-transition contract (be care_transition_api.py). Before this
 * surface the web had no caller of /care-transitions at all; the API flow is recorded in
 * evidence/opus-3/flows/flow006.json.
 *
 * Asserted: declared section states are stated (unknown / none-confirmed never look empty),
 * safety-critical gaps are named, a draft never renders, acknowledgement is ONE request whose
 * result comes from the server (no optimistic flip), and a refused acknowledgement says why.
 * Boundary-mocked (Layer B) with payload shapes captured from the local API.
 */
const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';

const locales = [
  { code: 'en', inbox: 'Handover packets received', open: 'Open handover', ack: 'Acknowledge receipt', awaiting: 'Awaiting acknowledgement', acked: 'Acknowledged', unknown: 'Not known — the sender declared this section unknown', none: 'None — confirmed by the sender', gap: 'Safety-critical sections not known: Reconciled medications', medications: 'Reconciled medications', forbidden: 'Only a current member of the receiving practice may acknowledge this handover.', type: 'Specialist to family doctor' },
  { code: 'ru', inbox: 'Полученные пакеты передачи', open: 'Открыть передачу', ack: 'Подтвердить получение', awaiting: 'Ожидает подтверждения', acked: 'Подтверждено', unknown: 'Неизвестно — отправитель указал, что сведений нет', none: 'Нет — подтверждено отправителем', gap: 'Неизвестны разделы, важные для безопасности: Сверенный список лекарств', medications: 'Сверенный список лекарств', forbidden: 'Подтвердить эту передачу может только действующий участник принимающей практики.', type: 'От специалиста к семейному врачу' },
  { code: 'uz', inbox: 'Qabul qilingan topshirish paketlari', open: 'Topshirishni ochish', ack: 'Qabul qilinganini tasdiqlash', awaiting: 'Tasdiqlash kutilmoqda', acked: 'Tasdiqlangan', unknown: 'Nomaʼlum — joʻnatuvchi bu boʻlim nomaʼlum ekanini koʻrsatgan', none: 'Yoʻq — joʻnatuvchi tasdiqlagan', gap: 'Xavfsizlik uchun muhim boʻlimlar nomaʼlum: Solishtirilgan dori-darmonlar', medications: 'Solishtirilgan dori-darmonlar', forbidden: 'Bu topshirishni faqat qabul qiluvchi amaliyotning amaldagi aʼzosi tasdiqlashi mumkin.', type: 'Mutaxassisdan oilaviy shifokorga' },
  { code: 'uz-Cyrl', inbox: 'Қабул қилинган топшириш пакетлари', open: 'Топширишни очиш', ack: 'Қабул қилинганини тасдиқлаш', awaiting: 'Тасдиқлаш кутилмоқда', acked: 'Тасдиқланган', unknown: 'Номаълум — жўнатувчи бу бўлим номаълум эканини кўрсатган', none: 'Йўқ — жўнатувчи тасдиқлаган', gap: 'Хавфсизлик учун муҳим бўлимлар номаълум: Солиштирилган дори-дармонлар', medications: 'Солиштирилган дори-дармонлар', forbidden: 'Бу топширишни фақат қабул қилувчи амалиётнинг амалдаги аъзоси тасдиқлаши мумкин.', type: 'Мутахассисдан оилавий шифокорга' },
] as const;

const SECTIONS = ['treatment_reason', 'problems', 'procedures', 'reconciled_medications', 'rehab_phase_plan', 'restrictions', 'monitoring', 'pending_investigations', 'appointments', 'red_flags', 'functional_status', 'local_contact', 'responsible_team', 'coordination_details'];
const states: Record<string, string> = Object.fromEntries(SECTIONS.map((key) => [key, 'present']));
states.procedures = 'none_confirmed';
states.reconciled_medications = 'unknown';

function packet(status: string, extra: Record<string, unknown> = {}) {
  return {
    id: 7, patient_id: 1, transition_type: 'specialist_to_gp', status, version: 1, root_id: 7, supersedes_id: null, sender_clinic_id: 1, sender_user_id: 1, receiver_org_id: 1, receiver_clinic_id: null,
    created_at: '2026-09-17T15:47:39+05:00', sent_at: '2026-09-17T15:48:00+05:00', acknowledged_at: status === 'acknowledged' ? '2026-09-17T16:02:00+05:00' : null, acknowledged_by_user_id: status === 'acknowledged' ? 6 : null,
    section_states: states, unresolved_conflicts: [],
    completeness: { is_complete: false, unknown_sections: ['reconciled_medications'], safety_critical_unknown: ['reconciled_medications'], has_safety_critical_gap: true, declared_sections: 13, total_sections: 14 },
    ...extra,
  };
}

async function mock(page: Page, language: string, ackStatus: 200 | 403) {
  await page.addInitScript((code) => localStorage.setItem('myrehab_lang', code), language);
  await page.route('**/api/auth/session-context', (route) => route.fulfill({ json: { role: 'gp', full_name: 'O3 GP', current_clinic_slug: 'main', authenticated: true } }));
  const item = { assignment_id: 1, patient_id: 1, patient_name: 'O3 Shahnoza Ergasheva-Mirzaahmedova', handover_state: 'treatment_center', queue: 'handover', acknowledged_at: null, first_contact_at: null, territory: { id: 1, code: 'o3', name: 'O3 territory' }, organization: { id: 1, code: 'o3_fp', name: 'O3 family practice' }, access_basis: 'named_holder' };
  await page.route('**/api/territory/queues/handover', (route) => route.fulfill({ json: { items: [item], summary: { total: 1 } } }));
  let acknowledged = false;
  const ackRequests: string[] = [];
  const detailRequests: string[] = [];
  await page.route('**/api/care-transitions/inbox/1**', (route) => route.fulfill({ json: { org_id: 1, total: 2, packets: [
    packet(acknowledged ? 'acknowledged' : 'sent', { content: undefined }),
    // A draft must never render even if a server ever returned one.
    { ...packet('draft'), id: 8, patient_id: 99 },
  ] } }));
  await page.route('**/api/care-transitions/7', (route) => {
    detailRequests.push(route.request().url());
    return route.fulfill({ json: packet(acknowledged ? 'acknowledged' : 'sent', { content: {
      treatment_reason: 'O3 Chap tizza boʻgʻimini toʻliq endoprotezlash (TKA) 2026-09-10; erta reabilitatsiya. / O3 Тотальное эндопротезирование левого коленного сустава.',
      red_flags: 'O3 Boldir shishi va ogʻrigʻi, hansirash, chokdan yiring, harorat >38°C — darhol shifokorga.',
    } }) });
  });
  await page.route('**/api/care-transitions/7/acknowledge', async (route) => {
    ackRequests.push(route.request().method());
    await new Promise((resolve) => setTimeout(resolve, 400));
    if (ackStatus === 403) return route.fulfill({ status: 403, json: { success: false, error: { code: 'FORBIDDEN', message: 'only a current member of the receiving organisation may acknowledge this handover' } } });
    acknowledged = true;
    return route.fulfill({ json: packet('acknowledged') });
  });
  return { ackRequests, detailRequests };
}

for (const locale of locales) {
  test(`GP reads and acknowledges a received handover once (${locale.code})`, async ({ page }) => {
    const { ackRequests } = await mock(page, locale.code, 200);
    await page.goto(`${basePath}/dashboard/gp-returning-home`, { waitUntil: 'domcontentloaded' });
    const inbox = page.getByTestId('gp-handover-inbox');
    await expect(inbox.getByRole('heading', { name: locale.inbox })).toBeVisible();
    await expect(inbox.locator('[data-packet-id]')).toHaveCount(1);
    await expect(inbox.locator('[data-packet-id="8"]')).toHaveCount(0);
    const row = inbox.locator('[data-packet-id="7"]');
    await expect(row).toContainText('O3 Shahnoza Ergasheva-Mirzaahmedova');
    await expect(row).toContainText(locale.type);
    await expect(row).toContainText(locale.awaiting);
    await expect(row).toContainText(locale.gap);

    await row.getByRole('button', { name: locale.open }).click();
    await expect(row.locator('[data-section="reconciled_medications"] [data-section-value]')).toHaveText(locale.unknown);
    await expect(row.locator('[data-section="procedures"] [data-section-value]')).toHaveText(locale.none);
    await expect(row.locator('[data-section="red_flags"] [data-section-value]')).toContainText('O3 Boldir shishi');
    await expect(row.locator('[data-section]')).toHaveCount(14);

    const ack = row.getByRole('button', { name: locale.ack });
    await ack.click();
    // A second press while the first is in flight must not send another acknowledgement.
    await ack.click({ force: true, timeout: 1000 }).catch(() => undefined);
    await expect(row).toContainText(locale.acked);
    await expect(row.getByRole('button', { name: locale.ack })).toHaveCount(0);
    expect(ackRequests).toEqual(['POST']);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= document.documentElement.clientWidth)).toBe(true);
  });
}

test('a refused acknowledgement says why and changes nothing', async ({ page }) => {
  const { ackRequests } = await mock(page, 'en', 403);
  await page.goto(`${basePath}/dashboard/gp-returning-home`, { waitUntil: 'domcontentloaded' });
  const row = page.getByTestId('gp-handover-inbox').locator('[data-packet-id="7"]');
  await row.getByRole('button', { name: locales[0].ack }).click();
  await expect(row.getByRole('alert')).toHaveText(locales[0].forbidden);
  await expect(row).toContainText(locales[0].awaiting);
  await expect(row.getByRole('button', { name: locales[0].ack })).toBeEnabled();
  expect(ackRequests).toEqual(['POST']);
});

test('a packet the server does not release (404, backend c6660a3c) is stated as unavailable, not as a load failure', async ({ page }) => {
  await mock(page, 'uz', 200);
  await page.route('**/api/care-transitions/7', (route) => route.fulfill({ status: 404, json: { success: false, error: { code: 'NOT_FOUND', message: 'care transition packet not found' } } }));
  await page.goto(`${basePath}/dashboard/gp-returning-home`, { waitUntil: 'domcontentloaded' });
  const row = page.getByTestId('gp-handover-inbox').locator('[data-packet-id="7"]');
  await row.getByRole('button', { name: locales[2].open }).click();
  await expect(row.getByRole('status').filter({ hasText: 'Bu topshirish amaliyotingiz uchun mavjud emas.' })).toBeVisible();
  await expect(row.getByRole('alert')).toHaveCount(0);
  await expect(row.locator('[data-section]')).toHaveCount(0);
});
