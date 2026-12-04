/**
 * THE CLINICAL TABLE BARRIER, on the first table converted to the column
 * contract: the doctor's attribution ledger inside /dashboard/audit.
 *
 * It fails on `432dda3a` because that table had no sort control of any kind —
 * `th[data-column] button` does not exist there — and it goes on failing if the
 * one property that makes a clinical sort safe is ever lost.
 *
 * THE RULE WITH TEETH. Money arrives from the ledger as a decimal STRING and is
 * printed exactly as sent ("1000.00 UZS"). Ordered as text, 1 000 000 comes
 * below 999, and a doctor reading "largest payout first" reads a lie. So the
 * fixture is chosen so that the string order and the numeric order disagree in
 * both directions, and on every numeric column:
 *
 *     gross        999.00  <  1000.00  <  20000.00      (text: "1000" < "20000" < "999")
 *     your share     8.25  <     9.10  <    10.05       (text: "10.05" < "8.25" < "9.10")
 *     date       2025-12-31 < 2026-01-09                (text order happens to agree; the
 *                                                        epoch sorter is asserted anyway)
 *
 * THE MUTATION THAT PROVES IT BITES — in
 * src/components/doctor-earnings-section.tsx, change the money columns' raw
 * sorter to the formatted text:
 *
 *     sortValue: (row) => moneySortValue(row.gross_subscription_amount),
 *     sortValue: (row) => money(row.gross_subscription_amount, currency),   // <- the mutation
 *
 * Nothing on screen changes — same rows, same formatting, same headers — and
 * "money sorts on the amount, not on the text" fails with
 * ["1000.00 UZS", "20000.00 UZS", "999.00 UZS"].
 */
import { expect, test, type Page } from '@playwright/test';

const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? '';
const LANGS = ['en', 'ru', 'uz', 'uz-Cyrl'] as const;

const LEDGER = [
  {
    id: 1,
    event_type: 'subscription_payment',
    plan_type: 'standard',
    gross_subscription_amount: '1000.00',
    net_eligible_subscription_revenue: '900.00',
    currency: 'UZS',
    reward_rate: '0.33',
    calculated_reward_amount: '10.05',
    eligibility_status: 'eligible',
    compliance_status: 'ok',
    payout_status: 'earned',
    updated_at: '2026-01-09T10:00:00Z',
  },
  {
    id: 2,
    event_type: 'subscription_payment',
    plan_type: 'premium',
    gross_subscription_amount: '999.00',
    net_eligible_subscription_revenue: '899.00',
    currency: 'UZS',
    reward_rate: '0.33',
    calculated_reward_amount: '9.10',
    eligibility_status: 'eligible',
    compliance_status: 'ok',
    payout_status: 'earned',
    updated_at: '2025-12-31T10:00:00Z',
  },
  {
    id: 3,
    event_type: 'reversal',
    plan_type: 'standard',
    gross_subscription_amount: '20000.00',
    net_eligible_subscription_revenue: '18000.00',
    currency: 'UZS',
    reward_rate: '0.33',
    calculated_reward_amount: '8.25',
    eligibility_status: 'excluded',
    compliance_status: 'pending',
    payout_status: 'reversed',
    updated_at: '2026-02-02T10:00:00Z',
  },
];

async function mount(page: Page, lang: string) {
  await page.addInitScript((value) => localStorage.setItem('myrehab_lang', value), lang);
  /* The doctor shell resolves a session, a profile and a verified specialty
     before it renders anything; a 401 on any of them ends the session and the
     route shows the signed-out state instead of the ledger. All three are
     stubbed so this spec is about the TABLE and nothing else. */
  await page.route('**/api/auth/session-context', (route) =>
    route.fulfill({
      json: {
        role: 'doctor',
        user_id: 7,
        full_name: 'Doctor',
        current_clinic_slug: 'main',
        workspace_session: true,
        csrf_token: 'test',
      },
    }),
  );
  await page.route('**/api/auth/me', (route) =>
    route.fulfill({
      json: {
        id: 7,
        role: 'doctor',
        full_name: 'Doctor',
        phone: '+998900000000',
        is_verified: true,
        specialty: 'physical_rehabilitation',
        specialty_verified: true,
      },
    }),
  );
  await page.route('**/api/eb-feed/profession', (route) =>
    route.fulfill({ json: { profession: 'doctor', specialty: 'physical_rehabilitation', specialty_verified: true } }),
  );
  await page.route('**/api/audit/logs**', (route) => route.fulfill({ json: { items: [], total: 0 } }));
  /* The shell's unread badge reads this on every workspace route; unstubbed it
     reaches the proxied API, answers 401 and ends the mocked session mid-test. */
  await page.route('**/api/inbox/unread-count', (route) =>
    route.fulfill({ json: { unread_count: 0, unresolved_alert_count: 0, by_severity: {} } }),
  );
  await page.route('**/api/doctor/rewards/audit', (route) =>
    route.fulfill({
      json: {
        audit_status: 'ok',
        currency: 'UZS',
        total_attributed: '27.40',
        buckets: {},
        reconciliation: {},
        payment_history: [],
        ledger_rows: LEDGER,
      },
    }),
  );
  /* The ledger table lives on the audit's finance tab, fed by /doctor/audit/finance. */
  await page.route('**/api/doctor/audit/finance**', (route) =>
    route.fulfill({
      json: {
        range: { from: '2025-12-01', to: '2026-02-28', timezone: 'Asia/Tashkent' },
        period: 'daily',
        currency: 'UZS',
        currencies: ['UZS'],
        policy: null,
        totals: { new_patients: 0, paying_patients: 0, brought_in: '0.00', earned: '0.00', reversed: '0.00', opening_balance: '0.00', closing_balance: '0.00' },
        periods: [],
        ledger: { items: LEDGER.map((row) => ({ ...row, recorded_at: row.updated_at, patient: null })), total: LEDGER.length, page: 1, limit: 50, total_pages: 1 },
      },
    }),
  );
  await page.goto(`${basePath}/dashboard/audit?tab=finance`, { waitUntil: 'domcontentloaded' });
  await expect(page.locator('[data-table-id="doctor-earnings-ledger"] [data-row]')).toHaveCount(LEDGER.length);
}

const cells = (page: Page, column: string) =>
  page.locator(`[data-table-id="doctor-earnings-ledger"] [data-cell="${column}"]`);
const header = (page: Page, column: string) =>
  page.locator(`[data-table-id="doctor-earnings-ledger"] [data-col-sort="${column}"]`);

test('money sorts on the amount, not on the text', async ({ page }) => {
  await mount(page, 'en');
  await header(page, 'gross').click();
  expect((await cells(page, 'gross').allInnerTexts()).map((s) => s.trim())).toEqual([
    '999.00 UZS',
    '1000.00 UZS',
    '20000.00 UZS',
  ]);
  await header(page, 'gross').click();
  expect((await cells(page, 'gross').allInnerTexts()).map((s) => s.trim())).toEqual([
    '20000.00 UZS',
    '1000.00 UZS',
    '999.00 UZS',
  ]);
});

test("the doctor's own share sorts on the amount, not on the text", async ({ page }) => {
  await mount(page, 'en');
  await header(page, 'reward-amount').click();
  expect((await cells(page, 'reward-amount').allInnerTexts()).map((s) => s.trim())).toEqual([
    '8.25 UZS',
    '9.10 UZS',
    '10.05 UZS',
  ]);
});

test('the date sorts on the instant it names', async ({ page }) => {
  await mount(page, 'en');
  await header(page, 'updated-at').click();
  const ascending = await cells(page, 'updated-at').allInnerTexts();
  expect(ascending[0]).toContain('2025');
  expect(ascending[2]).toContain('2026');
  await header(page, 'updated-at').click();
  const descending = await cells(page, 'updated-at').allInnerTexts();
  expect(descending[0]).toContain('2026');
});

test('the sort direction is announced, not only drawn', async ({ page }) => {
  await mount(page, 'en');
  const th = page.locator('[data-table-id="doctor-earnings-ledger"] th[data-column="gross"]');
  await expect(th).toHaveAttribute('aria-sort', 'none');
  await header(page, 'gross').click();
  await expect(th).toHaveAttribute('aria-sort', 'ascending');
  await header(page, 'gross').click();
  await expect(th).toHaveAttribute('aria-sort', 'descending');
});

test('numbers are right-aligned and tabular; text is not', async ({ page }) => {
  await mount(page, 'en');
  const numeric = await cells(page, 'gross').first().evaluate((el) => {
    const s = getComputedStyle(el);
    return { align: s.textAlign, figures: s.fontVariantNumeric };
  });
  expect(numeric.align).toBe('right');
  /* Digits that change width shift a column of money sideways as it sorts. */
  expect(numeric.figures).toContain('tabular-nums');

  const text = await cells(page, 'event-type').first().evaluate((el) => getComputedStyle(el).textAlign);
  expect(text).toBe('left');
});

test('a hidden column stays hidden for this reader', async ({ page }) => {
  await mount(page, 'en');
  await expect(cells(page, 'plan-type')).toHaveCount(LEDGER.length);
  await page.getByTestId('doctor-earnings-ledger-columns').click();
  await page.getByRole('checkbox', { name: 'Plan', exact: true }).uncheck();
  await expect(cells(page, 'plan-type')).toHaveCount(0);

  await page.reload({ waitUntil: 'domcontentloaded' });
  await expect(page.locator('[data-table-id="doctor-earnings-ledger"] [data-row]')).toHaveCount(LEDGER.length);
  await expect(cells(page, 'plan-type')).toHaveCount(0);
});

test('the header stays put while the ledger scrolls', async ({ page }) => {
  await mount(page, 'en');
  const position = await header(page, 'gross').evaluate(
    (el) => getComputedStyle(el.parentElement as HTMLElement).position,
  );
  expect(position).toBe('sticky');
});

for (const lang of LANGS) {
  test(`every ledger column is labelled and unbroken in ${lang}`, async ({ page }) => {
    await mount(page, lang);
    const defects = await page.evaluate(() => {
      const out: string[] = [];
      const table = document.querySelector('[data-table-id="doctor-earnings-ledger"]');
      if (!table) return ['the ledger table is not on the page'];
      const heads = [...table.querySelectorAll<HTMLElement>('[data-col-sort]')];
      if (heads.length === 0) out.push('no sortable column headers');
      for (const head of heads) {
        const label = (head.textContent ?? '').trim();
        const column = head.getAttribute('data-col-sort') ?? '?';
        /* An untranslated header shows the corpus KEY. Four languages is not a
           post-processing step; a missing entry has to be visible here. */
        if (!label) out.push(`${column}: empty label`);
        if (/^[a-z][A-Za-z]+Col[A-Z]/.test(label)) out.push(`${column}: untranslated key "${label}"`);
        const style = getComputedStyle(head);
        if (style.hyphens !== 'none') out.push(`${column}: hyphens is ${style.hyphens}`);
        if (style.overflowWrap === 'break-word' || style.overflowWrap === 'anywhere') {
          out.push(`${column}: overflow-wrap is ${style.overflowWrap}`);
        }
        if (head.getBoundingClientRect().height < 1) out.push(`${column}: collapsed to zero height`);
      }
      /* Ten columns do not fit a laptop, so the region scrolls — but it must be
         the region, not the page, and a keyboard must be able to reach it. */
      if (document.documentElement.scrollWidth > document.documentElement.clientWidth + 1) {
        out.push('the page scrolls horizontally');
      }
      const region = table.querySelector<HTMLElement>('[role="region"]');
      if (!region) out.push('the scrolling region is not exposed');
      else if (region.tabIndex !== 0) out.push('the scrolling region is not keyboard reachable');
      return out;
    });
    expect(defects).toEqual([]);
  });
}
