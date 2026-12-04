/**
 * One PQRST cycle, as a function of where you are inside it.
 *
 * `phase` is a position in the beat expressed as a fraction: 0 is the start of
 * a cycle, 1 the start of the next. The return value is the trace's height in
 * the same units, roughly -0.35 to 1, with the R peak at 1.
 *
 * Five Gaussian bumps: the P wave, then the Q dip, the R spike and the S dip
 * that make up the QRS complex, then the T wave. The fifteen numbers are the
 * shape itself, lifted from `drawEcg` in uzcure-static/js/landing.js, and both
 * screens that draw an ECG had their own byte-identical copy of them.
 *
 * Only the shape is shared. Everything that makes each trace its own — period,
 * speed, amplitude, trail length, how it fades, the ring at the R peak — stays
 * with the component, because those are the parts the two deliberately differ
 * on.
 */
export function pqrst(phase: number): number {
  const bump = (centre: number, width: number, amp: number) =>
    amp * Math.exp(-((phase - centre) / width) * ((phase - centre) / width));
  return (
    bump(0.14, 0.035, 0.1) -
    bump(0.29, 0.01, 0.12) +
    bump(0.315, 0.012, 1) -
    bump(0.345, 0.012, 0.34) +
    bump(0.54, 0.05, 0.2)
  );
}

/** The phase at `x` for a trace whose cycle is `period` pixels wide. */
export function phaseAt(x: number, period: number): number {
  return (((x % period) + period) % period) / period;
}
