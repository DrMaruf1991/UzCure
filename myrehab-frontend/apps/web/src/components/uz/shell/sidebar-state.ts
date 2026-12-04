"use client";

/**
 * Collapsed or expanded desktop sidebar. The document element is the source
 * of truth, as it is for the theme: the pre-paint script in app/layout.tsx
 * stamps `data-sidebar="collapsed"` before React runs, CSS sizes the sidebar
 * from it, and components subscribe to it rather than mirroring it in state.
 */
import { useEffect, useSyncExternalStore } from "react";

import { STORAGE_KEYS } from "@/lib/storage-keys";

const EVENT = "uzcure:sidebar";

function subscribe(onChange: () => void) {
  window.addEventListener(EVENT, onChange);
  return () => window.removeEventListener(EVENT, onChange);
}

const read = () =>
  document.documentElement.getAttribute("data-sidebar") === "collapsed" ||
  document.documentElement.getAttribute("data-sidebar-screen") === "collapsed";

export function useSidebarCollapsed(): boolean {
  return useSyncExternalStore(subscribe, read, () => false);
}

export function setSidebarCollapsed(collapsed: boolean) {
  const root = document.documentElement;
  if (collapsed) root.setAttribute("data-sidebar", "collapsed");
  else root.removeAttribute("data-sidebar");
  /* The doctor's own choice outranks a screen's default. */
  root.removeAttribute("data-sidebar-screen");
  try {
    window.localStorage.setItem(STORAGE_KEYS.sidebar, collapsed ? "collapsed" : "expanded");
  } catch {
    /* storage unavailable — the choice still holds for this page */
  }
  window.dispatchEvent(new Event(EVENT));
}

/**
 * A route that needs the width - the plan composer: its case input, the
 * generation and the plan review, a long clinical document with its own
 * section index - shows the sidebar as the icon rail between 1024px and
 * 1599px while it is mounted. Measured live 30 Sep 2026: at 1366x768 the
 * expanded 272px sidebar plus the plan's rail left the plan about 720px.
 *
 * THE WHOLE ROUTE, NOT ONE SCREEN, AND BEFORE PAINT. When only the plan
 * screen collapsed it, after its own paint, the hand-over from the running
 * generation to the produced plan snapped the sidebar shut under the doctor:
 * CLS 0.24 at 1366x768 and higher at 1093x614 (rehab-handover-cls). The
 * pre-paint script in app/layout.tsx stamps the attribute for the composer
 * path on a fresh load; this hook keeps it true for the route's whole life
 * (a client-side arrival, a window crossing the width band) and is
 * idempotent - a value already stamped is left alone, so mounting a screen
 * never re-announces a state nothing changed. The stored preference is never
 * written; leaving the route restores the doctor's own setting, and the
 * doctor pressing expand or collapse (setSidebarCollapsed) outranks it.
 */
export function useScreenCollapsedSidebar(active: boolean) {
  useEffect(() => {
    if (!active || typeof window === "undefined" || !window.matchMedia) return;
    const root = document.documentElement;
    const query = window.matchMedia("(min-width: 1024px) and (max-width: 1599.98px)");
    const set = (collapsed: boolean) => {
      const current = root.getAttribute("data-sidebar-screen") === "collapsed";
      if (current === collapsed) return;
      if (collapsed) root.setAttribute("data-sidebar-screen", "collapsed");
      else root.removeAttribute("data-sidebar-screen");
      window.dispatchEvent(new Event(EVENT));
    };
    const apply = () => set(query.matches && root.getAttribute("data-sidebar") !== "collapsed");
    apply();
    query.addEventListener("change", apply);
    return () => {
      query.removeEventListener("change", apply);
      set(false);
    };
  }, [active]);
}
