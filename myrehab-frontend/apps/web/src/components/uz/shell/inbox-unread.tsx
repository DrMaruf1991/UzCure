"use client";

/**
 * The doctor's unread inbox count, read once for the whole shell: the menu
 * badge on Inbox and the header bell state the same number from the same
 * response (GET /inbox/unread-count → { unread_count, unresolved_alert_count }).
 *
 * Every route mounts its own WorkspaceShell, so the last answer is kept at
 * module level for a short window: moving between pages reuses it instead of
 * refetching on every click, and the count still refreshes on a timer and
 * when the tab regains focus. A failed read leaves the count null — the badge
 * disappears rather than claiming "0 unread", which the server never said.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import { apiFetch } from "@/lib/api";

type Unread = { unread: number | null; unresolvedAlerts: number | null };
type UnreadContextValue = Unread & { refresh: () => void };

const FRESH_MS = 30_000;
const POLL_MS = 60_000;
let cached: { at: number; value: Unread } | null = null;

const UnreadContext = createContext<UnreadContextValue>({ unread: null, unresolvedAlerts: null, refresh: () => undefined });

const count = (value: unknown): number | null => (typeof value === "number" && Number.isFinite(value) && value >= 0 ? value : null);

export function InboxUnreadProvider({ enabled, children }: { enabled: boolean; children: ReactNode }) {
  const [value, setValue] = useState<Unread>(() => (enabled && cached ? cached.value : { unread: null, unresolvedAlerts: null }));
  const [nonce, setNonce] = useState(0);
  const refresh = useCallback(() => {
    cached = null;
    setNonce((n) => n + 1);
  }, []);

  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    const load = async (force: boolean) => {
      if (!force && cached && Date.now() - cached.at < FRESH_MS) {
        setValue(cached.value);
        return;
      }
      try {
        const response = await apiFetch("/inbox/unread-count", { signal: controller.signal });
        if (!response.ok) throw new Error(`inbox/unread-count ${response.status}`);
        const body = (await response.json()) as { unread_count?: unknown; unresolved_alert_count?: unknown };
        const next = { unread: count(body.unread_count), unresolvedAlerts: count(body.unresolved_alert_count) };
        cached = { at: Date.now(), value: next };
        setValue(next);
      } catch {
        if (controller.signal.aborted) return;
        cached = null;
        setValue({ unread: null, unresolvedAlerts: null });
      }
    };
    void load(false);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load(true);
    }, POLL_MS);
    const onFocus = () => void load(false);
    window.addEventListener("focus", onFocus);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      window.removeEventListener("focus", onFocus);
    };
  }, [enabled, nonce]);

  const context = useMemo<UnreadContextValue>(() => ({ ...(enabled ? value : { unread: null, unresolvedAlerts: null }), refresh }), [enabled, value, refresh]);
  return <UnreadContext.Provider value={context}>{children}</UnreadContext.Provider>;
}

export function useInboxUnread(): UnreadContextValue {
  return useContext(UnreadContext);
}
