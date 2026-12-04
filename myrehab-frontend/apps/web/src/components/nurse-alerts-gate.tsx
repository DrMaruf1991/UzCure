"use client";

/**
 * The nurse's alert stream (GET /notifications/?limit=50), most severe first.
 *
 * Two vocabulary defects were measured here. `alert.priority` printed straight
 * into the uppercase eyebrow, so the backend token was the severity a nurse
 * read in every language; and a read alert was badged with `ptInfoRead`, whose
 * corpus value is "Articles read" / "Статьи прочитаны" — a MyDisease reading
 * counter borrowed onto a clinical alert. Both now use words that mean what
 * they say, in four languages.
 *
 * The order is the server's within one severity; only the severity the server
 * sent moves a row up. The figures are the server's own `total` and
 * `unread_count`, read from the body rather than from items.length.
 *
 * A feed card (workbench grammar): the stream is grouped by that severity —
 * one 40px h3 row per group carrying the severity Badge and its count — and
 * every row states its severity through its icon and, for a screen reader, in
 * words. No row is tinted; unread is a Badge.
 */
import { useEffect, useMemo, useState } from "react";
import { AlertOctagon, AlertTriangle, Bell, ListFilter } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { collectionFrom, countFrom, readObject } from "@/lib/payload";
import { useSession } from "@/components/uz/session";
import { EmptyState, ErrorState, ForbiddenState, LoadingState, SignedOutState } from "@/components/uz/states";
import { Absent, Badge } from "@/components/uz/primitives";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { Select } from "@/components/uz/ui/field";
import { WbBody, WbCard, WbFooter, WbHeader, WbList, WbListRow } from "@/components/uz/workbench";
import { severityLabel, severityTone } from "@/components/uz/care-severity";
import { formatDateTime } from "@/lib/i18n/datetime";
import { useLanguage } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { communityCareCopy } from "@/lib/community-care-copy";
import { nurseUiCopy } from "@/lib/nurse-ui-copy";

type Alert = { id: number; title: string; body: string; priority: string; read: boolean; created_at?: string | null };
type Payload = { total: number; unread_count: number; items: Alert[] };
type Filter = "all" | "unread";

/* Lower is more severe; an unlisted severity sorts with "unspecified", after the known ones. */
const SEVERITY_RANK: Readonly<Record<string, number>> = { critical: 0, high: 1, medium: 2, moderate: 2, normal: 3, routine: 3, low: 4 };
const rankOf = (value: unknown) => SEVERITY_RANK[String(value ?? "").trim().toLowerCase()] ?? 5;

export function NurseAlertsGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const copy = communityCareCopy[lang];
  const ui = nurseUiCopy[lang];
  const [state, setState] = useState<"loading" | "signed-out" | "forbidden" | "error" | "ready">("loading");
  const [payload, setPayload] = useState<Payload | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [filter, setFilter] = useState<Filter>("all");

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        if (session.role !== "nurse") return active && setState("forbidden");
        const response = await apiFetch("/notifications/?limit=50");
        if (response.status === 401) return active && setState("signed-out");
        if (response.status === 403) return active && setState("forbidden");
        if (!response.ok) throw new Error("notifications");
        const body = await readObject<Record<string, unknown>>(response, "nurse alerts");
        const items = collectionFrom<Alert>(body, "nurse alert items", "items", "notifications");
        if (active) {
          setPayload({ total: countFrom(body.total, items.length), unread_count: countFrom(body.unread_count), items });
          setState("ready");
        }
      } catch {
        if (active) setState("error");
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [session.role, reloadKey]);

  const sorted = useMemo(
    () => (payload?.items ?? []).map((alert, index) => ({ alert, index })).sort((a, b) => rankOf(a.alert.priority) - rankOf(b.alert.priority) || a.index - b.index).map(({ alert }) => alert),
    [payload],
  );

  const titleId = "nurse-alerts-title";
  const title = t("navNurseAlerts", "Alerts");
  const figureLabels = [title, t("menuUnread", "Unread"), copy.urgentAlerts];
  const strip = "sm:grid-cols-3";

  if (state === "signed-out") return <SignedOutState description={t("nurseAlertsSignedOut", "Sign in securely to view alerts addressed to your nursing account.")} />;
  if (state === "forbidden") return <ForbiddenState description={t("nurseAlertsForbidden", "Your current role cannot open the nurse alert stream.")} />;
  if (state === "loading" || state === "error" || !payload) {
    return (
      <div className="grid gap-section">
        {state === "loading" ? (
          <StatStrip className={strip}>
            {figureLabels.map((label) => (
              <StatCard key={label} label={label} value={null} loading />
            ))}
          </StatStrip>
        ) : null}
        <WbCard aria-labelledby={titleId}>
          <WbHeader titleId={titleId} title={title} />
          <WbBody flush className={state === "loading" ? "py-3" : undefined}>
            {state === "loading" ? (
              <LoadingState label={t("nurseLoading", "Loading…")} rows={4} localized inline />
            ) : (
              <ErrorState inline onRetry={() => setReloadKey((key) => key + 1)} />
            )}
          </WbBody>
        </WbCard>
      </div>
    );
  }

  const rows = filter === "unread" ? sorted.filter((alert) => !alert.read) : sorted;
  const urgent = payload.items.filter((alert) => rankOf(alert.priority) <= 1).length;
  /* Runs of one severity rank, in the sorted order: each becomes a group. */
  const groups: Array<{ rank: number; priority: string; alerts: Alert[] }> = [];
  for (const alert of rows) {
    const rank = rankOf(alert.priority);
    const last = groups[groups.length - 1];
    if (last && last.rank === rank) last.alerts.push(alert);
    else groups.push({ rank, priority: alert.priority, alerts: [alert] });
  }
  const unspecified = t("gpAlertSeverityUnspecified", "Unspecified");

  return (
    <div className="grid gap-section">
      <StatStrip aria-label={title} className={strip}>
        {/* `total` and `unread_count` are the SERVER's own counts. */}
        <StatCard label={figureLabels[0]} value={payload.total} source="total" />
        <StatCard
          label={figureLabels[1]}
          value={<span className={payload.unread_count ? "text-warning" : undefined}>{payload.unread_count}</span>}
          source="unread_count"
        />
        <StatCard label={figureLabels[2]} value={<span className={urgent ? "text-danger" : undefined}>{urgent}</span>} source="notifications.items[].priority" />
      </StatStrip>

      <WbCard aria-labelledby={titleId}>
        <WbHeader
          titleId={titleId}
          title={title}
          meta={payload.items.length || undefined}
          actions={
            payload.items.length ? (
              <Select
                className="w-44"
                size="sm"
                icon={<ListFilter />}
                aria-label={ui.filterLabel}
                value={filter}
                onValueChange={(next) => setFilter(next as Filter)}
                options={[
                  { value: "all", label: t("nurseFilterAll", "All") },
                  { value: "unread", label: t("menuUnread", "Unread") },
                ]}
              />
            ) : undefined
          }
        />
        <WbBody flush>
          {!payload.items.length ? (
            <EmptyState size="inline" icon={<Bell />} title={t("nurseAlertsEmptyTitle", "No alerts")} description={t("nurseAlertsEmptyBody", "Notifications and red-flag alerts for you appear here.")} />
          ) : groups.length ? (
            groups.map((group) => {
              const tone = severityTone(group.priority);
              const label = severityLabel(t, group.priority) ?? unspecified;
              const groupId = `nurse-alerts-group-${group.rank}`;
              return (
                <section key={group.rank} aria-labelledby={groupId} className="border-b border-line last:border-b-0">
                  <h3 id={groupId} className="flex min-h-10 items-center gap-2 border-b border-line bg-surface-2 px-panel text-label-sm text-foreground">
                    <Badge tone={tone} dot>
                      {label}
                    </Badge>
                    <span className="text-paragraph-xs text-muted-foreground tabular-nums">{group.alerts.length}</span>
                  </h3>
                  <WbList>
                    {group.alerts.map((alert) => (
                      <AlertRow key={alert.id} alert={alert} />
                    ))}
                  </WbList>
                </section>
              );
            })
          ) : (
            <EmptyState size="inline" variant="no-results" title={copy.noUnreadAlerts} onClearFilters={() => setFilter("all")} />
          )}
        </WbBody>
        {payload.items.length ? (
          <WbFooter>
            <p className="text-paragraph-xs text-muted-foreground">{ui.alertsFootnote}</p>
          </WbFooter>
        ) : null}
      </WbCard>
    </div>
  );
}

/** One alert: its severity icon, the title, the service's text, when, and whether it was read. */
function AlertRow({ alert }: { alert: Alert }) {
  const { lang, t } = useLanguage();
  const tone = severityTone(alert.priority);
  const Icon = tone === "danger" ? AlertOctagon : tone === "warning" ? AlertTriangle : Bell;
  const when = alert.created_at ? formatDateTime(lang, alert.created_at, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
  return (
    <WbListRow data-alert-id={alert.id} data-read={alert.read ? "true" : "false"} className="items-start">
      <Icon aria-hidden="true" className={cn("mt-0.5 size-4 shrink-0", tone === "danger" ? "text-danger" : tone === "warning" ? "text-warning" : "text-soft-foreground")} />
      <div className="grid min-w-0 flex-1 gap-1">
        <p className="text-label-sm text-foreground">
          <span className="sr-only">{severityLabel(t, alert.priority) ?? t("gpAlertSeverityUnspecified", "Unspecified")}: </span>
          {alert.title || t("nurseAlertNoTitle", "Alert recorded without a title")}
        </p>
        {alert.body ? <p className="max-w-4xl text-paragraph-sm text-muted-foreground">{alert.body}</p> : null}
        <p className="text-paragraph-xs text-muted-foreground">
          {when ? (
            <time dateTime={alert.created_at ?? undefined} className="tabular-nums">
              {when}
            </time>
          ) : (
            <Absent label={t("nurseTimeNotRecorded", "No time recorded")} />
          )}
        </p>
      </div>
      <span className="shrink-0">
        {alert.read ? (
          <span className="text-paragraph-xs text-muted-foreground">{t("nurseAlertRead", "Read")}</span>
        ) : (
          <Badge tone="brand" dot>
            {t("menuUnread", "Unread")}
          </Badge>
        )}
      </span>
    </WbListRow>
  );
}
