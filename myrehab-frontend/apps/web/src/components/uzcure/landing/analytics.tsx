'use client';

import { CHART_VALUES } from './chart-series';
import { useFadeIn } from '@/components/uzcure/use-fade-in';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * "Tahlil" — the copy on the left, a compact summary card on the right.
 *
 * WHAT IS NOT HERE. This section used to be a full product mock: a
 * Hafta/Oy/Yil chart panel with a hover guide, a reminder feed and a staff
 * schedule. All of it is gone. Beside a 440 px column of copy, a 700 px panel
 * read as the section's subject rather than its illustration, and a landing
 * page does not need a working analytics screen to claim it has one.
 *
 * What is left is a stat tile, which is the right form for one figure: the
 * week's patient flow as a hero number, a sparkline for its shape, the
 * adherence figure under it, and the three clinic metrics as one-line rows.
 * `moveGuide`, the period tabs, the axis and the gridlines went with the chart;
 * `analytics.panelBody`, `.weekLabels`, `.monthLabels` and `.yearLabels` went
 * out of uzcure-copy with them.
 *
 * NOTHING HERE ANIMATES ON A TIMER. The old panel ran three: a 5.2 s period
 * cycle, a 2 s reminder walk and a 16 s schedule sweep. The card has one CSS
 * pulse on the live dot and the bars' entrance, and no JavaScript at all — so
 * this is a Server Component in everything but the 'use client' the landing
 * tree already sits under.
 */
const SERIES_COLOR = ['var(--primary-base)', 'var(--blue-400)'];
const TILE_ICON = ['ri-calendar-check-line', 'ri-heart-pulse-line', 'ri-checkbox-circle-line'];
/** The three clinic metrics, in the order `analytics.tiles` names them. */
const TILE_VALUE = [0.72, 0.54, 0.86];
const TILE_DELAY = ['0.2s', '0.3s', '0.4s'];

/** Both series are shares of a target on one 0–1 scale. */
const percent = (value: number) => `${Math.round(value * 100)}%`;

const WEEK = CHART_VALUES.hafta;
const FLOW_NOW = WEEK.flow[WEEK.flow.length - 1];
const ADHERENCE_NOW = WEEK.adherence[WEEK.adherence.length - 1];

/**
 * The sparkline, laid out once at module scope: the data never changes, so
 * there is nothing here for a render to recompute.
 *
 * It is scaled to the week's own range rather than to 0–1. A sparkline carries
 * the shape and the hero number beside it carries the level, so flattening the
 * curve into the bottom third of the box to keep an axis it does not draw would
 * cost the shape and buy nothing.
 */
const SPARK_W = 132;
const SPARK_H = 44;
const SPARK = (() => {
  const values = WEEK.flow;
  const lo = Math.min(...values);
  const hi = Math.max(...values);
  const at = (i: number) => (i / (values.length - 1)) * SPARK_W;
  const height = (v: number) => SPARK_H - 6 - ((v - lo) / (hi - lo)) * (SPARK_H - 14);
  const points = values.map((v, i) => `${at(i).toFixed(1)},${height(v).toFixed(1)}`);
  return {
    line: `M${points.join(' L')}`,
    area: `M${points.join(' L')} L${SPARK_W},${SPARK_H} L0,${SPARK_H} Z`,
    endX: at(values.length - 1),
    endY: height(values[values.length - 1]),
  };
})();

const cardStyle = {
  padding: '20px',
  borderRadius: 'var(--radius-20)',
  border: '1px solid var(--stroke-soft-200)',
  background: 'var(--bg-white-0)',
  boxShadow: 'var(--shadow-card)',
};

export function Analytics({ c }: { c: UzcureCopy['landing'] }) {
  const fade = useFadeIn<HTMLElement>();
  const a = c.analytics;

  return (
    <section
      ref={fade}
      data-screen-label="Tahlil"
      style={{
        position: 'relative',
        overflow: 'hidden',
        background: 'var(--bg-white-0)',
        borderBottom: '1px solid var(--stroke-soft-200)',
      }}
    >
      <div
        aria-hidden="true"
        style={{
          position: 'absolute',
          inset: 0,
          pointerEvents: 'none',
          backgroundImage: 'radial-gradient(var(--stroke-soft-200) 1px,transparent 1px)',
          backgroundSize: '22px 22px',
          maskImage: 'radial-gradient(70% 60% at 70% 30%,#000,transparent 75%)',
          WebkitMaskImage: 'radial-gradient(70% 60% at 70% 30%,#000,transparent 75%)',
        }}
      />
      <div
        style={{
          position: 'relative',
          maxWidth: '1120px',
          margin: '0 auto',
          padding: 'clamp(64px,8vw,104px) clamp(16px,4vw,32px)',
          // Two columns of the same weight, pushed to the outer edges. The
          // bases add up to 680 px, so they wrap into one column below that.
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 'clamp(32px,4vw,56px)',
        }}
      >
        <div style={{ flex: '1 1 320px', maxWidth: '440px', minWidth: 0 }}>
          <div style={{ animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0s both' }}>
            <span
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '8px',
                padding: '5px 12px 5px 6px',
                borderRadius: 'var(--radius-full)',
                border: '1px solid var(--blue-200)',
                background: 'var(--blue-50)',
                fontWeight: 500,
                fontSize: '12px',
                lineHeight: '16px',
                letterSpacing: '.04em',
                textTransform: 'uppercase',
                color: 'var(--primary-base)',
              }}
            >
              <span
                style={{
                  width: '20px',
                  height: '20px',
                  borderRadius: 'var(--radius-full)',
                  display: 'grid',
                  placeItems: 'center',
                  background: 'var(--primary-base)',
                  color: '#FFFFFF',
                  fontSize: '12px',
                }}
              >
                <i className="ri-line-chart-line" aria-hidden="true" />
              </span>
              {a.badge}
            </span>
            <h2
              style={{
                margin: '16px 0 0',
                fontFamily: 'var(--font-display)',
                fontWeight: 500,
                fontSize: 'clamp(28px,3.4vw,38px)',
                lineHeight: 1.08,
                letterSpacing: '-.02em',
                color: 'var(--text-strong-950)',
                textWrap: 'balance',
              }}
            >
              {a.title}
            </h2>
          </div>
          <p
            style={{
              margin: '18px 0 0',
              fontWeight: 400,
              fontSize: '16px',
              lineHeight: '24px',
              letterSpacing: '-.011em',
              color: 'var(--text-sub-600)',
              textWrap: 'pretty',
              animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) .06s both',
            }}
          >
            {a.body}
          </p>
        </div>

        <div
          style={{
            ...cardStyle,
            flex: '1 1 340px',
            maxWidth: '420px',
            minWidth: 0,
            animation: 'uzrise .5s cubic-bezier(.16,1,.3,1) .08s both',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <h3
              style={{
                margin: 0,
                flex: 1,
                minWidth: 0,
                fontWeight: 500,
                fontSize: '16px',
                lineHeight: '22px',
                letterSpacing: '-.013em',
                color: 'var(--text-strong-950)',
              }}
            >
              {a.panelTitle}
            </h3>
            <span
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
                padding: '2px 8px',
                borderRadius: 'var(--radius-full)',
                background: 'var(--blue-50)',
                fontWeight: 500,
                fontSize: '11px',
                lineHeight: '16px',
                color: 'var(--primary-base)',
              }}
            >
              <span
                style={{
                  width: '6px',
                  height: '6px',
                  borderRadius: 'var(--radius-full)',
                  background: 'var(--primary-base)',
                  animation: 'uzdot 2.4s ease-out infinite',
                }}
              />
              {a.live}
            </span>
          </div>

          {/* The headline figure, with the week's shape beside it. */}
          <div style={{ marginTop: '16px', display: 'flex', alignItems: 'flex-end', gap: '14px' }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <span
                style={{
                  display: 'block',
                  fontWeight: 500,
                  fontSize: '11px',
                  lineHeight: '16px',
                  letterSpacing: '.02em',
                  textTransform: 'uppercase',
                  color: 'var(--text-soft-400)',
                }}
              >
                {`${a.legend[0]} · ${a.periods[0]}`}
              </span>
              <span
                style={{
                  display: 'block',
                  marginTop: '2px',
                  fontWeight: 600,
                  fontSize: '36px',
                  lineHeight: '42px',
                  letterSpacing: '-.025em',
                  color: 'var(--text-strong-950)',
                }}
              >
                {percent(FLOW_NOW)}
              </span>
            </div>
            <svg
              width={SPARK_W}
              height={SPARK_H}
              viewBox={`0 0 ${SPARK_W} ${SPARK_H}`}
              style={{ flex: '0 0 auto', overflow: 'visible' }}
              aria-hidden="true"
            >
              <defs>
                <linearGradient id="uzSparkG" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="0%" stopColor="#335CFF" stopOpacity=".2" />
                  <stop offset="100%" stopColor="#335CFF" stopOpacity="0" />
                </linearGradient>
              </defs>
              <path d={SPARK.area} fill="url(#uzSparkG)" />
              <path
                d={SPARK.line}
                fill="none"
                stroke={SERIES_COLOR[0]}
                strokeWidth="2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
              <circle
                cx={SPARK.endX}
                cy={SPARK.endY}
                r="3.5"
                fill="var(--bg-white-0)"
                stroke={SERIES_COLOR[0]}
                strokeWidth="2"
              />
            </svg>
          </div>

          {/* The second series: one line, keyed by the dash that draws it. */}
          <div style={{ marginTop: '10px', display: 'flex', alignItems: 'center', gap: '8px' }}>
            <span
              aria-hidden="true"
              style={{
                width: '14px',
                height: '2px',
                flex: '0 0 auto',
                borderRadius: '1px',
                backgroundImage: `repeating-linear-gradient(90deg,${SERIES_COLOR[1]} 0 4px,transparent 4px 7px)`,
              }}
            />
            <span
              style={{
                flex: 1,
                minWidth: 0,
                fontWeight: 400,
                fontSize: '13px',
                lineHeight: '20px',
                color: 'var(--text-sub-600)',
              }}
            >
              {a.legend[1]}
            </span>
            <span
              style={{
                fontWeight: 600,
                fontSize: '13px',
                lineHeight: '20px',
                fontVariantNumeric: 'tabular-nums',
                color: 'var(--text-strong-950)',
              }}
            >
              {percent(ADHERENCE_NOW)}
            </span>
          </div>

          <div style={{ marginTop: '16px', paddingTop: '4px', borderTop: '1px solid var(--stroke-soft-200)' }}>
            {a.tiles.map(([eyebrow, title], i) => (
              <div key={title} style={{ padding: '12px 0 0' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
                  <span
                    style={{
                      width: '26px',
                      height: '26px',
                      flex: '0 0 auto',
                      borderRadius: 'var(--radius-8)',
                      display: 'grid',
                      placeItems: 'center',
                      background: 'var(--blue-50)',
                      color: 'var(--primary-base)',
                      fontSize: '14px',
                    }}
                  >
                    <i className={TILE_ICON[i]} aria-hidden="true" />
                  </span>
                  <span
                    style={{
                      flex: 1,
                      minWidth: 0,
                      fontWeight: 400,
                      fontSize: '13px',
                      lineHeight: '20px',
                      color: 'var(--text-sub-600)',
                      overflow: 'hidden',
                      whiteSpace: 'nowrap',
                      textOverflow: 'ellipsis',
                    }}
                  >
                    <span style={{ color: 'var(--text-soft-400)' }}>{`${eyebrow} · `}</span>
                    <span style={{ color: 'var(--text-strong-950)', fontWeight: 500 }}>{title}</span>
                  </span>
                  <span
                    style={{
                      flex: '0 0 auto',
                      fontWeight: 600,
                      fontSize: '13px',
                      lineHeight: '20px',
                      fontVariantNumeric: 'tabular-nums',
                      color: 'var(--text-strong-950)',
                    }}
                  >
                  {percent(TILE_VALUE[i])}
                  </span>
                </div>
                <div
                  style={{
                    // Indented to the text, so the bar starts where its label does.
                    marginTop: '7px',
                    marginLeft: '36px',
                    height: '4px',
                    borderRadius: 'var(--radius-full)',
                    background: 'var(--bg-soft-200)',
                    overflow: 'hidden',
                  }}
                >
                  <div
                    style={{
                      height: '100%',
                      width: percent(TILE_VALUE[i]),
                      borderRadius: 'var(--radius-full)',
                      background: 'var(--primary-base)',
                      animation: `uzgrow 1.2s cubic-bezier(.16,1,.3,1) ${TILE_DELAY[i]} both`,
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
