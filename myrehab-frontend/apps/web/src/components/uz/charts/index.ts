/**
 * The chart layer's public surface.
 *
 * A screen imports from here and nowhere else. `recharts` is imported by exactly
 * one module in this repository (observation-line.tsx), which is reached only
 * through a dynamic import, and `scripts/check-chart-layer-boundary.mjs` fails
 * the build if a second importer appears. That is the whole point of the layer:
 * seven hand-rolled SVGs is how a product gets seven inconsistent charts, and
 * seven direct `recharts` imports is how it gets seven inconsistent ones with a
 * dependency.
 */
export { ChartFrame, type ChartFrameProps, type ChartState } from "./chart-frame";
export { ObservationTrend, type ObservationTrendProps } from "./observation-trend";
export { ObservationTable } from "./observation-table";
export {
  dayStart,
  domain,
  hasGap,
  parseSeries,
  segments,
  strokeRuns,
  ticks,
  type Domain,
  type Observation,
  type ParsedSeries,
  type Segment,
  type StrokeRun,
} from "./clinical-series";
