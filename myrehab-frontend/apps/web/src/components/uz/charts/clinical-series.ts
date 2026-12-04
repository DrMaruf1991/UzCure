/**
 * The truth layer under every clinical chart.
 *
 * Nothing in this file renders. It turns a server payload into the small set of
 * facts a chart is allowed to draw, and it is deliberately the only place that
 * decides what "missing" means — because the mandate's chart rules are
 * arithmetic, not styling, and arithmetic belongs somewhere testable.
 *
 * The rules it enforces, in the order they bite:
 *
 *   1. VERBATIM. `value` is carried through unchanged. Nothing here averages,
 *      smooths, resamples, back-fills or rounds. A chart that shows a number the
 *      server did not send is the defect this product spent months removing from
 *      the API side.
 *
 *   2. MISSING IS NEVER ZERO. A row without a finite numeric `value` is dropped
 *      from the series and counted in `rejected`; it never becomes 0. The caller
 *      can say "3 of 9 readings could not be plotted" instead of drawing a floor.
 *
 *   3. GAPS STAY GAPS. `segments()` marks a join between two consecutive
 *      observations `contiguous` only when they are exactly one calendar day
 *      apart — i.e. when no day without an observation lies between them. Every
 *      other join spans at least one unmeasured day, and the renderer must draw
 *      it as a dashed "no measurement between" connector, never as a solid line.
 *      Note what this rule does NOT do: it invents no cadence and no threshold.
 *      It reads the gap out of the dates the server sent.
 *
 *   4. NO INVENTED CEILING. `domain()` starts at zero — a pain trend drawn from
 *      4 to 8 exaggerates recovery, which is why a truncated clinical y-axis is
 *      banned outright — and takes its top from the server's own `max`
 *      (OutcomeAssessment.score_max) when there is one. Where the server sends
 *      no scale the top is the largest OBSERVED value: that is an extent, which
 *      claims nothing, not a scale ceiling, which would.
 *
 *   5. ONE SCALE PER LINE. Observations whose server `max` disagrees are not the
 *      same measurement. `domain()` returns `null` for them and the chart must
 *      refuse to draw a single line rather than silently plot 7/10 and 70/100 on
 *      one axis. This is the rule that would otherwise ship as a quiet clinical
 *      falsehood.
 *
 * Source contract — GET /api/outcomes/my/chart-data?metric=pain&days=30,
 * app/api/endpoints/outcomes.py:289-362:
 *     { metric: string, unit: string|null,
 *       data: [{ date: "YYYY-MM-DD", value: number, max: number|null }] }
 * Days on which nothing was assessed are ABSENT from `data`; the handler builds
 * the array straight from the query rows and zero-fills nothing. That server
 * honesty is precisely what rule 3 exists to preserve on screen.
 */

/** One observation, exactly as the server reported it. */
export type Observation = {
  /** The server's own `YYYY-MM-DD`, kept as text for display and traceability. */
  date: string;
  /** UTC midnight of `date`, for ordering and gap arithmetic only. */
  time: number;
  /** The server's `value`, unmodified. */
  value: number;
  /** The server's `max` for this reading, or null when it sent none. */
  max: number | null;
};

export type ParsedSeries = {
  /** The server's `metric` string, or null. */
  metric: string | null;
  /** The server's `unit` string, or null. Never guessed. */
  unit: string | null;
  /** Plottable observations, oldest first. */
  observations: Observation[];
  /** Rows the server sent that carried no finite value — counted, never zeroed. */
  rejected: number;
};

const DAY_MS = 86_400_000;
const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})/;

/** UTC midnight of a `YYYY-MM-DD`, or NaN. Parsed explicitly rather than through
 *  `new Date(string)`, whose local-vs-UTC behaviour differs by format and would
 *  make a gap one day wide or two depending on the reader's timezone. */
export function dayStart(date: string): number {
  const m = ISO_DATE.exec(date);
  if (!m) return Number.NaN;
  return Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]));
}

function finite(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

/**
 * Read the payload. Unknown shapes yield an empty series rather than throwing:
 * the caller's "failed" state is for a request that failed, and a 200 carrying
 * something unreadable is reported through `rejected`, not as a crash.
 */
export function parseSeries(payload: unknown): ParsedSeries {
  const root = (payload ?? {}) as Record<string, unknown>;
  const rows = Array.isArray(root.data) ? (root.data as unknown[]) : [];
  const observations: Observation[] = [];
  let rejected = 0;
  for (const row of rows) {
    const r = (row ?? {}) as Record<string, unknown>;
    const date = typeof r.date === "string" ? r.date : "";
    const time = dayStart(date);
    const value = finite(r.value);
    if (!date || Number.isNaN(time) || value === null) {
      rejected += 1;
      continue;
    }
    observations.push({ date, time, value, max: finite(r.max) });
  }
  observations.sort((a, b) => a.time - b.time);
  return {
    metric: typeof root.metric === "string" ? root.metric : null,
    unit: typeof root.unit === "string" && root.unit !== "" ? root.unit : null,
    observations,
    rejected,
  };
}

export type Segment = {
  from: Observation;
  to: Observation;
  /** True only when no day without an observation lies between the two. */
  contiguous: boolean;
  /** Days from `from` to `to`; 1 when contiguous. */
  days: number;
};

/**
 * The joins between consecutive observations, each classified.
 *
 * Two readings on the SAME day (the API can return several, it groups by nothing)
 * are zero days apart and are treated as contiguous: no day is missing between
 * them.
 */
export function segments(observations: readonly Observation[]): Segment[] {
  const out: Segment[] = [];
  for (let i = 1; i < observations.length; i += 1) {
    const from = observations[i - 1];
    const to = observations[i];
    const days = Math.round((to.time - from.time) / DAY_MS);
    out.push({ from, to, days, contiguous: days <= 1 });
  }
  return out;
}

export type Domain = {
  min: 0;
  max: number;
  /** True when `max` is the server's own scale, false when it is the observed extent. */
  fromServer: boolean;
};

/**
 * The y-axis. Always zero-based. Returns null when the readings do not share one
 * scale, which is the signal to refuse the line and show the table instead.
 */
export function domain(observations: readonly Observation[]): Domain | null {
  if (observations.length === 0) return null;
  const declared = new Set(observations.map((o) => o.max).filter((m): m is number => m !== null && m > 0));
  if (declared.size > 1) return null;
  if (declared.size === 1) {
    const [max] = [...declared];
    // A reading above its own declared maximum is not a scale we can trust to
    // bound the axis; fall back to the observed extent so nothing is clipped.
    const highest = Math.max(...observations.map((o) => o.value));
    return highest > max ? { min: 0, max: highest, fromServer: false } : { min: 0, max, fromServer: true };
  }
  const highest = Math.max(...observations.map((o) => o.value), 0);
  return { min: 0, max: highest > 0 ? highest : 1, fromServer: false };
}

/**
 * Axis ticks, always including both ends.
 *
 * A clinical scale is usually integral — NRS 0-10, a 0-100 index — and a tick at
 * 2.5 on a 0-10 pain scale invites a reader to place a reading at half a point
 * the instrument does not have. So an integral domain gets an integral step
 * chosen from 1/2/5 and their decades; anything else falls back to even
 * division. A tick is a position on the axis and never a clinical threshold:
 * nothing here emphasises one, and no band is drawn between any two.
 */
export function ticks(d: Domain, count = 5): number[] {
  const span = d.max - d.min;
  const out: number[] = [];
  if (Number.isInteger(d.max) && span > 0) {
    const rough = span / Math.max(1, count - 1);
    const magnitude = 10 ** Math.floor(Math.log10(rough));
    const step = [1, 2, 5, 10].map((m) => m * magnitude).find((s) => s >= rough) ?? magnitude * 10;
    for (let v = d.min; v < d.max; v += step) out.push(Number(v.toFixed(4)));
    if (out[out.length - 1] !== d.max) out.push(d.max);
    return out;
  }
  const steps = Math.max(1, count - 1);
  for (let i = 0; i <= steps; i += 1) {
    const v = d.min + (span * i) / steps;
    out.push(Number.isInteger(v) ? v : Number(v.toFixed(2)));
  }
  return out;
}

export type StrokeRun = {
  /** Series key for the renderer; unique within one chart. */
  key: string;
  /** True when this run spans at least one day with no observation. */
  dashed: boolean;
  /** One entry per observation: the value inside this run, null outside it. */
  values: (number | null)[];
  /** Inclusive observation indices this run covers. */
  from: number;
  to: number;
};

/**
 * The stroke runs a truthful line is drawn from — one path per run of joins of
 * the same kind, and never one path over the whole series.
 *
 * THE BUG THIS REPLACES, because it is the exact mistake this rule exists to
 * catch and it was made here first. The obvious implementation is two series —
 * "solid" and "dashed" — where a point belongs to whichever kind of join touches
 * it, relying on `connectNulls={false}` to break the paths. It is wrong, and the
 * barrier caught it in Chrome. With observations one day apart, then seven days
 * apart, then one day apart, EVERY point touches a solid join, so the solid
 * series contains no nulls at all and the renderer draws one unbroken line
 * straight across the six unmeasured days — the precise clinical falsehood the
 * dashing was added to prevent.
 *
 * A run cannot make that mistake: it carries values only between `from` and `to`
 * and null everywhere else, so its path begins and ends on real observations and
 * can reach no further.
 */
export function strokeRuns(observations: readonly Observation[]): StrokeRun[] {
  const segs = segments(observations);
  const runs: StrokeRun[] = [];
  let start = 0;
  while (start < segs.length) {
    const dashed = !segs[start].contiguous;
    let end = start;
    while (end + 1 < segs.length && segs[end + 1].contiguous === segs[start].contiguous) end += 1;
    const from = start;
    const to = end + 1;
    runs.push({
      key: `run${runs.length}`,
      dashed,
      from,
      to,
      values: observations.map((o, i) => (i >= from && i <= to ? o.value : null)),
    });
    start = end + 1;
  }
  return runs;
}

/** True when at least one join spans a day with no observation. Drives the
 *  legend entry, so the dashed convention is never on screen unexplained. */
export function hasGap(observations: readonly Observation[]): boolean {
  return segments(observations).some((s) => !s.contiguous);
}
