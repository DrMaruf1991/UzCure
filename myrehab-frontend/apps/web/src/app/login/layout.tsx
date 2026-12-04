import type { Metadata } from 'next';

import { uzcureFontClass } from '../uzcure-fonts';

/**
 * Sign-in is a public entry point, so it opts out of the root layout's
 * deny-by-default `noindex, nofollow`. A segment layout is used because the
 * page itself is a client component and cannot export metadata.
 *
 * It also carries the redesign's root: `.uzc-login` scopes the design tokens
 * (app/uzcure-redesign.css) and the font class attaches the three families,
 * both from a Server Component so `next/font` never crosses the client
 * boundary.
 */
const DESCRIPTION =
  'Sign in to your UzCure workspace. Identity and clinical authority are checked on every entry, and each of the seven roles opens the workspace its work needs.';

export const metadata: Metadata = {
  title: 'Sign in | UzCure',
  description: DESCRIPTION,
  alternates: { canonical: '/login' },
  // Indexable so the door to the product is findable, but a sign-in form is
  // not a page anyone should land on from a search snippet about the product
  // itself: the landing page carries the description a searcher wants.
  robots: {
    index: true,
    follow: true,
    googleBot: { index: true, follow: true, 'max-image-preview': 'large' },
  },
  openGraph: {
    type: 'website',
    url: '/login',
    siteName: 'UzCure',
    locale: 'en',
    title: 'Sign in | UzCure',
    description: DESCRIPTION,
    images: [
      { url: '/uzcure/og-image.png', width: 1200, height: 630, alt: 'UzCure — medical rehabilitation, coordinated' },
    ],
  },
  twitter: {
    card: 'summary_large_image',
    title: 'Sign in | UzCure',
    description: DESCRIPTION,
    images: ['/uzcure/og-image.png'],
  },
};

export default function LoginLayout({ children }: { children: React.ReactNode }) {
  return <div className={`uzc-login ${uzcureFontClass}`}>{children}</div>;
}
