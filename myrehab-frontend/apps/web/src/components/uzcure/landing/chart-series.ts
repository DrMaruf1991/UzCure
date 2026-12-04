/**
 * The analytics samples, lifted from uzcure-static/index.html.
 *
 * The three period tables are all still here although the card only reads
 * `hafta`: they are data, not design, and the monthly and yearly curves cost
 * nothing to keep next to the one in use.
 *
 * The twelve SVG path strings that drew the old chart panel are not — the card
 * builds its sparkline from these numbers instead.
 */
export type ChartPeriod = 'hafta' | 'oy' | 'yil';

/**
 * One entry per point on the week, month or year.
 *
 * `flow` is `moveGuide()`'s table from js/landing.js verbatim. `adherence` is
 * not in that file — the source only ever read out the solid series — so it was
 * recovered from the dashed SVG path, whose cubic segments ended exactly on the
 * same x positions as the samples: `value = (196 - y) / 168`, the mapping
 * `moveGuide()` used in reverse. Every node lands within 0.0002 of a clean two
 * decimals, which is the rounding already in the path coordinates, so these are
 * the authored numbers rather than a curve read off a picture.
 *
 * Both series are shares of a target, drawn on one 0–1 axis; the panel renders
 * them as percentages.
 */
export const CHART_VALUES: Record<ChartPeriod, { flow: number[]; adherence: number[] }> = {
  hafta: {
    flow: [0.42, 0.55, 0.48, 0.66, 0.6, 0.8, 0.72],
    adherence: [0.3, 0.38, 0.36, 0.47, 0.45, 0.58, 0.55],
  },
  oy: {
    flow: [0.35, 0.4, 0.38, 0.5, 0.47, 0.58, 0.55, 0.66, 0.62, 0.74, 0.7, 0.84],
    adherence: [0.25, 0.3, 0.29, 0.37, 0.36, 0.44, 0.42, 0.5, 0.49, 0.56, 0.55, 0.64],
  },
  yil: {
    flow: [0.3, 0.36, 0.45, 0.43, 0.52, 0.6, 0.58, 0.67, 0.72, 0.7, 0.8, 0.88],
    adherence: [0.22, 0.27, 0.33, 0.33, 0.4, 0.45, 0.45, 0.51, 0.55, 0.55, 0.61, 0.68],
  },
};
