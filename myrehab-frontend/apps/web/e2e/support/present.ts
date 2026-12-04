import { expect, type Locator } from '@playwright/test';

/**
 * A measurement over a set means nothing on an empty set.
 *
 * Thirty-two runs of the composer geometry specs "passed" or "failed" their
 * attachment assertions with `attachments: 0`, and two patient-safety
 * assertions never executed because their setup selector matched nothing.
 * Before anything is measured over a collection — rows, segments, uploads,
 * submits — the collection is asserted to be there, and its size is handed
 * back so the measurement can be sized to it.
 */
export async function present(locator: Locator, min = 1): Promise<number> {
  const count = await locator.count();
  expect(count, `expected at least ${min} present: ${String(locator)}`).toBeGreaterThanOrEqual(min);
  return count;
}
