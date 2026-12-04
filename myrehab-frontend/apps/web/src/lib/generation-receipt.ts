/**
 * A GENERATE THE BROWSER STOPPED WAITING FOR IS NOT A GENERATE THAT FAILED
 * (UA-1 / AGENT-E E-10).
 *
 * POST /plans/jobs answers 202 only after admission has committed the job:
 * the policy check, the patient-context snapshot with its attached documents,
 * the patient-label check. apiFetch aborts every request at 12 s by default
 * (lib/api.ts), and the composer sent this one with the default, so a slow
 * admission was abandoned by the browser while the server went on to commit
 * the job. The composer then asked for the receipt ONCE, immediately — while
 * the request could still be committing — and on that 404 told the doctor it
 * did not know, inviting an edited second Generate: a second paid generation
 * beside the first.
 *
 * Two parts, both here so the composer cannot use one without the other:
 *  - the request waits as long as admission can take (GENERATION_ADMISSION_TIMEOUT_MS);
 *  - an unanswered request asks for its receipt (same Idempotency-Key) on a
 *    bounded schedule until the job appears, so a job that exists is opened.
 */
export const GENERATION_ADMISSION_TIMEOUT_MS = 60_000;

/** Waits before each receipt read: at once, then backing off, about a minute in all. */
export const RECEIPT_RECOVERY_DELAYS_MS: readonly number[] = [0, 2_000, 4_000, 8_000, 16_000, 30_000];

const wait = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * Ask for the receipt until it is there, the schedule is spent, or the caller
 * no longer wants it (`stillWanted` false: the patient changed, the screen
 * left). Null means no receipt was found — never that no job exists.
 */
export async function awaitReceipt<T>(
  ask: () => Promise<T | null>,
  {
    delays = RECEIPT_RECOVERY_DELAYS_MS,
    sleep = wait,
    stillWanted = () => true,
  }: { delays?: readonly number[]; sleep?: (ms: number) => Promise<void>; stillWanted?: () => boolean } = {},
): Promise<T | null> {
  for (const delay of delays) {
    if (delay > 0) await sleep(delay);
    if (!stillWanted()) return null;
    const receipt = await ask();
    if (receipt) return receipt;
  }
  return null;
}
