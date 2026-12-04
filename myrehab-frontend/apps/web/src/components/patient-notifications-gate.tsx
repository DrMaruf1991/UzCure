"use client";

/**
 * Patient notification centre (PAGE-046, NOTIF-001..005).
 *
 *   GET  /patient/notifications?filter_type=all&limit=20&lang=
 *        { unread{count}, important{count}, read{count}, total_count,
 *          notifications[{ id, title, message, type, is_read, is_important,
 *                          created_at, deep_link, category }] }
 *   POST /patient/notifications/{id}/read
 *
 * Before: a list of titles with a "New/Read" word. A notification could not be
 * opened, could not be marked read, and carried no time. The server's
 * `deep_link` (for example "/messages/12" or "/plans/7") was ignored.
 *
 * Now each item shows its time and read state, and offers:
 *   - Open: resolves `deep_link` to the patient's own screen. That screen
 *     fetches the CURRENT server state, so an old plan notice opens the plan as
 *     it is now, never a cached copy. Opening marks the item read.
 *   - Mark as read: read state only. Reading a notification is not an
 *     acknowledgement or a clinical resolution, and nothing here says so.
 * A notice without a link, or with a link to a screen the patient web app does
 * not have, is shown without an Open action rather than a dead link.
 *
 * LAYOUT (round 4, archetype E). The three counts, then one card: the filter
 * strip, and the notices in day groups (a 40px day row, then the notices:
 * a 16px kind icon, the title, the message, the time and at most two badges,
 * and the actions at the end of the row or under it on a phone).
 */
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { ArrowRight, Bell, CalendarClock, Check, CheckCheck, MessageSquare, Pill, ScrollText } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { collectionFrom, countFrom, expectObject, optionalCount, readObject } from "@/lib/payload";
import { useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { patientPagesCopy } from "@/lib/patient-pages-copy";
import { patientUiCopy } from "@/lib/patient-ui-copy";
import { useSession } from "@/components/uz/session";
import { Badge, Button } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { SegmentedControl } from "@/components/uz/ui/choice";
import { WbBody, WbCard, WbHeader, WbList } from "@/components/uz/workbench";
import { cn } from "@/lib/utils";

type Notice = {
  id: number;
  title: string;
  message: string;
  type?: string | null;
  is_read: boolean;
  is_important: boolean;
  created_at: string;
  deep_link?: string | null;
  category?: string | null;
};
type Payload = { unread: number | null; important: number | null; read: number | null; notifications: Notice[]; total_count: number };

type Filter = "all" | "unread" | "important";

/** The notice's kind, as an icon: what it is about before it is read. */
function iconFor(notice: Notice): ReactNode {
  const kind = `${notice.type ?? ""} ${notice.category ?? ""}`;
  if (/message/.test(kind)) return <MessageSquare />;
  if (/teleconsult/.test(kind)) return <CalendarClock />;
  if (/medication/.test(kind)) return <Pill />;
  if (/plan/.test(kind)) return <ScrollText />;
  return <Bell />;
}

const WHEN: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" };

/**
 * The server's resource path → the patient web screen that shows that resource's current state.
 * Unknown shapes return null (no Open action), never a guessed route.
 */
function patientRouteForDeepLink(deepLink: string | null | undefined): string | null {
  if (!deepLink) return null;
  const path = deepLink.split("?")[0];
  const plan = path.match(/^\/plans\/(\d+)$/);
  if (plan) return `/dashboard/patient-plan?plan=${plan[1]}`;
  if (/^\/messages\/\d+$/.test(path)) return "/dashboard/patient-messages";
  if (/^\/teleconsult\/\d+$/.test(path)) return "/dashboard/patient-teleconsult";
  if (/^\/(medications|monitoring\/(vitals|logs|adverse-events))\/\d+$/.test(path)) return "/dashboard/patient-today";
  return null;
}

export function PatientNotificationsGate() {
  const session = useSession();
  const router = useRouter();
  const { lang, t } = useLanguage();
  const copy = patientPagesCopy[lang];
  const ui = patientUiCopy[lang].notifications;
  const [state, setState] = useState<"loading" | "signed-out" | "forbidden" | "error" | "ready">("loading");
  const [payload, setPayload] = useState<Payload | null>(null);
  const [nonce, setNonce] = useState(0);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");

  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      if (session.role !== "patient") return setState("forbidden");
      const response = await apiFetch(`/patient/notifications?filter_type=all&limit=20&lang=${lang}`, { signal: controller.signal });
      if (response.status === 401) return setState("signed-out");
      if (response.status === 403) return setState("forbidden");
      if (!response.ok) throw new Error(`patient/notifications ${response.status}`);
      const body = await readObject<Record<string, unknown>>(response, "patient notifications");
      // A group the server did not send is not a count of zero: it renders "—".
      const tally = (key: string) => {
        const group = body[key];
        if (group === undefined || group === null) return null;
        return optionalCount(expectObject<Record<string, unknown>>(group, `notifications ${key}`).count);
      };
      setPayload({
        unread: tally("unread"),
        important: tally("important"),
        read: tally("read"),
        notifications: collectionFrom<Notice>(body, "notifications list", "notifications", "items"),
        total_count: countFrom(body.total_count),
      });
      setState("ready");
    })().catch(() => {
      if (controller.signal.aborted) return;
      setState("error");
    });
    return () => controller.abort();
  }, [session.role, lang, nonce]);

  const markRead = useCallback(
    async (notice: Notice) => {
      if (notice.is_read) return true;
      setBusyId(notice.id);
      setActionError(null);
      try {
        const response = await apiFetch(`/patient/notifications/${notice.id}/read`, { method: "POST" });
        if (!response.ok) throw new Error(String(response.status));
        setPayload((current) =>
          current
            ? {
                ...current,
                unread: current.unread === null ? null : Math.max(0, current.unread - 1),
                read: current.read === null ? null : current.read + 1,
                notifications: current.notifications.map((item) => (item.id === notice.id ? { ...item, is_read: true } : item)),
              }
            : current,
        );
        return true;
      } catch {
        setActionError(t("ptNotifMarkFailed", "The notification could not be marked as read. Try again."));
        return false;
      } finally {
        setBusyId(null);
      }
    },
    [t],
  );

  if (state === "loading") return <NotificationsSkeleton label={t("ptNotifTitle", "Notifications")} />;
  if (state === "signed-out") return <SignedOutState description={t("ptNotifSignedOut", "Sign in securely to see updates from your care team and rehabilitation plan.")} />;
  if (state === "forbidden") return <ForbiddenState description={t("ptNotifForbidden", "Your current role cannot open patient notifications.")} />;
  if (state === "error" || !payload) return <ErrorState heading={t("notifLoadError", "Could not load notifications")} body={t("ptNotifErrorBody", "Your information was not changed. Try again once the service responds.")} onRetry={() => { setState("loading"); setNonce((n) => n + 1); }} />;

  const unreadLoaded = payload.notifications.filter((notice) => !notice.is_read).length;
  const importantLoaded = payload.notifications.filter((notice) => notice.is_important).length;
  const shown = payload.notifications.filter((notice) => (filter === "unread" ? !notice.is_read : filter === "important" ? notice.is_important : true));
  const titleId = "patient-notifications-title";

  /* Day groups, newest first, in the order the service sent the notices. */
  const dayKey = (iso: string) => {
    const date = new Date(iso);
    return Number.isNaN(date.getTime()) ? "" : `${date.getFullYear()}-${date.getMonth()}-${date.getDate()}`;
  };
  const now = new Date();
  const today = dayKey(now.toISOString());
  const yesterday = dayKey(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1).toISOString());
  const groups: Array<{ key: string; label: string; items: Notice[] }> = [];
  for (const notice of shown) {
    const key = dayKey(notice.created_at);
    let group = groups.find((item) => item.key === key);
    if (!group) {
      const label = !key
        ? ui.undated
        : key === today
          ? ui.today
          : key === yesterday
            ? ui.yesterday
            : formatDateTime(lang, notice.created_at, { weekday: "long", day: "numeric", month: "long" });
      group = { key, label, items: [] };
      groups.push(group);
    }
    group.items.push(notice);
  }

  return (
    <div className="grid min-w-0 gap-section">
      <StatStrip className="grid-cols-3">
        <StatCard label={t("ptNotifUnread", "Unread")} value={payload.unread} source="patient/notifications.unread.count" />
        <StatCard label={t("ptNotifImportant", "Important")} value={payload.important} source="patient/notifications.important.count" />
        <StatCard label={t("ptNotifRead", "Read")} value={payload.read} source="patient/notifications.read.count" />
      </StatStrip>

      {actionError ? <Alert status="error" role="alert">{actionError}</Alert> : null}

      {payload.notifications.length === 0 ? (
        <EmptyState icon={<Bell />} title={t("ptEmptyNotifsTitle", "No notifications yet")} description={t("ptNotifEmptyHint", "When your care team sends an update, it appears here.")} />
      ) : (
        <WbCard aria-labelledby={titleId}>
          <WbHeader
            titleId={titleId}
            title={t("ptNotifRecentTitle", "Your recent notifications")}
            meta={ui.count(payload.notifications.length)}
            description={t("ptNotifBody", "Important updates from your rehabilitation team appear here.")}
          />
          <div className="flex flex-wrap items-center gap-3 border-b border-line px-panel py-3">
            <SegmentedControl<Filter>
              className="w-full sm:w-auto"
              label={copy.showLabel}
              value={filter}
              onChange={setFilter}
              options={[
                { value: "all", label: copy.all },
                { value: "unread", label: unreadLoaded ? `${t("ptNotifUnread", "Unread")} · ${unreadLoaded}` : t("ptNotifUnread", "Unread") },
                { value: "important", label: importantLoaded ? `${t("ptNotifImportant", "Important")} · ${importantLoaded}` : t("ptNotifImportant", "Important") },
              ]}
            />
          </div>
          <WbBody flush className="@container">
            {shown.length === 0 ? (
              <EmptyState size="inline" variant="no-results" icon={<CheckCheck />} title={filter === "unread" ? copy.allRead : undefined} onClearFilters={() => setFilter("all")} />
            ) : (
              groups.map((group, groupIndex) => {
                const groupId = `${titleId}-day-${groupIndex}`;
                return (
                  <section aria-labelledby={groupId} key={group.key || "undated"}>
                    <h3 className="flex h-10 items-center border-b border-line bg-surface-2 px-panel text-label-xs text-muted-foreground first-letter:uppercase" id={groupId}>
                      {group.label}
                    </h3>
                    <WbList className="border-b border-line last:border-b-0">
                      {group.items.map((notice) => {
                        const route = patientRouteForDeepLink(notice.deep_link);
                        const busy = busyId === notice.id;
                        return (
                          <li
                            key={notice.id}
                            data-notification-id={notice.id}
                            data-read={notice.is_read ? "true" : "false"}
                            className="grid min-h-16 min-w-0 grid-cols-[1rem_minmax(0,1fr)] gap-x-3 gap-y-3 px-panel py-4 @2xl:grid-cols-[1rem_minmax(0,1fr)_auto] @2xl:items-center"
                          >
                            {/* The kind as a 16px icon; importance in its colour and a
                                badge, never in a tinted row. */}
                            <span
                              aria-hidden="true"
                              className={cn("relative mt-0.5 self-start [&_svg]:size-4", notice.is_important ? "text-warning" : "text-muted-foreground")}
                            >
                              {iconFor(notice)}
                              {!notice.is_read ? <span className="absolute -top-1 -right-1 size-2 rounded-full bg-primary ring-2 ring-surface-1" /> : null}
                            </span>
                            <div className="grid min-w-0 gap-1">
                              <p className={cn("text-label-sm break-words", notice.is_read ? "font-normal text-muted-foreground" : "text-foreground")}>{notice.title}</p>
                              {notice.message ? <p className="max-w-3xl text-paragraph-sm break-words text-muted-foreground">{notice.message}</p> : null}
                              <div className="flex flex-wrap items-center gap-2">
                                {notice.created_at ? (
                                  <time className="text-paragraph-xs text-muted-foreground tabular-nums" dateTime={notice.created_at}>
                                    {formatDateTime(lang, notice.created_at, WHEN)}
                                  </time>
                                ) : null}
                                {notice.is_important ? <Badge tone="warning">{t("ptNotifImportant", "Important")}</Badge> : null}
                                {!notice.is_read ? (
                                  <Badge tone="brand" dot>
                                    {t("ptNotifNew", "New")}
                                  </Badge>
                                ) : (
                                  <span className="sr-only">{t("ptNotifRead", "Read")}</span>
                                )}
                              </div>
                            </div>
                            {!notice.is_read || route ? (
                              <span className="col-start-2 flex flex-wrap items-center gap-2 @2xl:col-start-3 @2xl:justify-end">
                                {!notice.is_read ? (
                                  <Button data-notification-action="mark-read" size="sm" variant="ghost" disabled={busy || session.readOnly} onClick={() => void markRead(notice)}>
                                    <Check aria-hidden="true" className="size-4" />
                                    {t("ptNotifMarkRead", "Mark as read")}
                                  </Button>
                                ) : null}
                                {route ? (
                                  <Button
                                    size="sm"
                                    variant="secondary"
                                    disabled={busy}
                                    data-href={route}
                                    onClick={async () => {
                                      if (!session.readOnly) await markRead(notice);
                                      router.push(route);
                                    }}
                                  >
                                    {t("ptNotifOpen", "Open")}
                                    <ArrowRight aria-hidden="true" className="size-4" />
                                  </Button>
                                ) : null}
                              </span>
                            ) : null}
                          </li>
                        );
                      })}
                    </WbList>
                  </section>
                );
              })
            )}
          </WbBody>
        </WbCard>
      )}
    </div>
  );
}

/** The page's shape while the notices load: the counts and the rows. */
function NotificationsSkeleton({ label }: { label: string }) {
  const bone = "uz-shimmer rounded-full bg-weak";
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="grid grid-cols-3 gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line">
        {[0, 1, 2].map((cell) => (
          <div className="grid gap-4 bg-surface-1 p-panel" key={cell}>
            <span className={cn(bone, "h-3 w-20")} />
            <span className="uz-shimmer h-7 w-8 rounded-md bg-weak" />
          </div>
        ))}
      </div>
      <WbCard aria-hidden="true" as="div">
        <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
          <span className={cn(bone, "h-4 w-56")} />
        </div>
        {[0, 1, 2, 3, 4].map((row) => (
          <div className="flex min-h-16 items-start gap-3 border-b border-line px-panel py-4 last:border-b-0" key={row}>
            <span className={cn(bone, "size-4 shrink-0")} />
            <span className="grid flex-1 gap-2">
              <span className={cn(bone, "h-3.5 w-1/2")} />
              <span className={cn(bone, "h-3 w-3/4")} />
            </span>
          </div>
        ))}
      </WbCard>
    </div>
  );
}
