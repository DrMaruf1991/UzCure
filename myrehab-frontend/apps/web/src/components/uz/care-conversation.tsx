"use client";

/**
 * One doctor↔patient conversation as a chat: runs of bubbles grouped by day on
 * a soft ground, over a composer that grows with the text.
 *
 * THE GAP THIS CLOSES. The API has always had a complete doctor↔patient
 * message contract (backend app/api/endpoints/messages.py: GET /messages/my,
 * POST /messages/my/send for the patient; GET /messages/patient/{id},
 * POST /messages/send for the doctor). The web product had no control that sent
 * a message on either side: Patient Messages was a read-only list that printed
 * the raw `sender_role` ("doctor"), and the doctor workspace had no
 * conversation view at all. A patient could not ask their doctor anything from
 * the web, and the doctor could not answer.
 *
 * This component is the single thread + composer both roles use. The caller
 * owns the endpoints (they differ per role); the thread owns rendering and the
 * send lifecycle:
 *   - a message appears only from the server's response, never optimistically;
 *   - one click → one POST (the button is disabled while sending; the backend
 *     has no idempotency key on send, so a double click would be two messages);
 *   - a failed send keeps the draft and says so;
 *   - "Read" is shown only from `read_at` and means the other person opened the
 *     conversation. It is not an acknowledgement that anything was acted on.
 *
 * The thread fills its container (the caller sizes it) and scrolls inside
 * itself. It follows the newest message while the reader is at the bottom; a
 * reader who has scrolled up keeps their place and gets a "jump to latest"
 * button instead of being pulled down.
 */
import { useEffect, useId, useLayoutEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { ArrowDown, Ban, Check, CheckCheck, File, FileImage, FileText, Lock, SendHorizontal } from "lucide-react";

import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { messengerCopy, type MessengerCopy } from "@/lib/messenger-copy";
import { cn } from "@/lib/utils";
import { Avatar, Button } from "./primitives";
import { Alert } from "./ui/alert";

export type ConversationMessage = {
  id: number;
  sender_role: string;
  sender_name?: string | null;
  content: string;
  message_type?: string | null;
  created_at: string;
  read_at?: string | null;
  is_mine: boolean;
  is_deleted?: boolean;
  attachment_name?: string | null;
};

/** The API's own limit (MessageSendRequest content 1–4000). */
export const MESSAGE_MAX_LENGTH = 4000;
/** The composer shows the count only when the limit is near. */
const COUNTER_FROM = 3600;
const COUNTER_DANGER_FROM = 3900;
/** Further than this from the bottom, the reader is reading back. */
const FOLLOW_SLACK_PX = 160;

const CLOCK: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit" };
const STAMP: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" };
const DAY: Intl.DateTimeFormatOptions = { day: "numeric", month: "long", year: "numeric" };

function localDay(iso: string): string {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

/** "Today", "Yesterday", or the date — the label between two days of messages. */
export function dayLabel(iso: string, lang: LanguageCode, now = new Date()): string {
  const copy = messengerCopy[lang];
  const today = localDay(now.toISOString());
  const yesterday = localDay(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1).toISOString());
  const day = localDay(iso);
  if (day === today) return copy.today;
  if (day === yesterday) return copy.yesterday;
  return formatDateTime(lang, iso, DAY);
}

/* ------------------------------------------------------------- avatar -- */

/* A person keeps one tint everywhere (list, header, thread): the tone is a
   hash of the name, so it is stable across reloads and between the two
   panes. Identity only — it carries no clinical meaning. */
const PERSON_TONES = [
  "bg-primary-soft text-primary-soft-foreground",
  "bg-success-soft text-success-soft-foreground",
  "bg-caution-soft text-caution-soft-foreground",
  "bg-warning-soft text-warning-soft-foreground",
  "bg-danger-soft text-danger-soft-foreground",
] as const;

function personTone(name: string): string {
  let hash = 0;
  for (const char of name.trim().toLocaleLowerCase()) hash = (hash * 31 + (char.codePointAt(0) ?? 0)) >>> 0;
  return PERSON_TONES[hash % PERSON_TONES.length];
}

const AVATAR_SIZE = {
  sm: "size-7 text-[0.625rem]",
  md: "size-10 text-xs",
  lg: "size-16 text-lg",
} as const;

export function PersonAvatar({ name, size = "md", className }: { name: string; size?: keyof typeof AVATAR_SIZE; className?: string }) {
  return <Avatar name={name} className={cn(AVATAR_SIZE[size], personTone(name), className)} />;
}

/* The thread's ground: the soft surface, plain. A texture drawn behind the
   bubbles was decoration; the bubbles and the day labels carry the thread. */
export const THREAD_GROUND = "bg-surface-2";

/* -------------------------------------------------------- attachments -- */

const IMAGE_EXT = new Set(["jpg", "jpeg", "png", "heic", "webp"]);
const DOCUMENT_EXT = new Set(["pdf", "doc", "docx", "txt"]);

function fileFacts(name: string, copy: MessengerCopy) {
  const dot = name.lastIndexOf(".");
  const ext = dot > 0 && dot < name.length - 1 ? name.slice(dot + 1).toLowerCase() : "";
  const upper = ext.toUpperCase();
  if (IMAGE_EXT.has(ext)) return { Icon: FileImage, label: copy.fileImage.replace("{ext}", upper), stem: name.slice(0, dot), suffix: name.slice(dot) };
  if (DOCUMENT_EXT.has(ext)) return { Icon: FileText, label: copy.fileDocument.replace("{ext}", upper), stem: name.slice(0, dot), suffix: name.slice(dot) };
  if (ext) return { Icon: File, label: copy.fileOther.replace("{ext}", upper), stem: name.slice(0, dot), suffix: name.slice(dot) };
  return { Icon: File, label: copy.fileUnknown, stem: name, suffix: "" };
}

/* The contract carries the file's name only (no URL), so the card names the
   file and its type; it is not a link and offers no download. A long name
   truncates in the middle of the stem, keeping the extension visible. */
function FileCard({ name, mine, copy, meta }: { name: string; mine: boolean; copy: MessengerCopy; meta?: ReactNode }) {
  const { Icon, label, stem, suffix } = fileFacts(name, copy);
  return (
    <div
      title={name}
      className={cn(
        "flex min-w-0 items-center gap-3 rounded-[10px] p-2 pr-3 sm:min-w-[16rem]",
        mine ? "bg-on-brand/12" : "bg-surface-2",
      )}
    >
      <Icon aria-hidden="true" className={cn("size-5 shrink-0", mine ? "text-on-brand" : "text-muted-foreground")} />
      <span className="grid min-w-0 flex-1 gap-0.5">
        <span className="flex min-w-0 text-label-sm">
          <span className="sr-only">{copy.attachment}: </span>
          <span className="truncate">{stem}</span>
          <span className="shrink-0">{suffix}</span>
        </span>
        <span className={cn("flex min-w-0 items-center justify-between gap-3 text-paragraph-xs", mine ? "text-on-brand/75" : "text-muted-foreground")}>
          <span className="truncate">{label}</span>
          {meta}
        </span>
      </span>
    </div>
  );
}

/* ------------------------------------------------------------ bubbles -- */

/** Time and, on one's own messages, the delivery tick — inside the bubble. */
function MessageMeta({ message, lang, t, decorative = false }: { message: ConversationMessage; lang: LanguageCode; t: (key: string, fallback: string) => string; decorative?: boolean }) {
  const mine = message.is_mine;
  const readLabel = message.read_at ? t("convoReadAt", "Read {time}").replace("{time}", formatDateTime(lang, message.read_at, STAMP)) : t("convoNotReadYet", "Sent, not read yet");
  return (
    <span
      aria-hidden={decorative || undefined}
      className={cn(
        "tabular inline-flex shrink-0 items-center gap-1 text-[0.6875rem] leading-4 whitespace-nowrap",
        mine && !message.is_deleted ? "text-on-brand/70" : "text-soft-foreground",
        decorative && "invisible",
      )}
    >
      <time dateTime={message.created_at} title={decorative ? undefined : formatDateTime(lang, message.created_at, STAMP)}>
        {formatDateTime(lang, message.created_at, CLOCK)}
      </time>
      {mine && !message.is_deleted ? (
        <span className={cn("inline-flex", message.read_at ? "text-on-brand" : "text-on-brand/50")} title={decorative ? undefined : readLabel}>
          {message.read_at ? <CheckCheck aria-hidden="true" className="size-3.5" /> : <Check aria-hidden="true" className="size-3.5" />}
          {decorative ? null : <span className="sr-only">{readLabel}</span>}
        </span>
      ) : null}
    </span>
  );
}

function Bubble({ message, tail, lang, t, copy }: { message: ConversationMessage; tail: boolean; lang: LanguageCode; t: (key: string, fallback: string) => string; copy: MessengerCopy }) {
  const mine = message.is_mine;
  const meta = <MessageMeta message={message} lang={lang} t={t} />;
  // The same meta, invisible, at the end of the last line: it reserves the
  // room the real one (pinned bottom-right) sits in, so text never runs under it.
  const room = <span className="ml-2.5 inline-flex align-bottom"><MessageMeta message={message} lang={lang} t={t} decorative /></span>;
  const corner = tail ? (mine ? "rounded-br-xs" : "rounded-bl-xs") : null;

  if (message.is_deleted) {
    return (
      <div className={cn("relative rounded-xl border border-dashed border-line-strong px-3 py-2 text-soft-foreground", corner)}>
        <p className="flex items-center gap-1.5 text-paragraph-sm italic">
          <Ban aria-hidden="true" className="size-3.5 shrink-0" />
          <span>
            {t("ptMsgDeleted", "Deleted")}
            {room}
          </span>
        </p>
        <span className="absolute right-3 bottom-2">{meta}</span>
      </div>
    );
  }

  const text = message.content ? (
    <p className="text-paragraph-sm break-words whitespace-pre-wrap">
      {message.content}
      {room}
    </p>
  ) : null;

  return (
    <div
      className={cn(
        "relative min-w-0 rounded-xl",
        mine ? "bg-brand-solid text-on-brand" : "bg-surface-1 text-foreground shadow-regular-xs ring-1 ring-line ring-inset",
        corner,
        message.attachment_name ? "grid gap-1.5 p-1.5" : "px-3 py-2",
      )}
    >
      {message.attachment_name ? (
        <>
          <FileCard name={message.attachment_name} mine={mine} copy={copy} meta={text ? undefined : meta} />
          {text ? <div className="px-2 pb-1">{text}</div> : null}
        </>
      ) : (
        text
      )}
      {text ? <span className={cn("absolute", message.attachment_name ? "right-3.5 bottom-2.5" : "right-3 bottom-2")}>{meta}</span> : null}
    </div>
  );
}

/* ------------------------------------------------------------- thread -- */

export function ConversationThread({
  messages,
  counterpartName,
  onSend,
  readOnly,
  emergencyNotice,
  className,
}: {
  messages: ConversationMessage[];
  counterpartName: string;
  /** Sends the text; resolves with the server's stored message, or throws. */
  onSend: (content: string) => Promise<ConversationMessage>;
  readOnly?: boolean;
  /** Shown above the composer; the patient side states this is not an emergency channel. */
  emergencyNotice?: string;
  className?: string;
}) {
  const { lang, t } = useLanguage();
  const copy = messengerCopy[lang];
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sent, setSent] = useState<ConversationMessage[]>([]);
  // The newest message id when the reader scrolled away from the bottom;
  // null while they are at the bottom (and the thread follows new messages).
  const [awayAt, setAwayAt] = useState<number | null | "none">(null);
  // `sending` is state, so two activations in one tick both still read false;
  // the ref closes that window before the first await.
  const inFlight = useRef(false);
  // Set when a send finishes, so focus returns to the composer AFTER the
  // re-render that re-enables it (a disabled textarea cannot take focus).
  const refocus = useRef(false);
  const scroller = useRef<HTMLDivElement>(null);
  const field = useRef<HTMLTextAreaElement>(null);
  const fieldId = useId();
  const hintId = useId();

  // Server-confirmed messages sent in this view, appended after the loaded
  // history; an id already present in `messages` (after a reload) is not repeated.
  // A chat reads oldest to newest whatever order the endpoint returned.
  const known = new Set(messages.map((message) => message.id));
  const thread = [...messages, ...sent.filter((message) => !known.has(message.id))].sort(
    (a, b) => (Date.parse(a.created_at) || 0) - (Date.parse(b.created_at) || 0) || a.id - b.id,
  );
  const trimmed = draft.trim();
  const newest = thread.length ? thread[thread.length - 1] : null;
  const last = newest?.id ?? null;
  const away = awayAt !== null;
  const unseen = away && awayAt !== last;

  // Follow the newest message: on open, after this view sends, and on a
  // refresh that brought new ones — unless the reader is reading back.
  const followed = useRef<number | null | undefined>(undefined);
  useLayoutEffect(() => {
    const node = scroller.current;
    if (!node) return;
    if (followed.current === undefined || !away || newest?.is_mine) node.scrollTop = node.scrollHeight;
    followed.current = last;
    // `away` and `newest` are read at the moment a new message lands only.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [last]);

  function onScroll() {
    const node = scroller.current;
    if (!node) return;
    const distance = node.scrollHeight - node.scrollTop - node.clientHeight;
    if (distance > FOLLOW_SLACK_PX) setAwayAt((current) => (current === null ? (last ?? "none") : current));
    else setAwayAt(null);
  }

  function jumpToLatest() {
    const node = scroller.current;
    if (!node) return;
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    node.scrollTo({ top: node.scrollHeight, behavior: still ? "auto" : "smooth" });
  }

  useEffect(() => {
    if (sending || !refocus.current) return;
    refocus.current = false;
    field.current?.focus();
  }, [sending]);

  // The composer grows with its text up to a cap, then scrolls.
  useEffect(() => {
    const node = field.current;
    if (!node) return;
    node.style.height = "auto";
    node.style.height = `${Math.min(node.scrollHeight, 160)}px`;
  }, [draft]);

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    if (!trimmed || inFlight.current || readOnly) return;
    inFlight.current = true;
    setSending(true);
    setError(null);
    try {
      const stored = await onSend(trimmed);
      setSent((current) => [...current, stored]);
      setDraft("");
    } catch {
      setError(t("convoSendFailed", "Your message was not sent. It is still in the box below — try again."));
    } finally {
      inFlight.current = false;
      refocus.current = true;
      setSending(false);
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      void submit();
    }
  }

  const count = draft.length;

  return (
    <div className={cn("flex min-h-0 flex-col", className)}>
      <div className="relative min-h-0 flex-1">
        <div ref={scroller} onScroll={onScroll} className={cn("absolute inset-0 flex flex-col overflow-y-auto overscroll-contain px-3 py-5 sm:px-6", THREAD_GROUND)}>
          {thread.length === 0 ? (
            <div className="grid flex-1 place-content-center py-6">
              <div className="flex max-w-xs flex-col items-center gap-3 text-center">
                <PersonAvatar name={counterpartName} />
                <div className="grid gap-1">
                  <h3 className="text-foreground">{copy.emptyThreadTitle}</h3>
                  {readOnly ? null : <p className="text-paragraph-xs text-muted-foreground">{copy.emptyThreadDescription}</p>}
                </div>
              </div>
            </div>
          ) : (
            // A short conversation sits at the bottom, over the composer.
            <ol className="mt-auto grid" data-message-thread="" aria-label={t("convoThreadLabel", "Conversation with {name}").replace("{name}", counterpartName)}>
              {thread.map((message, index) => {
                const previous = thread[index - 1];
                const next = thread[index + 1];
                const day = localDay(message.created_at);
                const newDay = !previous || localDay(previous.created_at) !== day;
                const firstOfRun = newDay || previous.is_mine !== message.is_mine;
                const lastOfRun = !next || next.is_mine !== message.is_mine || localDay(next.created_at) !== day;
                const author = message.sender_name || counterpartName;
                const who = message.is_mine ? t("ptMsgYou", "You") : author;
                return (
                  <li data-message="" key={message.id} className={cn(newDay ? "mt-2 first:mt-0" : firstOfRun ? "mt-4" : "mt-1")}>
                    {newDay ? (
                      <div className="mb-3 flex justify-center" aria-hidden="true">
                        <span className="rounded-full bg-surface-1 px-3 py-1 text-label-xs text-muted-foreground shadow-regular-xs ring-1 ring-line ring-inset">
                          {dayLabel(message.created_at, lang)}
                        </span>
                      </div>
                    ) : null}
                    {/* Who wrote it, once per run, for a screen reader; the
                        side and the avatar say it visually. */}
                    {firstOfRun ? <span className="sr-only">{who}</span> : null}
                    <div className={cn("flex items-end gap-2", message.is_mine && "justify-end")}>
                      {message.is_mine ? null : lastOfRun ? <PersonAvatar name={author} size="sm" /> : <span aria-hidden="true" className="w-7 shrink-0" />}
                      <div className="max-w-[85%] min-w-0 sm:max-w-[min(40rem,70%)]">
                        <Bubble message={message} tail={lastOfRun} lang={lang} t={t} copy={copy} />
                      </div>
                    </div>
                  </li>
                );
              })}
            </ol>
          )}
        </div>
        {away ? (
          <button
            type="button"
            onClick={jumpToLatest}
            aria-label={copy.jumpToLatest}
            title={copy.jumpToLatest}
            className="absolute right-4 bottom-4 grid size-10 place-content-center rounded-full bg-surface-1 text-muted-foreground shadow-regular-md ring-1 ring-line ring-inset transition-colors duration-200 hover:text-foreground motion-safe:animate-uz-pop"
          >
            <ArrowDown aria-hidden="true" className="size-5" />
            {unseen ? <span aria-hidden="true" className="absolute top-0.5 right-0.5 size-2.5 rounded-full bg-brand-solid ring-2 ring-surface-1" /> : null}
          </button>
        ) : null}
      </div>

      <form className="@container grid gap-2 border-t border-line bg-surface-1 px-3 py-3 sm:px-5" data-message-composer="" onSubmit={submit}>
        {emergencyNotice ? (
          <Alert size="xsmall" status="information">
            {emergencyNotice}
          </Alert>
        ) : null}
        {error ? (
          <Alert role="alert" size="xsmall" status="error">
            {error}
          </Alert>
        ) : null}
        <label htmlFor={fieldId} className="sr-only">
          {t("convoComposeLabel", "Message to {name}").replace("{name}", counterpartName)}
        </label>
        <div
          className={cn(
            "flex items-end gap-2 rounded-xl bg-surface-1 py-1.5 pr-1.5 pl-3.5 shadow-regular-xs ring-1 ring-line ring-inset transition-shadow duration-200 focus-within:shadow-focus-neutral focus-within:ring-line-strong",
            (readOnly || sending) && "bg-weak shadow-none",
          )}
        >
          <textarea
            data-message-input=""
            ref={field}
            id={fieldId}
            rows={1}
            aria-describedby={hintId}
            disabled={readOnly || sending}
            maxLength={MESSAGE_MAX_LENGTH}
            placeholder={t("ptMsgPh", "Write your message here...")}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={onKeyDown}
            className="uz-bare-field max-h-40 min-w-0 flex-1 resize-none self-center py-2.5 text-paragraph-sm text-foreground outline-none placeholder:text-soft-foreground"
          />
          <div className="flex h-10 shrink-0 items-center gap-2">
            {count >= COUNTER_FROM ? (
              <span className={cn("tabular text-label-xs", count >= COUNTER_DANGER_FROM ? "text-danger" : "text-warning")}>
                {count}/{MESSAGE_MAX_LENGTH}
              </span>
            ) : null}
            {readOnly ? null : (
              <span aria-hidden="true" className="hidden items-center gap-1 @md:flex">
                <kbd className="rounded-xs bg-weak px-1.5 py-0.5 font-sans text-[0.6875rem] leading-4 font-medium text-soft-foreground ring-1 ring-line ring-inset">Ctrl</kbd>
                <kbd className="rounded-xs bg-weak px-1.5 py-0.5 font-sans text-[0.6875rem] leading-4 font-medium text-soft-foreground ring-1 ring-line ring-inset">Enter</kbd>
              </span>
            )}
            <Button
              type="submit"
              variant="primary"
              size="icon"
              disabled={!trimmed || sending || readOnly}
              aria-busy={sending || undefined}
              aria-label={sending ? t("convoSending", "Sending…") : t("convoSend", "Send")}
              title={t("convoSend", "Send")}
              className="size-10 shrink-0"
            >
              <SendHorizontal aria-hidden="true" className={cn("size-5", sending && "animate-pulse motion-reduce:animate-none")} />
            </Button>
          </div>
        </div>
        {readOnly ? (
          <p id={hintId} className="flex items-center gap-1.5 text-paragraph-xs text-muted-foreground">
            <Lock aria-hidden="true" className="size-3.5 shrink-0" />
            {t("convoReadOnly", "This session is read-only. Messages cannot be sent from it.")}
          </p>
        ) : (
          <p id={hintId} className="sr-only">
            {copy.sendHint}
          </p>
        )}
      </form>
    </div>
  );
}
