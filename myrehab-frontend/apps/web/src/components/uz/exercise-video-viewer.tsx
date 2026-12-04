"use client";

import { useEffect, useId, useRef, useState } from 'react';
import { Button } from './primitives';
import { useLanguage } from '@/lib/i18n';
import { EXERCISE_VIDEO_VIEWER_COPY, EXERCISE_VIDEO_REPLACE_COPY } from '@/lib/exercise-video-viewer-copy';
import { validVideoSegment, videoFragmentSegment, videoSourceLabel, videoCanSeekTo, type VideoSegment } from '@/lib/exercise-video-viewer';

type Props = {
  open: boolean; source: string; sourceUrl: string; exerciseName?: string;
  provenance?: 'doctor_confirmed' | 'registry'; preview?: boolean;
  /** The exercise's media status as the plan states it (library video, awaiting approval…). */
  status?: string;
  segment?: VideoSegment; loading: boolean; error: string; decoded: boolean;
  onClose: () => void; onRetry: () => void;
  /** Supplied only where the existing media editor is authorized. */
  onReplace?: () => void;
  onDecoded: (playable: boolean) => void; onPlaybackError: (reason?: 'segment_unavailable') => void;
  /** The viewer's user started playback (custom or native control). The caller
   * records a preview's inspection from this; decoding or preload never calls it. */
  onPlaybackStarted?: () => void;
};

/** Read-only playback surface. The caller owns authenticated bytes and preview
 * binding. Closing or playing this viewer never confirms a clinical decision. */
export function ExerciseVideoViewer({ open, source, sourceUrl, exerciseName, provenance, preview, segment, loading, error, decoded, onClose, onRetry, onDecoded, onPlaybackError, onReplace, onPlaybackStarted, status }: Props) {
  const { lang } = useLanguage();
  const copy = EXERCISE_VIDEO_VIEWER_COPY[lang];
  const id = useId();
  const dialog = useRef<HTMLDialogElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const video = useRef<HTMLVideoElement>(null);
  const segmentFailed = useRef(false);
  const [playing, setPlaying] = useState(false);
  const [controlError, setControlError] = useState('');
  const range = validVideoSegment(segment) ?? videoFragmentSegment(sourceUrl);
  useEffect(() => {
    const surface = dialog.current;
    if (!surface) return;
    if (!open) { if (surface.open) surface.close(); return; }
    if (!surface.open) surface.showModal();
    closeButton.current?.focus({ preventScroll: true });
    /* The native modal dialog makes the page inert; the dialog contains its
       own overscroll. The document's overflow is never touched: on layouts
       where the document itself scrolls, hiding it reflowed the page and
       moved the doctor's place (owner requirement: no reflow, exact scroll). */
    return () => { if (surface.open) surface.close(); };
  }, [open]);
  useEffect(() => {
    if (!open) video.current?.pause();
  }, [open]);
  const close = () => { video.current?.pause(); if (dialog.current?.open) dialog.current.close(); onClose(); };
  const failSegment = (element: HTMLVideoElement) => {
    element.pause();
    if (segmentFailed.current) return;
    segmentFailed.current = true;
    onPlaybackError('segment_unavailable');
  };
  const canPlaySegment = (element: HTMLVideoElement): boolean => {
    if (segmentFailed.current) { element.pause(); return false; }
    if (range && !videoCanSeekTo(element, range.startSeconds)) { failSegment(element); return false; }
    return true;
  };
  const checkPlaybackReadiness = (element: HTMLVideoElement) => {
    // Seek ranges can change after loadeddata. A one-time decode result must
    // not keep a segmented source playable after that capability disappears.
    if (segmentFailed.current || element.seeking || element.readyState < 2) return;
    if (!canPlaySegment(element)) return;
    if (range) {
      if (element.currentTime < range.startSeconds) element.currentTime = range.startSeconds;
    }
    onDecoded(element.videoWidth > 0);
  };
  const toggle = async () => {
    const element = video.current;
    if (!element) return;
    setControlError('');
    if (!element.paused) { element.pause(); return; }
    if (!canPlaySegment(element)) return;
    if (range && (element.currentTime < range.startSeconds || (range.endSeconds !== undefined && element.currentTime >= range.endSeconds))) {
      if (!videoCanSeekTo(element, range.startSeconds)) { failSegment(element); return; }
      element.currentTime = range.startSeconds;
    }
    try { await element.play(); } catch { setControlError(copy.playbackFailed); }
  };
  const fullscreen = async () => {
    try {
      if (!video.current?.requestFullscreen) throw new Error('unavailable');
      await video.current.requestFullscreen();
      setControlError('');
    } catch { setControlError(copy.fullscreenFailed); }
  };
  const wrapFocus = (edge: 'first' | 'last') => {
    const controls = [...(dialog.current?.querySelectorAll<HTMLElement>('button:not([disabled]), input:not([disabled]), a[href], summary, video[controls], [tabindex="0"]:not([data-media-focus-guard])') ?? [])]
      .filter(element => element.getClientRects().length > 0);
    const target = edge === 'first' ? controls[0] : controls.at(-1);
    target?.focus({ preventScroll: true });
  };
  return (
    <dialog ref={dialog} data-media-viewer="" aria-labelledby={`${id}-title`} aria-describedby={`${id}-description`}
      className="uz-modal m-auto h-[calc(100dvh-2rem)] max-h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] max-w-[min(100vw-2rem,110rem)] flex-col overflow-hidden overscroll-contain rounded-xl border-0 bg-surface-1 p-0 text-foreground shadow-regular-md open:flex"
      onCancel={event => { event.preventDefault(); close(); }} onClick={event => { if (event.target === event.currentTarget) close(); }}>
      {/* Guard the browser-chrome boundary without intercepting keyboard
          navigation between the native video's own controls. */}
      <span aria-hidden="true" tabIndex={0} className="sr-only" data-media-focus-guard="start" onFocus={() => wrapFocus('last')} />
      {/* Exercise name | provenance and status | Replace (where authorized) | Full screen | Close */}
      <header className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-2 border-b border-line px-5 py-3" data-media-viewer-head="">
        <div className="grid min-w-0 flex-1 gap-0.5">
          <h2 id={`${id}-title`} className="m-0 text-label-md [overflow-wrap:anywhere]">{exerciseName || copy.title}</h2>
          <p id={`${id}-description`} className="m-0 text-paragraph-xs text-muted-foreground" data-media-viewer-status="">{[preview ? copy.preview : provenance === 'doctor_confirmed' ? copy.doctor : provenance === 'registry' ? copy.registry : copy.stored, status].filter(Boolean).join(' · ')}</p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {onReplace ? <Button data-media-viewer-replace="" onClick={() => { video.current?.pause(); if (dialog.current?.open) dialog.current.close(); onReplace(); }} className="min-h-10" variant="secondary">{EXERCISE_VIDEO_REPLACE_COPY[lang]}</Button> : null}
          <Button data-media-fullscreen="" disabled={!source || Boolean(error)} onClick={() => void fullscreen()} className="min-h-10" variant="secondary">{copy.fullscreen}</Button>
          <Button ref={closeButton} data-media-close="" data-media-viewer-close="" onClick={close} className="min-h-10" variant="secondary">{copy.close}</Button>
        </div>
      </header>
      <div className="flex min-h-0 flex-1 flex-col gap-2 overflow-y-auto p-3" data-dialog-body="">
      <div className="relative min-h-0 flex-1 overflow-hidden rounded-lg bg-black" data-media-viewport="" aria-busy={loading || Boolean(source && !decoded && !error)}>
        {open && source && !error ? <video ref={video} key={source} src={source} controls playsInline preload="auto" aria-label={exerciseName || copy.title}
          data-media-viewer-player="" data-media-frame="" className="absolute inset-0 h-full w-full object-contain"
          onLoadedMetadata={event => {
            segmentFailed.current = false;
            const element = event.currentTarget;
            if (range) {
              if (Number.isFinite(element.duration) && range.startSeconds >= element.duration) { failSegment(element); return; }
            }
          }}
          onLoadedData={event => checkPlaybackReadiness(event.currentTarget)}
          onProgress={event => checkPlaybackReadiness(event.currentTarget)}
          onCanPlayThrough={event => checkPlaybackReadiness(event.currentTarget)}
          onSeeked={event => checkPlaybackReadiness(event.currentTarget)}
          onPlay={event => { if (canPlaySegment(event.currentTarget)) { setPlaying(true); onPlaybackStarted?.(); } }} onPause={() => setPlaying(false)} onEnded={() => setPlaying(false)}
          onError={() => onPlaybackError()}
          onTimeUpdate={event => {
            if (!range || segmentFailed.current) return;
            const element = event.currentTarget;
            if (element.seeking) return;
            if (!canPlaySegment(element)) return;
            if (element.currentTime < range.startSeconds) {
              if (!videoCanSeekTo(element, range.startSeconds)) { failSegment(element); return; }
              element.currentTime = range.startSeconds;
            }
            if (range.endSeconds !== undefined && element.currentTime >= range.endSeconds) {
              element.pause();
              if (element.currentTime !== range.endSeconds) {
                if (!videoCanSeekTo(element, range.endSeconds)) { failSegment(element); return; }
                element.currentTime = range.endSeconds;
              }
            }
          }} /> : null}
        {loading || Boolean(source && !decoded && !error) ? <p className="absolute inset-0 m-0 grid place-items-center bg-black/80 p-4 text-center text-white" role="status">{copy.loading}</p> : null}
        {error ? <div className="absolute inset-0 grid place-content-center justify-items-center gap-4 p-6 text-center text-white"><p role="alert" data-media-error="">{error}</p><Button data-media-viewer-retry="" onClick={() => {
          // Retry removes its own error panel. Transfer focus to a persistent
          // control first so it cannot fall onto the inert page during loading.
          closeButton.current?.focus({ preventScroll: true });
          onRetry();
        }} className="min-h-11" variant="secondary">{copy.retry}</Button></div> : null}
      </div>
      {controlError ? <p className="m-0 text-paragraph-sm text-danger" role="alert">{controlError}</p> : null}
      <details className="shrink-0 text-paragraph-xs text-muted-foreground" data-media-viewer-source=""><summary className="cursor-pointer py-1">{copy.source}{range ? ` · ${copy.segment}: ${range.startSeconds}${range.endSeconds !== undefined ? `–${range.endSeconds}` : ''} s` : ''}</summary><p className="m-0 break-all py-1">{videoSourceLabel(sourceUrl)}</p></details>
      </div>
      <div className="flex shrink-0 flex-wrap items-center justify-center gap-3 border-t border-line px-5 py-3" data-dialog-footer="">
        <Button data-media-play="" data-media-viewer-play="" disabled={!source || loading || Boolean(error) || !decoded} onClick={() => void toggle()} className="min-h-12 min-w-40 text-label-md" variant="primary">{playing ? copy.pause : copy.play}</Button>
      </div>
      <span aria-hidden="true" tabIndex={0} className="sr-only" data-media-focus-guard="end" onFocus={() => wrapFocus('first')} />
    </dialog>
  );
}
