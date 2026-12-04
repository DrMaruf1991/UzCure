import type { CSSProperties } from 'react';

/**
 * The three styles a landing section's heading block is built from.
 *
 * Every other style on this page is inline and local to its component, because
 * the approved export writes it that way and copying it verbatim is the brief.
 * These three earned an exception: they were byte-identical across six, four
 * and two sections respectively, which is not a section expressing itself but
 * one type scale repeated, and a change to it had six places to reach.
 *
 * Only exact matches moved here. The sections that look similar but differ are
 * deliberately left alone: `services` uses the eyebrow in `--primary-base`
 * rather than `--text-soft-400`, `security` and `faq` set a smaller title
 * clamp for their narrower columns, and `cta` sets a white title with its own
 * margin and no entrance animation.
 *
 * The `uzrise` delays are part of the choreography, not of the type: 0.00s for
 * the eyebrow, 0.03s for the title and 0.06s for the body, so a section's three
 * lines arrive in reading order.
 */
export const SECTION_EYEBROW: CSSProperties = {
  display: 'inline-block',
  fontWeight: 500,
  fontSize: '14px',
  lineHeight: '20px',
  letterSpacing: '.06em',
  textTransform: 'uppercase',
  color: 'var(--text-soft-400)',
  animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.00s both',
};

export const SECTION_TITLE: CSSProperties = {
  margin: '12px 0 0',
  fontFamily: 'var(--font-display)',
  fontWeight: 500,
  fontSize: 'clamp(28px,3.6vw,40px)',
  lineHeight: 1.15,
  letterSpacing: '-.015em',
  textWrap: 'balance',
  animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.03s both',
};

export const SECTION_BODY: CSSProperties = {
  margin: '16px 0 0',
  fontWeight: 400,
  fontSize: '16px',
  lineHeight: '24px',
  letterSpacing: '-.011em',
  color: 'var(--text-sub-600)',
  textWrap: 'pretty',
  animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.06s both',
};
