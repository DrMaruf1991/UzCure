"use client";

/**
 * The header bell, for every workspace that has a feed of its own.
 *
 *   doctor        the unread count from GET /inbox/unread-count (shared with
 *                 the Inbox menu badge), and on open the head of the inbox
 *                 feed itself — GET /inbox/?status_filter=all, the same request
 *                 and server ordering the Inbox's alert view uses.
 *   patient       GET /patient/notifications            → Notifications
 *   nurse         GET /notifications/                   → Alerts
 *   caregiver     GET /caregivers/my/alerts (red flags) → Red flags
 *   gp            GET /territory/alerts                 → Clinical alerts
 *   clinic admin  GET /clinic/join-requests (doctors' pending requests) → Join requests,
 *                 and the head of GET /inbox/ (the notices addressed to the
 *                 administrator, e.g. the RC-5 daily generation budget alert)
 *
 * Each is the same request that role's own page makes, read here only for its
 * head; nothing is re-ranked, and the popover is a window onto that page,
 * which stays the place where items are read and acted on. The system
 * administrator has no per-user feed, so no bell.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { Menu } from "@base-ui/react/menu";
import { ArrowRight, Bell, BellOff } from "lucide-react";

import { apiFetch, apiHeaders, apiUrl } from "@/lib/api";
import { clinicianFacingInboxText } from "@/lib/inbox-text";
import { localeWordedNotice } from "@/lib/notification-copy";
import { fill, useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { shellCopy } from "@/lib/shell-copy";
import { cn } from "@/lib/utils";
import type { WorkspaceRole } from "../nav";
import { useInboxUnread } from "./inbox-unread";
import { onNavClick } from "./nav-watchdog";

type Row = { id: string; title: string; body?: string | null; tone: "critical" | "high" | "normal"; unread: boolean; at?: string | null };
type FeedState = { state: "idle" | "loading" | "ready" | "failed"; rows: Row[] };

const PREVIEW = 6;
const WHEN: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" };

const dotTone: Record<Row["tone"], string> = { critical: "bg-danger", high: "bg-warning", normal: "bg-primary" };

function tone(value: unknown): Row["tone"] {
  const v = String(value ?? "").toLowerCase();
  if (v === "critical" || v === "urgent") return "critical";
  if (v === "high" || v === "important") return "high";
  return "normal";
}

const list = (value: unknown): Record<string, unknown>[] => (Array.isArray(value) ? (value as Record<string, unknown>[]) : []);
/** A count the server sent as a number or as `{ count }`; anything else is unknown, never 0. */
const countIn = (value: unknown): number | null => {
  if (typeof value === "number") return value;
  if (value && typeof value === "object" && typeof (value as { count?: unknown }).count === "number") return (value as { count: number }).count;
  return null;
};
const str = (value: unknown): string | null => (typeof value === "string" && value ? value : null);

type Translate = (key: string, fallback?: string) => string;
type Parse = (body: Record<string, unknown>, lang: LanguageCode, t: Translate) => { count: number | null; rows: Row[] };
type Source = {
  path: (lang: LanguageCode) => string;
  href: string;
  parse: Parse;
  /** A second feed whose head is shown beside the first (newest first). */
  also?: { path: (lang: LanguageCode) => string; parse: Parse };
};

/* One inbox item as a bell row. A type the interface words itself
   (lib/notification-copy) is read from the locale files with the server's
   parameters; any other keeps the server's localized text. */
function inboxRow(item: Record<string, unknown>, lang: LanguageCode, t: Translate, fallbackTitle: string): Row {
  const worded = localeWordedNotice(item, t);
  return {
    id: String(item.item_id),
    title: worded ? worded.title : str(item.title) ? clinicianFacingInboxText(String(item.title), lang) : fallbackTitle,
    body: worded ? worded.body : str(item.body) ? clinicianFacingInboxText(String(item.body), lang) : null,
    tone: tone(item.severity),
    unread: !item.is_read,
    at: str(item.created_at),
  };
}
const inboxPath = (lang: LanguageCode) => `/inbox/?${new URLSearchParams({ status_filter: "all", lang, page: "1", limit: String(PREVIEW) }).toString()}`;

/* The request each role's own alerts page makes, and how to read its head. */
const SOURCES: Partial<Record<WorkspaceRole, Source>> = {
  patient: {
    path: (lang) => `/patient/notifications?filter_type=all&limit=${PREVIEW}&lang=${lang}`,
    href: "/dashboard/patient-notifications",
    parse: (body) => ({
      // /patient/notifications answers `unread: { count }` (patient-notifications-gate's tally).
      count: countIn(body.unread),
      rows: list(body.notifications).map((n) => ({ id: String(n.id), title: str(n.title) ?? "", body: str(n.message), tone: n.is_important ? "high" : "normal", unread: !n.is_read, at: str(n.created_at) })),
    }),
  },
  nurse: {
    path: () => `/notifications/?limit=${PREVIEW}`,
    href: "/dashboard/nurse-alerts",
    parse: (body) => ({
      count: countIn(body.unread_count),
      rows: list(body.items).map((a) => ({ id: String(a.id), title: str(a.title) ?? "", body: str(a.body), tone: tone(a.priority), unread: !a.read, at: str(a.created_at) })),
    }),
  },
  caregiver: {
    path: () => `/caregivers/my/alerts?limit=${PREVIEW}&alert_type=red_flag`,
    href: "/dashboard/caregiver-red-flags",
    parse: (body) => {
      const rows = list(body.alerts).map((a) => ({ id: String(a.id), title: str(a.title) ?? "", body: str(a.message), tone: tone(a.severity), unread: !a.read_at, at: str(a.created_at) }));
      return { count: countIn(body.unread_count) ?? rows.filter((r) => r.unread).length, rows };
    },
  },
  gp: {
    path: () => "/territory/alerts",
    href: "/dashboard/gp-alerts",
    parse: (body) => {
      const items = list(body.items);
      const summary = body.summary as Record<string, unknown> | undefined;
      return {
        count: typeof summary?.unacknowledged === "number" ? summary.unacknowledged : items.filter((a) => !a.acknowledged_at).length,
        rows: items.slice(0, PREVIEW).map((a) => ({ id: String(a.alert_id), title: str(a.patient_name) ?? `#${a.patient_id}`, body: str(a.message), tone: tone(a.severity), unread: !a.acknowledged_at, at: str(a.created_at) })),
      };
    },
  },
  clinic_admin: {
    path: () => "/clinic/join-requests?status_filter=all&initiated_by=all",
    href: "/dashboard/clinic-requests",
    parse: (body, lang) => {
      // A doctor's own request that the clinic has not answered yet.
      const pending = list(body.requests).filter((r) => r.status === "invited" && r.initiated_by === "doctor");
      return {
        count: pending.length,
        rows: pending.slice(0, PREVIEW).map((r) => ({
          id: String(r.id),
          title: str(r.doctor_name) ?? `#${r.doctor_user_id}`,
          body: [shellCopy[lang].joinRequest, str(r.doctor_specialty)].filter(Boolean).join(" · "),
          tone: "normal",
          unread: true,
          at: str(r.created_at),
        })),
      };
    },
    also: {
      path: inboxPath,
      parse: (body, lang, t) => ({
        count: typeof body.unread_count === "number" ? body.unread_count : null,
        rows: list(body.items).map((item) => inboxRow(item, lang, t, shellCopy[lang].notifications)),
      }),
    },
  },
};

export function NotificationsMenu({ role }: { role: WorkspaceRole }) {
  if (role === "doctor") return <DoctorNotifications />;
  const source = SOURCES[role];
  return source ? <RoleNotifications source={source} /> : null;
}

function DoctorNotifications() {
  const { lang, t } = useLanguage();
  const copy = shellCopy[lang];
  const unread = useInboxUnread();
  const [feed, setFeed] = useState<FeedState>({ state: "idle", rows: [] });

  const load = useCallback(async () => {
    setFeed((current) => ({ state: "loading", rows: current.rows }));
    try {
      const response = await apiFetch(inboxPath(lang));
      if (!response.ok) throw new Error(`inbox ${response.status}`);
      const body = (await response.json()) as { items?: unknown };
      setFeed({
        state: "ready",
        rows: list(body.items)
          .slice(0, PREVIEW)
          .map((item) => inboxRow(item, lang, t, copy.notifications)),
      });
    } catch {
      setFeed({ state: "failed", rows: [] });
    }
  }, [lang, t, copy.notifications]);

  return (
    <BellPopover
      count={unread.unread}
      feed={feed}
      href="/dashboard/inbox?view=alerts"
      footer={copy.notificationsAll}
      onOpen={() => {
        void load();
        unread.refresh();
      }}
    />
  );
}

/* Every route mounts its own shell, so without this each menu click would
   re-request the bell's feed. A read younger than 30 s is reused on mount (the
   same window InboxUnreadProvider uses for the doctor's count); opening the
   bell always reads afresh. */
const FRESH_MS = 30_000;
const bellCache = new Map<string, { at: number; count: number | null; rows: Row[] }>();

function RoleNotifications({ source }: { source: Source }) {
  const { lang, t } = useLanguage();
  /* The translator is read through a ref, not a dependency: its identity
     changes when the full corpus arrives, and re-running the read then aborted
     the bell's own request mid-flight (net::ERR_ABORTED on every role's feed). */
  const tRef = useRef(t);
  useEffect(() => {
    tRef.current = t;
  }, [t]);
  const path = source.path(lang);
  const [feed, setFeed] = useState<FeedState>(() => {
    const hit = bellCache.get(path);
    return hit ? { state: "ready", rows: hit.rows } : { state: "idle", rows: [] };
  });
  const [count, setCount] = useState<number | null>(() => bellCache.get(path)?.count ?? null);
  const [nonce, setNonce] = useState(0);

  // Read on mount for the badge (unless a fresh read is cached), and again
  // whenever the bell opens.
  useEffect(() => {
    const hit = bellCache.get(path);
    if (nonce === 0 && hit && Date.now() - hit.at < FRESH_MS) return;
    const controller = new AbortController();
    let cancelled = false;
    const timeout = window.setTimeout(() => controller.abort(), 12_000);
    (async () => {
      /* A plain fetch, not apiFetch: the bell is advisory, and apiFetch
         answers a 401 by ending the whole workspace session. A bell whose
         feed is refused (a role the endpoint does not serve, a stale cookie
         the page's own reads will refresh) must fail quietly into its own
         "could not be loaded" line, never sign the reader out. */
      const read = async (feedPath: string, parse: Parse) => {
        const response = await fetch(apiUrl(feedPath), { credentials: "include", headers: apiHeaders(), signal: controller.signal });
        if (!response.ok) throw new Error(`bell ${response.status}`);
        const body = (await response.json()) as unknown;
        return parse(body && typeof body === "object" ? (body as Record<string, unknown>) : {}, lang, tRef.current);
      };
      const feeds = await Promise.all([read(path, source.parse), ...(source.also ? [read(source.also.path(lang), source.also.parse)] : [])]);
      /* Newest first across the feeds; a count any feed cannot state is unknown, never 0. */
      const rows = feeds
        .flatMap((parsed) => parsed.rows)
        .sort((a, b) => (Date.parse(b.at ?? "") || 0) - (Date.parse(a.at ?? "") || 0))
        .slice(0, PREVIEW);
      const count = feeds.some((parsed) => parsed.count === null) ? null : feeds.reduce((sum, parsed) => sum + (parsed.count ?? 0), 0);
      bellCache.set(path, { at: Date.now(), count, rows });
      setCount(count);
      setFeed({ state: "ready", rows });
    })()
      .catch(() => {
        // Only this effect's own cleanup is silent; a timeout is a failure.
        if (cancelled) return;
        setFeed((current) => ({ state: "failed", rows: current.rows }));
      })
      .finally(() => window.clearTimeout(timeout));
    return () => {
      cancelled = true;
      controller.abort();
    };
  }, [source, path, lang, nonce]);

  return (
    <BellPopover
      count={count}
      feed={feed}
      href={source.href}
      footer={shellCopy[lang].notificationsSeeAll}
      onOpen={() => {
        setFeed((current) => ({ state: "loading", rows: current.rows }));
        setNonce((value) => value + 1);
      }}
    />
  );
}

function BellPopover({ count, feed, href, footer, onOpen }: { count: number | null; feed: FeedState; href: string; footer: string; onOpen: () => void }) {
  const { lang } = useLanguage();
  const copy = shellCopy[lang];
  const label = count !== null && count > 0 ? `${copy.notifications}: ${fill(copy.unread, { n: count })}` : copy.notifications;

  return (
    <Menu.Root
      onOpenChange={(open) => {
        if (open) onOpen();
      }}
    >
      <Menu.Trigger
        data-testid="shell-notifications"
        aria-label={label}
        title={copy.notifications}
        className="relative grid size-10 place-content-center rounded-[10px] text-muted-foreground transition-colors duration-200 hover:bg-weak hover:text-foreground data-popup-open:bg-weak data-popup-open:text-foreground"
      >
        <Bell aria-hidden="true" className="size-5" />
        {count !== null && count > 0 ? (
          <span aria-hidden="true" className="tabular absolute top-1 right-1 grid h-4 min-w-4 place-content-center rounded-full bg-danger-solid px-1 text-[0.625rem] leading-none font-semibold text-on-solid ring-2 ring-surface-1">
            {count > 9 ? "9+" : count}
          </span>
        ) : null}
      </Menu.Trigger>
      <Menu.Portal>
        <Menu.Positioner sideOffset={8} align="end" className="z-[var(--uz-z-menu)] outline-none">
          <Menu.Popup className="uz-popup flex w-[min(24rem,calc(100vw-1.5rem))] flex-col rounded-xl bg-surface-1 text-foreground shadow-regular-md ring-1 ring-inset ring-line outline-none">
            <div className="flex items-center justify-between gap-3 border-b border-line px-4 py-3">
              <p className="text-label-sm text-foreground">{copy.notifications}</p>
              {count !== null && count > 0 ? (
                <span className="tabular rounded-sm bg-primary-soft px-2 py-0.5 text-xs font-medium text-primary-soft-foreground">{fill(copy.unread, { n: count })}</span>
              ) : null}
            </div>
            <div className="grid max-h-[min(24rem,60dvh)] gap-px overflow-y-auto p-1.5" aria-busy={feed.state === "loading"}>
              {(feed.state === "loading" || feed.state === "idle") && feed.rows.length === 0
                ? [0, 1, 2].map((row) => (
                    <div key={row} className="flex gap-3 px-2.5 py-2.5" aria-hidden="true">
                      <span className="mt-1.5 size-2 shrink-0 rounded-full bg-surface-3" />
                      <span className="grid flex-1 gap-1.5">
                        <span className="h-3.5 w-3/5 animate-pulse rounded-full bg-surface-3" />
                        <span className="h-3 w-4/5 animate-pulse rounded-full bg-surface-3" />
                      </span>
                    </div>
                  ))
                : null}
              {feed.state === "failed" ? (
                <p className="px-2.5 py-4 text-paragraph-sm text-danger" role="alert">
                  {copy.notificationsFailed}
                </p>
              ) : null}
              {feed.state === "ready" && feed.rows.length === 0 ? (
                <div className="grid justify-items-center gap-2 px-2.5 py-6 text-center">
                  <span aria-hidden="true" className="grid size-10 place-content-center rounded-full bg-weak text-soft-foreground">
                    <BellOff className="size-5" />
                  </span>
                  <p className="text-paragraph-sm text-muted-foreground">{copy.notificationsEmpty}</p>
                </div>
              ) : null}
              {feed.rows.map((row) => (
                <Menu.LinkItem
                  key={row.id}
                  render={<Link href={href} prefetch={false} onClick={onNavClick(href)} />}
                  className="flex cursor-pointer gap-3 rounded-sm px-2.5 py-2.5 text-left no-underline outline-none transition-colors duration-200 data-highlighted:bg-weak"
                >
                  <span aria-hidden="true" className={cn("mt-1.5 size-2 shrink-0 rounded-full", row.unread ? dotTone[row.tone] : "bg-surface-3")} />
                  <span className="grid min-w-0 flex-1 gap-0.5">
                    <span className={cn("text-sm break-words text-foreground", row.unread && "font-medium")}>{row.title || copy.notifications}</span>
                    {row.body ? <span className="line-clamp-2 text-xs break-words text-muted-foreground">{row.body}</span> : null}
                    {row.at ? (
                      <time className="text-xs text-soft-foreground" dateTime={row.at}>
                        {formatDateTime(lang, row.at, WHEN)}
                      </time>
                    ) : null}
                  </span>
                </Menu.LinkItem>
              ))}
            </div>
            <div className="border-t border-line p-1.5">
              <Menu.LinkItem
                render={<Link href={href} prefetch={false} onClick={onNavClick(href)} />}
                className="flex h-9 items-center justify-center gap-1.5 rounded-sm text-sm font-medium text-primary no-underline outline-none data-highlighted:bg-weak"
              >
                {footer}
                <ArrowRight aria-hidden="true" className="size-4" />
              </Menu.LinkItem>
            </div>
          </Menu.Popup>
        </Menu.Positioner>
      </Menu.Portal>
    </Menu.Root>
  );
}
