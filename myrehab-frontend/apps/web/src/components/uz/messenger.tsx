"use client";

/**
 * The messenger frame both roles use: a conversation list and the open
 * conversation, side by side from lg up, one at a time below it (the list,
 * then the thread with a way back). The frame fills the viewport under the
 * page head and scrolls inside itself, the way a chat application does.
 *
 * The list's title row and the thread's header share one 64px band, so the
 * two panes read as one surface with a single hairline under their heads.
 */
import { useMemo, useState, type CSSProperties, type ReactNode } from "react";
import { ArrowLeft, RefreshCw, SearchX } from "lucide-react";

import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { messengerCopy } from "@/lib/messenger-copy";
import { cn } from "@/lib/utils";
import { Button } from "./primitives";
import { StateCard } from "./states";
import { SearchInput } from "./ui/field";
import { SegmentedControl } from "./ui/choice";
import { Tooltip } from "./ui/tooltip";
import { PersonAvatar, THREAD_GROUND, dayLabel } from "./care-conversation";

export { PersonAvatar } from "./care-conversation";

export type ConversationListItem = {
  id: number;
  name: string;
  /** A second line under the name when there is no preview (a role, a relation). */
  subtitle?: string | null;
  preview?: string | null;
  at?: string | null;
  unread?: number;
};

/** "14:05" today, "Yesterday", or "24 Sep" — the list's time column. */
function listTime(iso: string, lang: LanguageCode): string {
  const label = dayLabel(iso, lang);
  return label === messengerCopy[lang].today ? formatDateTime(lang, iso, { hour: "2-digit", minute: "2-digit" }) : label === messengerCopy[lang].yesterday ? label : formatDateTime(lang, iso, { day: "numeric", month: "short" });
}

/** The brand count bubble: unread per conversation and in total. */
function CountBubble({ count, label, text, className }: { count: number; label: string; /** The whole spoken phrase, replacing "label: count". */ text?: string; className?: string }) {
  return (
    <span className={cn("tabular grid h-5 min-w-5 shrink-0 place-content-center rounded-full bg-brand-solid px-1.5 text-[0.6875rem] leading-none font-semibold text-on-brand", className)}>
      <span aria-hidden="true">{count}</span>
      <span className="sr-only">{text ?? `${label}: ${count}`}</span>
    </span>
  );
}

/**
 * The frame's height is what the viewport leaves: minus the shell above the
 * page (--uz-shell-flow-h: header + page head), minus main's own padding
 * (24px top + 40px bottom = 4rem), minus `above` — whatever the page puts
 * between its head and the frame (the doctor Inbox's view tabs and their gap).
 *
 * `top` is a band across every pane (the doctor Inbox's channel tabs);
 * `aside` a third pane after the thread (the doctor's patient details), which
 * the caller passes only where the width holds three panes.
 */
export function MessengerFrame({
  list,
  thread,
  threadOpen,
  above = "0px",
  top,
  aside,
  body,
  className,
}: {
  list: ReactNode;
  thread: ReactNode;
  /** Below lg, show the thread instead of the list. */
  threadOpen: boolean;
  /** CSS length of what sits between the page head and the frame. */
  above?: string;
  top?: ReactNode;
  aside?: ReactNode;
  /** Replaces the panes: one state across the whole frame under `top`. */
  body?: ReactNode;
  className?: string;
}) {
  return (
    <div
      style={{ "--uz-messenger-above": above } as CSSProperties}
      className={cn(
        "uz-messenger relative flex h-[calc(100dvh-var(--uz-shell-flow-h,9rem)-4rem-var(--uz-messenger-above))] min-h-[32rem] flex-col overflow-hidden rounded-xl bg-surface-1 shadow-regular-xs ring-1 ring-line",
        className,
      )}
    >
      {top}
      {body ? (
        <div className="flex min-h-0 flex-1 flex-col">{body}</div>
      ) : (
      <div
        className={cn(
          "grid min-h-0 flex-1 grid-rows-[minmax(0,1fr)]",
          aside ? "lg:grid-cols-[19rem_minmax(0,1fr)_18rem]" : "lg:grid-cols-[21rem_minmax(0,1fr)] xl:grid-cols-[23rem_minmax(0,1fr)]",
        )}
      >
        <div className={cn("min-h-0 min-w-0 flex-col border-line lg:flex lg:border-r", threadOpen ? "hidden" : "flex")}>{list}</div>
        <div className={cn("min-h-0 min-w-0 flex-col lg:flex", threadOpen ? "flex" : "hidden")}>{thread}</div>
        {aside ? <div className="hidden min-h-0 min-w-0 flex-col border-l border-line lg:flex">{aside}</div> : null}
      </div>
      )}
    </div>
  );
}

/** A 40px ghost icon action with its tooltip (refresh, check for new). */
export function ChatIconButton({ label, onClick, spinning, icon }: { label: string; onClick: () => void; spinning?: boolean; icon?: ReactNode }) {
  return (
    <Tooltip content={label} side="bottom">
      <Button variant="ghost" size="icon" onClick={onClick} aria-label={label} aria-busy={spinning || undefined} className="size-10 shrink-0 text-soft-foreground">
        {icon ?? <RefreshCw aria-hidden="true" className={cn("size-[1.125rem]", spinning && "animate-spin motion-reduce:animate-none")} />}
      </Button>
    </Tooltip>
  );
}

/** The list pane's head: the 64px title band. */
function ListHead({ title, unread, action }: { title: string; unread?: number; action?: ReactNode }) {
  const { t } = useLanguage();
  return (
    <div className="flex h-16 shrink-0 items-center gap-2 border-b border-line pr-3 pl-4">
      <h2 className="flex min-w-0 flex-1 items-center gap-2 text-foreground">
        <span className="truncate text-label-lg">{title}</span>
        {unread ? <CountBubble count={unread} label={t("convoUnreadLabel", "Unread")} /> : null}
      </h2>
      {action}
    </div>
  );
}

export function ConversationList({
  title,
  items,
  selectedId,
  onSelect,
  onRefresh,
  refreshing,
  empty,
  footer,
  rowActionLabel,
  unreadText,
}: {
  title: string;
  items: ConversationListItem[];
  selectedId: number | null;
  onSelect: (id: number) => void;
  onRefresh?: () => void;
  refreshing?: boolean;
  /** Shown when there are no conversations at all. */
  empty: ReactNode;
  /** Pinned under the rows (the patient's response-time note). */
  footer?: ReactNode;
  /** Read after each row's own words by a screen reader ("Open conversation"). */
  rowActionLabel?: string;
  /** How a row's unread count is read out ("2 unread"); defaults to "Unread: 2". */
  unreadText?: (count: number) => string;
}) {
  const { lang, t } = useLanguage();
  const copy = messengerCopy[lang];
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<"all" | "unread">("all");
  const unreadTotal = items.reduce((sum, item) => sum + (item.unread ?? 0), 0);
  const unreadLabel = t("convoUnreadLabel", "Unread");

  const visible = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return items.filter(
      (item) =>
        (filter === "all" || (item.unread ?? 0) > 0) &&
        (!needle || item.name.toLocaleLowerCase().includes(needle) || (item.preview ?? "").toLocaleLowerCase().includes(needle)),
    );
  }, [items, query, filter]);

  return (
    <>
      <ListHead title={title} unread={unreadTotal} action={onRefresh ? <ChatIconButton label={copy.refresh} onClick={onRefresh} spinning={refreshing} /> : null} />
      {items.length ? (
        <div className="grid shrink-0 gap-2 px-3 pt-3 pb-2">
          <SearchInput value={query} onChange={(event) => setQuery(event.target.value)} placeholder={copy.searchPlaceholder} aria-label={copy.searchPlaceholder} />
          <SegmentedControl
            label={copy.filterLabel}
            value={filter}
            onChange={setFilter}
            options={[
              { value: "all", label: copy.filterAll },
              {
                value: "unread",
                label: (
                  <>
                    {copy.filterUnread}
                    {unreadTotal ? <span className="tabular rounded-full bg-primary-soft px-1.5 text-label-xs text-primary-soft-foreground">{unreadTotal}</span> : null}
                  </>
                ),
              },
            ]}
          />
        </div>
      ) : null}
      <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain pb-2">
        {!items.length ? (
          empty
        ) : !visible.length ? (
          <StateCard
            size="compact"
            state="no-results"
            icon={<SearchX />}
            title={filter === "unread" && !query ? copy.noUnreadTitle : copy.noMatchesTitle}
            action={
              query ? (
                <Button variant="secondary" size="sm" onClick={() => setQuery("")}>
                  {copy.clearSearch}
                </Button>
              ) : filter === "unread" ? (
                <Button variant="secondary" size="sm" onClick={() => setFilter("all")}>
                  {copy.filterAll}
                </Button>
              ) : undefined
            }
          />
        ) : (
          <ul className="grid" aria-label={title}>
            {visible.map((item) => {
              const active = item.id === selectedId;
              const unread = item.unread ?? 0;
              const second = item.preview || item.subtitle;
              return (
                <li key={item.id}>
                  <button
                    type="button"
                    aria-current={active ? "true" : undefined}
                    onClick={() => onSelect(item.id)}
                    className={cn(
                      "relative flex min-h-[4.25rem] w-full min-w-0 items-center gap-3 py-3 pr-4 pl-4 text-left transition-colors duration-200 -outline-offset-2 hover:bg-weak",
                      active && "bg-weak before:absolute before:inset-y-0 before:left-0 before:w-0.5 before:bg-primary hover:bg-weak",
                    )}
                  >
                    <PersonAvatar name={item.name} />
                    <span className="grid min-w-0 flex-1 gap-0.5">
                      <span className="flex min-w-0 items-baseline gap-2">
                        <span className={cn("min-w-0 flex-1 truncate text-label-sm text-foreground", unread && "font-semibold")}>{item.name}</span>
                        {item.at ? (
                          <time dateTime={item.at} className={cn("tabular shrink-0 text-paragraph-xs", unread ? "font-medium text-primary" : "text-soft-foreground")}>
                            {listTime(item.at, lang)}
                          </time>
                        ) : null}
                      </span>
                      <span className="flex min-w-0 items-center gap-2">
                        <span className={cn("min-w-0 flex-1 truncate text-paragraph-xs", !second ? "text-soft-foreground italic" : unread ? "text-foreground" : "text-muted-foreground")}>
                          {second || t("convoNoMessagesYet", "No messages in this conversation yet.")}
                        </span>
                        {unread ? <CountBubble count={unread} label={unreadLabel} text={unreadText?.(unread)} /> : null}
                      </span>
                    </span>
                    {rowActionLabel ? <span className="sr-only">{rowActionLabel}</span> : null}
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </div>
      {footer}
    </>
  );
}

/** The open conversation's header: back (below lg), who, what, actions. */
export function ChatHeader({ name, subtitle, actions, onBack }: { name: string; subtitle?: ReactNode; actions?: ReactNode; onBack?: () => void }) {
  const { lang } = useLanguage();
  const copy = messengerCopy[lang];
  return (
    <div className="flex h-16 shrink-0 items-center gap-3 border-b border-line bg-surface-1 pr-3 pl-2 sm:pr-4 lg:pl-5">
      {onBack ? (
        <Button variant="ghost" size="icon" onClick={onBack} aria-label={copy.back} className="size-10 shrink-0 lg:hidden">
          <ArrowLeft aria-hidden="true" className="size-5" />
        </Button>
      ) : null}
      <PersonAvatar name={name} className={cn(!onBack && "ml-2 lg:ml-0")} />
      <div className="grid min-w-0 flex-1">
        <h3 className="min-w-0 text-foreground">
          <span className="block truncate text-label-md">{name}</span>
        </h3>
        {subtitle ? <p className="truncate text-paragraph-xs text-muted-foreground">{subtitle}</p> : null}
      </div>
      {actions ? <div className="flex shrink-0 items-center gap-1.5">{actions}</div> : null}
    </div>
  );
}

/**
 * The thread pane when no conversation is open (or there is none): on the
 * thread's own ground, what to do and an optional next action. Words and one
 * action, nothing drawn for decoration.
 */
export function ThreadPlaceholder({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return (
    <div className={cn("grid min-h-0 flex-1 place-content-center p-panel", THREAD_GROUND)}>
      <div className="flex max-w-sm flex-col items-center gap-4 text-center">
        <div className="grid gap-1">
          <h2 className="text-foreground">{title}</h2>
          {description ? <p className="text-paragraph-sm text-muted-foreground">{description}</p> : null}
        </div>
        {action}
      </div>
    </div>
  );
}

/** List loading: the real title band, then the toolbar and rows as shapes. */
export function ConversationListSkeleton({ title, label, rows = 6 }: { title: string; label: string; rows?: number }) {
  return (
    <div role="status" aria-busy="true" className="flex min-h-0 flex-1 flex-col">
      <span className="sr-only">{label}</span>
      <ListHead title={title} />
      <div className="grid gap-2 px-3 pt-3 pb-2" aria-hidden="true">
        <span className="uz-shimmer h-10 rounded-[10px] bg-weak" />
        <span className="uz-shimmer h-12 rounded-[10px] bg-weak" />
      </div>
      <div className="grid" aria-hidden="true">
        {Array.from({ length: rows }, (_, row) => (
          <span key={row} className="flex min-h-[4.25rem] items-center gap-3 px-4 py-3">
            <span className="uz-shimmer size-10 shrink-0 rounded-full bg-weak" />
            <span className="grid flex-1 gap-2">
              <span className="flex items-center justify-between gap-6">
                <span className={cn("uz-shimmer h-3 rounded-full bg-weak", row % 2 ? "w-2/5" : "w-1/2")} />
                <span className="uz-shimmer h-2.5 w-8 rounded-full bg-weak" />
              </span>
              <span className={cn("uz-shimmer h-2.5 rounded-full bg-weak", row % 3 ? "w-4/5" : "w-3/5")} />
            </span>
          </span>
        ))}
      </div>
    </div>
  );
}

/** Thread loading: runs of bubble shapes on the thread ground, the composer's bar under them. */
export function ThreadSkeleton({ label }: { label: string }) {
  const shapes: Array<{ mine: boolean; width: string; height: string; avatar?: boolean }> = [
    { mine: false, width: "w-3/5 sm:w-2/5", height: "h-10" },
    { mine: false, width: "w-2/5 sm:w-1/4", height: "h-10", avatar: true },
    { mine: true, width: "w-3/5 sm:w-1/3", height: "h-16" },
    { mine: false, width: "w-1/2 sm:w-1/3", height: "h-10", avatar: true },
    { mine: true, width: "w-2/5 sm:w-1/5", height: "h-10" },
  ];
  return (
    <div role="status" aria-busy="true" className="flex min-h-0 flex-1 flex-col">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className={cn("grid min-h-0 flex-1 content-end gap-2 overflow-hidden px-3 py-5 sm:px-6", THREAD_GROUND)}>
        {shapes.map((shape, index) => (
          <span key={index} className={cn("flex items-end gap-2", shape.mine && "justify-end", index > 0 && shapes[index - 1].mine !== shape.mine && "mt-3")}>
            {shape.mine ? null : shape.avatar ? <span className="size-7 shrink-0 rounded-full bg-surface-3 ring-1 ring-line ring-inset" /> : <span className="w-7 shrink-0" />}
            <span className={cn("uz-shimmer rounded-xl", shape.mine ? "bg-primary-soft" : "bg-surface-1 ring-1 ring-line ring-inset", shape.width, shape.height)} />
          </span>
        ))}
      </div>
      <div aria-hidden="true" className="border-t border-line bg-surface-1 px-3 py-3 sm:px-5">
        <span className="uz-shimmer block h-[3.25rem] rounded-xl bg-weak" />
      </div>
    </div>
  );
}
