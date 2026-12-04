'use client';

import Image from 'next/image';
import type { ReactNode } from 'react';

import { useFadeIn } from '@/components/uzcure/use-fade-in';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * The footer — the one near-black band on the page (`#0E121B`), with the brand,
 * five social marks and three link columns.
 *
 * The social marks invert to solid blue on hover (`.l-h47…51`); the link lists
 * only brighten to white (`.l-h52…64`). Every href in the export points back to
 * an anchor on this page, because the destinations these labels name do not
 * exist yet; they are reproduced as written rather than invented.
 */
const SOCIAL_HOVER = ['l-h47', 'l-h48', 'l-h49', 'l-h50', 'l-h51'];
const SECTION_HREF = ['#imkoniyatlar', '#platforma', '#tariflar', '#savollar'];

const socialIcon = {
  width: 19,
  height: 19,
  viewBox: '0 0 24 24',
  fill: 'none',
  stroke: 'currentColor',
  strokeWidth: 1.6,
  strokeLinecap: 'round' as const,
  strokeLinejoin: 'round' as const,
  'aria-hidden': true,
};

const SOCIAL_ICONS: ReactNode[] = [
  <svg key="telegram" {...socialIcon}><path d="M21 4L3 11l6 2 2 6 10-15z" /><path d="M9 13l3 3" /></svg>,
  <svg key="instagram" {...socialIcon}>
    <rect x="3.5" y="3.5" width="17" height="17" rx="5" />
    <circle cx="12" cy="12" r="3.8" />
    <circle cx="17.2" cy="6.8" r=".9" fill="currentColor" stroke="none" />
  </svg>,
  <svg key="facebook" {...socialIcon}>
    <path d="M14.5 8.5h2.2V5.6h-2.6c-2.3 0-3.7 1.4-3.7 3.8v1.4H8.2v3h2.2V21h3.2v-7.2h2.4l.5-3h-2.9V9.7c0-.8.3-1.2 1.4-1.2z" />
  </svg>,
  <svg key="youtube" {...socialIcon}>
    <rect x="2.6" y="5.6" width="18.8" height="12.8" rx="4" />
    <path d="M10.4 9.6l5 2.4-5 2.4V9.6z" />
  </svg>,
  <svg key="phone" {...socialIcon}>
    <path d="M6.2 3.8h3l1.5 3.8-2 1.3a10.5 10.5 0 005.4 5.4l1.3-2 3.8 1.5v3a1.7 1.7 0 01-1.9 1.7A15.4 15.4 0 014.5 5.7 1.7 1.7 0 016.2 3.8z" />
  </svg>,
];

const columnTitle = {
  fontWeight: 500,
  fontSize: '11px',
  lineHeight: '12px',
  letterSpacing: '.06em',
  textTransform: 'uppercase' as const,
  color: 'var(--primary-base)',
};

const columnLink = {
  fontWeight: 400,
  fontSize: '14px',
  lineHeight: '22px',
  color: 'rgba(255,255,255,.7)',
  transition: 'color .15s ease',
};

function LinkColumn({
  title,
  links,
  hrefs,
  hoverFrom,
  delay,
}: {
  title: string;
  links: string[];
  hrefs: string[];
  hoverFrom: number;
  delay: string;
}) {
  return (
    <div className="uzc-footer-col" style={{ animation: `uzrise .42s cubic-bezier(.16,1,.3,1) ${delay} both` }}>
      <div style={columnTitle}>{title}</div>
      <div
        className="uzc-footer-col-links"
        style={{ marginTop: '16px', display: 'flex', flexDirection: 'column', gap: '9px' }}
      >
        {links.map((label, i) => (
          <a key={label} href={hrefs[i]} className={`l-h${hoverFrom + i}`} style={columnLink}>
            {label}
          </a>
        ))}
      </div>
    </div>
  );
}

export function Footer({ c }: { c: UzcureCopy['landing'] }) {
  const fade = useFadeIn<HTMLElement>();
  const f = c.footer;

  return (
    <footer ref={fade} style={{ position: 'relative', overflow: 'hidden', background: '#0E121B' }}>
      <div
        style={{
          position: 'relative',
          maxWidth: '1120px',
          margin: '0 auto',
          padding: 'clamp(56px,7vw,88px) clamp(16px,4vw,32px) 0',
        }}
      >
        <div
          className="uzc-footer-grid"
          style={{
            display: 'grid',
            gridTemplateColumns: 'repeat(auto-fit,minmax(280px,1fr))',
            gap: 'clamp(28px,4vw,48px)',
            alignItems: 'start',
          }}
        >
          <div className="uzc-footer-brand" style={{ animation: 'uzrise .42s cubic-bezier(.16,1,.3,1) 0.00s both' }}>
            <Image
              src="/uzcure/logo-white.svg"
              alt="UzCure"
              width={371}
              height={99}
              style={{ display: 'block', height: '30px', width: 'auto' }}
            />
            <p
              style={{
                margin: '18px 0 0',
                maxWidth: '40ch',
                fontWeight: 400,
                fontSize: '15px',
                lineHeight: '24px',
                color: 'rgba(255,255,255,.72)',
                textWrap: 'pretty',
              }}
            >
              {f.blurb}
            </p>
            <div className="uzc-footer-social" style={{ marginTop: '22px', display: 'flex', gap: '10px', flexWrap: 'wrap' }}>
              {f.social.map((label, i) => (
                <a
                  key={label}
                  href="#top"
                  aria-label={label}
                  className={SOCIAL_HOVER[i]}
                  style={{
                    width: '40px',
                    height: '40px',
                    borderRadius: 'var(--radius-10)',
                    display: 'grid',
                    placeItems: 'center',
                    border: '1px solid rgba(255,255,255,.18)',
                    color: 'rgba(255,255,255,.82)',
                    transition: 'background .15s ease,border-color .15s ease,color .15s ease,transform .15s ease',
                  }}
                >
                  {SOCIAL_ICONS[i]}
                </a>
              ))}
            </div>
          </div>

          <div className="uzc-footer-cols" style={{ display: 'grid', gridTemplateColumns: 'repeat(3,minmax(0,1fr))', gap: '24px' }}>
            <LinkColumn
              title={f.sectionsTitle}
              links={c.nav.links}
              hrefs={SECTION_HREF}
              hoverFrom={52}
              delay="0.02s"
            />
            <LinkColumn
              title={f.workspacesTitle}
              links={f.workspaces}
              hrefs={f.workspaces.map(() => '#top')}
              hoverFrom={56}
              delay="0.06s"
            />
            <LinkColumn
              title={f.contactTitle}
              links={f.contact}
              hrefs={f.contact.map(() => '#top')}
              hoverFrom={60}
              delay="0.10s"
            />
          </div>
        </div>

        <div
          className="uzc-footer-bottom"
          style={{
            marginTop: 'clamp(40px,5vw,64px)',
            padding: '22px 0 36px',
            borderTop: '1px solid rgba(255,255,255,.12)',
            display: 'flex',
            gap: '18px',
            flexWrap: 'wrap',
            alignItems: 'center',
          }}
        >
          <span style={{ fontWeight: 400, fontSize: '13px', lineHeight: '20px', color: 'rgba(255,255,255,.56)' }}>
            {f.copyright}
          </span>
          <span className="uzc-footer-legal" style={{ marginLeft: 'auto', display: 'flex', gap: '20px', flexWrap: 'wrap' }}>
            {f.legal.map((label, i) => (
              <a
                key={label}
                href="#top"
                className={`l-h${63 + i}`}
                style={{
                  fontWeight: 400,
                  fontSize: '13px',
                  lineHeight: '20px',
                  color: 'rgba(255,255,255,.56)',
                  transition: 'color .15s ease',
                }}
              >
                {label}
              </a>
            ))}
          </span>
        </div>
      </div>
    </footer>
  );
}
