'use client';

import { SECTION_EYEBROW, SECTION_TITLE } from './section-heading';
import { useFadeIn } from '@/components/uzcure/use-fade-in';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * "Tariflar" — four plans in one bordered slab rather than four detached cards,
 * so the columns line up and the Pro column can be marked by a filled
 * background and a 3 px blue cap instead of by being lifted out.
 *
 * Every plan quotes "Soʻrov asosida" — on request. No figure is stated because
 * the product does not publish one.
 */
const PLAN_DELAY = ['0.00s', '0.04s', '0.07s', '0.11s'];
const PLAN_ACTION_HOVER = ['l-h41', 'l-h42', 'l-h43', 'l-h44'];

const outlineAction = {
  display: 'block',
  padding: '12px',
  borderRadius: 'var(--radius-10)',
  textAlign: 'center' as const,
  fontWeight: 500,
  fontSize: '14px',
  lineHeight: '20px',
  border: '1px solid var(--stroke-sub-300)',
  background: 'var(--bg-white-0)',
  color: 'var(--text-strong-950)',
  transition: 'background .15s ease,transform .15s ease',
};

const filledAction = {
  display: 'block',
  padding: '12px',
  borderRadius: 'var(--radius-10)',
  textAlign: 'center' as const,
  fontWeight: 500,
  fontSize: '14px',
  lineHeight: '20px',
  background: 'var(--primary-base)',
  color: 'var(--text-white-0)',
  boxShadow: 'var(--shadow-blue)',
  transition: 'background .15s ease,transform .15s ease',
};

export function Pricing({ c }: { c: UzcureCopy['landing'] }) {
  const fade = useFadeIn<HTMLElement>();
  const p = c.pricing;

  return (
    <section
      ref={fade}
      id="tariflar"
      data-screen-label="Tariflar"
      style={{ background: 'var(--bg-weak-50)', borderBottom: '1px solid var(--stroke-soft-200)' }}
    >
      <div style={{ maxWidth: '1120px', margin: '0 auto', padding: 'clamp(64px,8vw,104px) clamp(16px,4vw,32px)' }}>
        <div style={{ maxWidth: '56ch' }}>
          <span
            style={SECTION_EYEBROW}
          >
            {p.eyebrow}
          </span>
          <h2
            style={SECTION_TITLE}
          >
            {p.title}
          </h2>
          <p
            style={{
              margin: '16px 0 0',
              fontWeight: 400,
              fontSize: '16px',
              lineHeight: '24px',
              letterSpacing: '-.011em',
              color: 'var(--text-sub-600)',
              animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.06s both',
            }}
          >
            {p.body}
          </p>
        </div>

        <div
          className="uzc-pricing-grid uzc-tablet-2col"
          style={{
            marginTop: '36px',
            border: '1px solid var(--stroke-soft-200)',
            borderRadius: 'var(--radius-20)',
            background: 'var(--bg-white-0)',
            boxShadow: 'var(--shadow-card)',
            overflow: 'hidden',
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit,minmax(min(50%,186px),1fr))',
            alignItems: 'stretch',
          }}
        >
          {p.plans.map((plan, i) => {
            const featured = i === 2;
            return (
              <div
                key={plan.name}
                className="uzc-plan"
                data-pricing-plan=""
                style={{
                  position: 'relative',
                  display: 'flex',
                  flexDirection: 'column',
                  padding: '24px 22px',
                  background: featured ? 'var(--bg-weak-50)' : 'var(--bg-white-0)',
                  borderLeft: i === 0 ? 0 : '1px solid var(--stroke-soft-200)',
                  animation: `uzrise .42s cubic-bezier(.16,1,.3,1) ${PLAN_DELAY[i]} both`,
                }}
              >
                {featured ? (
                  <span
                    style={{ position: 'absolute', top: 0, left: 0, right: 0, height: '3px', background: 'var(--primary-base)' }}
                  />
                ) : null}
                <div style={{ display: 'flex', alignItems: 'center', gap: '10px', minHeight: '28px' }}>
                  <h3
                    style={{
                      margin: 0,
                      fontFamily: 'var(--font-display)',
                      fontWeight: 500,
                      fontSize: '19px',
                      lineHeight: '28px',
                      letterSpacing: '-.01em',
                    }}
                  >
                    {plan.name}
                  </h3>
                  {plan.tag ? (
                    <span
                      style={{
                        marginLeft: 'auto',
                        padding: '4px 10px',
                        borderRadius: 'var(--radius-full)',
                        background: featured ? 'var(--primary-base)' : 'var(--bg-weak-50)',
                        border: `1px solid ${featured ? 'var(--primary-base)' : 'var(--stroke-soft-200)'}`,
                        color: featured ? 'var(--text-white-0)' : 'var(--text-sub-600)',
                        fontWeight: 500,
                        fontSize: '11px',
                        lineHeight: '16px',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {plan.tag}
                    </span>
                  ) : null}
                </div>

                <div style={{ marginTop: '14px', display: 'flex', alignItems: 'baseline', gap: '8px' }}>
                  <span
                    data-plan-price=""
                    style={{
                      fontFamily: 'var(--font-display)',
                      fontWeight: 500,
                      fontSize: '24px',
                      lineHeight: '32px',
                      letterSpacing: '-.015em',
                    }}
                  >
                    {p.priceValue}
                  </span>
                  {p.priceUnit ? (
                    <span style={{ fontWeight: 400, fontSize: '13px', lineHeight: '20px', color: 'var(--text-soft-400)' }}>
                      {p.priceUnit}
                    </span>
                  ) : null}
                </div>

                <p
                  data-plan-description=""
                  style={{
                    margin: '10px 0 0',
                    fontWeight: 400,
                    fontSize: '13.5px',
                    lineHeight: '20px',
                    color: 'var(--text-sub-600)',
                  }}
                >
                  {plan.subtitle}
                </p>
                <p
                  style={{
                    margin: '12px 0 0',
                    paddingTop: '12px',
                    borderTop: '1px solid var(--stroke-soft-200)',
                    fontWeight: 500,
                    fontSize: '13px',
                    lineHeight: '20px',
                    color: 'var(--text-strong-950)',
                  }}
                >
                  {plan.bestFor}
                </p>

                <div style={{ marginTop: '16px', display: 'flex', flexDirection: 'column', gap: '10px' }}>
                  {plan.bullets.map((bullet) => (
                    <span
                      key={bullet}
                      style={{
                        display: 'flex',
                        gap: '9px',
                        fontWeight: 400,
                        fontSize: '13.5px',
                        lineHeight: '20px',
                        color: 'var(--text-sub-600)',
                      }}
                    >
                      <svg
                        width="15"
                        height="15"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2.2"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        style={{ flex: '0 0 auto', marginTop: '3px', color: 'var(--primary-base)' }}
                        aria-hidden="true"
                      >
                        <path d="M4 12.5l5 5L20 6.5" />
                      </svg>
                      {bullet}
                    </span>
                  ))}
                </div>

                <a href="#platforma" style={{ marginTop: 'auto', paddingTop: '22px', display: 'block', color: 'inherit' }}>
                  <span className={PLAN_ACTION_HOVER[i]} style={featured ? filledAction : outlineAction}>
                    {p.action}
                  </span>
                </a>
              </div>
            );
          })}
        </div>
      </div>
    </section>
  );
}
