/**
 * The static-export client router can leave a `next/link` click pending
 * indefinitely in an existing Chrome profile (commit 5c23365). The earlier
 * fix fell back to a plain `<a>` for the persistent desktop rail — trading a
 * stuck nav for a full document reload (and, with it, the shell and its
 * session remounting) on every single click.
 *
 * This keeps the same-document navigation everywhere and adds back the one
 * guarantee the plain `<a>` was standing in for: if the client router has not
 * moved AT ALL within NAV_WATCHDOG_MS of the click, fall back to a real
 * document navigation, exactly as the anchor always did.
 *
 * A single module-level timer (not per-link state) is deliberate: a click
 * anywhere must retire whatever a previous click armed, otherwise clicking
 * item A and then B within the window lets A's stale watchdog fire after B
 * has already landed and throw the tab back to A.
 *
 * The check is "did the URL move from where the click happened", never "did
 * it reach the href that was clicked": /dashboard immediately redirects the
 * doctor to /dashboard/today, and that completed redirect must not read as a
 * stuck router. "Moved" is compared on the full path+search, never the
 * pathname alone — a click on the page already open arms nothing, and two URLs
 * that differ only in search are a real, completed navigation.
 */
import type { MouseEvent } from "react";

const NAV_WATCHDOG_MS = 4000;

let navWatchdogTimer: number | null = null;

export function clearNavigationWatchdog() {
  if (navWatchdogTimer !== null) {
    window.clearTimeout(navWatchdogTimer);
    navWatchdogTimer = null;
  }
}

if (typeof window !== "undefined") {
  // Back/forward is a same-document navigation the watchdog must never
  // second-guess; a stale timer could otherwise force a reload after it.
  window.addEventListener("popstate", clearNavigationWatchdog);
}

/** Full path+search, trailing slash normalised — the unit the watchdog compares. */
function pathAndSearch(href: string): string {
  const url = new URL(href, window.location.origin);
  return (url.pathname.replace(/\/$/, "") || "/") + url.search;
}

function armNavigationWatchdog(href: string) {
  if (typeof window === "undefined") return;
  clearNavigationWatchdog();
  const from = pathAndSearch(window.location.href);
  if (pathAndSearch(href) === from) return;
  navWatchdogTimer = window.setTimeout(() => {
    navWatchdogTimer = null;
    if (pathAndSearch(window.location.href) === from) window.location.assign(href);
  }, NAV_WATCHDOG_MS);
}

/**
 * A modifier or non-primary click (open-in-new-tab, middle click) never
 * navigates the current tab, so arming the watchdog for one would later force
 * the CURRENT tab into the clicked href.
 */
function isPlainPrimaryClick(event: MouseEvent): boolean {
  return !event.defaultPrevented && event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
}

export function onNavClick(href: string) {
  return (event: MouseEvent) => {
    if (isPlainPrimaryClick(event)) armNavigationWatchdog(href);
  };
}

/** For navigations started in code (quick search, keyboard): arm unconditionally. */
export function armNavigation(href: string) {
  armNavigationWatchdog(href);
}
