'use client';

import Image from 'next/image';

import { SECTION_EYEBROW } from './section-heading';
import { useFadeIn } from '@/components/uzcure/use-fade-in';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * "Xavfsizlik chegarasi" — four safety pillars beside the clinician photograph.
 *
 * Only the first pillar carries the blue rule; the other three are grey, which
 * is what makes the column read as a list with one lead rather than four equal
 * claims.
 *
 * The photograph is `clinical-doctor.png` at its exported size. The static
 * README notes it was downscaled to 900 px and may want a larger original for
 * 4K, which is still true here: `next/image` is given the intrinsic size and
 * will not invent detail the file does not have.
 */
const PILLAR_DELAY = ['0.00s', '0.04s', '0.07s', '0.11s'];

export function Security({ c }: { c: UzcureCopy['landing'] }) {
  const fade = useFadeIn<HTMLElement>();
  const s = c.security;

  return (
    <section
      ref={fade}
      data-screen-label="Xavfsizlik chegarasi"
      style={{ borderBottom: '1px solid var(--stroke-soft-200)', background: 'var(--bg-weak-50)' }}
    >
      <div
        style={{
          maxWidth: '1120px',
          margin: '0 auto',
          padding: 'clamp(64px,8vw,104px) clamp(16px,4vw,32px)',
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit,minmax(320px,1fr))',
          gap: 'clamp(32px,5vw,56px)',
          alignItems: 'center',
        }}
      >
        <div>
          <span
            style={SECTION_EYEBROW}
          >
            {s.eyebrow}
          </span>
          <h2
            style={{
              margin: '12px 0 0',
              fontFamily: 'var(--font-display)',
              fontWeight: 500,
              fontSize: 'clamp(28px,3.4vw,38px)',
              lineHeight: 1.15,
              letterSpacing: '-.015em',
              textWrap: 'balance',
              animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.03s both',
            }}
          >
            {s.title}
          </h2>
          <p
            style={{
              margin: '16px 0 0',
              maxWidth: '52ch',
              fontWeight: 400,
              fontSize: '16px',
              lineHeight: '24px',
              letterSpacing: '-.011em',
              color: 'var(--text-sub-600)',
              textWrap: 'pretty',
              animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.06s both',
            }}
          >
            {s.body}
          </p>

          <div
            style={{
              marginTop: '32px',
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit,minmax(220px,1fr))',
              gap: '22px',
            }}
          >
            {s.pillars.map(([title, body], i) => (
              <div
                key={title}
                style={{
                  paddingLeft: '18px',
                  borderLeft: `2px solid ${i === 0 ? 'var(--primary-base)' : 'var(--stroke-soft-200)'}`,
                  animation: `uzrise .42s cubic-bezier(.16,1,.3,1) ${PILLAR_DELAY[i]} both`,
                }}
              >
                <h3
                  style={{
                    margin: 0,
                    fontWeight: 500,
                    fontSize: '15px',
                    lineHeight: '24px',
                    letterSpacing: '-.011em',
                  }}
                >
                  {title}
                </h3>
                <p
                  style={{
                    margin: '6px 0 0',
                    fontWeight: 400,
                    fontSize: '13.5px',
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

        <div style={{ position: 'relative', animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.06s both' }}>
          <div
            style={{
              position: 'relative',
              borderRadius: 'var(--radius-24)',
              background: 'linear-gradient(180deg,var(--blue-50),var(--bg-white-0))',
              border: '1px solid var(--stroke-soft-200)',
              overflow: 'hidden',
              minHeight: '360px',
              display: 'flex',
              alignItems: 'flex-end',
              justifyContent: 'center',
            }}
          >
            <div
              aria-hidden="true"
              style={{
                position: 'absolute',
                top: '-14%',
                left: '50%',
                width: '78%',
                height: '78%',
                marginLeft: '-39%',
                borderRadius: 'var(--radius-full)',
                background: 'radial-gradient(circle at 50% 50%,var(--blue-alpha-16),rgba(255,255,255,0) 68%)',
                filter: 'blur(22px)',
                animation: 'uzcloud 26s ease-in-out infinite',
              }}
            />
            <Image
              src="/uzcure/clinical-doctor.png"
              alt={s.photoAlt}
              width={900}
              height={1118}
              sizes="(max-width: 900px) 92vw, 400px"
              style={{
                position: 'relative',
                display: 'block',
                width: '92%',
                maxWidth: '400px',
                height: 'auto',
                objectFit: 'contain',
                filter: 'drop-shadow(0 26px 40px rgba(14,18,27,.14))',
              }}
            />
            <div
              style={{
                position: 'absolute',
                top: '18px',
                left: '18px',
                display: 'inline-flex',
                alignItems: 'center',
                gap: '8px',
                padding: '9px 13px',
                borderRadius: 'var(--radius-full)',
                background: 'var(--bg-white-0)',
                border: '1px solid var(--stroke-soft-200)',
                boxShadow: 'var(--shadow-md)',
                fontWeight: 500,
                fontSize: '12px',
                lineHeight: '16px',
              }}
            >
              <svg
                width="15"
                height="15"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
                strokeLinejoin="round"
                style={{ color: 'var(--primary-base)' }}
                aria-hidden="true"
              >
                <path d="M12 3.2l7 2.7v5.8c0 4.3-2.9 7.6-7 9.1-4.1-1.5-7-4.8-7-9.1V5.9l7-2.7z" />
                <path d="M9 12.2l2.1 2.1L15.2 10" />
              </svg>
              {s.verified}
            </div>
            <div
              style={{
                position: 'absolute',
                bottom: '18px',
                right: '18px',
                display: 'inline-flex',
                alignItems: 'center',
                gap: '8px',
                padding: '9px 13px',
                borderRadius: 'var(--radius-full)',
                background: 'var(--bg-white-0)',
                border: '1px solid var(--stroke-soft-200)',
                boxShadow: 'var(--shadow-md)',
                fontWeight: 500,
                fontSize: '12px',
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
              {s.teamActive}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
