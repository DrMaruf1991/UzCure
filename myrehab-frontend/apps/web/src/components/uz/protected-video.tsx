"use client";

/**
 * A protected plan demonstration in a patient or caregiver view.
 *
 * The demonstration lives at `/api/plans/jobs/{job}/media/{asset}/content`,
 * which resolves its clinic from X-Clinic-Slug; a bare `<video src>` sends the
 * session cookie and nothing else. On request this asks the API for a
 * short-lived playback handle (apiFetch: clinic selector and CSRF token
 * included) and the media element then streams it by HTTP range: playback
 * starts and seeks without downloading the whole file. A failed or expired
 * handle shows the failure and Try again asks for a fresh one.
 */
import { useEffect, useRef, useState } from "react";
import { PlayCircle } from "lucide-react";
import { Button } from "./primitives";
import { useLanguage } from "@/lib/i18n";
import { EXERCISE_VIDEO_VIEWER_COPY } from "@/lib/exercise-video-viewer-copy";
import { playbackHandle } from "@/lib/media-playback";
import { videoCanSeekTo, type VideoSegment } from '@/lib/exercise-video-viewer';

type Props = {
  /** The API path of the demonstration (lib/media-playback.ts managedMediaPath). */
  contentPath: string;
  /** Visible action text; the accessible name is this text followed by the exercise name. */
  action: string;
  name: string;
  className: string;
  poster?: string;
};

export function ProtectedVideo(props: Props) {
  // A changed demonstration/subject retires its handle, segment and in-flight
  // request before rendering the next label; cleanup aborts the old session.
  return <ProtectedVideoSession key={JSON.stringify([props.contentPath, props.name])} {...props} />;
}

function ProtectedVideoSession({ contentPath, action, name, className, poster }: Props) {
  const { lang } = useLanguage();
  const copy = EXERCISE_VIDEO_VIEWER_COPY[lang];
  const [source, setSource] = useState("");
  const [segment, setSegment] = useState<VideoSegment | undefined>();
  const [state, setState] = useState<"idle" | "loading" | "ready" | "failed">("idle");
  const request = useRef<AbortController | null>(null);
  const player = useRef<HTMLVideoElement>(null);
  useEffect(() => () => request.current?.abort(), []);
  /* The Watch control is replaced by the player: keep keyboard focus on it (WCAG 2.4.3). */
  useEffect(() => {
    if (state === "ready") player.current?.focus({ preventScroll: true });
  }, [state]);

  const open = async () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setSource("");
    setState("loading");
    try {
      const handle = await playbackHandle(contentPath, controller.signal);
      if (controller.signal.aborted) return;
      setSource(handle.source);
      setSegment(handle.segment);
      setState("ready");
    } catch {
      if (!controller.signal.aborted) setState("failed");
    }
  };

  const guardSegment = (element: HTMLVideoElement, restarting = false) => {
    if (!segment || element.seeking || element.readyState < 2) return;
    if (!videoCanSeekTo(element, segment.startSeconds)
      || (Number.isFinite(element.duration) && segment.startSeconds >= element.duration)) {
      element.pause(); setSource(''); setState('failed'); return;
    }
    if (element.currentTime < segment.startSeconds
      || (restarting && segment.endSeconds !== undefined && element.currentTime >= segment.endSeconds)) {
      element.currentTime = segment.startSeconds;
    } else if (segment.endSeconds !== undefined && element.currentTime >= segment.endSeconds) {
      element.pause();
      if (element.currentTime !== segment.endSeconds) {
        if (!videoCanSeekTo(element, segment.endSeconds)) { setSource(''); setState('failed'); return; }
        element.currentTime = segment.endSeconds;
      }
    }
  };

  if (state === "ready" && source) {
    return (
      <video
        aria-label={name ? `${action}: ${name}` : action}
        autoPlay
        className={className}
        controls
        data-protected-video-player=""
        onError={() => { setSource(""); setState("failed"); }}
        onLoadedData={event => guardSegment(event.currentTarget)}
        onSeeked={event => guardSegment(event.currentTarget)}
        onPlay={event => guardSegment(event.currentTarget, true)}
        onTimeUpdate={event => guardSegment(event.currentTarget)}
        playsInline
        poster={poster}
        ref={player}
        preload="metadata"
        src={source}
      />
    );
  }
  const visible = state === "failed" ? copy.retry : state === "loading" ? copy.loading : action;
  return (
    <span className="grid justify-items-start gap-1" data-protected-video="">
      {state === "failed" ? <span className="text-paragraph-sm text-danger" role="alert">{copy.playbackFailed}</span> : null}
      <Button aria-busy={state === "loading"} aria-label={name ? `${visible}: ${name}` : visible} disabled={state === "loading"} onClick={() => void open()} size="sm" variant="secondary">
        <PlayCircle aria-hidden="true" className="size-4" />
        {visible}
      </Button>
    </span>
  );
}
