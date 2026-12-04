/**
 * Protected plan media reaches the browser's media element as HTTP ranges.
 *
 * A confirmed or previewed demonstration lives at
 * `/api/plans/jobs/{job}/media/{asset}/content`. That route resolves its clinic
 * from X-Clinic-Slug, and a `<video src>` request carries the session cookie
 * and nothing else, so the viewer used to download the whole object through
 * apiFetch and play a blob: no Range request, no seeking before the complete
 * download, and a 35 s abort on a slow connection.
 *
 * The API issues a short-lived playback handle (POST …/playback, through
 * apiFetch: clinic selector and CSRF token included). The media element then
 * streams `/api/plans/media/playback/{handle}` with ordinary Range requests;
 * the server re-authorizes the same session on every request. A handle is a
 * selector, never a credential: this client never stores, logs or shows it (it
 * does appear in server and edge access logs, where it grants nothing without
 * the same live session cookie and expires within minutes), and an
 * expired one is replaced by asking again (the viewer's Retry).
 */
import { apiFetch, apiUrl } from "@/lib/api";
import type { VideoSegment } from './exercise-video-viewer';

const MANAGED = /\/api\/plans\/jobs\/[A-Za-z0-9-]{1,64}\/media\/[A-Za-z0-9-]{1,64}\/content$/;
const PLAYBACK = /^\/plans\/media\/playback\/[A-Za-z0-9_-]{120,1024}={0,2}$/;

/** The API path (without `/api`) of a protected demonstration, or null for a URL that plays directly.
 * Identified by its path: a client-side `#t=` segment fragment or a query never
 * turns a protected address into a direct, header-less `<video src>`. */
export function managedMediaPath(source: string): string | null {
  try {
    const url = new URL(source, typeof window === "undefined" ? "https://origin.invalid" : window.location.origin);
    if (url.username || url.password) return null;
    const match = url.pathname.match(MANAGED)?.[0];
    return match ? match.slice(4) : null;
  } catch {
    return null;
  }
}

export class PlaybackRefused extends Error {
  constructor(readonly status: number | null) {
    super("playback");
  }
}

/** A media-element URL for one protected demonstration, issued for this session now. */
export async function playbackHandle(contentPath: string, signal?: AbortSignal): Promise<{ source: string; segment?: VideoSegment }> {
  if (!/^\/plans\/jobs\/[A-Za-z0-9-]{1,64}\/media\/[A-Za-z0-9-]{1,64}\/content$/.test(contentPath)) throw new PlaybackRefused(null);
  const response = await apiFetch(contentPath.replace(/\/content$/, "/playback"), { method: "POST", signal }, 15000);
  if (!response.ok) throw new PlaybackRefused(response.status);
  const value = (await response.json()) as { playback_path?: unknown; segment?: unknown };
  if (typeof value.playback_path !== "string" || !PLAYBACK.test(value.playback_path)) throw new PlaybackRefused(null);
  let segment: VideoSegment | undefined;
  if (value.segment !== undefined && value.segment !== null) {
    if (typeof value.segment !== 'object' || Array.isArray(value.segment)) throw new PlaybackRefused(null);
    const supplied = value.segment as Record<string, unknown>;
    if (typeof supplied.start_seconds !== 'number' || !Number.isFinite(supplied.start_seconds) || supplied.start_seconds < 0
      || typeof supplied.end_seconds !== 'number' || !Number.isFinite(supplied.end_seconds) || supplied.end_seconds <= supplied.start_seconds) throw new PlaybackRefused(null);
    segment = { startSeconds: supplied.start_seconds, endSeconds: supplied.end_seconds };
  }
  return { source: apiUrl(value.playback_path), ...(segment ? { segment } : {}) };
}

export async function playbackUrl(contentPath: string, signal?: AbortSignal): Promise<string> {
  return (await playbackHandle(contentPath, signal)).source;
}
