/**
 * Whether a <video> element can play this address directly.
 *
 * A file address (.mp4 / .webm / .ogg) plays directly. A protected plan
 * demonstration (`/api/plans/jobs/{job}/media/{asset}/content`) never does:
 * that route needs the clinic selector a media element cannot send, so it is
 * played only through a session-bound playback handle (lib/media-playback.ts,
 * ProtectedVideo) and this returns false for it. Anything else (a hosted player
 * page) is linked out instead of embedded.
 *
 * Before this, both patient pages put the protected address straight into
 * `<video src>`, a header-less read the API refuses for any session whose
 * clinic is not the API host's own.
 */
import { managedMediaPath } from "@/lib/media-playback";

const FILE = /\.(mp4|webm|ogg)(?:$|[?#])/i;

export function isPlayableVideoSource(url: string): boolean {
  if (managedMediaPath(url)) return false;
  return FILE.test(url);
}
