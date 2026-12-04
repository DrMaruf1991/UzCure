import type { Metadata } from 'next';

import LandingView from './landing-view';
import { uzcureFontClass } from './uzcure-fonts';
import { SmoothScroll } from '@/components/uzcure/smooth-scroll';
import { LandingStructuredData } from '@/components/uzcure/structured-data';

/**
 * The public landing page.
 *
 * This is a Server Component so it can own `metadata` and so the redesign's
 * font variables are attached without shipping `next/font` through the client
 * boundary. It renders the `#uz-root` wrapper the static export wraps the page
 * in — `.uzc-landing` scopes the design tokens (see app/uzcure-redesign.css),
 * and `#uz-root` is the element the >1440 px page zoom scales.
 *
 * `robots` is overridden here rather than in the root layout so the app keeps
 * deny-by-default: a clinical route added tomorrow stays unindexable without
 * anyone having to remember.
 *
 * THE COPY HERE IS ENGLISH ON PURPOSE. Locale is client state restored after
 * hydration (lib/i18n), so the server renders the default language and that is
 * what a crawler, a link preview and a social card receive. Title, description,
 * the Open Graph card and the JSON-LD graph all describe that same document.
 */
const DESCRIPTION =
  'UzCure coordinates rehabilitation between doctors, general practitioners, nurses, caregivers, clinic teams and patients — one approved plan, one schedule, role-based access. Built for clinics in Uzbekistan and the CIS.';

export const metadata: Metadata = {
  // Byte-identical to what useDocumentTitle writes for the default language
  // (uzcure-copy.en.landing.documentTitle + " | UzCure"), so an English reader
  // never sees the tab title change after hydration and a crawler that runs
  // the page indexes the same title it was served.
  title: 'Medical rehabilitation platform for clinics | UzCure',
  description: DESCRIPTION,
  keywords: [
    'rehabilitation platform',
    'clinic management',
    'patient rehabilitation plan',
    'care coordination',
    'Uzbekistan clinics',
    'reabilitatsiya platformasi',
    'клиника реабилитация',
  ],
  applicationName: 'UzCure',
  category: 'medical',
  alternates: { canonical: '/' },
  robots: {
    index: true,
    follow: true,
    googleBot: { index: true, follow: true, 'max-image-preview': 'large', 'max-snippet': -1 },
  },
  openGraph: {
    type: 'website',
    url: '/',
    siteName: 'UzCure',
    locale: 'en',
    title: 'Medical rehabilitation platform for clinics | UzCure',
    description: DESCRIPTION,
    images: [
      {
        url: '/uzcure/og-image.png',
        width: 1200,
        height: 630,
        alt: 'UzCure — medical rehabilitation, coordinated',
      },
    ],
  },
  twitter: {
    card: 'summary_large_image',
    title: 'Medical rehabilitation platform for clinics | UzCure',
    description: DESCRIPTION,
    images: ['/uzcure/og-image.png'],
  },
};

export default function Home() {
  return (
    <div
      id="uz-root"
      className={`uzc-landing ${uzcureFontClass}`}
      style={{ position: 'relative', background: 'var(--bg-white-0)' }}
    >
      <LandingStructuredData />
      {/* Inertial wheel scrolling, mounted once for the page. There is no
          landing-only layout segment in this app — the landing IS the root
          route — so this server wrapper is where "once per page" lives.
          Pass `enabled={false}` to turn it off. */}
      <SmoothScroll />
      <LandingView />
    </div>
  );
}
