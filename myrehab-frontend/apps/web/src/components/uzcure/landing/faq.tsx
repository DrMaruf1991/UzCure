'use client';

import { useEffect, useRef, useState } from 'react';

import { SECTION_EYEBROW } from './section-heading';
import { useFadeIn } from '@/components/uzcure/use-fade-in';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * "Savollar" — one open answer at a time, with the `+` turning 45° into a `×`.
 *
 * `toggleFaq()` in uzcure-static/js/landing.js animates `max-height` from 0 to
 * the answer's `scrollHeight + 24`, because `height: auto` cannot be
 * transitioned. That measurement has to happen after layout, so it is done here
 * in an effect keyed on the open index rather than during render — and it is
 * re-measured on every open, so a longer translation in Russian still gets the
 * height it actually needs.
 */
export function Faq({ c }: { c: UzcureCopy['landing'] }) {
  const fade = useFadeIn<HTMLElement>();
  const [open, setOpen] = useState<number | null>(null);
  const bodies = useRef<(HTMLDivElement | null)[]>([]);

  useEffect(() => {
    bodies.current.forEach((body, i) => {
      if (!body) return;
      if (i === open) {
        body.style.maxHeight = `${body.scrollHeight + 24}px`;
        body.style.opacity = '1';
      } else {
        body.style.maxHeight = '0px';
        body.style.opacity = '0';
      }
    });
  }, [open, c]);

  return (
    <section
      ref={fade}
      id="savollar"
      data-screen-label="Savollar"
      style={{ borderTop: '1px solid var(--stroke-soft-200)', background: 'var(--bg-weak-50)' }}
    >
      <div style={{ maxWidth: '800px', margin: '0 auto', padding: 'clamp(64px,8vw,104px) clamp(16px,4vw,32px)' }}>
        <div>
          <span
            style={SECTION_EYEBROW}
          >
            {c.faq.eyebrow}
          </span>
          <h2
            style={{
              margin: '12px 0 0',
              fontFamily: 'var(--font-display)',
              fontWeight: 500,
              fontSize: 'clamp(26px,3.2vw,36px)',
              lineHeight: 1.15,
              letterSpacing: '-.015em',
              textWrap: 'balance',
              animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.03s both',
            }}
          >
            {c.faq.title}
          </h2>
          <p
            style={{
              margin: '14px 0 0',
              fontWeight: 400,
              fontSize: '16px',
              lineHeight: '24px',
              letterSpacing: '-.011em',
              color: 'var(--text-sub-600)',
              animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.06s both',
            }}
          >
            {c.faq.body}
          </p>

          <div
            style={{
              marginTop: '28px',
              border: '1px solid var(--stroke-soft-200)',
              borderRadius: 'var(--radius-16)',
              background: 'var(--bg-white-0)',
              overflow: 'hidden',
              animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.08s both',
            }}
          >
            {c.faq.items.map(([question, answer], i) => (
              <div key={question} style={i === 0 ? undefined : { borderTop: '1px solid var(--stroke-soft-200)' }}>
                <button
                  type="button"
                  aria-expanded={open === i}
                  onClick={() => setOpen((current) => (current === i ? null : i))}
                  style={{
                    width: '100%',
                    appearance: 'none',
                    border: 0,
                    background: 'transparent',
                    textAlign: 'left',
                    fontFamily: 'inherit',
                    color: 'inherit',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '14px',
                    padding: '18px 20px',
                    cursor: 'pointer',
                    fontWeight: 500,
                    fontSize: '15px',
                    lineHeight: '24px',
                    letterSpacing: '-.011em',
                  }}
                >
                  {question}
                  <span
                    aria-hidden="true"
                    style={{
                      marginLeft: 'auto',
                      width: '22px',
                      height: '22px',
                      flex: '0 0 auto',
                      borderRadius: 'var(--radius-6)',
                      display: 'grid',
                      placeItems: 'center',
                      background: 'var(--bg-weak-50)',
                      color: 'var(--text-sub-600)',
                      fontSize: '13px',
                      transform: open === i ? 'rotate(45deg)' : 'rotate(0deg)',
                      transition: 'transform .2s ease',
                    }}
                  >
                    +
                  </span>
                </button>
                <div
                  ref={(node) => {
                    bodies.current[i] = node;
                  }}
                  style={{
                    maxHeight: 0,
                    opacity: 0,
                    overflow: 'hidden',
                    transition: 'max-height .25s ease,opacity .2s ease',
                  }}
                >
                  <p
                    style={{
                      margin: 0,
                      padding: '0 20px 18px',
                      fontWeight: 400,
                      fontSize: '14px',
                      lineHeight: '20px',
                      color: 'var(--text-sub-600)',
                    }}
                  >
                    {answer}
                  </p>
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}
