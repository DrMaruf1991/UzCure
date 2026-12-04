/**
 * Route states shared by every workspace gate.
 *
 * These carry real clinical weight: a patient must never be shown a reassuring
 * screen when data failed to load, and a signed-out view must say plainly that
 * nothing was fetched. Each state names what happened and what to do next.
 */
import { PLAN_DRAFT_PREFIX, SESSION_ENDED_KEY } from "@/components/uz/session";
import { useState, type ReactNode } from "react";
import { AlertTriangle, CircleDashed, Clock, Inbox, Lock, SearchX, ShieldOff, WifiOff, X } from "lucide-react";

import { cn } from "@/lib/utils";
import { Button, LinkButton, Panel } from "./primitives";
import { Alert } from "./ui/alert";
import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { kitCopy } from "@/lib/kit-copy";

type Tone = "neutral" | "info" | "warning" | "danger" | "success";

type StateSize = "panel" | "inline" | "compact";

/* The workspace state grammar, centred: the state's icon in its tone (no
   disc, no halo — the workbench spec bans decorative discs), a title, a
   paragraph-sm explanation, then the next action(s). The same body serves
   every state — empty, no results, not reported, failed, signed out,
   restricted — so a reader learns one shape and reads the tone and the
   words for what happened. */
const iconTone: Record<Tone, string> = {
  neutral: "text-soft-foreground",
  info: "text-primary",
  warning: "text-warning",
  danger: "text-danger",
  success: "text-success",
};

const statePadding: Record<StateSize, string> = {
  panel: "px-6 py-10 sm:px-8 sm:py-12",
  inline: "px-panel py-10",
  compact: "px-4 py-6",
};

export function StateCard({
  icon,
  title,
  description,
  action,
  secondaryAction,
  tone = "neutral",
  className,
  role,
  inline = false,
  size,
  state,
  ...rest
}: {
  icon: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
  /** A quieter second action, placed before the primary one. */
  secondaryAction?: ReactNode;
  tone?: Tone;
  className?: string;
  role?: "status" | "alert";
  /** Inside an existing Panel: the same state without a second card around it. */
  inline?: boolean;
  /** panel (own card) · inline (inside a panel) · compact (inside a small widget). */
  size?: StateSize;
  /** data-state, so a test can tell empty from no-results from not-reported. */
  state?: string;
  /** Further data-* marks a specific state carries (e.g. data-session-ended). */
  [key: `data-${string}`]: string | undefined;
}) {
  const resolved: StateSize = size ?? (inline ? "inline" : "panel");
  const body = <StateBody icon={icon} title={title} description={description} action={action} secondaryAction={secondaryAction} tone={tone} compact={resolved === "compact"} />;
  if (resolved !== "panel") {
    return (
      <div className={cn(statePadding[resolved], className)} role={role} data-state={state} {...rest}>
        {body}
      </div>
    );
  }
  return (
    <Panel className={cn(statePadding.panel, className)} role={role} data-state={state} {...rest}>
      {body}
    </Panel>
  );
}

function StateBody({
  icon,
  title,
  description,
  action,
  secondaryAction,
  tone,
  compact,
}: {
  icon: ReactNode;
  title: string;
  description?: string;
  action?: ReactNode;
  secondaryAction?: ReactNode;
  tone: Tone;
  compact: boolean;
}) {
  return (
    <div className={cn("mx-auto flex max-w-md flex-col items-center text-center", compact ? "gap-3" : "gap-4")}>
      <span aria-hidden="true" className={cn("grid shrink-0 place-content-center", compact ? "[&_svg]:size-5" : "[&_svg]:size-6", iconTone[tone])}>
        {icon}
      </span>
      <div className="grid gap-1">
        {/* Deliberately sized as UI, not as an editorial headline. The size
            comes from the heading level (.uz-app h2 16px · h3 14px, unlayered
            rules a utility cannot override): a compact state inside a widget is
            a sub-heading of that widget's own h2. */}
        {compact ? <h3 className="text-foreground">{title}</h3> : <h2 className="text-foreground">{title}</h2>}
        {description ? <p className={cn("text-muted-foreground", compact ? "text-paragraph-xs" : "text-paragraph-sm")} data-state-description="">{description}</p> : null}
      </div>
      {action || secondaryAction ? (
        <div className="flex flex-wrap justify-center gap-2">
          {secondaryAction}
          {action}
        </div>
      ) : null}
    </div>
  );
}

/** Content-shaped loading. A skeleton that matches the real layout avoids the
 *  jump that a centred spinner causes when data lands. */
export function LoadingState({ label = "Loading", rows = 3, localized = false, inline = false }: { label?: string; rows?: number; /** `label` is already in the reader's language (from t()). */ localized?: boolean; /** Inside an existing Panel: skeleton rows without cards of their own. */ inline?: boolean }) {
  const { lang, t } = useLanguage();
  const accessibleLabel = localized || lang === "en" ? label : t("ui.loading", "Loading…");
  return (
    <div role="status" aria-live="polite" aria-busy="true" className="grid gap-3">
      <span className="sr-only">{accessibleLabel}</span>
      {Array.from({ length: rows }).map((_, i) => (
        <div key={i} className={inline ? "px-panel py-3" : "uz-surface p-panel"}>
          <div className="uz-shimmer h-3 w-28 rounded-full bg-weak" />
          <div className="mt-3 uz-shimmer h-6 w-40 rounded-md bg-weak" />
          <div className="mt-3 uz-shimmer h-3 w-full max-w-sm rounded-full bg-weak" />
        </div>
      ))}
    </div>
  );
}

/** Table-shaped loading. `LoadingState` reserves card-shaped rows, which is
 *  the wrong shape for a screen whose ready state is a table: the one-line
 *  placeholder on /dashboard/admin-audit was replaced by a full table and the
 *  page shifted 0.667 CLS, measured in Chrome on deployed staging (00ceb1a7)
 *  with a fresh context:
 *
 *    <DIV>                        y,h 198,390 -> 173,595
 *    <DIV>.dashboard-tabs          y,h 132,54  -> 107,54
 *    <NAV>.admin-user-pagination   y,h 548,40  -> 0,0
 *
 *  Reserving the same head and row count keeps the block the height it will
 *  become, so the tab strip above it and the pagination below it stay put. */
export function TableLoadingState({ label = "Loading", cols = 5, rows = 10 }: { label?: string; cols?: number; rows?: number }) {
  const { lang, t } = useLanguage();
  const accessibleLabel = lang === "en" ? label : t("ui.loading", "Loading…");
  return (
    <div role="status" aria-live="polite" aria-busy="true" className="doctor-table-wrap">
      <span className="sr-only">{accessibleLabel}</span>
      <table className="doctor-priority-table" aria-hidden="true">
        <thead><tr>{Array.from({ length: cols }).map((_, i) => (
          <th key={i} scope="col"><span className="uz-shimmer block h-3 w-20 rounded-full bg-surface-3" /></th>
        ))}</tr></thead>
        <tbody>{Array.from({ length: rows }).map((_, r) => (
          <tr key={r}>{Array.from({ length: cols }).map((_, c) => (
            <td key={c}><span className="uz-shimmer block h-3 w-full max-w-[10rem] rounded-full bg-surface-3" /></td>
          ))}</tr>
        ))}</tbody>
      </table>
    </div>
  );
}
/**
 * Empty, no-results and not-reported — three different statements, kept
 * visibly different because the difference is clinical:
 *
 *   empty         the service answered, and there is nothing (yet)
 *   no-results    there is data, but the reader's search / filters match none
 *                 of it — offers "clear filters"
 *   not-reported  the service did not provide this at all; nothing was shown
 *                 in its place. Never used for a failed request: that is
 *                 ErrorState, which says so and offers a retry.
 *
 * Title and description default to the kit's own words for the variant.
 */
export function EmptyState({
  variant = "empty",
  title,
  description,
  action,
  secondaryAction,
  onClearFilters,
  icon,
  tone,
  inline,
  size,
  className,
}: {
  variant?: "empty" | "no-results" | "not-reported";
  title?: string;
  description?: string;
  action?: ReactNode;
  secondaryAction?: ReactNode;
  /** no-results: shows a "Clear filters" action calling this. */
  onClearFilters?: () => void;
  icon?: ReactNode;
  /** The icon's tone; "success" for an all-clear the service actually stated. */
  tone?: Tone;
  inline?: boolean;
  size?: StateSize;
  className?: string;
}) {
  const { lang } = useLanguage();
  const copy = kitCopy[lang];
  const defaults =
    variant === "no-results"
      ? { title: copy.noResultsTitle, description: copy.noResultsDescription, icon: <SearchX /> }
      : variant === "not-reported"
        ? { title: copy.notReportedTitle, description: copy.notReportedDescription, icon: <CircleDashed /> }
        : { title: copy.emptyTitle, description: copy.emptyDescription, icon: <Inbox /> };
  const clear =
    variant === "no-results" && onClearFilters ? (
      <Button variant="secondary" size="sm" onClick={onClearFilters}>
        <X aria-hidden="true" className="size-4" />
        {copy.clearFilters}
      </Button>
    ) : null;
  return (
    <StateCard
      state={variant}
      icon={icon ?? defaults.icon}
      title={title ?? defaults.title}
      // A caller's own title keeps its own (or no) description; the kit's
      // generic sentence only accompanies the kit's generic title.
      description={description ?? (title ? undefined : defaults.description)}
      action={action ?? clear}
      secondaryAction={action ? (secondaryAction ?? clear) : secondaryAction}
      tone={tone ?? (variant === "not-reported" ? "warning" : "neutral")}
      inline={inline}
      size={size}
      className={className}
    />
  );
}

/**
 * Error state. Names the loading failure and preserves an explicit retry action.
 */
export function ErrorState({
  title = "We could not load this information.",
  description = "The information is unavailable right now. Please try again.",
  heading,
  body,
  onRetry,
  inline,
}: {
  title?: string;
  description?: string;
  /** Already-translated title that replaces the shared one (e.g. a screen-specific failure). */
  heading?: string;
  /** Already-translated description that replaces the shared one. */
  body?: string;
  onRetry?: () => void;
  inline?: boolean;
}) {
  const { ui } = useLanguage();
  return (
    <StateCard
      inline={inline}
      icon={<WifiOff className="size-5" />}
      title={heading ?? ui("sharedStateLoadErrorTitle", title)}
      description={body ?? ui("sharedStateLoadErrorDescription", description)}
      tone="danger"
      role="alert"
      action={
        onRetry ? (
          <Button variant="primary" onClick={onRetry}>
            {ui("sharedStateRetry", "Try again")}
          </Button>
        ) : undefined
      }
    />
  );
}

export function SignedOutState({ description, heading }: { description?: string; /** Already-translated title replacing the shared one. */ heading?: string }) {
  const { ui } = useLanguage();
  /* A session that ENDED while the workspace was in use says so, and says
     what happened to an unsaved edit: kept in this tab, restored after
     sign-in (session.tsx SESSION_ENDED_KEY, plan-section-editor.tsx). */
  const [ended] = useState(() => {
    try { return typeof sessionStorage !== "undefined" && sessionStorage.getItem(SESSION_ENDED_KEY) === "1"; } catch { return false; }
  });
  const [draftKept] = useState(() => {
    try { return typeof sessionStorage !== "undefined" && Object.keys(sessionStorage).some((key) => key.startsWith(PLAN_DRAFT_PREFIX)); } catch { return false; }
  });
  return (
    <StateCard
      data-session-ended={ended ? "true" : undefined}
      data-draft-kept={draftKept ? "true" : undefined}
      icon={<Lock className="size-5" />}
      title={heading ?? (ended ? ui("sharedStateSessionExpiredTitle", "Your session expired — sign in again.") : ui("sharedStateSignedOutTitle", "Sign in to continue."))}
      description={
        description ??
        (ended
          ? draftKept
            ? ui("sharedStateSignedOutDraftKept", "Your unsaved edit was not sent. It is kept in this tab and restored after you sign in.")
            : ui("sharedStateSessionExpiredDescription", "Nothing you did after that moment was saved. Sign in and check the plan's revision.")
          : ui("sharedStateSignedOutDescription", "This information is protected. No clinical data was requested for this session."))
      }
      tone="info"
      action={
        <LinkButton variant="primary" href="/login">
          {ui("sharedStateSignIn", "Sign in securely")}
        </LinkButton>
      }
    />
  );
}

export function ForbiddenState({ description, heading }: { description?: string; /** Already-translated title replacing the shared one. */ heading?: string }) {
  const { ui } = useLanguage();
  return (
    <StateCard
      icon={<ShieldOff className="size-5" />}
      title={heading ?? ui("sharedStateForbiddenTitle", "This workspace is not available for your role.")}
      description={description ?? ui("sharedStateForbiddenDescription", "Your account does not have access here. No clinical data was displayed.")}
      tone="warning"
      role="alert"
      action={
        <LinkButton variant="secondary" href="/dashboard">
          {ui("sharedStateReturn", "Return to your workspace")}
        </LinkButton>
      }
    />
  );
}

/** Inline non-blocking notice used inside a populated page (Align UI Alert, lighter/small). */
export function Notice({ tone = "warning", children }: { tone?: Tone; children: ReactNode }) {
  const status = tone === "danger" ? "error" : tone === "warning" ? "warning" : "information";
  return (
    <Alert role="status" status={status} icon={<AlertTriangle className="size-5" />}>
      {children}
    </Alert>
  );
}

/**
 * PARTIAL DATA (REC-001, REC-002). Some independent sections of a page failed
 * while the rest loaded. The page keeps what it has, names what is missing and
 * says nothing was substituted — a failed count is never shown as zero or as an
 * expected dash without saying so. `sections` are the reader-facing names of
 * the parts that are not shown.
 */
export function PartialDataNotice({ sections, onRetry }: { sections: readonly string[]; onRetry?: () => void }) {
  const { t } = useLanguage();
  if (!sections.length) return null;
  return (
    <Alert
      role="status"
      data-state="partial"
      status="warning"
      size="large"
      title={t("sharedStatePartialTitle", "Part of this page could not be loaded.")}
      action={
        onRetry ? (
          <Button variant="secondary" size="sm" onClick={onRetry}>
            {t("sharedStateRetry", "Try again")}
          </Button>
        ) : undefined
      }
    >
      {fill(t("sharedStatePartialBody", "Not shown: {sections}. Nothing was estimated in its place; the rest of the page loaded normally."), { sections: sections.join(", ") })}
    </Alert>
  );
}

/**
 * TIME CONTEXT (REC-004). When the page itself loaded the data it shows. Use a
 * server timestamp instead whenever the API supplies one; this names the
 * retrieval time and never implies the underlying data is newer than that.
 */
export function LoadedAt({ at, className }: { at: Date | number; className?: string }) {
  const { t, lang } = useLanguage();
  const date = new Date(at);
  const time = formatDateTime(lang, date, { dateStyle: "medium", timeStyle: "short" });
  return (
    <p className={cn("inline-flex items-center gap-1.5 text-xs text-muted-foreground", className)} data-state="loaded-at">
      <Clock aria-hidden="true" className="size-3.5 shrink-0" />
      <time dateTime={date.toISOString()}>{fill(t("sharedStateLoadedAt", "Loaded at {time}"), { time })}</time>
    </p>
  );
}
