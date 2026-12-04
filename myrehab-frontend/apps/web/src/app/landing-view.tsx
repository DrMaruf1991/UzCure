'use client';

import { Analytics } from '@/components/uzcure/landing/analytics';
import { Coverage } from '@/components/uzcure/landing/coverage';
import { CallToAction } from '@/components/uzcure/landing/cta';
import { Faq } from '@/components/uzcure/landing/faq';
import { Features } from '@/components/uzcure/landing/features';
import { Footer } from '@/components/uzcure/landing/footer';
import { Hero } from '@/components/uzcure/landing/hero';
import { Navbar } from '@/components/uzcure/landing/navbar';
import { Pricing } from '@/components/uzcure/landing/pricing';
import { Security } from '@/components/uzcure/landing/security';
import { Services } from '@/components/uzcure/landing/services';
import { Steps } from '@/components/uzcure/landing/steps';
import { PageLoader } from '@/components/uzcure/page-loader';
import { PageZoom } from '@/components/uzcure/page-zoom';
import { useLanguage } from '@/lib/i18n';
import { uzcureCopy } from '@/lib/uzcure-copy';
import { useDocumentTitle } from '@/lib/use-document-title';

/**
 * The public landing page, in the order uzcure-static/index.html lays it out:
 *
 *   loader · navbar · hero · rejalashtirilgan davolash · klinik imkoniyatlar ·
 *   qamrov · reja vositalari · tahlil · xavfsizlik chegarasi · tariflar ·
 *   CTA · savollar · footer
 *
 * One component per `data-screen-label` section, each owning its own markup and
 * its own behaviour, so a section can be read or changed without opening the
 * whole page.
 *
 * WHY THE WHOLE PAGE IS A CLIENT COMPONENT.
 *
 * Locale in this repo is client state — `useLanguage()` reads a module store
 * through `useSyncExternalStore` (lib/i18n), there is no `[locale]` route
 * segment and no server-side locale. Every visible string on this page comes
 * from that store, so the tree below it cannot be a Server Component. The
 * wrapper that carries the design's tokens, fonts and page zoom IS rendered on
 * the server (app/page.tsx), which is as far up as the server can reach here.
 *
 * NEVER gate this page's visibility on `ready`. It only flips inside
 * `restoreStoredLanguage()`, which LocaleBootstrap calls from a useEffect, so
 * it is false until after hydration; gating on it shipped a blank landing page
 * to production once already. scripts/check-no-visibility-gate.mjs keeps that
 * from coming back.
 */
export default function LandingView() {
  const { lang, ready } = useLanguage();
  const copy = uzcureCopy[lang];
  const c = copy.landing;
  useDocumentTitle(c.documentTitle, ready);

  return (
    <>
      <PageZoom targetId="uz-root" />
      <PageLoader theme="dark" label={copy.loader.loading} ariaLabel={copy.loader.ariaLabel} />
      <Navbar c={c} />
      <main id="landing-content">
      <Hero c={c} />
      <Services c={c} />
      <Features c={c} />
      <Coverage c={c} />
      <Steps c={c} />
      <Analytics c={c} />
      <Security c={c} />
      <Pricing c={c} />
      <CallToAction c={c} />
      <Faq c={c} />
      </main>
      <Footer c={c} />
    </>
  );
}
