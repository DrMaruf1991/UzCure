import { expect, test } from '@playwright/test';

// Route fixtures only: these tests must never create an actual session.
const roles = [
  ['Doctor', 'doctor', 'today'], ['General practitioner', 'gp', 'gp-today'],
  ['Clinic administrator', 'clinic_admin', 'clinic'], ['Patronage nurse', 'nurse', 'nurse'],
  ['Patient', 'patient', 'patient-today'], ['Caregiver', 'caregiver', 'caregiver'],
];

for (const [label, role, destination] of roles) {
  test(`sign-in chip opens the existing ${role} workspace contract`, async ({ page }) => {
    const posts: unknown[] = [];
    await page.addInitScript(() => localStorage.setItem('uzcure.lang', 'en'));
    await page.route('**/api/**', async route => {
      const pathname = new URL(route.request().url()).pathname;
      if (pathname.endsWith('/auth/workspace-access')) posts.push(route.request().postDataJSON());
      const session = { role, current_clinic_slug: 'qa', csrf_token: 'fixture-chip-csrf', workspace_read_only: true };
      await route.fulfill({ contentType: 'application/json', body: JSON.stringify(
        pathname.endsWith('/auth/workspace-access') || pathname.endsWith('/auth/session-context') ? session : {}
      ) });
    });
    await page.goto('/login');
    await expect(page.getByRole('button', { name: 'System administrator', exact: true })).toHaveCount(0);
    await page.getByRole('button', { name: label, exact: true }).click();
    await expect(page).toHaveURL(new RegExp(`/dashboard/${destination}$`));
    expect(posts).toEqual([{ role }]);
    expect(await page.evaluate(() => ({ clinic: localStorage.getItem('uzcure.currentClinicSlug'), csrf: sessionStorage.getItem('uzcure.csrfToken') })))
      .toEqual({ clinic: 'qa', csrf: 'fixture-chip-csrf' });
  });
}

test('pending role entry cannot double submit and an unavailable workspace can be retried', async ({ page }) => {
  let calls = 0;
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  await page.addInitScript(() => localStorage.setItem('uzcure.lang', 'en'));
  await page.route('**/api/**', async route => {
    if (new URL(route.request().url()).pathname.endsWith('/auth/workspace-access')) {
      calls += 1;
      if (calls === 1) await held;
      return route.fulfill({ status: 503, contentType: 'application/json', body: '{}' });
    }
    return route.fulfill({ contentType: 'application/json', body: '{}' });
  });
  await page.goto('/login');
  const doctor = page.getByRole('button', { name: 'Doctor', exact: true });
  await doctor.evaluate(button => { (button as HTMLButtonElement).click(); (button as HTMLButtonElement).click(); });
  await expect.poll(() => calls).toBe(1);
  await expect(doctor).toBeDisabled();
  await expect(page.getByRole('button', { name: 'Patient', exact: true })).toBeDisabled();
  release();
  await expect(page.locator('[data-screen-label="Brand panel"]').getByRole('alert')).toBeVisible();
  await expect(doctor).toBeEnabled();
  await doctor.click();
  await expect.poll(() => calls).toBe(2);
});
