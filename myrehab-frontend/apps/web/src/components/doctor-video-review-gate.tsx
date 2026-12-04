"use client";

/**
 * Registry video content review — the reviewer's screen (/dashboard/video-review).
 *
 * A registry video binds to a patient's plan only when a verified Doctor has
 * recorded that this exact file demonstrates this exact exercise text (backend
 * app/core/registry_media_authority.py). Before this screen nothing could
 * record that, so no registry video could ever bind (audit D-17). Here the
 * Doctor watches each video beside the exercise's own name and instructions —
 * in the reader's language first, the other three one click away — and
 * approves it, or rejects it with a reason.
 *
 * Nothing is approved for the Doctor. Approve stays disabled until this
 * video's playback has started on this screen; a rejection needs a reason; and
 * the request carries only the verdict and the revision the Doctor was shown
 * (src/lib/video-review.ts), so a decision about a file or text that changed in
 * the meantime is refused by the server and the current version is shown.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { CheckCircle2, ChevronLeft, ChevronRight, ExternalLink, Film, ShieldOff, XCircle } from "lucide-react";
import { apiErrorCode, apiFetch } from "@/lib/api";
import { fill, LANGUAGES, useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { useSession } from "@/components/uz/session";
import { Badge, Button } from "@/components/uz/primitives";
import { ErrorState, LoadingState, SignedOutState, StateCard } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { Label, SearchInput, Select, Textarea, type SelectOption } from "@/components/uz/ui/field";
import { StatCard, StatStrip, Toolbar } from "@/components/uz/ui/layout";
import {
  QUEUE_FILTERS,
  changedItem,
  contentByLanguage,
  decisionBody,
  decisionFailure,
  decisionPath,
  indexAfterDecision,
  initialQuery,
  itemName,
  pageRange,
  position,
  progress,
  queuePath,
  shortHash,
  shortcutFor,
  step,
  withFilter,
  type DecisionKind,
  type QueueFilter,
  type QueueQuery,
  type ReviewItem,
  type ReviewQueuePage,
  type ReviewState,
} from "@/lib/video-review";

type LoadState = "loading" | "ready" | "forbidden" | "signed-out" | "error";
type Intent = { kind: "first" } | { kind: "last" } | { kind: "keep" } | { kind: "exercise"; id: string } | { kind: "after-decision"; id: string; index: number };
type Message = { tone: "success" | "warning" | "error"; text: string };

const ALL = "__all__";
const STATE_TONE: Record<ReviewState, "neutral" | "warning" | "outline" | "success" | "danger"> = {
  pending: "neutral",
  stale: "warning",
  hash_missing: "outline",
  approved: "success",
  rejected: "danger",
};

function isEditable(target: EventTarget | null): boolean {
  const element = target instanceof HTMLElement ? target : null;
  return Boolean(element?.closest('input, textarea, select, [contenteditable="true"], [role="listbox"], [role="combobox"], [role="option"], [role="menu"]'));
}

export function DoctorVideoReviewGate() {
  const { lang, t } = useLanguage();
  const session = useSession();
  const [query, setQuery] = useState<QueueQuery>(initialQuery);
  const [searchDraft, setSearchDraft] = useState("");
  const [reload, setReload] = useState(0);
  const [page, setPage] = useState<ReviewQueuePage | null>(null);
  const [load, setLoad] = useState<LoadState>("loading");
  const [index, setIndex] = useState(0);
  const intent = useRef<Intent>({ kind: "first" });
  /* Keyed by `${exercise_id}:${revision}`, so moving to another video, or the
     same video changing, starts again from "not played" with no reset effect. */
  const [played, setPlayed] = useState("");
  const [failed, setFailed] = useState("");
  const [rejectDraft, setRejectDraft] = useState<{ key: string; reason: string } | null>(null);
  const [reasonError, setReasonError] = useState(false);
  const [busy, setBusy] = useState<"" | DecisionKind>("");
  const [message, setMessage] = useState<Message | null>(null);
  /* Which request the shown page answers, so a page being replaced is marked
     busy without setting state inside the fetching effect. */
  const requestKey = `${queuePath(query)}#${reload}`;
  const [loadedKey, setLoadedKey] = useState("");

  const stateLabel = useCallback(
    (state: ReviewState | QueueFilter): string =>
      ({
        awaiting: t("videoReviewStatAwaiting", "Awaiting review"),
        pending: t("videoReviewStatePending", "Not yet reviewed"),
        stale: t("videoReviewStateStale", "Changed since its review"),
        hash_missing: t("videoReviewStatHashMissing", "Awaiting file hash"),
        approved: t("videoReviewStatApproved", "Approved"),
        rejected: t("videoReviewStatRejected", "Rejected"),
        all: t("videoReviewStateAll", "All videos"),
      })[state],
    [t],
  );

  /* The search is applied after the Doctor stops typing, from the first page. */
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setQuery((current) => {
        if (current.q === searchDraft) return current;
        intent.current = { kind: "first" };
        return withFilter(current, { q: searchDraft });
      });
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchDraft]);

  useEffect(() => {
    const controller = new AbortController();
    const key = `${queuePath(query)}#${reload}`;
    void (async () => {
      try {
        const response = await apiFetch(queuePath(query), { signal: controller.signal });
        if (response.status === 401) return setLoad("signed-out");
        if (response.status === 403) return setLoad("forbidden");
        if (!response.ok) return setLoad("error");
        const next = (await response.json()) as ReviewQueuePage;
        const wanted = intent.current;
        intent.current = { kind: "keep" };
        const items = next.items;
        let selected = 0;
        if (wanted.kind === "last") selected = Math.max(0, items.length - 1);
        else if (wanted.kind === "exercise") selected = Math.max(0, items.findIndex((item) => item.exercise_id === wanted.id));
        else if (wanted.kind === "keep") selected = Math.min(index, Math.max(0, items.length - 1));
        else if (wanted.kind === "after-decision") {
          const landing = indexAfterDecision(items, wanted.id, wanted.index);
          if (landing === "next-page" && next.offset + items.length < next.total) {
            intent.current = { kind: "first" };
            setQuery((current) => ({ ...current, offset: current.offset + current.limit }));
            return;
          }
          if (landing === "previous-page" && next.offset > 0) {
            intent.current = { kind: "last" };
            setQuery((current) => ({ ...current, offset: Math.max(0, current.offset - current.limit) }));
            return;
          }
          selected = typeof landing === "number" ? landing : Math.max(0, items.length - 1);
        }
        setPage(next);
        setIndex(selected);
        setLoad("ready");
      } catch (error) {
        if ((error as { name?: string })?.name !== "AbortError") setLoad("error");
      } finally {
        if (!controller.signal.aborted) setLoadedKey(key);
      }
    })();
    return () => controller.abort();
    // `index` is read once, when a page arrives; it must not refetch the page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query, reload]);

  const items = page?.items ?? [];
  const selected: ReviewItem | null = items[index] ?? null;
  const selectedKey = selected ? `${selected.exercise_id}:${selected.revision}` : "";
  const rejecting = rejectDraft !== null && rejectDraft.key === selectedKey;
  const readOnly = session.readOnly;

  const navigate = useCallback(
    (direction: 1 | -1) => {
      if (!page) return;
      const next = step({ offset: page.offset, index, pageLength: page.items.length, total: page.total, pageSize: query.limit }, direction);
      setMessage(null);
      if (next.kind === "same-page") setIndex(next.index);
      else if (next.kind === "page") {
        intent.current = { kind: next.index };
        setQuery((current) => ({ ...current, offset: next.offset }));
      }
    },
    [index, page, query.limit],
  );

  const decide = useCallback(
    async (decision: DecisionKind) => {
      if (!selected || busy || readOnly) return;
      const prepared = decisionBody(selected, decision, { reason: rejectDraft?.key === selectedKey ? rejectDraft.reason : "", played: played === selectedKey });
      if (!prepared.ok) {
        if (prepared.refusal === "reason_required") {
          setReasonError(true);
          document.getElementById("video-review-reason")?.focus();
        } else if (prepared.refusal === "not_played") {
          setMessage({ tone: "warning", text: t("videoReviewWatchFirst", "Play the video before approving it.") });
        } else {
          setMessage({ tone: "warning", text: t("videoReviewHashMissingDecision", "This video has no measured file hash yet, so it cannot be decided.") });
        }
        return;
      }
      setBusy(decision);
      setMessage(null);
      try {
        const response = await apiFetch(decisionPath(selected.exercise_id), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(prepared.body),
        });
        if (response.ok) {
          const result = (await response.json()) as { status: "recorded" | "replayed" };
          setMessage({
            tone: "success",
            text:
              result.status === "replayed"
                ? t("videoReviewReplayed", "This decision was already recorded; nothing changed.")
                : decision === "approve"
                  ? t("videoReviewRecordedApproved", "Approval recorded. Plans now use this video directly.")
                  : t("videoReviewRecordedRejected", "Rejection recorded. The video stays unbound and is no longer offered for this exercise."),
          });
          setRejectDraft(null);
          intent.current = { kind: "after-decision", id: selected.exercise_id, index };
          setReload((value) => value + 1);
          return;
        }
        const failure = decisionFailure(response.status, await apiErrorCode(response));
        if (failure === "signed_out") return setLoad("signed-out");
        if (failure === "forbidden") return setLoad("forbidden");
        if (failure === "changed") {
          const current = changedItem(await response.json().catch(() => null));
          setMessage({ tone: "warning", text: t("videoReviewChanged", "The video, the exercise or its review changed while you were reviewing. Nothing was recorded; the current version is shown.") });
          intent.current = { kind: "exercise", id: current?.exercise_id ?? selected.exercise_id };
          setReload((value) => value + 1);
          return;
        }
        if (failure === "hash_missing") {
          setMessage({ tone: "warning", text: t("videoReviewHashMissingDecision", "This video has no measured file hash yet, so it cannot be decided.") });
          intent.current = { kind: "exercise", id: selected.exercise_id };
          setReload((value) => value + 1);
          return;
        }
        if (failure === "not_found") {
          setMessage({ tone: "warning", text: t("videoReviewNotFound", "This video is no longer in the review registry.") });
          intent.current = { kind: "keep" };
          setReload((value) => value + 1);
          return;
        }
        setMessage({ tone: "error", text: t("videoReviewFailed", "The decision was not recorded. Try again.") });
      } catch {
        setMessage({ tone: "error", text: t("videoReviewFailed", "The decision was not recorded. Try again.") });
      } finally {
        setBusy("");
      }
    },
    [busy, index, played, readOnly, rejectDraft, selected, selectedKey, t],
  );

  const openReject = useCallback(() => {
    if (!selected?.reviewable || readOnly) return;
    setRejectDraft((current) => (current?.key === selectedKey ? current : { key: selectedKey, reason: "" }));
    setReasonError(false);
    window.setTimeout(() => document.getElementById("video-review-reason")?.focus(), 0);
  }, [readOnly, selected, selectedKey]);

  /* J / K move between videos, A approves a played video, R opens the reason.
     Never while typing, and never with a modifier held (lib/video-review.ts). */
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat) return;
      const shortcut = shortcutFor({ key: event.key, altKey: event.altKey, ctrlKey: event.ctrlKey, metaKey: event.metaKey, editable: isEditable(event.target) });
      if (!shortcut) return;
      event.preventDefault();
      if (shortcut === "next") navigate(1);
      else if (shortcut === "previous") navigate(-1);
      else if (shortcut === "approve") void decide("approve");
      else openReject();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [decide, navigate, openReject]);

  const options = useMemo(() => {
    const facet = (values: string[] | undefined): SelectOption[] => [
      { value: ALL, label: t("videoReviewFilterAll", "All") },
      ...(values ?? []).map((value) => ({ value, label: value })),
    ];
    return {
      state: QUEUE_FILTERS.map((value) => ({ value, label: stateLabel(value) })),
      specialty: facet(page?.facets.specialties),
      region: facet(page?.facets.body_regions),
      condition: facet(page?.facets.conditions),
    };
  }, [page?.facets, stateLabel, t]);

  if (load === "signed-out") return <SignedOutState />;
  if (load === "forbidden")
    return (
      <StateCard
        icon={<ShieldOff className="size-5" />}
        tone="warning"
        title={t("videoReviewForbiddenTitle", "Only a verified doctor can review registry videos")}
        description={t("videoReviewForbiddenBody", "A video review is a clinical attestation. Ask your clinic to verify your doctor profile.")}
        state="forbidden"
      />
    );
  if (load === "error" && !page)
    return <ErrorState heading={t("videoReviewLoadFailed", "The review queue could not be loaded.")} onRetry={() => setReload((value) => value + 1)} />;
  if (!page) return <LoadingState label={t("videoReviewLoading", "Loading the review queue")} localized />;

  const summary = page.summary;
  const done = progress(summary);
  const range = pageRange({ offset: page.offset, total: page.total, length: items.length });
  const filterChange = (change: Partial<Omit<QueueQuery, "offset" | "limit">>) => {
    intent.current = { kind: "first" };
    setMessage(null);
    setQuery((current) => withFilter(current, change));
  };

  return (
    <div aria-busy={requestKey !== loadedKey || undefined} className="grid min-w-0 gap-section" data-video-review="">
      {load === "error" ? (
        <Alert
          action={
            <Button onClick={() => setReload((value) => value + 1)} size="sm" variant="secondary">
              {t("shared.empty.retry", "Try again")}
            </Button>
          }
          status="error"
        >
          {t("videoReviewLoadFailed", "The review queue could not be loaded.")}
        </Alert>
      ) : null}
      <p className="max-w-3xl text-paragraph-sm text-muted-foreground">
        {t("videoReviewIntro", "Watch each registry video and record whether it demonstrates its exercise exactly as written. An approval is your clinical attestation: plans then use the video directly. Nothing is approved automatically.")}
      </p>

      <div className="grid gap-3">
        <StatStrip aria-label={t("videoReviewProgressLabel", "Review progress")} className="grid-cols-2 lg:grid-cols-4">
          <StatCard label={t("videoReviewStatAwaiting", "Awaiting review")} source="summary.awaiting" tone="warning" value={summary.awaiting} />
          <StatCard label={t("videoReviewStatApproved", "Approved")} source="summary.approved" tone="success" value={summary.approved} />
          <StatCard label={t("videoReviewStatRejected", "Rejected")} source="summary.rejected" tone="danger" value={summary.rejected} />
          <StatCard label={t("videoReviewStatHashMissing", "Awaiting file hash")} source="summary.hash_missing" tone="neutral" value={summary.hash_missing} />
        </StatStrip>
        <div className="grid gap-1.5">
          <div
            aria-label={t("videoReviewProgressLabel", "Review progress")}
            aria-valuemax={100}
            aria-valuemin={0}
            aria-valuenow={done.percent}
            className="h-2 overflow-hidden rounded-full bg-surface-3"
            role="progressbar"
          >
            <div className="h-full rounded-full bg-success transition-[width] duration-300" style={{ width: `${done.percent}%` }} />
          </div>
          <p className="text-paragraph-xs text-muted-foreground" data-video-review-progress="">
            {fill(t("videoReviewProgress", "{decided} of {eligible} decided ({percent}%)"), done)}
          </p>
        </div>
      </div>

      {summary.hash_missing > 0 ? (
        <Alert data-video-review-hash-missing="" status="warning">
          {fill(t("videoReviewHashMissingNotice", "Videos without a measured file hash: {count}. They can be watched, but a decision must name the exact file, so they can be decided only after the content hash backfill has run."), { count: summary.hash_missing })}
        </Alert>
      ) : null}

      <Toolbar
        search={
          <SearchInput
            aria-label={t("videoReviewSearchLabel", "Search exercises")}
            onChange={(event) => setSearchDraft(event.target.value)}
            placeholder={t("videoReviewSearchPlaceholder", "Name or exercise ID")}
            value={searchDraft}
          />
        }
        filters={
          <>
            <Select aria-label={t("videoReviewFilterState", "Review state")} onValueChange={(value) => filterChange({ state: value as QueueFilter })} options={options.state} value={query.state} />
            <Select aria-label={t("videoReviewFilterSpecialty", "Specialty")} onValueChange={(value) => filterChange({ specialty: value === ALL ? "" : value })} options={options.specialty} value={query.specialty || ALL} />
            <Select aria-label={t("videoReviewFilterRegion", "Body region")} onValueChange={(value) => filterChange({ bodyRegion: value === ALL ? "" : value })} options={options.region} searchable value={query.bodyRegion || ALL} />
            <Select aria-label={t("videoReviewFilterCondition", "Condition")} onValueChange={(value) => filterChange({ condition: value === ALL ? "" : value })} options={options.condition} searchable value={query.condition || ALL} />
          </>
        }
      />

      {items.length === 0 ? (
        <StateCard
          description={t("videoReviewEmptyBody", "No registry video matches these filters.")}
          icon={<Film className="size-5" />}
          state="empty"
          title={t("videoReviewEmptyTitle", "Nothing to review in this view")}
        />
      ) : (
        <div className="grid min-w-0 gap-section lg:grid-cols-[minmax(15rem,21rem)_minmax(0,1fr)]">
          <nav aria-label={t("videoReviewListLabel", "Videos in this view")} className="grid min-w-0 content-start gap-3">
            <ol className="grid gap-1" data-video-review-list="">
              {items.map((item, itemIndex) => (
                <li key={item.exercise_id}>
                  <button
                    aria-current={itemIndex === index ? "true" : undefined}
                    className="grid w-full min-h-11 gap-1 rounded-[10px] px-3 py-2 text-left outline-none transition-colors hover:bg-weak focus-visible:shadow-focus-primary aria-[current=true]:bg-primary-soft"
                    data-exercise-id={item.exercise_id}
                    onClick={() => {
                      setMessage(null);
                      setIndex(itemIndex);
                    }}
                    type="button"
                  >
                    <span className="text-label-sm text-foreground" lang={lang}>
                      {itemName(item, lang)}
                    </span>
                    <span className="flex flex-wrap items-center gap-1.5 text-paragraph-xs text-muted-foreground">
                      <span className="font-mono">{item.exercise_id}</span>
                      <Badge data-review-state={item.review_state} tone={STATE_TONE[item.review_state]}>
                        {stateLabel(item.review_state)}
                      </Badge>
                    </span>
                  </button>
                </li>
              ))}
            </ol>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(t("videoReviewRange", "{from}–{to} of {total}"), range)}</span>
              <span className="flex gap-1.5">
                <Button
                  aria-label={t("videoReviewPrevPage", "Previous page")}
                  disabled={page.offset === 0}
                  onClick={() => {
                    intent.current = { kind: "first" };
                    setQuery((current) => ({ ...current, offset: Math.max(0, current.offset - current.limit) }));
                  }}
                  size="icon"
                  variant="secondary"
                >
                  <ChevronLeft className="size-4" />
                </Button>
                <Button
                  aria-label={t("videoReviewNextPage", "Next page")}
                  disabled={page.offset + items.length >= page.total}
                  onClick={() => {
                    intent.current = { kind: "first" };
                    setQuery((current) => ({ ...current, offset: current.offset + current.limit }));
                  }}
                  size="icon"
                  variant="secondary"
                >
                  <ChevronRight className="size-4" />
                </Button>
              </span>
            </div>
          </nav>

          {selected ? (
            <ReviewDetail
              busy={busy}
              failed={failed === selectedKey}
              item={selected}
              lang={lang}
              message={message}
              onDecide={(decision) => void decide(decision)}
              onFailed={() => setFailed(selectedKey)}
              onNavigate={navigate}
              onOpenReject={openReject}
              onPlayed={() => setPlayed(selectedKey)}
              onReason={(reason) => {
                setReasonError(false);
                setRejectDraft({ key: selectedKey, reason });
              }}
              onCancelReject={() => setRejectDraft(null)}
              played={played === selectedKey}
              positionLabel={fill(t("videoReviewPosition", "Video {position} of {total}"), { position: position({ offset: page.offset, index }), total: page.total })}
              readOnly={readOnly}
              reason={rejecting ? (rejectDraft?.reason ?? "") : ""}
              reasonError={reasonError}
              rejecting={rejecting}
              stateLabel={stateLabel}
              userId={session.userId}
            />
          ) : null}
        </div>
      )}

      <p className="text-paragraph-xs text-muted-foreground" data-video-review-shortcuts="">
        {t("videoReviewShortcuts", "Keys: J next · K previous · A approve after playing · R reject")}
      </p>
    </div>
  );
}

function ReviewDetail({
  item,
  lang,
  played,
  failed,
  rejecting,
  reason,
  reasonError,
  busy,
  readOnly,
  message,
  positionLabel,
  userId,
  stateLabel,
  onPlayed,
  onFailed,
  onDecide,
  onOpenReject,
  onReason,
  onCancelReject,
  onNavigate,
}: {
  item: ReviewItem;
  lang: LanguageCode;
  played: boolean;
  failed: boolean;
  rejecting: boolean;
  reason: string;
  reasonError: boolean;
  busy: "" | DecisionKind;
  readOnly: boolean;
  message: Message | null;
  positionLabel: string;
  userId: number | null;
  stateLabel: (state: ReviewState) => string;
  onPlayed: () => void;
  onFailed: () => void;
  onDecide: (decision: DecisionKind) => void;
  onOpenReject: () => void;
  onReason: (reason: string) => void;
  onCancelReject: () => void;
  onNavigate: (direction: 1 | -1) => void;
}) {
  const { t } = useLanguage();
  const [primary, ...others] = contentByLanguage(item, lang);
  const missing = t("videoReviewTextMissing", "Not written in this language");
  const name = primary.name ?? item.canonical_name;
  const languageName = (code: LanguageCode) => LANGUAGES.find((entry) => entry.code === code)?.label ?? code;
  const decision = item.decision;
  const decisionLine = decision
    ? fill(t("videoReviewDecisionBy", "{decision} · {date} · reviewer {reviewer}"), {
        decision: stateLabel(decision.status),
        date: formatDateTime(lang, decision.reviewed_at, { dateStyle: "medium", timeStyle: "short" }) || "—",
        reviewer: decision.reviewed_by && userId !== null && decision.reviewed_by === String(userId) ? t("videoReviewReviewerYou", "you") : `#${decision.reviewed_by ?? "—"}`,
      })
    : null;
  const submitReject = (event: FormEvent) => {
    event.preventDefault();
    onDecide("reject");
  };

  return (
    <section aria-labelledby="video-review-title" className="grid min-w-0 content-start gap-section" data-review-exercise={item.exercise_id} data-review-state={item.review_state}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-paragraph-xs text-muted-foreground tabular-nums">{positionLabel}</span>
        <span className="flex gap-1.5">
          <Button aria-keyshortcuts="K" onClick={() => onNavigate(-1)} size="sm" variant="secondary">
            <ChevronLeft className="size-4" />
            {t("videoReviewPrevious", "Previous video")}
          </Button>
          <Button aria-keyshortcuts="J" onClick={() => onNavigate(1)} size="sm" variant="secondary">
            {t("videoReviewNext", "Next video")}
            <ChevronRight className="size-4" />
          </Button>
        </span>
      </div>

      <div className="grid gap-2">
        <video
          aria-label={fill(t("videoReviewPlayerLabel", "Demonstration video: {name}"), { name })}
          className="aspect-video w-full rounded-xl bg-strong"
          controls
          data-review-player=""
          key={`${item.exercise_id}:${item.revision}`}
          onError={onFailed}
          onPlay={onPlayed}
          playsInline
          preload="metadata"
          src={item.playback_url ?? item.video_url}
        />
        {failed ? (
          <Alert data-review-player-failed="" status="error">
            {t("videoReviewPlayerFailed", "This video could not be played. If the file is broken or shows a different movement, reject it and say why.")}
          </Alert>
        ) : null}
      </div>

      <div className="grid gap-3" lang={primary.lang}>
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="text-foreground" id="video-review-title">
            {primary.name ?? missing}
          </h2>
          <Badge data-review-state={item.review_state} tone={STATE_TONE[item.review_state]}>
            {stateLabel(item.review_state)}
          </Badge>
        </div>
        <div className="grid gap-1">
          <h3 className="text-label-sm text-muted-foreground">{t("videoReviewInstructions", "How to perform it")}</h3>
          <p className="whitespace-pre-line text-paragraph-md text-foreground" data-review-instructions={primary.lang}>
            {primary.instructions ?? missing}
          </p>
        </div>
      </div>

      <details className="rounded-xl ring-1 ring-line ring-inset" data-review-other-languages="">
        <summary className="min-h-11 cursor-pointer px-4 py-3 text-label-sm text-foreground">{t("videoReviewOtherLanguages", "The other three languages")}</summary>
        <div className="grid gap-4 px-4 pb-4">
          {others.map((content) => (
            <div className="grid gap-1" key={content.lang} lang={content.lang}>
              <p className="text-subheading-xs text-soft-foreground uppercase">{languageName(content.lang)}</p>
              <p className="text-label-sm text-foreground">{content.name ?? missing}</p>
              <p className="whitespace-pre-line text-paragraph-sm text-muted-foreground">{content.instructions ?? missing}</p>
            </div>
          ))}
        </div>
      </details>

      <section aria-labelledby="video-review-details" className="grid gap-2">
        <h3 className="text-label-sm text-muted-foreground" id="video-review-details">
          {t("videoReviewDetailsHeading", "Exercise and file")}
        </h3>
        <dl className="grid gap-x-6 gap-y-2 text-paragraph-sm sm:grid-cols-2">
          <div className="grid gap-0.5">
            <dt className="text-paragraph-xs text-muted-foreground">{t("videoReviewExerciseId", "Exercise ID")}</dt>
            <dd className="font-mono text-foreground">{item.exercise_id}</dd>
          </div>
          <div className="grid gap-0.5">
            <dt className="text-paragraph-xs text-muted-foreground">{t("videoReviewFilterSpecialty", "Specialty")}</dt>
            <dd className="text-foreground">{[item.specialty, item.body_region].filter(Boolean).join(" · ") || "—"}</dd>
          </div>
          <div className="grid gap-0.5">
            <dt className="text-paragraph-xs text-muted-foreground">{t("videoReviewConditions", "Conditions")}</dt>
            <dd className="text-foreground">{item.applicable_conditions.join(", ") || "—"}</dd>
          </div>
          <div className="grid gap-0.5">
            <dt className="text-paragraph-xs text-muted-foreground">{t("videoReviewFileHash", "File hash (SHA-256)")}</dt>
            <dd className="font-mono text-foreground" title={item.content_sha256 ?? undefined}>
              {item.content_sha256 ? shortHash(item.content_sha256) : t("videoReviewStatHashMissing", "Awaiting file hash")}
            </dd>
          </div>
          <div className="grid gap-0.5 sm:col-span-2">
            <dt className="text-paragraph-xs text-muted-foreground">{t("videoReviewAddress", "Video address")}</dt>
            <dd className="min-w-0 break-all text-foreground">
              <a className="inline-flex items-center gap-1 text-primary underline-offset-2 hover:underline" href={item.playback_url ?? item.video_url} rel="noopener noreferrer" target="_blank">
                {t("videoReviewOpenFile", "Open the video file")}
                <ExternalLink aria-hidden="true" className="size-3.5" />
              </a>
            </dd>
          </div>
          {decision && decisionLine ? (
            <div className="grid gap-0.5 sm:col-span-2" data-review-decision={decision.status}>
              <dt className="text-paragraph-xs text-muted-foreground">{t("videoReviewDecisionLabel", "Recorded decision")}</dt>
              <dd className="text-foreground">{decisionLine}</dd>
              {decision.reason ? (
                <dd className="text-muted-foreground">
                  {t("videoReviewReason", "Reason")}: {decision.reason}
                </dd>
              ) : null}
            </div>
          ) : null}
        </dl>
        {item.review_state === "stale" ? (
          <Alert status="warning">{t("videoReviewStaleNote", "The file, its address or the exercise text changed after this decision, so it no longer applies. Review the video as it is now.")}</Alert>
        ) : null}
      </section>

      <section aria-labelledby="video-review-decide" className="grid gap-3 rounded-xl bg-surface-2 p-panel" data-review-decide="">
        <h3 className="text-foreground" id="video-review-decide">
          {t("videoReviewDecideHeading", "Your decision")}
        </h3>
        {!item.reviewable ? (
          <Alert status="warning">{t("videoReviewHashMissingDecision", "This video has no measured file hash yet, so it cannot be decided.")}</Alert>
        ) : (
          <p className="text-paragraph-sm text-muted-foreground">
            {t("videoReviewAttestation", "Approve only if this video demonstrates this exercise exactly as written above. The approval is recorded under your account with the time and this exact file.")}
          </p>
        )}
        <div className="flex flex-wrap items-center gap-2">
          <Button
            aria-describedby={item.reviewable && !played ? "video-review-watch-first" : undefined}
            aria-keyshortcuts="A"
            data-review-approve=""
            disabled={!item.reviewable || !played || readOnly || busy !== ""}
            onClick={() => onDecide("approve")}
            variant="primary"
          >
            <CheckCircle2 className="size-4" />
            {busy === "approve" ? t("videoReviewSaving", "Recording…") : t("videoReviewApprove", "Approve video")}
          </Button>
          <Button
            aria-controls="video-review-reason-form"
            aria-expanded={rejecting}
            aria-keyshortcuts="R"
            data-review-reject=""
            disabled={!item.reviewable || readOnly || busy !== ""}
            onClick={onOpenReject}
            variant="danger-outline"
          >
            <XCircle className="size-4" />
            {t("videoReviewReject", "Reject video")}
          </Button>
        </div>
        {item.reviewable && !played ? (
          <p className="text-paragraph-xs text-muted-foreground" id="video-review-watch-first">
            {t("videoReviewWatchFirst", "Play the video before approving it.")}
          </p>
        ) : null}
        {rejecting ? (
          <form className="grid gap-2" id="video-review-reason-form" onSubmit={submitReject}>
            <Label htmlFor="video-review-reason">{t("videoReviewReasonLabel", "Why does this video not demonstrate the exercise?")}</Label>
            <Textarea
              aria-describedby="video-review-reason-hint"
              aria-invalid={reasonError || undefined}
              id="video-review-reason"
              maxLength={1000}
              onChange={(event) => onReason(event.target.value)}
              required
              rows={3}
              value={reason}
            />
            <p className={reasonError ? "text-paragraph-xs text-danger" : "text-paragraph-xs text-muted-foreground"} id="video-review-reason-hint">
              {reasonError ? t("videoReviewReasonRequired", "Write the reason before rejecting.") : t("videoReviewReasonHint", "Required to reject. Saved with the decision.")}
            </p>
            <div className="flex flex-wrap gap-2">
              <Button data-review-confirm-reject="" disabled={busy !== ""} type="submit" variant="danger">
                {busy === "reject" ? t("videoReviewSaving", "Recording…") : t("videoReviewConfirmReject", "Record rejection")}
              </Button>
              <Button disabled={busy !== ""} onClick={onCancelReject} variant="ghost">
                {t("videoReviewCancel", "Cancel")}
              </Button>
            </div>
          </form>
        ) : null}
        <p aria-live="polite" className={message ? (message.tone === "error" ? "text-paragraph-sm text-danger" : message.tone === "warning" ? "text-paragraph-sm text-warning-soft-foreground" : "text-paragraph-sm text-success") : "sr-only"} data-review-message={message?.tone ?? ""} role="status">
          {message?.text ?? ""}
        </p>
      </section>
    </section>
  );
}
