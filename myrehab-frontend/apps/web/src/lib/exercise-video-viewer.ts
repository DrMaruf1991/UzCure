export type VideoSegment = { startSeconds: number; endSeconds?: number };

export function videoCanSeekTo(element: { seekable: TimeRanges }, time: number): boolean {
  for (let index = 0; index < element.seekable.length; index++) {
    const start = element.seekable.start(index);
    const end = element.seekable.end(index);
    if (end > start && time >= start && time <= end) return true;
  }
  return false;
}

export function validVideoSegment(segment: VideoSegment | undefined): VideoSegment | undefined {
  if (!segment || !Number.isFinite(segment.startSeconds) || segment.startSeconds < 0) return undefined;
  if (segment.endSeconds !== undefined && (!Number.isFinite(segment.endSeconds) || segment.endSeconds <= segment.startSeconds)) return undefined;
  return segment;
}

/** Preserve supplied media-fragment timing when an authenticated URL is played
 * from a blob. No range is inferred from exercise dose or duration. */
export function videoFragmentSegment(source: string): VideoSegment | undefined {
  const fragment = source.split('#')[1];
  if (!fragment) return undefined;
  const value = new URLSearchParams(fragment).get('t')?.replace(/^npt:/, '');
  if (!value) return undefined;
  const parts = value.split(',');
  if (parts.length > 2) return undefined;
  const seconds = (part: string): number => {
    if (/^\d+(?:\.\d+)?$/.test(part)) return Number(part);
    const clock = part.match(/^(\d+):([0-5]\d):([0-5]\d(?:\.\d+)?)$/);
    return clock ? Number(clock[1]) * 3600 + Number(clock[2]) * 60 + Number(clock[3]) : NaN;
  };
  return validVideoSegment({ startSeconds: seconds(parts[0]), ...(parts[1] ? { endSeconds: seconds(parts[1]) } : {}) });
}

/** Playback keeps the exact URL; displayed metadata omits access credentials. */
export function videoSourceLabel(source: string): string {
  try {
    const url = new URL(source, 'https://relative.invalid');
    url.username = '';
    url.password = '';
    for (const key of [...url.searchParams.keys()]) {
      if (/token|secret|password|signature|credential|authorization|api.?key|^key$|^sig$|^policy$|^x-amz-|^x-goog-/i.test(key)) url.searchParams.set(key, '…');
    }
    return source.startsWith('/') ? url.pathname + url.search + url.hash : url.toString();
  } catch { return ''; }
}

/** Restore the same document position even when the opener sits in a nested
 * workstation scroller. Focus itself must never scroll that prescription. */
export function rememberVideoFocus(opener: HTMLElement | null) {
  const positions: Array<{ element: HTMLElement; top: number; left: number }> = [];
  let element = opener;
  while (element) {
    positions.push({ element, top: element.scrollTop, left: element.scrollLeft });
    element = element.parentElement;
  }
  return (fallback?: HTMLElement | null) => {
    const target = opener?.isConnected ? opener : fallback;
    target?.focus({ preventScroll: true });
    positions.forEach(position => {
      if (position.element.isConnected) {
        position.element.scrollTop = position.top;
        position.element.scrollLeft = position.left;
      }
    });
  };
}
