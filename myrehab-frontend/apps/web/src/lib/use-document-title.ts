"use client";

import { useEffect } from "react";

/**
 * Keep browser history, tabs, and task switchers in the same language as the
 * rendered route. Static metadata remains as the no-JavaScript fallback; once
 * the stored client locale is restored, the visible localized route title is
 * authoritative.
 */
export function useDocumentTitle(title: string, ready = true) {
  useEffect(() => {
    if (!ready || !title.trim()) return;
    const localizedTitle = `${title.trim()} | UzCure`;
    const apply = () => {
      if (document.title !== localizedTitle) document.title = localizedTitle;
    };
    apply();
    // Next's streamed metadata can settle after a client effect on a hard
    // reload. Observe only <head> title changes and reassert this route's
    // locale-owned value; route changes replace the effect and its observer.
    const observer = new MutationObserver(apply);
    observer.observe(document.head, { childList: true, subtree: true, characterData: true });
    return () => observer.disconnect();
  }, [ready, title]);
}
