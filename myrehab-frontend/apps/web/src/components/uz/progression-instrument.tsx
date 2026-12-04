/**
 * The generation instrument: ONE object, many truthful states.
 *
 * WHAT THIS REPLACES, AND WHY. The previous form was three geometric elements,
 * one per logical model call, that drew together as each finished. It was
 * honest and it was the wrong picture: it showed the doctor the ARCHITECTURE.
 * Three parts, three labels, and a screen whose entire vocabulary was the
 * number of provider calls the backend happens to make. A clinician does not
 * care that a plan takes three calls; they care that the case is being read,
 * that evidence is being found, that the prescription is being individualised,
 * that the result is being checked.
 *
 * So this is one continuous mechanism instead:
 *
 *   outer ring      the run's lifecycle: the phases the server reports done,
 *                   over three. Never a percentage, never a count of
 *                   milestones.
 *   layer arcs      the three logical layers, resolved as the record says each
 *                   passed. They stay resolved; nothing un-draws.
 *   milestone nodes one facet per step the server actually reported, placed on
 *                   the arc of the layer it belongs to. They accumulate.
 *   tick ring       ambient radial movement while the run is live. It carries
 *                   LIVENESS ONLY and is stationary the moment it is not live
 *                   or the reader prefers reduced motion.
 *   core            the state of the run and the number of completed phases —
 *                   the only figure on the instrument.
 *
 * NOTHING HERE ADVANCES ON ITS OWN. Every value is a projection of props the
 * progression computed from the job record. There is no timer inside this file,
 * no interpolation between polls, and no path from "time passed" to "a
 * milestone completed". A run that stalls shows a stationary mechanism with a
 * live tick ring, which is the truth: still working, nothing new reported.
 *
 * MANY VISUAL STATES ARE NOT MANY BACKEND STAGES. The milestones are the steps
 * `report_progress` already emits; drawing more of them richly adds no call, no
 * stage and no cost. The call budget on the delivered plan is what proves that,
 * and it is asserted separately.
 *
 * DEPTH IS REAL, AND IT COSTS NOTHING. The mechanism is not one flat drawing:
 * it is six planes stacked in Z inside a `preserve-3d` stage tilted once,
 * statically. The ground sits at 0, the tick ring at 10, the layer arcs at 24,
 * a RUNNING milestone at 27 and a SETTLED one at 38 -- so a facet the record has
 * resolved literally lifts off the arc that produced it -- and the core rides at
 * 48, counter-rotated so the one number on the instrument still faces the reader
 * square. Nothing spins, drifts or eases on a clock: the tilt and every Z are
 * constants, composited once, and `prefers-reduced-motion` flattens the whole
 * stage back to the flat drawing this replaced.
 *
 * It is CSS transforms on the compositor, not a 3D engine: no Three.js, no
 * canvas, no dependency and no WebGL context on a clinician's Chromebook.
 *
 * SVG and CSS only. Measured in real Chrome against a dependency-free WebGL2
 * prototype of the same geometry (2026-09-06, .probe/instrument-bench.mjs):
 * both hold 60 fps at 1x and 4x CPU throttle; the SVG/CSS instrument costs
 * ~26 ms/s of main thread at 1x on the full screen, the WebGL loop 9-110 ms/s
 * of script plus a dependency this form does not need. Ambient motion is an
 * HTML ring rotated on the compositor, not an SVG animation: an SVG dash-offset
 * sweep forced 60 style recalculations a second and an SVG transform 60 layouts
 * a second; the HTML ring forces neither.
 *
 * Non-visual equivalent: the caller renders the phase list, the activity line
 * and the sr-only state text. This element is aria-hidden, and it is sized in a
 * reserved box so no state changes the frame.
 */
"use client";

import type { CSSProperties } from "react";

export type InstrumentState = "pending" | "active" | "done" | "stopped" | "failed";

export type InstrumentElement = {
  id: string;
  state: InstrumentState;
};

/** One step the server actually reported, in the order it reported them. */
export type InstrumentMilestone = {
  /** The backend step name. Identity only; never rendered here. */
  id: string;
  /** Which of the three layer arcs it belongs to, 0..2. */
  layer: number;
  /** False while it is the one currently running. */
  settled: boolean;
};

type Props = {
  elements: readonly InstrumentElement[];
  /** Steps the ledger has recorded. Drives the nodes only; the outer arc is
      the completed phases. */
  milestones?: readonly InstrumentMilestone[];
  /** The outcome tone once settled: colours the closed form. */
  tone?: "brand" | "ready" | "hold" | "neutral";
  /** Whether the run is being watched live: drives ambient motion only. */
  live?: boolean;
  /** The run lost its worker and is being picked up again. */
  restoring?: boolean;
  size?: number;
  className?: string;
};

const CENTER = 120;
const OUTER = 104; // lifecycle ring
const LAYER = 84; // the three layer arcs
const TICKS = 58; // ambient tick ring
const CORE = 30;

/* The three layer arcs, each a 108-degree span with 12 degrees of gap, starting
   at the top and running clockwise. A layer's milestones sit along its own arc,
   so where a facet appears says which layer produced it without a label. */
const ARC_SPAN = 108;
const ARC_GAP = 12;
const ARC_START = -90 + ARC_GAP / 2;

function at(angleDeg: number, radius: number): [number, number] {
  const a = (angleDeg * Math.PI) / 180;
  return [CENTER + Math.cos(a) * radius, CENTER + Math.sin(a) * radius];
}

/** An SVG arc path on a circle of `radius`, from `fromDeg` to `toDeg`. */
function arc(fromDeg: number, toDeg: number, radius: number): string {
  const [x1, y1] = at(fromDeg, radius);
  const [x2, y2] = at(toDeg, radius);
  const large = Math.abs(toDeg - fromDeg) > 180 ? 1 : 0;
  return `M ${x1.toFixed(2)} ${y1.toFixed(2)} A ${radius} ${radius} 0 ${large} 1 ${x2.toFixed(2)} ${y2.toFixed(2)}`;
}

function layerAngles(index: number): [number, number] {
  const from = ARC_START + index * (ARC_SPAN + ARC_GAP);
  return [from, from + ARC_SPAN];
}

export function ProgressionInstrument({
  elements,
  milestones = [],
  tone = "brand",
  live = false,
  restoring = false,
  size,
  className,
}: Props) {
  const complete = elements.length > 0 && elements.every((e) => e.state === "done");
  /* THE ONLY QUANTITY: the phases the server reports done, over how many there
     are (A-FE-1). It was the share of milestones SEEN that had settled, so the
     incumbent — whose steps are not milestones — drew a full ring the moment
     its first phase finished, and a refresh changed the denominator. */
  const done = elements.filter((e) => e.state === "done").length;
  const share = elements.length ? done / elements.length : 0;
  const lifecycleTo = -90 + 360 * share;

  return (
    /* THE STYLESHEET OWNS THE SIZE, NOT THIS FILE.
     *
     * This wrote `style={{ width: 220, height: 220 }}`. An inline style beats
     * every stylesheet rule, so `--rg-inst-size` -- and with it the entire
     * `@media (max-height: 640px)` block written for exactly this case, whose
     * own comment reads "a 1366x768 Chromebook at 125%" -- had never once
     * applied. The instrument was 220px on a 1440x900 laptop and 220px on a
     * 512px-tall viewport alike, and the progression screen therefore needed
     * 946px of a 512px viewport and scrolled.
     *
     * `size` stays as an explicit escape hatch for a caller that genuinely
     * wants a fixed box, and does nothing when it is not given.
     */
    <span
      className="rg-inst-box"
      data-ring={`${done}/${elements.length}`}
      style={size === undefined ? undefined : { width: size, height: size }}
    >
      {/* THE STAGE owns the tilt and the run's state. Every plane below takes
          its depth from `data-plane` and nothing else. The state attributes
          live here rather than on a drawing because there are six drawings. */}
      <span
        aria-hidden="true"
        className="rg-inst-space"
        data-complete={complete ? "true" : "false"}
        data-live={live ? "true" : "false"}
        data-restoring={restoring ? "true" : "false"}
        data-tone={tone}
      >
        {/* GROUND, z=0. Registration circle, lifecycle track and the resolved
            share of it, over the well the rest of the mechanism sits in --
            which is what makes the depth read as depth rather than as scale. */}
        <svg
          aria-hidden="true"
          className={`rg-inst rg-inst-p ${className ?? ""}`.trim()}
          data-plane="ground"
          focusable="false"
          viewBox="0 0 240 240"
        >
          <defs>
            {/* The one specular pass on the instrument, and it travels the
                RESOLVED arc only: the finish states what has been earned. */}
            <linearGradient id="rgInstLife" x1="0%" x2="100%" y1="0%" y2="100%">
              <stop className="rg-inst-life-a" offset="0%" />
              <stop className="rg-inst-life-b" offset="52%" />
              <stop className="rg-inst-life-c" offset="100%" />
            </linearGradient>
            <radialGradient id="rgInstWell">
              <stop className="rg-inst-well-a" offset="55%" />
              <stop className="rg-inst-well-b" offset="100%" />
            </radialGradient>
          </defs>
          <circle className="rg-inst-well" cx={CENTER} cy={CENTER} r={OUTER} />
          <circle className="rg-inst-ground" cx={CENTER} cy={CENTER} r={OUTER} />
          <circle className="rg-inst-track" cx={CENTER} cy={CENTER} r={OUTER} />
          {share > 0 ? (
            <path className="rg-inst-life" d={arc(-90, Math.min(lifecycleTo, 269.9), OUTER)} />
          ) : null}
        </svg>

        {/* TICKS, z=10. Twenty-four radial marks. Ambient liveness is carried
            by the sweep outside the stage, never by this ring itself. */}
        <svg aria-hidden="true" className="rg-inst rg-inst-p" data-plane="ticks" focusable="false" viewBox="0 0 240 240">
          <g className="rg-inst-ticks">
            {Array.from({ length: 24 }, (_, index) => {
              const angle = -90 + index * 15;
              const [x1, y1] = at(angle, TICKS - 5);
              const [x2, y2] = at(angle, TICKS + 5);
              return (
                <line
                  className="rg-inst-tick"
                  key={`tick-${index}`}
                  x1={x1.toFixed(2)}
                  x2={x2.toFixed(2)}
                  y1={y1.toFixed(2)}
                  y2={y2.toFixed(2)}
                />
              );
            })}
          </g>
        </svg>

        {/* LAYERS, z=24. Each arc keeps its place and resolves where it is; a
            completed layer never moves and never disappears. */}
        <svg aria-hidden="true" className="rg-inst rg-inst-p" data-plane="layers" focusable="false" viewBox="0 0 240 240">
          {[0, 1, 2].map((index) => {
            const [from, to] = layerAngles(index);
            const state = elements[index]?.state ?? "pending";
            return (
              <g className="rg-inst-layer" data-index={index + 1} data-state={state} key={`layer-${index}`}>
                <path className="rg-inst-layer-track" d={arc(from, to, LAYER)} />
                {state === "done" || state === "active" || complete ? (
                  <path className="rg-inst-layer-fill" d={arc(from, to, LAYER)} />
                ) : null}
              </g>
            );
          })}
        </svg>

        {/* MILESTONES, ON TWO PLANES. A step still running sits at z=27, just
            clear of its arc; a step the record has settled rides at z=38. The
            lift IS the state -- not decoration, and not a timer. */}
        {(["live", "settled"] as const).map((band) => {
          const drawn = milestones.filter((m) => (band === "settled" ? m.settled : !m.settled));
          if (!drawn.length) return null;
          return (
            <svg
              className="rg-inst rg-inst-p"
              data-lift={band}
              data-plane="nodes"
              focusable="false"
              key={`nodes-${band}`}
              viewBox="0 0 240 240"
            >
              {drawn.map((milestone, index) => {
                const layer = Math.max(0, Math.min(2, milestone.layer));
                const [from, to] = layerAngles(layer);
                /* Placed against ALL peers on the layer, not only the ones on
                   this plane, so a facet never jumps sideways when it settles.
                   It only rises. */
                const peers = milestones.filter((m) => m.layer === layer);
                const position = peers.indexOf(milestone);
                const step = (to - from) / (peers.length + 1);
                const [x, y] = at(from + step * (position + 1), LAYER);
                return (
                  <polygon
                    className="rg-inst-node"
                    data-settled={milestone.settled ? "true" : "false"}
                    key={`node-${milestone.id}-${index}`}
                    points={`${x},${y - 5} ${x + 5},${y} ${x},${y + 5} ${x - 5},${y}`}
                  />
                );
              })}
            </svg>
          );
        })}

        {/* THE CORE, z=48, counter-rotated. A hexagonal facet carrying the run
            state and the count of completed phases -- the one figure on the
            instrument, a counted one, and the only thing here that must be READ
            rather than sensed. Which is why it faces the reader square while
            everything beneath it is tilted. */}
        <svg aria-hidden="true" className="rg-inst rg-inst-p" data-plane="core" focusable="false" viewBox="0 0 240 240">
          <polygon
            className="rg-inst-core"
            points={Array.from({ length: 6 }, (_, index) => {
              const [x, y] = at(-90 + index * 60, CORE);
              return `${x.toFixed(1)},${y.toFixed(1)}`;
            }).join(" ")}
          />
          <text className="rg-inst-count" dominantBaseline="central" textAnchor="middle" x={CENTER} y={CENTER}>
            {done}
          </text>
        </svg>
      </span>

      {/* AMBIENT MOTION, ON THE COMPOSITOR. One ring rotated by CSS while the
          run is live; absent otherwise, stationary under reduced motion. It
          says the run is being watched -- never that anything advanced. It sits
          OUTSIDE the tilted stage so liveness reads identically at every angle
          and its rotation never compounds with the perspective. */}
      {live ? (
        <span
          aria-hidden="true"
          className="rg-inst-sweep"
          style={{ "--rg-inst-r": `${((TICKS * 2 * 100) / 240).toFixed(2)}%` } as CSSProperties}
        />
      ) : null}
    </span>
  );
}
