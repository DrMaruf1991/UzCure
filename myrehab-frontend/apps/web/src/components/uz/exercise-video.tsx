"use client";

/**
 * The exercise's demonstration, in ONE of three states the registry declares
 * (entities.py media_state), each said in words before any control:
 *
 *   available     "Internal video available" — a play box, Replace, Remove
 *   not_required  "Video not required" — a complete state, never a gap
 *   unavailable   "No internal video available" — + Add video, or accept it
 *                 without one; a missing video never breaks the plan
 *
 * Attaching a demonstration: preview, then confirm (C8). The backend refuses a
 * whole-plan edit that introduces a video URL it has not previewed and
 * confirmed (application/media_binding.py validate_video_edits), so "type a
 * URL, watch it, save through /edit" failed for every doctor. The server
 * imports the address (POST …/media/preview); the doctor watches the server's
 * copy through a short-lived playback handle the media element streams by
 * HTTP range (lib/media-playback.ts); starting playback records the doctor's
 * explicit inspection (POST …/inspect), which no byte read can record; and
 * only then binds it to this revision (POST …/confirm). Removing a
 * demonstration is an ordinary edit that clears the URL (the validator accepts
 * an empty one), offered here as Remove.
 *
 * It sits in the video cell of the exercise table: one column of 40px
 * controls, the state said in words first (`plan-ex-vask` / `plan-ex-vgap` /
 * `plan-ex-vnone` are the hooks the specs read).
 */
import { useEffect, useRef, useState } from "react";
import { RiIcon } from "@/components/uz/align";
import { ConfirmDialog } from "@/components/uz/confirm-dialog";
import { Button } from "@/components/uz/primitives";
import { Input } from "@/components/uz/ui/field";
import { Tooltip } from "@/components/uz/ui/tooltip";
import { apiFetch } from "@/lib/api";
import { useLanguage } from "@/lib/i18n";
import type { MediaConfirmed, MediaPreview } from "@/lib/job-contract";
import type { ReviewExerciseMedia } from "@/lib/plan-review-contract";
import { ExerciseVideoViewer } from "@/components/uz/exercise-video-viewer";
import { ExerciseVideoCandidates } from "@/components/uz/exercise-video-candidates";
import { EMPTY_VIDEO_RIGHTS, PlanVideoRights, VIDEO_RIGHTS_COPY, type DoctorVideoRights } from "@/components/uz/plan-video-rights";
import { EXERCISE_VIDEO_VIEWER_COPY, EXERCISE_VIDEO_SEGMENT_ERROR, EXERCISE_VIDEO_INSPECT_HINT } from "@/lib/exercise-video-viewer-copy";
import { managedMediaPath, playbackHandle } from "@/lib/media-playback";
import { rememberVideoFocus, type VideoSegment } from "@/lib/exercise-video-viewer";
import { isManagedVideoCandidate, type ManagedVideoCandidate, type VideoCandidate } from '@/lib/video-candidates';
import { readMediaPreview } from '@/lib/media-preview';
import { MANAGED_VIDEO_COPY } from '@/lib/managed-video-copy';

export type ExerciseMediaScope = { jobId: string; patientId: number; revision: number; exercisePath: string; masterRevision?: string | null };

type Props = {
  review?: ReviewExerciseMedia;
  source: string;
  reviewCandidate?: string;
  videoSource?: string;
  mediaState: string;
  scope?: ExerciseMediaScope;
  onConfirmed?: (confirmed: MediaConfirmed) => void;
  /** Present while the plan can be edited: clear the demonstration through the whole-plan edit. */
  onRemove?: () => void;
  busy?: boolean;
  /** The exercise's name, for the confirmation that names what is removed. */
  exerciseName?: string;
  /** Optional explicit range from a caller that actually received segment metadata. */
  segment?: VideoSegment;
  /** "cell": the row's compact thumbnail that opens the large viewer (owner
      requirement 2026-10-11: compact by default, large on demand). "manager":
      the full add/replace/remove flow, drawn under the row on demand. */
  variant?: "cell" | "manager";
  /** The cell's status line under "Play demo" (library video, awaiting approval…). */
  statusLabel?: string;
  /** The manager opens straight into the doctor's URL entry ("+ Add video"). */
  startEditing?: boolean;
};

/* A cell control: 40px tall, and its label wraps inside the button rather
   than spilling out of a narrow column. */
const CELL_BUTTON = "h-auto min-h-10 max-w-full shrink justify-start py-2 text-left whitespace-normal";
/* A ghost control starts on the text edge of the cell, like the line above it. */
const CELL_GHOST = `${CELL_BUTTON} -ml-3`;

export function ExerciseVideo(props: Props) {
  const { review } = props;
  const authoritative = review ? {
    ...props,
    // A URL left in an old result is not proof of a binding in this revision.
    source: review.state === "bound" ? props.source : "",
    reviewCandidate: review.state === "awaiting_confirmation" ? review.candidate_url ?? undefined : undefined,
    mediaState: review.state,
  } : props;
  // A new patient, exercise, revision or source is a new session: every
  // preview state is dropped before the next document paints.
  return <ExerciseVideoSession key={JSON.stringify([authoritative.scope, authoritative.source, authoritative.reviewCandidate, authoritative.segment, review])} {...authoritative} />;
}

/** One line that names the state, before any control. */
function StateLine({ state, tone, icon, children }: { state: string; tone: "success" | "warning" | "neutral"; icon: string; children: string }) {
  return (
    <span
      className={`inline-flex items-start gap-1.5 text-paragraph-sm ${tone === "warning" ? "text-warning-soft-foreground" : "text-muted-foreground"}`}
      data-media-state={state}
      data-media-error={state === "failed" ? "" : undefined}
      role={state === "failed" ? "alert" : undefined}
    >
      <RiIcon className={`mt-px text-base ${tone === "success" ? "text-success" : tone === "warning" ? "text-warning" : "text-soft-foreground"}`} name={icon} />
      {children}
    </span>
  );
}

function ExerciseVideoSession({ source, reviewCandidate, videoSource, mediaState, scope, onConfirmed, onRemove, busy, exerciseName, review, segment, variant = "manager", statusLabel, startEditing: openEditing = false }: Props) {
  const { t, lang } = useLanguage();
  /* plan-review/1.2.0: a missing video is never a question (media rule 2);
     the server's record of an approval closed without one is only read. */
  const recordedAcceptance = Boolean(review?.accepted_without_video);
  const viewerCopy = EXERCISE_VIDEO_VIEWER_COPY[lang];
  const [editing, setEditing] = useState(openEditing && !source);
  const [draft, setDraft] = useState("");
  const [rights, setRights] = useState<DoctorVideoRights>(EMPTY_VIDEO_RIGHTS);
  const [preview, setPreview] = useState<MediaPreview | null>(null);
  const [selectedCandidate, setSelectedCandidate] = useState<ManagedVideoCandidate | null>(null);
  const [playback, setPlayback] = useState("");
  const [playbackSegment, setPlaybackSegment] = useState<VideoSegment | undefined>();
  const [decoded, setDecoded] = useState(false);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [confirmingRemove, setConfirmingRemove] = useState(false);
  /* The server's record that the doctor started this exact preview (POST …/inspect). */
  const [inspected, setInspected] = useState(false);
  const request = useRef<AbortController | null>(null);
  const inspection = useRef<AbortController | null>(null);
  const restoreFocus = useRef<((fallback?: HTMLElement | null) => void) | null>(null);
  const addressField = useRef<HTMLInputElement | null>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const wasEditing = useRef(false);
  const openViewer = () => {
    if (!playing) restoreFocus.current = rememberVideoFocus(document.activeElement instanceof HTMLElement ? document.activeElement : null);
    setPlaying(true);
  };
  const closeViewer = (returnFocus = true) => {
    request.current?.abort();
    setLoading(false);
    setPlaying(false);
    setPlayback("");
    setPlaybackSegment(undefined);
    if (!editing) setDecoded(false);
    // The native dialog closes in its effect; restore only afterwards, with
    // preventScroll and the exact saved ancestor positions.
    if (returnFocus) requestAnimationFrame(() => restoreFocus.current?.(addressField.current ?? opener.current));
  };
  /* FOCUS FOLLOWS THE EDIT (WCAG 2.4.3): the address field on open, the
     control that opened it on close, never <body>. */
  useEffect(() => {
    if (editing) {
      wasEditing.current = true;
      addressField.current?.focus({ preventScroll: true });
    } else if (wasEditing.current) {
      wasEditing.current = false;
      opener.current?.focus({ preventScroll: true });
    }
  }, [editing]);

  const clearPlayback = () => {
    inspection.current?.abort();
    setPlayback("");
    setPlaybackSegment(undefined);
    setDecoded(false);
    setPreview(null);
    setInspected(false);
  };
  useEffect(
    () => () => {
      request.current?.abort();
      inspection.current?.abort();
    },
    [],
  );
  const begin = () => {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setError("");
    return controller;
  };
  const end = (controller: AbortController) => {
    if (request.current === controller) setLoading(false);
  };
  /* A fresh handle every time: Retry after an expired handle or session asks again. */
  const loadPlayback = async (path: string, signal: AbortSignal) => {
    const handle = await playbackHandle(path, signal);
    if (!signal.aborted) { setPlayback(handle.source); setPlaybackSegment(handle.segment); }
  };
  /* What the server's refusal of a preview or a confirmation means, by its
     status (v2 media_service.MediaBindingError, through media_routes): 409 the
     plan or exercise changed, 410 the preview expired, 429 the plan's storage
     or import capacity is used, 404 the job or preview is gone, 403 current
     permission for the demonstration is unavailable (media_permissions.py,
     media_service.py), 422 the address could not be imported, 503 private
     demonstration storage is unavailable. Every refused preview used to read
     "This address could not be imported", so a doctor whose plan revision had
     moved kept trying other addresses, and LIVE on preview (0 licence grants)
     every 403 permission refusal told the doctor to supply a different MP4.
     Only a 422 is about the address; any status outside this contract, a
     network failure or a malformed answer uses the caller's neutral fallback. */
  const refusedBecause = (status: number | null, fallback: string): string =>
    status === 409
      ? t("planVideoPlanChanged", "The plan changed. Reload it and preview the demonstration on its current version.")
      : status === 410
        ? t("planVideoExpired", "This preview expired. Preview the demonstration again.")
        : status === 429
          ? t("planVideoCapacity", "This plan's demonstration storage or import capacity is in use. Finish or remove an existing preview, or continue without a video.")
          : status === 404
            ? t("planVideoGone", "This plan or preview is no longer available. Reload the saved plan.")
            : status === 403
              ? t("planVideoPermissionUnavailable", "Permission to use this demonstration is not currently available, so it was not previewed. You can continue without a video.")
              : status === 503
                ? t("planVideoStorageUnavailable", "Private demonstration storage is unavailable, so the demonstration was not previewed. Try again later or continue without a video.")
                : status === 422
                  ? t("planVideoImportFailed", "This address could not be imported. Use a direct HTTPS MP4 or WebM video up to 20 MB, or continue without a video.")
                  : fallback;
  /* THE ADDRESS IS CHECKED BEFORE IT LEAVES THE BROWSER (Astra A-09, 2026-10-16):
     "notaurl" and plain-http addresses were POSTed and each wrote a quarantined
     submission row server-side. The server contract (https only, DNS/TLS and
     container checks, exact exercise binding) is unchanged; the screen simply
     refuses what cannot be a web video address: not an https:// URL, no host
     with a dot, or credentials in the address. */
  const invalidSource = (value: string): boolean => {
    try {
      const url = new URL(value.trim());
      return url.protocol !== "https:" || !url.hostname.includes(".") || Boolean(url.username || url.password);
    } catch {
      return true;
    }
  };
  const importPreview = async (sourceUrl = draft, candidate: VideoCandidate | undefined = selectedCandidate ?? undefined) => {
    if (!scope) return;
    if (!(candidate && isManagedVideoCandidate(candidate)) && invalidSource(sourceUrl)) {
      setError(t("planVideoUrlInvalid", "Enter the complete https:// web address of a video file (MP4 or WebM)."));
      return;
    }
    openViewer();
    const controller = begin();
    clearPlayback();
    let refusedStatus: number | null = null;
    let quarantineMessage = "";
    try {
      const managed = candidate && isManagedVideoCandidate(candidate) ? candidate : undefined;
      const endpoint = managed ? managed.preview_endpoint : `/plans/jobs/${encodeURIComponent(scope.jobId)}/media/preview`;
      const response = await apiFetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({ exercise_path: scope.exercisePath, expected_patient_id: scope.patientId, expected_edit_count: scope.revision,
          ...(managed ? { expected_master_revision: scope.masterRevision ?? null } : { source_url: sourceUrl.trim(),
            ...(sourceUrl === draft && rights.licence_basis ? { attestation: rights } : {}) }) }),
      }, 40000);
      if (!response.ok) {
        refusedStatus = response.status;
        if (response.status === 422) {
          const refusal = await response.json().catch(() => null);
          const copy = VIDEO_RIGHTS_COPY[lang];
          quarantineMessage = refusal?.quarantine_reason === 'licence_not_attested' ? copy.licence
            : refusal?.quarantine_reason === 'embedding_not_permitted' ? copy.display
              : refusal?.quarantine_reason === 'source_not_permitted' ? copy.refused : "";
        }
        throw new Error("import");
      }
      const value = readMediaPreview(await response.json(), scope, managed);
      // The server's copy must be bound to exactly what this row asked for.
      if (!value) {
        throw new Error("binding");
      }
      if (!controller.signal.aborted) setPreview(value);
      await loadPlayback(value.preview_path, controller.signal);
    } catch {
      if (!controller.signal.aborted) setError(quarantineMessage || refusedBecause(refusedStatus, t("planVideoPreviewFailed", "The demonstration preview could not be completed. Try again or continue without a video.")));
    } finally {
      end(controller);
    }
  };
  /* The doctor started playing this exact preview: record the inspection the
     server requires before confirmation. Once per preview; decoding, preload
     or any byte read never records it. */
  const recordInspection = async () => {
    if (!scope || !preview || inspected || inspection.current) return;
    const controller = new AbortController();
    inspection.current = controller;
    let refusedStatus: number | null = null;
    try {
      const response = await apiFetch(`/plans/jobs/${encodeURIComponent(scope.jobId)}/media/${encodeURIComponent(preview.asset_id)}/inspect`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({ preview_token: preview.preview_token, exercise_path: scope.exercisePath, expected_patient_id: scope.patientId, expected_edit_count: scope.revision }),
      }, 15000);
      if (!response.ok) {
        refusedStatus = response.status;
        throw new Error("inspect");
      }
      const value = (await response.json()) as { asset_id?: unknown; exercise_path?: unknown; edit_count?: unknown; previewed_at?: unknown };
      if (value.asset_id !== preview.asset_id || value.exercise_path !== scope.exercisePath || value.edit_count !== scope.revision || typeof value.previewed_at !== "string") {
        throw new Error("binding");
      }
      if (!controller.signal.aborted) setInspected(true);
    } catch {
      if (!controller.signal.aborted) setError(refusedBecause(refusedStatus, t("planVideoConfirmFailed", "The demonstration could not be confirmed on this plan version. Reload the saved plan and preview again.")));
    } finally {
      if (inspection.current === controller) inspection.current = null;
    }
  };
  const confirm = async () => {
    if (!scope || !preview || !decoded || !inspected) return;
    const controller = begin();
    let refusedStatus: number | null = null;
    try {
      const response = await apiFetch(`/plans/jobs/${encodeURIComponent(scope.jobId)}/media/${encodeURIComponent(preview.asset_id)}/confirm`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({ preview_token: preview.preview_token, exercise_path: scope.exercisePath, expected_patient_id: scope.patientId, expected_edit_count: scope.revision }),
      }, 30000);
      if (!response.ok) {
        refusedStatus = response.status;
        throw new Error("confirm");
      }
      const confirmed = (await response.json()) as MediaConfirmed;
      setEditing(false);
      setDraft("");
      clearPlayback();
      onConfirmed?.(confirmed);
    } catch {
      if (!controller.signal.aborted) setError(refusedBecause(refusedStatus, t("planVideoConfirmFailed", "The demonstration could not be confirmed on this plan version. Reload the saved plan and preview again.")));
    } finally {
      end(controller);
    }
  };
  const playStored = async () => {
    setError("");
    clearPlayback();
    openViewer();
    const path = managedMediaPath(source);
    if (!path) {
      setPlayback(source);
      return;
    }
    const controller = begin();
    try {
      await loadPlayback(path, controller.signal);
    } catch {
      if (!controller.signal.aborted) setError(t("planVideoLoadFailed", "The saved demonstration could not be opened. Try again."));
    } finally {
      end(controller);
    }
  };
  const reopenPreview = async () => {
    if (!preview) { await importPreview(); return; }
    openViewer();
    const controller = begin();
    setDecoded(false);
    try { await loadPlayback(preview.preview_path, controller.signal); }
    catch { if (!controller.signal.aborted) setError(t("planVideoLoadFailed")); }
    finally { end(controller); }
  };
  const startEditing = () => {
    setDraft("");
    setSelectedCandidate(null);
    setRights(EMPTY_VIDEO_RIGHTS);
    clearPlayback();
    setEditing(true);
    setPlaying(false);
  };

  const previewInternal = () => {
    if (!reviewCandidate || !scope) return;
    setDraft(reviewCandidate);
    setEditing(true);
    setPlaying(false);
    void importPreview(reviewCandidate);
  };

  const disabled = busy || loading;
  const candidateLookup = scope && !source ? <ExerciseVideoCandidates scope={scope} disabled={disabled} onPreview={(candidate) => {
    const url = isManagedVideoCandidate(candidate) ? '' : candidate.source_url;
    setSelectedCandidate(isManagedVideoCandidate(candidate) ? candidate : null);
    setDraft(url); setEditing(true); setPlaying(false); void importPreview(url, candidate);
  }} /> : null;
  /* ONE UNIVERSAL VIEWER, mounted only while it is open: a closed viewer's
     controls were mounted in every video cell (UI-R4). */
  const viewer = playing ? (
    <ExerciseVideoViewer open={playing} source={playback} sourceUrl={editing ? draft : source} exerciseName={exerciseName}
      provenance={videoSource === "doctor_confirmed" || videoSource === "registry" ? videoSource : undefined} status={statusLabel}
      preview={editing} segment={playbackSegment ?? (editing && preview?.segment ? { startSeconds: preview.segment.start_seconds, endSeconds: preview.segment.end_seconds } : segment)} loading={loading} error={error} decoded={decoded}
      onClose={closeViewer} onRetry={() => { if (editing) void reopenPreview(); else void playStored(); }}
      onReplace={scope && source && !editing && !busy && variant === "manager" ? () => { closeViewer(false); startEditing(); } : undefined}
      onDecoded={setDecoded} onPlaybackStarted={editing && preview && !inspected ? () => void recordInspection() : undefined} onPlaybackError={(reason) => { setDecoded(false); setError(reason === "segment_unavailable" ? EXERCISE_VIDEO_SEGMENT_ERROR[lang] : editing ? t("planExVideoUnplayable") : t("planVideoLoadFailed")); }} />
  ) : null;
  if (variant === "cell" && source) {
    /* COMPACT BY DEFAULT, LARGE ON DEMAND: a small tile that opens the viewer. */
    return (
      <span className="inline-flex min-w-0" data-exercise-media="" data-media-cell="" data-media-contract-state={review?.state}>
        <button
          aria-label={`${t("planWatchVideo", "Watch demonstration")}: ${exerciseName ?? ""}`}
          className="inline-flex min-h-9 min-w-0 items-center gap-2 rounded-[10px] py-0 pr-2 pl-1 text-left text-label-xs leading-tight text-primary outline-none hover:bg-weak focus-visible:shadow-focus-primary disabled:cursor-not-allowed disabled:opacity-60"
          data-media-watch=""
          disabled={disabled}
          onClick={() => void playStored()}
          type="button"
        >
          <span aria-hidden="true" className="grid h-8 w-[3.25rem] shrink-0 place-content-center rounded-md bg-[color-mix(in_oklab,var(--color-foreground)_82%,var(--color-primary))] text-white">
            <RiIcon className="text-lg" name="play-fill" />
          </span>
          <span className="grid min-w-0">
            <span>{t("planWatchVideo", "Watch demonstration")}</span>
            {statusLabel ? <span className="truncate text-paragraph-xs font-normal text-muted-foreground" data-media-status="">{statusLabel}</span> : null}
          </span>
        </button>
        {error ? <span className="sr-only" role="alert">{error}</span> : null}
        {viewer}
      </span>
    );
  }
  if (review?.state === "bound" && !source && !editing) {
    // The binding state is retained, but there is no playable URL in result.
    // Do not substitute the candidate or invent a fallback demonstration.
    return (
      <span className="grid gap-1" data-exercise-media="" data-media-contract-state="bound">
        <StateLine icon="error-warning-line" state="bound" tone="warning">{t("planVideoLoadFailed")}</StateLine>
        {scope ? <Button className={CELL_BUTTON} disabled={disabled} onClick={startEditing} size="sm" variant="ghost">{t("planVideoReplace")}</Button> : null}
      </span>
    );
  }
  if (!source && mediaState === "not_required" && !editing) {
    // A complete state, said so: the registry declares this movement needs no demonstration.
    return (
      <StateLine icon="checkbox-circle-fill" state="not_required" tone="success">
        {t("planMediaStateNotRequired", "Video not required")}
      </StateLine>
    );
  }
  return (
    <div aria-busy={loading} className={`${editing ? "" : "plan-ex-vask "}grid min-w-0 content-start justify-items-start gap-2`} data-exercise-media="" data-media-contract-state={review?.state} data-media-editing={editing ? "" : undefined}>
      {editing ? (
        <>
          {!selectedCandidate ? candidateLookup : null}
          {selectedCandidate ? <span data-media-managed-selection="" className="text-paragraph-sm">{MANAGED_VIDEO_COPY[lang].review}</span> : <><Input
            aria-label={t("planExAddVideo", "Add video")}
            className="plan-ex-videoinput" data-media-url-input=""
            disabled={disabled}
            ref={addressField}
            onChange={(event) => { setDraft(event.target.value); setRights(EMPTY_VIDEO_RIGHTS); clearPlayback(); setError(""); }}
            placeholder="https://…"
            type="url"
            value={draft}
          />
          <span className="plan-ex-vgap text-paragraph-xs text-muted-foreground">{t("planVideoSupportedTypes", "Direct HTTPS MP4 or WebM · up to 20 MB")}</span>
          <PlanVideoRights value={rights} disabled={disabled} onChange={value => { setRights(value); clearPlayback(); setError(""); }} /></>}
          {preview && decoded && !inspected && !error ? <span className="text-paragraph-xs text-muted-foreground" data-media-inspect-hint="" role="status">{EXERCISE_VIDEO_INSPECT_HINT[lang]}</span> : null}
          {preview ? <Button data-media-expand="" ref={selectedCandidate ? opener : undefined} className={CELL_BUTTON} disabled={disabled} onClick={() => void reopenPreview()} size="sm" variant="secondary">{viewerCopy.expand}</Button> : null}
          <span className="flex flex-wrap gap-2" data-media-actions="">
            <Button className={CELL_BUTTON} disabled={disabled || (!selectedCandidate && !draft.trim())} onClick={() => void importPreview()} size="sm" variant="secondary">{t("planExPreviewVideo", "Preview")}</Button>
            <Button className={CELL_BUTTON} disabled={disabled || !preview || !decoded || !inspected} onClick={() => void confirm()} size="sm" variant="primary">{t("planExConfirmVideo", "Use this demonstration")}</Button>
            <Button className={CELL_BUTTON} disabled={disabled} onClick={() => { clearPlayback(); setSelectedCandidate(null); setEditing(false); setError(""); }} size="sm" variant="ghost">{t("planExVideoCancel", "Cancel")}</Button>
          </span>
        </>
      ) : (
        <>
          {source ? (
            <>
              <StateLine icon={error ? "error-warning-line" : "checkbox-circle-fill"} state={error ? "failed" : review?.state ?? "available"} tone={error ? "warning" : "success"}>
                {error ? t("planVideoLoadFailed") : review ? t("planMediaStateAvailable") : videoSource === "doctor_confirmed" || managedMediaPath(source)
                  ? t("planDoctorVideoReady", "Doctor-added video")
                  : t("planRegistryVideoReady", "Internal video available")}
              </StateLine>
              <span className="flex w-full min-w-0 flex-wrap items-start gap-1">
                  {/* Keep the prescription compact; playback opens the large viewer. */}
                  <button
                    aria-label={t("planWatchVideo", "Watch demonstration")}
                    className="inline-flex min-h-10 items-center gap-1.5 rounded-[10px] px-1 text-label-sm text-primary outline-none hover:bg-weak focus-visible:shadow-focus-primary disabled:cursor-not-allowed disabled:opacity-60"
                    data-media-watch=""
                    disabled={disabled}
                    onClick={() => void playStored()}
                    type="button"
                  >
                    <RiIcon className="text-xl" name="play-circle-fill" />
                    {t("planWatchVideo", "Watch demonstration")}
                  </button>
              </span>
              {scope || onRemove ? (
                <span className="flex flex-wrap items-center gap-1" data-media-actions="">
                  {scope ? (
                    <Tooltip content={t("planVideoReplace", "Preview or replace video")}>
                      <Button aria-label={t("planVideoReplace", "Preview or replace video")} className="size-10" data-media-replace="" disabled={disabled} onClick={startEditing} ref={opener} size="icon" variant="ghost">
                        <RiIcon className="text-lg" name="refresh-line" />
                      </Button>
                    </Tooltip>
                  ) : null}
                  {onRemove ? (
                    <Tooltip content={t("planVideoRemove", "Remove video")}>
                      <Button aria-label={t("planVideoRemove", "Remove video")} className="size-10 text-danger hover:text-danger" data-media-remove="" disabled={disabled} onClick={() => setConfirmingRemove(true)} size="icon" variant="ghost">
                        <RiIcon className="text-lg" name="delete-bin-line" />
                      </Button>
                    </Tooltip>
                  ) : null}
                </span>
              ) : null}
              {onRemove ? (
                <ConfirmDialog
                  body={t("planVideoRemoveBody", "The demonstration will be detached from “{name}” in this draft. The exercise stays in the plan; the change is recorded in its history.").replace("{name}", exerciseName ?? "")}
                  busy={Boolean(busy)}
                  confirmLabel={t("planVideoRemove", "Remove video")}
                  onCancel={() => setConfirmingRemove(false)}
                  onConfirm={() => {
                    setConfirmingRemove(false);
                    onRemove();
                  }}
                  open={confirmingRemove}
                  title={t("planVideoRemoveTitle", "Remove this demonstration?")}
                  tone="danger"
                />
              ) : null}
            </>
          ) : (
            <span className="plan-ex-vgap contents">
              {recordedAcceptance ? (
                <StateLine icon="checkbox-circle-fill" state="accepted" tone="neutral">
                  {t("planMediaAcceptedWithout", "Accepted without a video")}
                </StateLine>
              ) : (
                <StateLine icon="error-warning-line" state={review?.state ?? (reviewCandidate ? "pending_review" : "unavailable")} tone="warning">
                  {(review ? review.state === "awaiting_confirmation" : reviewCandidate)
                    ? t("planVideoCandidateReview")
                    /* A reviewed library video exists but its delivery is not enabled (engine
                       delivery_reason): never "no internal video" (staging 2026-10-10). */
                    : review?.state === "unavailable" && review.delivery_reason
                      ? t("planVideoApprovedNotDelivered")
                      : t("planNoInternalVideo")}
                </StateLine>
              )}
            </span>
          )}
          {scope && !source && reviewCandidate ? (
            <Button className={CELL_GHOST} data-media-review-internal="" disabled={disabled} onClick={previewInternal} ref={opener} size="sm" variant="ghost">
              <RiIcon className="text-xl" name="play-circle-fill" />
              {t("planWatchVideo", "Watch demonstration")}
            </Button>
          ) : null}
          {/* The shared library's reviewed associations, asked for only when
              the doctor asks (no automatic search; nothing is attached). */}
          {candidateLookup}
          {scope && !source ? (
            <Button className={CELL_GHOST} data-media-add="" disabled={disabled} onClick={startEditing} ref={reviewCandidate ? undefined : opener} size="sm" variant="ghost">
              <RiIcon className="text-base" name="add-line" />
              {t("planExAddVideo", "Add video")}
            </Button>
          ) : null}
        </>
      )}
      {error && (editing || !source) ? <span className="text-paragraph-xs text-danger" data-media-error="" role="alert">{error}</span> : null}
      {viewer}
    </div>
  );
}
