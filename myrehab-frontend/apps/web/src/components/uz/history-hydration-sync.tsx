"use client";

/**
 * Keeps the rendered page on the URL the browser shows when a history
 * traversal lands before React hydrates.
 *
 * Root (OPUS-3 request, reproduced by OPUS-5 on db41da05 in real Chrome):
 * after a reload, browser Back to an earlier entry of the same document is a
 * same-document `popstate`. When it fires before hydration — before
 * `pageshow`, while the App Router has not yet attached its popstate
 * listener — nothing handles it: the address bar moves to the earlier route
 * and the router hydrates the reloaded route's content under it. Measured:
 * 11/16 Backs fired before `pageshow` disagreed (URL "/dashboard/nurse",
 * heading "Today"); 32/32 fired after `pageshow` agreed. On a patient-bound
 * route that is another page's content under this page's address.
 *
 * The root layout records the URL the document was rendered for
 * (`window.__uzDocHref`, inline in <head>, before any bundle runs). On mount
 * this component compares it with the live location; if a traversal moved the
 * URL in between, it asks the router to render the live URL, once, replacing
 * the entry rather than adding one. A hash-only difference (skip link) is not a
 * route change and is ignored.
 */
import { useEffect } from "react";
import { useRouter } from "next/navigation";

declare global {
  interface Window {
    __uzDocHref?: string;
  }
}

function withoutHash(href: string): string {
  const url = new URL(href, window.location.origin);
  return url.pathname + url.search;
}

export function HistoryHydrationSync() {
  const router = useRouter();
  useEffect(() => {
    const rendered = window.__uzDocHref;
    if (!rendered) return;
    window.__uzDocHref = undefined;
    const live = window.location.href;
    if (withoutHash(rendered) === withoutHash(live)) return;
    const url = new URL(live);
    // Router hrefs exclude the configured base path (next-pilot builds).
    const basePath = process.env.NEXT_PUBLIC_BASE_PATH ?? "";
    const pathname = basePath && url.pathname.startsWith(basePath) ? url.pathname.slice(basePath.length) || "/" : url.pathname;
    router.replace(pathname + url.search + url.hash, { scroll: false });
  }, [router]);
  return null;
}
