'use client';

import Image from 'next/image';
import Link from 'next/link';
import { useEffect, useRef, useState } from 'react';

import { useLanguage, type LanguageCode } from '@/lib/i18n';
import type { UzcureCopy } from '@/lib/uzcure-copy';

/**
 * The fixed landing navbar — transparent over the hero, white once the page
 * has moved.
 *
 * `onScroll()` in uzcure-static/js/landing.js flips at 12 pixels, and flips six
 * things at once: background, bottom border, shadow, backdrop filter, text
 * colour, and which of the two stacked logos is opaque. Both logos are always
 * in the DOM and cross-fade over 0.25 s; swapping the `src` would flash.
 *
 * The language dropdown is the design's, wired to this repo's locale store
 * (`setLanguage` from lib/i18n) rather than to a URL segment: locale here is
 * client state under `uzcure.lang`, not a route, so there is nothing to
 * navigate to. It closes on Escape and on any click outside itself, exactly as
 * the source's document-level handlers do.
 *
 * BELOW 768px THIS IS A DIFFERENT BAR, AND DELIBERATELY SO.
 *
 * The export's navbar is one row that has to hold a logo, four section links, a
 * language picker and a call to action. Measured against the port: it wraps to
 * two rows at 700px, to four rows at 480px, and at 375px the "Kirish" button
 * starts at x=392 in a 375-wide viewport — off screen, with no way to reach it.
 * At 320px the page scrolls sideways.
 *
 * So under 768px the links, the language picker and the call to action move
 * into a sheet behind a menu button, and the bar keeps only the logo and that
 * button. 768px and up is untouched, which is why the port stays pixel-exact at
 * every width it was signed off at.
 */
const LANGUAGE_ORDER: LanguageCode[] = ['uz', 'ru', 'uz-Cyrl', 'en'];
/** The export's per-option hover rules; all four are the same declaration. */
const OPTION_HOVER = ['l-h5', 'l-h6', 'l-h7', 'l-h7'];
const NAV_HOVER = ['l-h0', 'l-h1', 'l-h2', 'l-h3'];
const NAV_HREF = ['#imkoniyatlar', '#platforma', '#tariflar', '#savollar'];
/** The width at and above which the export's single-row bar fits. */
const DESKTOP_BAR = 768;

export function Navbar({ c }: { c: UzcureCopy['landing'] }) {
  const { lang, setLanguage } = useLanguage();
  const [scrolled, setScrolled] = useState(false);
  const [langOpen, setLangOpen] = useState(false);
  const [menuOpen, setMenuOpen] = useState(false);
  const langRef = useRef<HTMLDivElement>(null);
  const barRef = useRef<HTMLElement>(null);

  useEffect(() => {
    const onScroll = () => setScrolled((window.scrollY || window.pageYOffset || 0) > 12);
    onScroll();
    window.addEventListener('scroll', onScroll, { passive: true });
    return () => window.removeEventListener('scroll', onScroll);
  }, []);

  useEffect(() => {
    if (!langOpen && !menuOpen) return;
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return;
      setLangOpen(false);
      setMenuOpen(false);
    };
    const onClick = (event: MouseEvent) => {
      if (!langRef.current?.contains(event.target as Node)) setLangOpen(false);
      if (!barRef.current?.contains(event.target as Node)) setMenuOpen(false);
    };
    document.addEventListener('keydown', onKey);
    document.addEventListener('click', onClick);
    return () => {
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('click', onClick);
    };
  }, [langOpen, menuOpen]);

  // A sheet that is open when the viewport crosses back into the desktop bar
  // would otherwise stay in the tree with nothing to show it.
  useEffect(() => {
    if (!menuOpen) return;
    const onResize = () => {
      if (window.innerWidth >= DESKTOP_BAR) setMenuOpen(false);
    };
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [menuOpen]);

  // The sheet is white, so the bar behind it goes to its scrolled state even at
  // the top of the page — a transparent bar over a white sheet would put white
  // text on white.
  const solid = scrolled || menuOpen;

  const chooseLanguage = (code: LanguageCode) => {
    setLanguage(code);
    setLangOpen(false);
    setMenuOpen(false);
  };

  const languageOptions = (compact: boolean) =>
    LANGUAGE_ORDER.map((code, i) => {
      const on = code === lang;
      return (
        <button
          key={code}
          type="button"
          role="option"
          aria-selected={on}
          className={OPTION_HOVER[i]}
          onClick={() => chooseLanguage(code)}
          style={{
            width: '100%',
            display: 'flex',
            alignItems: 'center',
            gap: '10px',
            padding: compact ? '12px 10px' : '10px',
            border: 0,
            borderRadius: 'var(--radius-8)',
            background: on ? 'var(--bg-weak-50)' : 'transparent',
            color: 'var(--text-strong-950)',
            fontFamily: 'inherit',
            textAlign: 'left',
            cursor: 'pointer',
            transition: 'background .15s ease',
          }}
        >
          <span style={{ minWidth: 0, fontWeight: 500, fontSize: '14px', lineHeight: '20px' }}>
            {c.nav.languageNames[code]}
          </span>
          <span
            aria-hidden="true"
            style={{
              marginLeft: 'auto',
              color: 'var(--primary-base)',
              fontSize: '13px',
              opacity: on ? 1 : 0,
              transition: 'opacity .15s ease',
            }}
          >
            ✓
          </span>
        </button>
      );
    });

  return (
    <nav
      id="uz-nav"
      ref={barRef}
      style={{
        position: 'fixed',
        top: 0,
        left: 0,
        right: 0,
        zIndex: 50,
        color: solid ? 'var(--text-strong-950)' : '#FFFFFF',
        background: solid ? 'rgba(255,255,255,.96)' : 'rgba(255,255,255,0)',
        borderBottom: `1px solid ${solid ? 'var(--stroke-soft-200)' : 'transparent'}`,
        boxShadow: solid ? 'var(--shadow-sm)' : 'none',
        backdropFilter: solid ? 'blur(14px)' : 'none',
        transition: 'background .25s ease,border-color .25s ease,color .25s ease,box-shadow .25s ease',
      }}
    >
      <div
        style={{
          maxWidth: '1120px',
          margin: '0 auto',
          padding: '14px clamp(16px,4vw,32px)',
          display: 'flex',
          alignItems: 'center',
          gap: '24px',
        }}
      >
        <a href="#top" style={{ display: 'flex', alignItems: 'center', flex: '0 0 auto' }} aria-label={c.nav.home}>
          <span style={{ position: 'relative', display: 'block', height: '26px' }}>
            <Image
              src="/uzcure/logo-white.svg"
              alt="UzCure"
              data-landing-logo=""
              width={371}
              height={99}
              priority
              style={{
                display: 'block',
                height: '26px',
                width: 'auto',
                opacity: solid ? 0 : 1,
                transition: 'opacity .25s ease',
              }}
            />
            <Image
              src="/uzcure/logo-dark.svg"
              alt=""
              aria-hidden="true"
              width={371}
              height={99}
              priority
              style={{
                position: 'absolute',
                top: 0,
                left: 0,
                display: 'block',
                height: '26px',
                width: 'auto',
                opacity: solid ? 1 : 0,
                transition: 'opacity .25s ease',
              }}
            />
          </span>
        </a>

        <div className="uzc-nav-links" style={{ display: 'flex', gap: '2px', marginLeft: 'auto', flexWrap: 'wrap' }}>
          {c.nav.links.map((label, i) => (
            <a
              key={label}
              href={NAV_HREF[i]}
              className={NAV_HOVER[i]}
              style={{
                padding: '8px 12px',
                borderRadius: 'var(--radius-8)',
                fontWeight: 500,
                fontSize: '14px',
                lineHeight: '20px',
                color: 'inherit',
                opacity: 0.78,
                transition: 'background .15s ease,opacity .15s ease',
              }}
            >
              {label}
            </a>
          ))}
        </div>

        <div className="uzc-nav-actions" style={{ display: 'flex', alignItems: 'center', gap: '12px' }}>
          <div id="uz-lang" ref={langRef} style={{ position: 'relative' }}>
            <button
              type="button"
              className="l-h4"
              aria-haspopup="listbox"
              aria-expanded={langOpen}
              aria-label={c.nav.languageLabel}
              onClick={() => setLangOpen((v) => !v)}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: '8px',
                padding: '9px 12px',
                borderRadius: 'var(--radius-10)',
                border: `1px solid ${langOpen ? 'var(--primary-base)' : 'rgba(127,127,127,.34)'}`,
                background: 'rgba(127,127,127,.08)',
                color: 'inherit',
                fontFamily: 'inherit',
                fontWeight: 500,
                fontSize: '14px',
                lineHeight: '20px',
                cursor: 'pointer',
                transition: 'background .15s ease,border-color .15s ease',
              }}
            >
              <svg
                width="18"
                height="18"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                style={{ opacity: 0.7 }}
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="9" />
                <path d="M3 12h18M12 3c2.5 2.5 2.5 15 0 18M12 3c-2.5 2.5-2.5 15 0 18" />
              </svg>
              <span>{c.nav.languageNames[lang]}</span>
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
                aria-hidden="true"
                style={{ opacity: 0.6, transition: 'transform .2s ease', transform: langOpen ? 'rotate(180deg)' : 'none' }}
              >
                <path d="M6 9l6 6 6-6" />
              </svg>
            </button>

            <div
              role="listbox"
              aria-label={c.nav.languageTitle}
              style={{
                position: 'absolute',
                top: 'calc(100% + 8px)',
                right: 0,
                width: '248px',
                padding: '6px',
                border: '1px solid var(--stroke-soft-200)',
                borderRadius: 'var(--radius-12)',
                background: 'var(--bg-white-0)',
                boxShadow: 'var(--shadow-md)',
                opacity: langOpen ? 1 : 0,
                visibility: langOpen ? 'visible' : 'hidden',
                transform: langOpen ? 'translateY(0) scale(1)' : 'translateY(-6px) scale(.98)',
                transformOrigin: '100% 0',
                transition: 'opacity .18s ease,transform .18s ease,visibility .18s ease',
                zIndex: 70,
              }}
            >
              <div
                style={{
                  padding: '8px 10px 6px',
                  fontWeight: 500,
                  fontSize: '11px',
                  lineHeight: '12px',
                  letterSpacing: '.02em',
                  textTransform: 'uppercase',
                  color: 'var(--text-soft-400)',
                }}
              >
                {c.nav.languageTitle}
              </div>
              {languageOptions(false)}
            </div>
          </div>

          <Link
            prefetch={false}
            href="/login"
            className="l-h8"
            style={{
              padding: '10px 16px',
              borderRadius: 'var(--radius-10)',
              background: 'var(--primary-base)',
              color: 'var(--text-white-0)',
              fontWeight: 500,
              fontSize: '14px',
              lineHeight: '20px',
              boxShadow: 'var(--shadow-blue)',
              transition: 'background .15s ease',
            }}
          >
            {c.nav.signIn}
          </Link>
        </div>

        {/* The menu button replaces the links, the language picker and the call
            to action below 768px. It is in the markup at every width and hidden
            by CSS above the breakpoint, so the desktop bar is unchanged. */}
        <button
          type="button"
          className="uzc-nav-toggle l-h4"
          aria-expanded={menuOpen}
          aria-controls="uz-nav-sheet"
          aria-label={menuOpen ? c.nav.menuClose : c.nav.menuOpen}
          onClick={() => {
            setMenuOpen((v) => !v);
            setLangOpen(false);
          }}
          style={{
            marginLeft: 'auto',
            width: '44px',
            height: '44px',
            borderRadius: 'var(--radius-10)',
            border: `1px solid ${menuOpen ? 'var(--primary-base)' : 'rgba(127,127,127,.34)'}`,
            background: 'rgba(127,127,127,.08)',
            color: 'inherit',
            cursor: 'pointer',
            alignItems: 'center',
            justifyContent: 'center',
            transition: 'background .15s ease,border-color .15s ease',
          }}
        >
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
            {menuOpen ? <path d="M6 6l12 12M18 6L6 18" /> : <path d="M4 7h16M4 12h16M4 17h16" />}
          </svg>
        </button>
      </div>

      <div
        id="uz-nav-sheet"
        className="uzc-nav-sheet"
        data-open={menuOpen ? 'true' : 'false'}
        hidden={!menuOpen}
        style={{
          borderTop: '1px solid var(--stroke-soft-200)',
          background: 'var(--bg-white-0)',
          boxShadow: 'var(--shadow-md)',
          padding: '10px clamp(16px,4vw,32px) 18px',
          maxHeight: 'calc(100dvh - 70px)',
          overflowY: 'auto',
          animation: 'uzrise .22s cubic-bezier(.16,1,.3,1) both',
        }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: '2px' }}>
          {c.nav.links.map((label, i) => (
            <a
              key={label}
              href={NAV_HREF[i]}
              className="l-h5"
              onClick={() => setMenuOpen(false)}
              style={{
                display: 'flex',
                alignItems: 'center',
                minHeight: '48px',
                padding: '8px 10px',
                borderRadius: 'var(--radius-8)',
                fontWeight: 500,
                fontSize: '16px',
                lineHeight: '24px',
                letterSpacing: '-.011em',
                color: 'var(--text-strong-950)',
                transition: 'background .15s ease',
              }}
            >
              {label}
            </a>
          ))}
        </div>

        <div
          role="listbox"
          aria-label={c.nav.languageTitle}
          style={{ marginTop: '10px', paddingTop: '10px', borderTop: '1px solid var(--stroke-soft-200)' }}
        >
          <div
            style={{
              padding: '2px 10px 8px',
              fontWeight: 500,
              fontSize: '11px',
              lineHeight: '12px',
              letterSpacing: '.02em',
              textTransform: 'uppercase',
              color: 'var(--text-soft-400)',
            }}
          >
            {c.nav.languageTitle}
          </div>
          {languageOptions(true)}
        </div>

        <Link
          prefetch={false}
          href="/login"
          className="l-h8"
          onClick={() => setMenuOpen(false)}
          style={{
            marginTop: '14px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            minHeight: '48px',
            borderRadius: 'var(--radius-10)',
            background: 'var(--primary-base)',
            color: 'var(--text-white-0)',
            fontWeight: 500,
            fontSize: '15px',
            lineHeight: '20px',
            boxShadow: 'var(--shadow-blue)',
            transition: 'background .15s ease',
          }}
        >
          {c.nav.signIn}
        </Link>
      </div>
    </nav>
  );
}
