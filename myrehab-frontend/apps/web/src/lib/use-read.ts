"use client";

/**
 * One GET, keyed by the request that asked for it — the read every
 * workspace panel is built on.
 *
 *   - "loading" is derived (`null` until the answer for THIS request lands),
 *     never assigned, so a retry or refresh simply changes `request`;
 *   - the effect aborts on cleanup, so a superseded request (a retry, a
 *     refresh, leaving the page, React's development double-mount) is
 *     cancelled rather than left running against the server;
 *   - apiFetch's own 12 s timeout is a FAILURE the panel must state — only
 *     this effect's cleanup is silent. Swallowing every AbortError (the old
 *     pattern) left a timed-out panel loading forever;
 *   - 401/403 is `unavailable`: the server's expected answer for a session the
 *     read does not apply to. It is neither a failure nor an empty result, and
 *     a figure behind it renders "—", never 0.
 *
 * Independent panels use independent reads, so one slow endpoint never
 * blanks the rest of the page.
 */
import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";

export type Read<T> = { request: string; state: "ready" | "unavailable" | "failed"; value: T | null; at: number };

export function useRead<T>(request: string, enabled: boolean, path: string, parse: (body: unknown) => T): Read<T> | null {
  const [read, setRead] = useState<Read<T> | null>(null);
  useEffect(() => {
    if (!enabled) return;
    const controller = new AbortController();
    (async () => {
      const response = await apiFetch(path, { signal: controller.signal });
      if (response.status === 401 || response.status === 403) {
        setRead({ request, state: "unavailable", value: null, at: Date.now() });
        return;
      }
      if (!response.ok) throw new Error(`${path} ${response.status}`);
      setRead({ request, state: "ready", value: parse(await response.json()), at: Date.now() });
    })().catch(() => {
      if (controller.signal.aborted) return;
      setRead({ request, state: "failed", value: null, at: Date.now() });
    });
    return () => controller.abort();
  }, [request, enabled, path, parse]);
  return read && read.request === request ? read : null;
}
