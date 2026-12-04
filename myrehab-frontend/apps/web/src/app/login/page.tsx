'use client';

import Image from 'next/image';
import Link from 'next/link';

import { BrandPanel } from '@/components/uzcure/login/brand-panel';
import { SignInCard } from '@/components/uzcure/login/sign-in-card';
import { PageLoader } from '@/components/uzcure/page-loader';
import { useLanguage } from '@/lib/i18n';
import { uzcureCopy } from '@/lib/uzcure-copy';
import { useDocumentTitle } from '@/lib/use-document-title';

/**
 * The sign-in page — the form on the left, the navy brand panel on the right,
 * collapsing to one column under 920 px because the grid's track minimum is
 * `min(100%, 460px)`.
 *
 * NEVER gate this page's visibility on i18n readiness. `ready` only flips in
 * `restoreStoredLanguage()`, which LocaleBootstrap calls from a useEffect, so
 * it cannot be true until AFTER hydration. This shipped to production once as
 * `<main aria-busy="true" style="visibility:hidden">`: complete markup in a
 * 14.8 KB document, invisible until 669 KB of JavaScript had downloaded and
 * hydrated — a blank white screen on the one page every user must pass
 * through. scripts/check-no-visibility-gate.mjs keeps it from coming back.
 */
export default function LoginPage() {
  const { lang, ready } = useLanguage();
  const copy = uzcureCopy[lang];
  const c = copy.login;
  useDocumentTitle(c.documentTitle, ready);

  return (
    <>
      <PageLoader theme="light" label={copy.loader.loading} ariaLabel={copy.loader.ariaLabel} />
      <div
        style={{
          minHeight: '100vh',
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit,minmax(min(100%,460px),1fr))',
          background: '#FFFFFF',
        }}
      >
        <main
          data-screen-label="Login"
          style={{ display: 'flex', flexDirection: 'column', padding: '28px clamp(20px,5vw,64px)' }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '16px' }}>
            <Link prefetch={false} href="/" style={{ display: 'flex' }} aria-label="UzCure">
              <Image
                src="/uzcure/logo-dark.svg"
                alt="UzCure"
                width={371}
                height={99}
                priority
                style={{ display: 'block', height: '26px', width: 'auto' }}
              />
            </Link>
            <Link
              prefetch={false}
              href="/"
              className="l-h0"
              style={{
                marginLeft: 'auto',
                display: 'inline-flex',
                alignItems: 'center',
                gap: '6px',
                padding: '8px 12px',
                borderRadius: '10px',
                fontWeight: 500,
                fontSize: '14px',
                lineHeight: '20px',
                color: '#525866',
                transition: 'background .15s ease',
              }}
            >
              <i className="ri-arrow-left-line" aria-hidden="true" />
              {c.home}
            </Link>
          </div>

          <div
            style={{
              flex: 1,
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              padding: '40px 0',
            }}
          >
            <SignInCard c={c} />
          </div>

          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: '16px',
              flexWrap: 'wrap',
              fontSize: '13px',
              lineHeight: '18px',
              color: '#A3A3A3',
            }}
          >
            <span>{c.copyright}</span>
            <span style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
              <i className="ri-lock-line" aria-hidden="true" />
              {c.secureConnection}
            </span>
            <a href="#" style={{ color: '#525866' }}>
              {c.privacy}
            </a>
          </div>
        </main>

        <BrandPanel c={c} />
      </div>
    </>
  );
}
