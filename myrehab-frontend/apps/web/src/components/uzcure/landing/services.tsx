'use client';

import { useEffect, useState, type ReactNode } from 'react';

import { useFadeIn } from '@/components/uzcure/use-fade-in';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * "Rejalashtirilgan davolash" — two marquees running in opposite directions
 * over four counted figures.
 *
 * Each marquee holds its four chips twice and translates by -50%, so the
 * second copy lands exactly where the first began and the loop is seamless.
 * The top row takes 34 s, the bottom 40 s and runs in reverse.
 *
 * The figures count 0 → 7, 6, 4, 5 over 900 ms on an ease-out cubic, ticking
 * every 40 ms — `rampCounts()` in uzcure-static/js/landing.js. They are
 * rounded, so most of the movement is visible in the first third of the
 * animation and the last steps hold.
 */
const COUNTER_TARGETS = [7, 6, 4, 5];
const COUNTER_DELAY = ['0.00s', '0.04s', '0.07s', '0.11s'];

const iconStroke = {
  width: 18,
  height: 18,
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.6,
  strokeLinecap: 'round' as const,
  strokeLinejoin: 'round' as const,
  style: { flex: '0 0 auto', color: 'var(--primary-base)' },
  'aria-hidden': true,
};

const ROW_ONE_ICONS: ReactNode[] = [
  <svg key="send" {...iconStroke}><path d="M21 4L3 11l6 2 2 6 10-15z" /><path d="M9 13l3 3" /></svg>,
  <svg key="card" {...iconStroke}><rect x="2.5" y="5.5" width="19" height="13" rx="2.5" /><path d="M2.5 10h19" /></svg>,
  <svg key="calendar" {...iconStroke}><rect x="3.5" y="4.5" width="17" height="16" rx="2.5" /><path d="M3.5 9.5h17M8 3v3M16 3v3" /></svg>,
  <svg key="bars" {...iconStroke}><path d="M5 20V10M10 20V5M15 20v-7M20 20v-11" /></svg>,
];

const ROW_TWO_ICONS: ReactNode[] = [
  <svg key="chat" {...iconStroke}><path d="M20.5 12.5a7.5 7.5 0 01-10.9 6.7L4 20.5l1.4-5A7.5 7.5 0 1120.5 12.5z" /></svg>,
  <svg key="file" {...iconStroke}><path d="M14 3.5H7.5A2 2 0 005.5 5.5v13a2 2 0 002 2h9a2 2 0 002-2V8.5L14 3.5z" /><path d="M14 3.5v5h4.5" /></svg>,
  <svg key="target" {...iconStroke}><circle cx="12" cy="12" r="3" /><path d="M12 3v4M12 17v4M3 12h4M17 12h4" /></svg>,
  <svg key="network" {...iconStroke}><circle cx="12" cy="5" r="2.2" /><circle cx="5" cy="19" r="2.2" /><circle cx="19" cy="19" r="2.2" /><path d="M12 7.2v4.3m0 0L6.4 17m5.6-5.5L17.6 17" /></svg>,
];

function Chip({ icon, label, hover }: { icon: ReactNode; label: string; hover: string }) {
  return (
    <span
      className={hover}
      style={{
        flex: '0 0 auto',
        display: 'inline-flex',
        alignItems: 'center',
        gap: '12px',
        padding: '14px 22px',
        borderRadius: 'var(--radius-full)',
        border: '1px solid var(--stroke-soft-200)',
        background: 'var(--bg-white-0)',
        boxShadow: 'var(--shadow-xs)',
        whiteSpace: 'nowrap',
        transition: 'background .18s ease,border-color .18s ease',
      }}
    >
      {icon}
      <span
        style={{
          fontWeight: 500,
          fontSize: '16px',
          lineHeight: '24px',
          letterSpacing: '-.011em',
          color: 'var(--text-strong-950)',
        }}
      >
        {label}
      </span>
    </span>
  );
}

function Marquee({
  labels,
  icons,
  hoverFrom,
  animation,
}: {
  labels: string[];
  icons: ReactNode[];
  hoverFrom: number;
  animation: string;
}) {
  return (
    <div style={{ display: 'flex', gap: '12px', width: 'max-content', animation }}>
      {[0, 1].map((copy) =>
        labels.map((label, i) => (
          <Chip
            key={`${copy}-${label}`}
            icon={icons[i]}
            label={label}
            hover={`l-h${hoverFrom + copy * labels.length + i}`}
          />
        )),
      )}
    </div>
  );
}

function useCounters() {
  const [values, setValues] = useState(() => COUNTER_TARGETS.map(() => 0));

  useEffect(() => {
    const t0 = Date.now();
    const duration = 900;
    const timer = setInterval(() => {
      const p = Math.min(1, (Date.now() - t0) / duration);
      const e = 1 - Math.pow(1 - p, 3);
      setValues(COUNTER_TARGETS.map((target) => Math.round(target * e)));
      if (p >= 1) clearInterval(timer);
    }, 40);
    return () => clearInterval(timer);
  }, []);

  return values;
}

export function Services({ c }: { c: UzcureCopy['landing'] }) {
  const fade = useFadeIn<HTMLElement>();
  const counters = useCounters();

  return (
    <section
      ref={fade}
      data-screen-label="Rejalashtirilgan davolash"
      style={{
        position: 'relative',
        overflow: 'hidden',
        background: 'var(--bg-weak-50)',
        borderBottom: '1px solid var(--stroke-soft-200)',
      }}
    >
      <div
        aria-hidden="true"
        style={{
          position: 'absolute',
          inset: 0,
          pointerEvents: 'none',
          background: 'radial-gradient(70% 60% at 50% 0%,var(--blue-alpha-10),rgba(247,247,247,0) 70%)',
        }}
      />
      <div
        style={{
          position: 'relative',
          maxWidth: '1120px',
          margin: '0 auto',
          padding: 'clamp(56px,7vw,88px) clamp(16px,4vw,32px) clamp(32px,4vw,44px)',
          textAlign: 'center',
        }}
      >
        <span
          style={{
            display: 'inline-block',
            fontWeight: 500,
            fontSize: '14px',
            lineHeight: '20px',
            letterSpacing: '.06em',
            textTransform: 'uppercase',
            color: 'var(--primary-base)',
            animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.00s both',
          }}
        >
          {c.services.eyebrow}
        </span>
        <h2
          style={{
            margin: '12px auto 0',
            maxWidth: '26ch',
            fontFamily: 'var(--font-display)',
            fontWeight: 500,
            fontSize: 'clamp(28px,3.8vw,44px)',
            lineHeight: 1.12,
            letterSpacing: '-.018em',
            color: 'var(--text-strong-950)',
            textWrap: 'balance',
            animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.03s both',
          }}
        >
          {c.services.title}
        </h2>
        <p
          style={{
            margin: '14px auto 0',
            maxWidth: '60ch',
            fontWeight: 400,
            fontSize: '16px',
            lineHeight: '24px',
            letterSpacing: '-.011em',
            color: 'var(--text-sub-600)',
            textWrap: 'pretty',
            animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.06s both',
          }}
        >
          {c.services.body}
        </p>
      </div>

      <div style={{ position: 'relative', maxWidth: '1120px', margin: '0 auto', padding: '0 clamp(16px,4vw,32px)' }}>
        <div
          style={{
            overflow: 'hidden',
            display: 'flex',
            flexDirection: 'column',
            gap: '12px',
            maskImage: 'linear-gradient(90deg,transparent,#000 12%,#000 88%,transparent)',
            WebkitMaskImage: 'linear-gradient(90deg,transparent,#000 12%,#000 88%,transparent)',
          }}
        >
          <Marquee
            labels={c.services.rowOne}
            icons={ROW_ONE_ICONS}
            hoverFrom={12}
            animation="uzmarquee 34s linear infinite"
          />
          <Marquee
            labels={c.services.rowTwo}
            icons={ROW_TWO_ICONS}
            hoverFrom={20}
            animation="uzmarquee 40s linear infinite reverse"
          />
        </div>
      </div>

      <div
        style={{
          position: 'relative',
          maxWidth: '1120px',
          margin: '0 auto',
          padding: 'clamp(36px,4.5vw,52px) clamp(16px,4vw,32px) clamp(56px,7vw,88px)',
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit,minmax(170px,1fr))',
          gap: '20px',
          textAlign: 'left',
        }}
      >
        {c.services.counters.map((label, i) => (
          <div
            key={label}
            style={{
              padding: '20px 0 0',
              borderTop: '1px solid var(--stroke-sub-300)',
              animation: `uzrise .42s cubic-bezier(.16,1,.3,1) ${COUNTER_DELAY[i]} both`,
            }}
          >
            <div
              style={{
                fontFamily: 'var(--font-display)',
                fontWeight: 500,
                fontSize: 'clamp(36px,4.2vw,48px)',
                lineHeight: 1,
                letterSpacing: '-.02em',
                color: 'var(--text-strong-950)',
              }}
            >
              <span>{counters[i]}</span>
            </div>
            <div
              style={{
                marginTop: '8px',
                fontWeight: 500,
                fontSize: '12px',
                lineHeight: '16px',
                letterSpacing: '.04em',
                textTransform: 'uppercase',
                color: 'var(--text-soft-400)',
              }}
            >
              {label}
            </div>
          </div>
        ))}
      </div>
    </section>
  );
}
