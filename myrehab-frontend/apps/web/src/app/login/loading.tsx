'use client';

import { PageLoader } from '@/components/uzcure/page-loader';
import { useLanguage } from '@/lib/i18n';
import { uzcureCopy } from '@/lib/uzcure-copy';

/**
 * Route-level loading for /login: the same `PageLoader` the page itself mounts,
 * in its light theme, so a navigation that suspends and a first paint look the
 * same.
 *
 * `auto` is off here. The page-mounted loader times itself out against
 * `window.load`; this one is unmounted by the router the instant the segment is
 * ready, and a self-imposed 8-second cap would only ever fire on a route that
 * never arrives.
 *
 * There is deliberately no equivalent at app/loading.tsx. A loading file at the
 * root segment covers every nested route that lacks its own, so the landing
 * page's dark loader would appear over dashboard navigations too. The landing
 * page mounts its loader itself instead.
 */
export default function LoginLoading() {
  const { lang } = useLanguage();
  const copy = uzcureCopy[lang];
  return <PageLoader theme="light" label={copy.loader.loading} ariaLabel={copy.loader.ariaLabel} auto={false} />;
}
