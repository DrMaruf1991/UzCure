'use client';

import type { ReactNode } from 'react';

import { SECTION_EYEBROW, SECTION_TITLE } from './section-heading';
import { useFadeIn } from '@/components/uzcure/use-fade-in';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * "Klinik imkoniyatlar" — six capability cards.
 *
 * AN ODDITY REPRODUCED ON PURPOSE. Each card's `animation` in
 * uzcure-static/index.html reads
 * `uzrise .42s cubic-bezier(.16,1,.3,1) Xs both, box-shadow .18s ease,
 * border-color .18s ease` — the last two items were meant to be `transition`
 * and ended up in `animation`, where they parse as two animations named after
 * properties that have no keyframes. They are silent no-ops, so the card's
 * entrance still runs and the `.l-h28…33` hover shadow lands with no easing.
 * Copied verbatim rather than "fixed", because the approved design is what the
 * browser actually renders.
 */
const CARD_HOVER = ['l-h28', 'l-h29', 'l-h30', 'l-h31', 'l-h32', 'l-h33'];
const CARD_DELAY = ['0.00s', '0.03s', '0.06s', '0.09s', '0.12s', '0.15s'];
/** The sixth card reaches for the raw blue alpha; on landing it is the same value. */
const CARD_ICON_BG = [
  'var(--primary-alpha-10)',
  'var(--primary-alpha-10)',
  'var(--primary-alpha-10)',
  'var(--primary-alpha-10)',
  'var(--primary-alpha-10)',
  'var(--blue-alpha-10)',
];

const icon = {
  width: 20,
  height: 20,
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.6,
  strokeLinecap: 'round' as const,
  strokeLinejoin: 'round' as const,
  'aria-hidden': true,
};

const CARD_ICONS: ReactNode[] = [
  <svg key="plans" {...icon}>
    <path d="M9 3.5h6a1.5 1.5 0 011.5 1.5v0a1.5 1.5 0 01-1.5 1.5H9A1.5 1.5 0 017.5 5v0A1.5 1.5 0 019 3.5z" />
    <path d="M16.5 5H18a2 2 0 012 2v11a2 2 0 01-2 2H6a2 2 0 01-2-2V7a2 2 0 012-2h1.5" />
    <path d="M8.5 12.5l2 2 4.5-4.5" />
  </svg>,
  <svg key="coordination" {...icon}>
    <circle cx="12" cy="12" r="2.4" />
    <circle cx="12" cy="4.5" r="1.8" />
    <circle cx="4.8" cy="17" r="1.8" />
    <circle cx="19.2" cy="17" r="1.8" />
    <path d="M12 6.3v3.3M10.1 13.3l-3.7 2.7M13.9 13.3l3.7 2.7" />
  </svg>,
  <svg key="records" {...icon}>
    <path d="M6 3.5h9L19 7.5v13a1.5 1.5 0 01-1.5 1.5h-11A1.5 1.5 0 015 20.5v-15A2 2 0 016 3.5z" />
    <path d="M14.5 3.7V8h4.3" />
    <path d="M8.5 13h7M8.5 17h4.5" />
  </svg>,
  <svg key="governance" {...icon}>
    <path d="M4 19V5" />
    <path d="M4 19h16" />
    <path d="M8 16V11M12.5 16V7.5M17 16v-6" />
  </svg>,
  <svg key="languages" {...icon}>
    <circle cx="12" cy="12" r="8.5" />
    <path d="M3.5 12h17M12 3.5c2.6 2.6 2.6 14 0 17M12 3.5c-2.6 2.6-2.6 14 0 17" />
  </svg>,
  <svg key="access" {...icon}>
    <path d="M12 3.2l7 2.7v5.8c0 4.3-2.9 7.6-7 9.1-4.1-1.5-7-4.8-7-9.1V5.9l7-2.7z" />
    <path d="M9 12.2l2.1 2.1L15.2 10" />
  </svg>,
];

export function Features({ c }: { c: UzcureCopy['landing'] }) {
  const fade = useFadeIn<HTMLElement>();
  return (
    <section
      ref={fade}
      id="imkoniyatlar"
      data-screen-label="Klinik imkoniyatlar"
      style={{ borderBottom: '1px solid var(--stroke-soft-200)' }}
    >
      <div style={{ maxWidth: '1120px', margin: '0 auto', padding: 'clamp(64px,8vw,104px) clamp(16px,4vw,32px)' }}>
        <div style={{ display: 'flex', gap: '24px', flexWrap: 'wrap', alignItems: 'center' }}>
          <div style={{ maxWidth: '52ch' }}>
            <span
              style={SECTION_EYEBROW}
            >
              {c.features.eyebrow}
            </span>
            <h2
              style={SECTION_TITLE}
            >
              {c.features.title}
            </h2>
          </div>
          <span
            style={{
              marginLeft: 'auto',
              display: 'inline-flex',
              alignItems: 'center',
              gap: '8px',
              padding: '8px 14px',
              borderRadius: 'var(--radius-full)',
              background: 'var(--blue-50)',
              fontWeight: 500,
              fontSize: '13px',
              lineHeight: '20px',
              color: 'var(--primary-base)',
              animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.06s both',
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
            {c.features.available}
          </span>
        </div>

        <div
          style={{
            marginTop: '36px',
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit,minmax(280px,1fr))',
            gap: '16px',
            alignItems: 'stretch',
          }}
        >
          {c.features.cards.map(([title, body], i) => (
            <div
              key={title}
              className={CARD_HOVER[i]}
              style={{
                display: 'flex',
                flexDirection: 'column',
                padding: '24px',
                border: '1px solid var(--stroke-soft-200)',
                borderRadius: 'var(--radius-16)',
                background: 'var(--bg-white-0)',
                animation: `uzrise .42s cubic-bezier(.16,1,.3,1) ${CARD_DELAY[i]} both,box-shadow .18s ease,border-color .18s ease`,
              }}
            >
              <span
                style={{
                  width: '40px',
                  height: '40px',
                  borderRadius: 'var(--radius-12)',
                  display: 'grid',
                  placeItems: 'center',
                  background: CARD_ICON_BG[i],
                  color: 'var(--primary-base)',
                }}
              >
                {CARD_ICONS[i]}
              </span>
              <h3
                style={{
                  margin: '18px 0 0',
                  fontFamily: 'var(--font-display)',
                  fontWeight: 500,
                  fontSize: '20px',
                  lineHeight: '28px',
                  letterSpacing: '-.01em',
                }}
              >
                {title}
              </h3>
              <p
                style={{
                  margin: '8px 0 0',
                  fontWeight: 400,
                  fontSize: '14px',
                  lineHeight: '20px',
                  letterSpacing: '-.006em',
                  color: 'var(--text-sub-600)',
                }}
              >
                {body}
              </p>
            </div>
          ))}
        </div>
      </div>
    </section>
  );
}
