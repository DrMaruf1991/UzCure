'use client';

import type { ReactNode } from 'react';

import { SECTION_BODY, SECTION_EYEBROW, SECTION_TITLE } from './section-heading';
import { useFadeIn } from '@/components/uzcure/use-fade-in';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * "Qamrov" — three cards, each with a small specimen of the panel it describes:
 * a week of appointments, six months of revenue, and a patient-flow curve.
 *
 * The three accent colours in the export are `--primary-base`, `--purple-500`
 * and `--teal-500`, and landing.css redefines purple and teal to the same blue
 * as primary. They are kept under their own names rather than collapsed, so the
 * cards still read as three panels if the palette is ever re-separated.
 *
 * The figures are sample data, as the static README says. Nothing here is read
 * from a service.
 */
const DAY_NUMBERS = ['9', '10', '11', '12', '13', '14', '15'];
/** Sunday-relative states in the export: one booked day, two half-filled. */
const DAY_STATE: ('plain' | 'booked' | 'soft')[] = ['plain', 'booked', 'plain', 'soft', 'plain', 'soft', 'plain'];

const REVENUE_BARS = [
  { height: '42%', fill: 'var(--purple-200)', delay: '0s' },
  { height: '62%', fill: 'var(--purple-300)', delay: '0.06s' },
  { height: '50%', fill: 'var(--purple-200)', delay: '0.12s' },
  { height: '78%', fill: 'var(--purple-500)', delay: '0.18s' },
  { height: '66%', fill: 'var(--purple-300)', delay: '0.24s' },
  { height: '92%', fill: 'var(--purple-500)', delay: '0.3s' },
];

const cardStyle = (delay: string) => ({
  display: 'flex',
  flexDirection: 'column' as const,
  padding: '20px',
  border: '1px solid var(--stroke-soft-200)',
  borderRadius: 'var(--radius-16)',
  background: 'var(--bg-white-0)',
  animation: `uzrise .42s cubic-bezier(.16,1,.3,1) ${delay} both`,
});

const captionStyle = {
  marginTop: '12px',
  fontWeight: 500,
  fontSize: '11px',
  lineHeight: '16px',
  letterSpacing: '.04em',
  textTransform: 'uppercase' as const,
  color: 'var(--text-soft-400)',
};

const wellStyle = {
  marginTop: '10px',
  padding: '14px',
  borderRadius: 'var(--radius-12)',
  background: 'var(--bg-weak-50)',
  height: '164px',
  display: 'flex',
  flexDirection: 'column' as const,
};

const tinyLabel = { fontWeight: 500, fontSize: '10px', lineHeight: '12px', color: 'var(--text-soft-400)' };

const legendStrip = {
  marginTop: '12px',
  paddingTop: '10px',
  borderTop: '1px solid var(--stroke-soft-200)',
  display: 'flex',
  gap: '14px',
  flexWrap: 'wrap' as const,
};

const legendItem = {
  display: 'inline-flex',
  alignItems: 'center',
  gap: '6px',
  fontWeight: 500,
  fontSize: '11px',
  lineHeight: '16px',
  color: 'var(--text-sub-600)',
};

function CardHead({ icon, title, live, dot }: { icon: ReactNode; title: string; live: string; dot: string }) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
      <span
        style={{
          width: '32px',
          height: '32px',
          flex: '0 0 auto',
          borderRadius: 'var(--radius-8)',
          display: 'grid',
          placeItems: 'center',
          background: 'var(--bg-weak-50)',
          color: dot,
        }}
      >
        {icon}
      </span>
      <h3 style={{ margin: 0, fontWeight: 500, fontSize: '16px', lineHeight: '24px', letterSpacing: '-.011em' }}>
        {title}
      </h3>
      <span
        style={{
          marginLeft: 'auto',
          display: 'inline-flex',
          alignItems: 'center',
          gap: '6px',
          fontWeight: 500,
          fontSize: '11px',
          lineHeight: '16px',
          color: 'var(--text-soft-400)',
        }}
      >
        <span
          style={{
            width: '6px',
            height: '6px',
            borderRadius: 'var(--radius-full)',
            background: dot,
            animation: 'uzdot 2.4s ease-out infinite',
          }}
        />
        {live}
      </span>
    </div>
  );
}

function Bullets({ items }: { items: string[] }) {
  return (
    <div style={{ marginTop: '16px', display: 'flex', flexDirection: 'column' }}>
      {items.map((item) => (
        <span
          key={item}
          style={{
            display: 'flex',
            alignItems: 'center',
            gap: '10px',
            padding: '10px 0',
            fontWeight: 400,
            fontSize: '14px',
            lineHeight: '20px',
            color: 'var(--text-sub-600)',
            borderTop: '1px solid var(--stroke-soft-200)',
          }}
        >
          <svg
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            style={{ flex: '0 0 auto', color: 'var(--primary-base)' }}
            aria-hidden="true"
          >
            <path d="M4 12.5l5 5L20 6.5" />
          </svg>
          {item}
        </span>
      ))}
    </div>
  );
}

export function Coverage({ c }: { c: UzcureCopy['landing'] }) {
  const fade = useFadeIn<HTMLElement>();
  const { coverage } = c;

  return (
    <section
      ref={fade}
      data-screen-label="Qamrov"
      style={{ background: 'var(--bg-weak-50)', borderBottom: '1px solid var(--stroke-soft-200)' }}
    >
      <div style={{ maxWidth: '1120px', margin: '0 auto', padding: 'clamp(64px,8vw,104px) clamp(16px,4vw,32px)' }}>
        <div style={{ maxWidth: '58ch' }}>
          <span
            style={SECTION_EYEBROW}
          >
            {coverage.eyebrow}
          </span>
          <h2
            style={SECTION_TITLE}
          >
            {coverage.title}
          </h2>
          <p
            style={SECTION_BODY}
          >
            {coverage.body}
          </p>
        </div>

        <div
          className="uzc-tablet-1col"
          style={{
            marginTop: '36px',
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit,minmax(288px,1fr))',
            gap: '16px',
            alignItems: 'stretch',
          }}
        >
          {/* Weekly appointment schedule */}
          <div style={cardStyle('0.00s')}>
            <CardHead
              dot="var(--primary-base)"
              title={coverage.schedule.title}
              live={coverage.live}
              icon={
                <svg
                  width="17"
                  height="17"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.7"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <rect x="3.5" y="4.5" width="17" height="16" rx="2.5" />
                  <path d="M3.5 9.5h17M8 3v3M16 3v3" />
                </svg>
              }
            />
            <div style={captionStyle}>{coverage.schedule.caption}</div>
            <div style={wellStyle}>
              <div style={{ display: 'flex', gap: '5px' }}>
                {coverage.schedule.days.map((day, i) => {
                  const state = DAY_STATE[i];
                  return (
                    <span
                      key={day}
                      style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '6px' }}
                    >
                      <span style={tinyLabel}>{day}</span>
                      <span
                        style={{
                          width: '100%',
                          height: '28px',
                          borderRadius: 'var(--radius-6)',
                          display: 'grid',
                          placeItems: 'center',
                          background:
                            state === 'booked'
                              ? 'var(--primary-base)'
                              : state === 'soft'
                                ? 'var(--blue-100)'
                                : 'var(--bg-white-0)',
                          border: `1px solid ${state === 'booked' ? 'var(--primary-base)' : 'var(--stroke-soft-200)'}`,
                          fontWeight: 500,
                          fontSize: '11px',
                          color: state === 'booked' ? 'var(--text-white-0)' : 'var(--text-sub-600)',
                        }}
                      >
                        {DAY_NUMBERS[i]}
                      </span>
                    </span>
                  );
                })}
              </div>
              <div style={{ marginTop: 'auto', display: 'flex', flexDirection: 'column', gap: '6px' }}>
                {coverage.schedule.rows.map(([time, label, status]) => (
                  <span
                    key={time}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: '9px',
                      padding: '8px 10px',
                      borderRadius: 'var(--radius-8)',
                      background: 'var(--bg-white-0)',
                      border: '1px solid var(--stroke-soft-200)',
                    }}
                  >
                    <span style={{ fontFamily: 'var(--font-mono)', fontSize: '11px', color: 'var(--text-soft-400)' }}>
                      {time}
                    </span>
                    <span style={{ fontWeight: 500, fontSize: '12px', lineHeight: '16px' }}>{label}</span>
                    <span
                      style={{
                        marginLeft: 'auto',
                        fontWeight: 500,
                        fontSize: '11px',
                        color: 'var(--primary-base)',
                      }}
                    >
                      {status}
                    </span>
                  </span>
                ))}
              </div>
            </div>
            <Bullets items={coverage.schedule.bullets} />
          </div>

          {/* Monthly revenue */}
          <div style={cardStyle('0.04s')}>
            <CardHead
              dot="var(--purple-500)"
              title={coverage.finance.title}
              live={coverage.live}
              icon={
                <svg
                  width="17"
                  height="17"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.7"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M4 19V5" />
                  <path d="M4 19h16" />
                  <path d="M8 16v-4M12.5 16V8.5M17 16v-6.5" />
                </svg>
              }
            />
            <div style={captionStyle}>{coverage.finance.caption}</div>
            <div style={wellStyle}>
              <div style={{ flex: 1, display: 'flex', alignItems: 'flex-end', gap: '7px', minHeight: 0 }}>
                {coverage.finance.months.map((month, i) => (
                  <span
                    key={month}
                    style={{
                      flex: 1,
                      display: 'flex',
                      flexDirection: 'column',
                      alignItems: 'center',
                      gap: '6px',
                      height: '100%',
                      justifyContent: 'flex-end',
                    }}
                  >
                    <span
                      style={{
                        width: '100%',
                        height: REVENUE_BARS[i].height,
                        borderRadius: 'var(--radius-4) var(--radius-4) 2px 2px',
                        background: REVENUE_BARS[i].fill,
                        animation: `uzbar .9s cubic-bezier(.16,1,.3,1) ${REVENUE_BARS[i].delay} both`,
                      }}
                    />
                    <span style={tinyLabel}>{month}</span>
                  </span>
                ))}
              </div>
              <div style={legendStrip}>
                {coverage.finance.legend.map((label, i) => (
                  <span key={label} style={legendItem}>
                    <span
                      style={{
                        width: '7px',
                        height: '7px',
                        borderRadius: '2px',
                        background: i === 0 ? 'var(--purple-500)' : 'var(--purple-200)',
                      }}
                    />
                    {label}
                  </span>
                ))}
              </div>
            </div>
            <Bullets items={coverage.finance.bullets} />
          </div>

          {/* Patient flow trend */}
          <div style={cardStyle('0.07s')}>
            <CardHead
              dot="var(--teal-500)"
              title={coverage.reports.title}
              live={coverage.live}
              icon={
                <svg
                  width="17"
                  height="17"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.7"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M3 17l5.5-6 4 3.5L21 6" />
                  <path d="M21 6h-4.5M21 6v4.5" />
                </svg>
              }
            />
            <div style={captionStyle}>{coverage.reports.caption}</div>
            <div style={wellStyle}>
              {/* Relative so the end marker can sit over the plot: it has to
                  live outside the SVG, see below. */}
              <div style={{ position: 'relative', flex: 1, minHeight: 0 }}>
                <svg
                  viewBox="0 0 300 96"
                  preserveAspectRatio="none"
                  style={{ display: 'block', width: '100%', height: '100%' }}
                  aria-hidden="true"
                >
                  <g stroke="var(--stroke-soft-200)" strokeWidth="1">
                    <line x1="0" y1="32" x2="300" y2="32" />
                    <line x1="0" y1="64" x2="300" y2="64" />
                    <line x1="0" y1="95" x2="300" y2="95" />
                  </g>
                  <path d="M0 80 L50 64 L100 70 L150 42 L200 50 L250 24 L300 12 L300 96 L0 96 Z" fill="url(#uzqg)" />
                  {/* NO DRAW-ON DASH HERE, DELIBERATELY.

                      The line used to arrive with `stroke-dasharray: 420`, a
                      length measured once against a ~300px card. `viewBox` is
                      300 wide and `preserveAspectRatio="none"`, so the rendered
                      path is as long as the card: in one column on a tablet it
                      runs past 600px and the 420 dash left the last third
                      undrawn — a chart with a hole in it.

                      `pathLength="1"` normalises the dash, but Chrome measures
                      a `non-scaling-stroke` dash in screen space, which is
                      exactly what pathLength normalises away, so the two
                      together truncate it again. Dropping `non-scaling-stroke`
                      fixes the dash and hands the stroke to a 2.2x horizontal
                      scale instead. The line is simply drawn now; an entrance
                      flourish is not worth a chart that renders wrong at half
                      the widths it ships at. */}
                  <path
                    d="M0 80 L50 64 L100 70 L150 42 L200 50 L250 24 L300 12"
                    fill="none"
                    stroke="var(--teal-500)"
                    strokeWidth="2.4"
                    strokeLinejoin="round"
                    strokeLinecap="round"
                    vectorEffect="non-scaling-stroke"
                  />
                  <defs>
                    <linearGradient id="uzqg" x1="0" y1="0" x2="0" y2="1">
                      <stop offset="0%" stopColor="var(--teal-200)" stopOpacity=".75" />
                      <stop offset="100%" stopColor="var(--teal-200)" stopOpacity="0" />
                    </linearGradient>
                  </defs>
                </svg>
                {/* The end marker is an HTML dot, not an SVG circle: the same
                    `preserveAspectRatio="none"` that lets the plot fill the
                    well stretches a circle into an ellipse once the card is
                    wider than its 300-unit viewBox. Positioned in percentages
                    of the same box, it stays round at every width. */}
                <span
                  aria-hidden="true"
                  style={{
                    position: 'absolute',
                    left: `${(298 / 300) * 100}%`,
                    top: `${(12 / 96) * 100}%`,
                    transform: 'translate(-50%,-50%)',
                    width: '9px',
                    height: '9px',
                    borderRadius: 'var(--radius-full)',
                    background: 'var(--bg-white-0)',
                    border: '2.4px solid var(--teal-500)',
                    boxSizing: 'border-box',
                  }}
                />
              </div>
              <div style={{ marginTop: '8px', display: 'flex', justifyContent: 'space-between' }}>
                {coverage.reports.axis.map((label) => (
                  <span key={label} style={tinyLabel}>
                    {label}
                  </span>
                ))}
              </div>
              <div style={legendStrip}>
                {coverage.reports.legend.map((label) => (
                  <span key={label} style={legendItem}>
                    <span style={{ width: '7px', height: '7px', borderRadius: '2px', background: 'var(--teal-500)' }} />
                    {label}
                  </span>
                ))}
              </div>
            </div>
            <Bullets items={coverage.reports.bullets} />
          </div>
        </div>
      </div>
    </section>
  );
}
