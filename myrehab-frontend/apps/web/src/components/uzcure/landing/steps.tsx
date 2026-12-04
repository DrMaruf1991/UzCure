'use client';

import { useEffect, useState } from 'react';

import { SECTION_BODY, SECTION_EYEBROW, SECTION_TITLE } from './section-heading';
import { useFadeIn } from '@/components/uzcure/use-fade-in';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * "Reja vositalari" — the four stages a plan passes through.
 *
 * WHAT IS NOT HERE. The source drove these four as tabs over a sliding panel of
 * mock product UI — an intake form, a draft with load bars, a reviewer card and
 * a delivery list. The panel is gone, and with it the tab role: nothing is
 * switched by a click any more, so the stages are plain items rather than
 * buttons that lead nowhere. `steps.intake`, `.draft`, `.review` and
 * `.delivery` went out of uzcure-copy with it.
 *
 * What stays is the progression: `armSteps()` in uzcure-static/js/landing.js
 * advances every 5,200 ms. The source re-armed that timer on a tab click too,
 * which is why the effect below once depended on `step`; with the tabs gone the
 * interval is the only thing that moves it, so the dependency only tore the
 * timer down and rebuilt it on its own output. The hairline
 * over the active stage is a CSS animation, not a transition, so it has to be
 * restarted rather than re-targeted; the bars carry a key derived from the
 * active index, so React replaces the element and the animation starts from
 * zero. Stages left of the active one keep a full rule, those right of it an
 * empty one — the four read as ordered rather than as a menu.
 */
const AUTO_ADVANCE_MS = 5200;

const monoTiny = { fontFamily: 'var(--font-mono)', fontWeight: 500, fontSize: '12px' };

export function Steps({ c }: { c: UzcureCopy['landing'] }) {
  const fade = useFadeIn<HTMLElement>();
  const { steps } = c;
  const [step, setStep] = useState(0);

  useEffect(() => {
    const timer = setInterval(() => setStep((s) => (s + 1) % 4), AUTO_ADVANCE_MS);
    return () => clearInterval(timer);
  }, []);

  return (
    <section
      ref={fade}
      id="platforma"
      data-screen-label="Reja vositalari"
      style={{ borderBottom: '1px solid var(--stroke-soft-200)' }}
    >
      <div style={{ maxWidth: '1120px', margin: '0 auto', padding: 'clamp(64px,8vw,104px) clamp(16px,4vw,32px)' }}>
        <div style={{ maxWidth: '60ch' }}>
          <span
            style={SECTION_EYEBROW}
          >
            {steps.eyebrow}
          </span>
          <h2
            style={SECTION_TITLE}
          >
            {steps.title}
          </h2>
          <p
            style={SECTION_BODY}
          >
            {steps.body}
          </p>
        </div>

        <div
          id="uz-steps"
          className="uzc-tablet-2col"
          style={{
            marginTop: '36px',
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit,minmax(190px,1fr))',
            gap: '16px',
          }}
        >
          {steps.tabs.map(([title, body], k) => (
            <div
              key={title}
              style={{
                padding: '16px 0 0',
                borderTop: `2px solid ${k < step ? 'var(--primary-base)' : 'var(--stroke-soft-200)'}`,
                position: 'relative',
                transition: 'border-color .25s ease',
              }}
            >
              <span
                key={`bar-${k}-${step}`}
                aria-hidden="true"
                style={{
                  position: 'absolute',
                  top: '-2px',
                  left: 0,
                  width: k === step ? '0%' : k < step ? '100%' : '0%',
                  height: '2px',
                  background: 'var(--primary-base)',
                  animation: k === step ? `uzprog ${AUTO_ADVANCE_MS}ms linear forwards` : undefined,
                }}
              />
              <span
                style={{
                  ...monoTiny,
                  color: k === step ? 'var(--primary-base)' : 'var(--text-soft-400)',
                  transition: 'color .25s ease',
                }}
              >
                {`0${k + 1}`}
              </span>
              <span
                style={{
                  display: 'block',
                  marginTop: '10px',
                  fontWeight: 500,
                  fontSize: '16px',
                  lineHeight: '24px',
                  letterSpacing: '-.011em',
                  color: 'var(--text-strong-950)',
                }}
              >
                {title}
              </span>
              <span
                style={{
                  display: 'block',
                  marginTop: '8px',
                  fontWeight: 400,
                  fontSize: '14px',
                  lineHeight: '20px',
                  letterSpacing: '-.006em',
                  color: 'var(--text-sub-600)',
                }}
              >
                {body}
              </span>
            </div>
          ))}
        </div>

      </div>
    </section>
  );
}
