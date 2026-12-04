/**
 * Selection that cannot narrow a suite in silence.
 *
 * Every barrier in this repository can be pointed at a subset of its matrix
 * through environment variables. Two failure modes follow, and both were found
 * by execution rather than by reading (external review of the OPUS-6 matrices,
 * 2026-09-18; the mandate harness, 2026-09-18):
 *
 *   1. An unknown value filters everything out, or — worse — is iterated as if
 *      it were real. `UZCURE_MATRIX_ROLES=system_admin` registered zero
 *      authenticated cases and reported "2 passed"; `MANDATE_LOCALES=fr`
 *      registered a live matrix cell named "fr" whose session env falls back to
 *      the generic doctor session, so a locale the product does not support
 *      would have produced measurements under that name.
 *   2. A legitimate subset simply omits registrations. Nothing is skipped, so
 *      nothing is reported: the summary looks like a full run with fewer tests.
 *
 * The remedy is the same in both cases: validate the values, and make any
 * narrowing DECLARED, with the declaration checked against what was actually
 * left out. A run that narrows and does not say so fails.
 */

/** Values named in a declaration variable (comma-separated), sorted. */
export function declaredShortfall(declarationEnv: string): string[] {
  return (process.env[declarationEnv] ?? '').split(',').map((s) => s.trim()).filter(Boolean).sort();
}

/**
 * The selection named by `envVar`, or everything when it is unset.
 * An unknown value throws AT REGISTRATION, so it can never become an empty or
 * a fictional matrix.
 */
export function validatedSelection<T extends string>(all: readonly T[], envVar: string): T[] {
  const wanted = (process.env[envVar] ?? '').split(',').map((s) => s.trim()).filter(Boolean);
  if (!wanted.length) return [...all];
  const unknown = wanted.filter((w) => !all.includes(w as T));
  if (unknown.length) throw new Error(`${envVar}: unknown value(s) ${unknown.join(', ')}; allowed ${all.join(', ')}`);
  return all.filter((a) => wanted.includes(a));
}

/**
 * As `validatedSelection`, and any narrowing must be declared by `token` in
 * `declarationEnv` — otherwise the suite refuses to register.
 *
 * Registration time, not test time, on purpose: a suite whose tests are all
 * skipped by an outer guard (the mandate harness skips everything without
 * UZCURE_LIVE_READ) cannot enforce anything from inside a test, because the
 * gate would be skipped with the rest. A throw here fails every configuration,
 * including `--list`. Suites whose tests always run keep their gate as an
 * ordinary prerequisite test, where the failure is reported as a failure.
 */
export function declaredSelection<T extends string>(all: readonly T[], envVar: string, token: string, declarationEnv: string): T[] {
  const selection = validatedSelection(all, envVar);
  if (selection.length === all.length) return selection;
  if (!declaredShortfall(declarationEnv).includes(token)) {
    throw new Error(
      `${envVar} narrows this barrier to ${selection.length} of ${all.length} ${token} (${selection.join(', ')}), ` +
      `which omits cells without reporting them. Declare it: ${declarationEnv} must contain "${token}".`,
    );
  }
  return selection;
}

/**
 * What a declaration must contain, given what was really left out. Callers
 * compare this with `declaredShortfall(declarationEnv)` inside a prerequisite
 * test, so the failure is visible as a failed test rather than a load error.
 */
export function shortfall(parts: Record<string, boolean | string[]>): string[] {
  const out: string[] = [];
  for (const [token, value] of Object.entries(parts)) {
    if (Array.isArray(value)) out.push(...value);
    else if (value) out.push(token);
  }
  return [...new Set(out)].sort();
}
