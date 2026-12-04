"use client";

/**
 * A longitudinal line over clinical OBSERVATIONS — the only module in this
 * repository that imports the chart library, and the only one that ever should.
 *
 * It is loaded through `next/dynamic` from `lazy-observation-line.tsx`, so the
 * library lands in its own async chunk and costs nothing on a route that shows
 * no chart.
 *
 * WHAT THIS DRAWS, AND WHAT IT REFUSES TO DRAW
 *
 * `type="linear"`, never `monotone` or `natural`. A spline through clinical
 * observations invents values that were never measured — a smooth curve between
 * a pain score of 8 on Monday and 3 on Friday asserts a Wednesday reading of
 * about 5.5 that nobody took. Linear at least admits it is a join; the dashing
 * below is what says so out loud.
 *
 One path per RUN of joins of the same kind (clinical-series.ts / strokeRuns):
 *   - SOLID joins observations on consecutive days. No day is missing between
 *     them, so a straight line between them omits nothing.
 *   - DASHED joins observations with at least one unmeasured day between. The
 *     legend names it "no measurement between", so the reader is told that the
 *     chart does not know what happened in the gap.
 * A run's values are null outside its own span and `connectNulls` is false, so a
 * path cannot reach past the observations it was built to join.
 *
 * Every observation is drawn as its own point, focusable, carrying the exact
 * value in its accessible name. A point with no neighbours still appears — a
 * single reading is a fact, and the line-only rendering would have hidden it.
 *
 * The y-axis is supplied, zero-based, by `domain()`; nothing here computes a
 * scale. No reference band, target line or shaded "normal range" is rendered at
 * all: this product's clinical policy does not supply one for outcome
 * assessments, and a band drawn without one is an invented threshold.
 *
 * Colour is not the only encoding — the line carries a dash pattern, the points
 * carry a shape and a focusable accessible name, and the numbers are in the
 * table below the frame. All colours resolve through `--uz-*` custom properties
 * so a theme switch repaints without a re-render, and so dark mode gets the
 * palette the token file declares for it rather than a saturated clinical red
 * blooming on a dark surface.
 */
import { useMemo } from "react";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, XAxis, YAxis } from "recharts";

import type { Domain, Observation } from "./clinical-series";
import { strokeRuns, ticks as axisTicks } from "./clinical-series";

export type ObservationLineProps = {
  observations: readonly Observation[];
  domain: Domain;
  /** Localised label for each observation's date, aligned by index. */
  dateLabels: readonly string[];
  /** The accessible name of each point — date, value and unit. Aligned by index. */
  pointLabels: readonly string[];
  /** The whole chart's accessible name. */
  groupLabel: string;
  /** Index of the observation currently under the pointer or the focus, or null. */
  activeIndex: number | null;
  onActiveChange: (index: number | null) => void;
};

type Row = { i: number; value: number } & Record<string, number | null>;

const SERIES_STROKE = "hsl(var(--uz-primary))";
const POINT_FILL = "hsl(var(--uz-surface-1))";
const AXIS = "var(--uz-ch-axis)";
const GRID = "var(--uz-ch-grid)";
const RING = "hsl(var(--uz-ring))";

export default function ObservationLine({
  observations,
  domain,
  dateLabels,
  pointLabels,
  groupLabel,
  activeIndex,
  onActiveChange,
}: ObservationLineProps) {
  const runs = useMemo(() => strokeRuns(observations), [observations]);
  const rows = useMemo<Row[]>(
    () =>
      observations.map((o, i) => {
        const row: Row = { i, value: o.value };
        for (const run of runs) row[run.key] = run.values[i];
        return row;
      }),
    [observations, runs],
  );

  const yTicks = useMemo(() => axisTicks(domain), [domain]);

  /* One dot renderer for both stroke series and the point series would draw each
     observation up to three times. Only the point series draws dots. */
  const renderPoint = (props: { cx?: number; cy?: number; index?: number }) => {
    const { cx, cy, index } = props;
    if (typeof cx !== "number" || typeof cy !== "number" || typeof index !== "number") {
      return <g key={`empty-${String(index)}`} />;
    }
    const active = activeIndex === index;
    return (
      <g
        aria-label={pointLabels[index] ?? ""}
        data-point-index={index}
        data-point-value={observations[index]?.value}
        data-point-date={observations[index]?.date}
        key={`point-${index}`}
        onBlur={() => onActiveChange(null)}
        onFocus={() => onActiveChange(index)}
        onMouseEnter={() => onActiveChange(index)}
        onMouseLeave={() => onActiveChange(null)}
        role="img"
        style={{ outline: "none" }}
        tabIndex={0}
      >
        {/* A generous invisible hit area: the visible dot is 4px and neither a
            finger nor a focus ring can be aimed at that. */}
        <circle cx={cx} cy={cy} fill="transparent" r={14} />
        {active ? <circle cx={cx} cy={cy} fill="none" r={9} stroke={RING} strokeWidth={2} /> : null}
        <circle cx={cx} cy={cy} fill={POINT_FILL} r={4.5} stroke={SERIES_STROKE} strokeWidth={2} />
      </g>
    );
  };

  return (
    <div aria-label={groupLabel} className="h-56 w-full" data-chart-canvas="" role="group">
      <ResponsiveContainer height="100%" width="100%">
        {/* accessibilityLayer=false: Recharts otherwise puts role="application"
            and its own tab stop on the surface, which hands the whole chart to
            assistive technology as an opaque widget. Every observation here is
            already an individually focusable node carrying its exact value, and
            two competing keyboard models on one chart is worse than either. */}
        <LineChart
          accessibilityLayer={false}
          data={rows}
          desc={groupLabel}
          margin={{ top: 8, right: 12, bottom: 4, left: 4 }}
          title={groupLabel}
        >
          <CartesianGrid stroke={GRID} vertical={false} />
          <XAxis
            dataKey="i"
            interval="preserveStartEnd"
            stroke={AXIS}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickFormatter={(i: number) => dateLabels[i] ?? ""}
            tickLine={false}
            type="number"
            /* The axis spans the observations that exist. It is not padded out to
               a calendar window, because an empty stretch of axis reads as a
               period that was measured and found flat. */
            domain={[0, Math.max(0, rows.length - 1)]}
            ticks={rows.map((r) => r.i)}
          />
          <YAxis
            allowDecimals
            /* Zero-based, always. `domain` refuses to truncate and refuses to mix
               two scales; nothing here may override it. */
            domain={[domain.min, domain.max]}
            stroke={AXIS}
            tick={{ fill: AXIS, fontSize: 12 }}
            tickLine={false}
            ticks={yTicks}
            width={36}
          />
          {/* One path per RUN of joins of the same kind. A run's values are null
              outside its own span, so its path physically cannot extend past the
              observations it joins — see strokeRuns() for the two-series version
              that could, and did. */}
          {runs.map((run) => (
            <Line
              activeDot={false}
              connectNulls={false}
              dataKey={run.key}
              dot={false}
              /* NOT ANIMATED, for two reasons that point the same way.
                 The mandate forbids animating a value being read for a decision,
                 and a pain trend is exactly that. And Recharts draws its line
                 animation BY ANIMATING strokeDasharray — the very attribute this
                 chart uses to say "no measurement between these dates". For the
                 length of the animation a solid, fully-measured segment would
                 render dashed, which is a clinical falsehood on a timer. There is
                 therefore nothing here for prefers-reduced-motion to switch off. */
              isAnimationActive={false}
              key={run.key}
              stroke={SERIES_STROKE}
              strokeDasharray={run.dashed ? "4 4" : undefined}
              strokeWidth={2}
              type="linear"
            />
          ))}
          <Line
            activeDot={false}
            connectNulls={false}
            dataKey="value"
            dot={renderPoint}
            isAnimationActive={false}
            stroke="none"
            type="linear"
          />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
