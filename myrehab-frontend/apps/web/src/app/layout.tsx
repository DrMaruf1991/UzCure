import type { Metadata, Viewport } from 'next';
import { Manrope, Newsreader, Inter, Source_Serif_4 } from 'next/font/google';
import './globals.css';
import { LocaleBootstrap } from '@/components/locale-bootstrap';
import { HistoryHydrationSync } from '@/components/uz/history-hydration-sync';
import { uzcureFontClass } from './uzcure-fonts';

// Manrope/Newsreader remain for the public landing and sign-in routes, which are
// out of scope for the workspace migration and keep their existing treatment.
// LANG-004: every glyph in four languages must come from these web fonts, never
// from whatever the reader has installed. Measured on 4424f7d4 in Chrome
// (e2e/font-coverage.spec.ts, CSS.getPlatformFontsForNode): Newsreader has no
// Cyrillic, so Russian and Uzbek Cyrillic headings were painted in local Times
// New Roman, and Uzbek letters (ғ ў қ ҳ, ʻ) fell back to local Arial/Times.
// Manrope and Inter carry the extended subsets those letters live in. Source
// Serif 4 (OFL, via the same next/font mechanism, self-hosted at build) is the
// per-glyph Cyrillic and Uzbek companion of Newsreader in every serif stack
// (globals.css); a Latin page still renders in Newsreader. Manrope has no
// Uzbek turned comma (ʻ, U+02BB), so Inter follows it in every sans stack.
// adjustFontFallback is off for Newsreader and Manrope: next/font otherwise puts
// a size-adjusted alias of the LOCAL Times New Roman / Arial ("Newsreader
// Fallback", no unicode-range) right after the family inside the variable, and
// that alias claimed every Cyrillic and Uzbek glyph before the companion web
// font in the stack was ever consulted (measured: fix without this had no effect). Browsers download a
// subset only when a glyph in its unicode-range is on the page.
const manrope = Manrope({ variable: '--font-manrope', subsets: ['latin', 'latin-ext', 'cyrillic', 'cyrillic-ext'], adjustFontFallback: false });
const newsreader = Newsreader({ variable: '--font-newsreader', subsets: ['latin', 'latin-ext'], adjustFontFallback: false });
const sourceSerif = Source_Serif_4({ variable: '--font-source-serif', subsets: ['latin', 'latin-ext', 'cyrillic', 'cyrillic-ext'] });
// Inter is the workspace face. tokens.css is explicit that headings and metric
// values must not be serif, so `.uz-app` resolves everything to this stack.
const inter = Inter({ variable: '--font-inter', subsets: ['latin', 'latin-ext', 'cyrillic', 'cyrillic-ext'], display: 'swap' });

// Deny by default, opt in per public route.
//
// This used to be an unconditional noindex,nofollow across the whole app, which
// correctly protected every dashboard route and incorrectly hid the public
// landing page - the one page whose purpose is to be found.
//
// Deny-by-default is kept deliberately rather than inverted: forgetting to opt a
// marketing page in costs discoverability, while forgetting to opt a clinical
// route out would put a patient workspace in a search index. Only the public
// routes override this.
//
// metadataBase is required for Next to resolve the relative canonical and Open
// Graph URLs; without it they are dropped from the static export.
export const metadata: Metadata = {
  metadataBase: new URL('https://uzcure.com'),
  title: 'UzCure | Medical rehabilitation platform',
  description:
    'Secure, role-based rehabilitation workflows for patients, clinicians, nurses, caregivers, and clinic teams.',
  // The landing-page mark is the canonical UzCure identity. Keep browser,
  // bookmark and home-screen surfaces on that exact verified asset rather than
  // introducing a second symbol through Next's file-based icon convention.
  //
  // Every entry below is generated from public/uzcure/logo.svg — the mark that
  // ships with the approved redesign — by scripts/build-uzcure-icons.mjs, and
  // each one is the size the slot actually asks for. The asset this replaces
  // was a single 293x222 PNG served to every slot at once, which browsers
  // downscaled into a non-square favicon and iOS composited onto black.
  //
  // The SVG is listed first so a browser that supports it renders the mark
  // crisp at any density; 32 and 16 are the raster fallbacks, and `apple`
  // points at the 180px icon with its own white ground because iOS does not
  // honour transparency here.
  icons: {
    icon: [
      { url: '/uzcure/mark.svg', type: 'image/svg+xml' },
      { url: '/icons/favicon-32.png', type: 'image/png', sizes: '32x32' },
      { url: '/icons/favicon-16.png', type: 'image/png', sizes: '16x16' },
    ],
    shortcut: ['/icons/favicon-32.png'],
    apple: [{ url: '/icons/apple-touch-icon.png', type: 'image/png', sizes: '180x180' }],
  },
  robots: { index: false, follow: false }
};

/**
 * The browser UI colour, matched to the manifest's theme_color and to the
 * redesign's primary. Without it Android draws its own grey chrome above a page
 * whose own header is UzCure blue.
 *
 * `width` and `initialScale` are restated because exporting `viewport` at all
 * replaces Next's default object; omitting them would ship a document with no
 * viewport meta, which is the single fastest way to break every phone.
 */
export const viewport: Viewport = {
  width: 'device-width',
  initialScale: 1,
  themeColor: '#335CFF',
};

// Applies the stored theme before first paint so a dark-mode user never sees a
// light flash. Falls through to the system preference when nothing is stored.
// The collapsed desktop sidebar is stamped the same way, so the workspace never
// paints a full-width menu and then snaps it shut. The plan composer route
// (case input, generation, plan review) shows the icon rail between 1024px and
// 1599px whatever the stored preference says, stamped here as
// data-sidebar-screen so its three screens paint alike from the first frame
// and the hand-over between them moves nothing (rehab-handover-cls: CLS 0.24
// measured when only the plan screen collapsed it, after paint);
// components/uz/shell/sidebar-state.ts keeps it true while the route is
// mounted. The stored preference is never written here.
const composerPath = `${process.env.NEXT_PUBLIC_BASE_PATH ?? ''}/dashboard/composer`;
const themeScript = `try{var t=localStorage.getItem("uzcure.theme");if(t==="dark"||t==="light")document.documentElement.setAttribute("data-theme",t);var f=localStorage.getItem("uzcure.fontsize");if(f==="large"||f==="xlarge")document.documentElement.setAttribute("data-font-size",f);if(localStorage.getItem("uzcure.sidebar")==="collapsed")document.documentElement.setAttribute("data-sidebar","collapsed");var p=location.pathname.replace(/[/]+$/,"");if((p===${JSON.stringify(composerPath)}||p.indexOf(${JSON.stringify(`${composerPath}/`)})===0)&&innerWidth>=1024&&innerWidth<1600&&document.documentElement.getAttribute("data-sidebar")!=="collapsed")document.documentElement.setAttribute("data-sidebar-screen","collapsed")}catch(e){}`;

// The URL this document was rendered for, recorded before any bundle runs.
// HistoryHydrationSync compares it with the live location on mount: a Back that
// lands before hydration moves the URL but is handled by no router listener yet.
const historyHydrationScript = `try{window.__uzDocHref=location.href}catch(e){}`;

export default function RootLayout({ children }: LayoutProps<'/'>) {
  return (
    <html
      lang="en"
      // The redesign faces are declared here, above every route, because the
      // clinical workspace now wears them too (uzcure-theme.css `.uz-app`), not
      // only the landing and sign-in roots.
      className={`${manrope.variable} ${newsreader.variable} ${sourceSerif.variable} ${inter.variable} ${uzcureFontClass}`}
      suppressHydrationWarning
    >
      <head>
        <script dangerouslySetInnerHTML={{ __html: themeScript }} />
        <script dangerouslySetInnerHTML={{ __html: historyHydrationScript }} />
      </head>
      <body>
        <LocaleBootstrap />
        <HistoryHydrationSync />
        {children}
      </body>
    </html>
  );
}
