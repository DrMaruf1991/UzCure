"use client";

/**
 * Alerts (GET /territory/alerts): red flags and deterioration signals raised
 * by the patient, a caregiver or the patronage nurse. Read-only: clinical
 * disposition remains with an authorised physician, and there is no
 * territorial acknowledge contract.
 *
 * Feed (APP-SPEC archetype E): the figures, then one card — toolbar strip,
 * the alerts grouped under their severity (the service's own severity decides
 * the order: critical first, then by recency), the paged footer. Severity
 * lives in the row's icon and its badge, never in a tinted row.
 */
import { useMemo, useState } from "react";
import { CircleAlert, ShieldCheck, Siren, TriangleAlert } from "lucide-react";

import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { gpCopy } from "@/lib/gp-clinic-copy";
import { cn } from "@/lib/utils";
import { Badge } from "../primitives";
import { EmptyState } from "../states";
import { Select } from "../ui/field";
import { StatCard, StatStrip } from "../ui/layout";
import { WbBody, WbCard, WbHeader } from "../workbench";
import { patientName, unique, usePaged, useTerritory, type AlertItem, type Translate } from "./model";
import { AccessState, ListFooter, ReadError, RowsSkeleton, ToolbarSearch, ToolbarStrip, filterFit } from "./parts";

const SEVERITY_RANK: Readonly<Record<string, number>> = { critical: 0, high: 1, medium: 2, normal: 3, low: 4 };
const ALERT_PAGE = 8;
const WHEN: Intl.DateTimeFormatOptions = { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" };

const isUrgent = (key: string) => key === "critical" || key === "high";
const severityTone = (key: string) => (isUrgent(key) ? "danger" : key === "medium" ? "warning" : "neutral");

function severityText(t: Translate, key: string) {
  return (
    ({
      critical: t("gpAlertSeverityCritical", "Critical"),
      high: t("gpAlertSeverityHigh", "High"),
      medium: t("gpAlertSeverityMedium", "Medium"),
      normal: t("gpAlertSeverityNormal", "Normal"),
      low: t("gpAlertSeverityLow", "Low"),
    } as Record<string, string>)[key] ?? t("gpAlertSeverityUnspecified", "Unspecified")
  );
}

/** The 16px mark that carries the severity at the head of a row or a group. */
function SeverityIcon({ severity, className }: { severity: string; className?: string }) {
  const Icon = isUrgent(severity) ? Siren : severity === "medium" ? TriangleAlert : CircleAlert;
  const tone = isUrgent(severity) ? "text-danger" : severity === "medium" ? "text-warning" : "text-soft-foreground";
  return <Icon aria-hidden="true" className={cn("size-4 shrink-0", tone, className)} />;
}

const bySeverity = (a: AlertItem, b: AlertItem) =>
  (SEVERITY_RANK[a.severity.toLowerCase()] ?? 9) - (SEVERITY_RANK[b.severity.toLowerCase()] ?? 9) || String(b.created_at ?? "").localeCompare(String(a.created_at ?? ""));

export function GpAlerts() {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const read = useTerritory<AlertItem>("/territory/alerts", "GP gp-alerts");
  const [query, setQuery] = useState("");
  const [severity, setSeverity] = useState("");
  const [review, setReview] = useState("");
  const items = read.items;
  const sorted = useMemo(() => [...items].sort(bySeverity), [items]);
  const needle = query.trim().toLocaleLowerCase();
  const rows = sorted.filter((item) => {
    const key = item.severity.toLowerCase();
    if (severity === "urgent" && !isUrgent(key)) return false;
    if (severity && severity !== "urgent" && key !== severity) return false;
    if (review === "awaiting" && item.acknowledged_at) return false;
    if (review === "acknowledged" && !item.acknowledged_at) return false;
    if (!needle) return true;
    return patientName(t, item).toLocaleLowerCase().includes(needle) || (item.message ?? "").toLocaleLowerCase().includes(needle);
  });
  const paged = usePaged(rows, ALERT_PAGE, `${needle}\u0000${severity}\u0000${review}`);
  const severities = unique(items.map((item) => item.severity.toLowerCase())).sort((a, b) => (SEVERITY_RANK[a] ?? 9) - (SEVERITY_RANK[b] ?? 9));
  const titleId = "gp-alerts-title";
  const loading = read.state === "loading";
  const counted = read.state === "ready" || read.state === "empty";

  if (read.state === "signed-out" || read.state === "forbidden") return <AccessState state={read.state} />;

  /* The page's rows under their severity; a group's count is over every row the filters kept. */
  const groups: Array<{ key: string; items: AlertItem[] }> = [];
  for (const item of paged.rows) {
    const key = item.severity.toLowerCase();
    const last = groups[groups.length - 1];
    if (last && last.key === key) last.items.push(item);
    else groups.push({ key, items: [item] });
  }
  const inGroup = (key: string) => rows.filter((item) => item.severity.toLowerCase() === key).length;
  const clear = () => {
    setQuery("");
    setSeverity("");
    setReview("");
  };

  return (
    <div className="@container grid gap-section">
      <StatStrip className="sm:grid-cols-3">
        <StatCard label={copy.alertsOpen} hint={copy.serviceTotalHint} value={read.total} loading={loading} source="summary.total" />
        <StatCard
          label={copy.alertsUrgent}
          hint={copy.alertsUrgentHint}
          value={counted ? items.filter((item) => isUrgent(item.severity.toLowerCase())).length : null}
          loading={loading}
          source="territory/alerts.items[].severity"
        />
        <StatCard
          label={copy.alertsAwaiting}
          hint={copy.alertsAwaitingHint}
          value={counted ? items.filter((item) => !item.acknowledged_at).length : null}
          loading={loading}
          source="territory/alerts.items[].acknowledged_at"
        />
      </StatStrip>

      <WbCard aria-labelledby={titleId}>
        <WbHeader
          titleId={titleId}
          title={t("gpAlertsTitle", "Open territorial alerts")}
          meta={read.state === "ready" ? (rows.length === items.length ? items.length : `${rows.length} / ${items.length}`) : undefined}
          description={t("gpAlertsSummaryNoCount", "Unresolved clinical alerts requiring territorial awareness. Clinical disposition remains with an authorised physician.")}
        />
        {read.state === "ready" ? (
          <ToolbarStrip>
            <ToolbarSearch value={query} onChange={setQuery} placeholder={copy.searchAlerts} fit="many" />
            <Select
              aria-label={copy.severity}
              className={filterFit("many")}
              value={severity}
              onValueChange={setSeverity}
              options={[{ value: "", label: copy.allSeverities }, { value: "urgent", label: copy.urgentOnly }, ...severities.map((value) => ({ value, label: severityText(t, value) }))]}
            />
            <Select
              aria-label={copy.review}
              className={filterFit("many", "lg")}
              value={review}
              onValueChange={setReview}
              options={[
                { value: "", label: copy.anyReview },
                { value: "awaiting", label: t("gpAlertAwaitingReview", "Awaiting clinical-team review") },
                { value: "acknowledged", label: t("gpAlertAcknowledged", "Acknowledged by the clinical team") },
              ]}
            />
          </ToolbarStrip>
        ) : null}
        <WbBody flush>
          {read.state === "loading" ? <RowsSkeleton rows={6} /> : null}
          {read.state === "error" ? <ReadError onRetry={read.retry} /> : null}
          {read.state === "empty" ? (
            <EmptyState
              size="inline"
              tone="success"
              icon={<ShieldCheck />}
              title={t("gpAlertsEmptyTitle", "No open territorial alerts")}
              description={t("gpAlertsEmptyDescription", "No unresolved clinical alert is recorded for the authorised territorial caseload.")}
            />
          ) : null}
          {read.state === "ready" && rows.length ? (
            <div className="grid">
              {groups.map((group) => (
                <section key={group.key} aria-labelledby={`gp-alerts-${group.key}`} className="border-b border-line last:border-b-0">
                  <div className="flex min-h-10 items-center gap-2 border-b border-line bg-surface-2 px-panel py-2">
                    <SeverityIcon severity={group.key} />
                    <h3 id={`gp-alerts-${group.key}`} className="text-label-sm text-foreground">
                      {severityText(t, group.key)}
                    </h3>
                    <span className="text-paragraph-xs text-muted-foreground tabular-nums">{inGroup(group.key)}</span>
                  </div>
                  <ul className="m-0 grid list-none divide-y divide-line p-0">
                    {group.items.map((item) => (
                      <AlertRow key={item.alert_id} item={item} lang={lang} />
                    ))}
                  </ul>
                </section>
              ))}
            </div>
          ) : null}
          {read.state === "ready" && !rows.length ? <EmptyState size="inline" variant="no-results" onClearFilters={clear} /> : null}
        </WbBody>
        {read.state === "ready" && rows.length ? <ListFooter paged={paged} /> : null}
      </WbCard>
    </div>
  );
}

function AlertRow({ item, lang }: { item: AlertItem; lang: LanguageCode }) {
  const { t } = useLanguage();
  const copy = gpCopy[lang];
  const key = item.severity.toLowerCase();
  const type = copy.alertType[item.alert_type] ?? null;
  const acknowledged = Boolean(item.acknowledged_at);
  return (
    <li className="flex min-h-14 items-start gap-3 px-panel py-3" data-alert-id={item.alert_id}>
      <SeverityIcon severity={key} className="mt-0.5" />
      <div className="grid min-w-0 flex-1 gap-1">
        <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5">
          <span className="text-label-sm text-foreground" translate="no">
            {patientName(t, item)}
          </span>
          {type ? <span className="text-paragraph-xs text-muted-foreground">{type}</span> : null}
          {/* On a phone the badge joins the name, so the message keeps the row's width. */}
          <Badge dot tone={severityTone(key)} className="sm:hidden">
            {severityText(t, key)}
          </Badge>
        </div>
        <p className="m-0 text-paragraph-sm text-foreground">{item.message || t("gpAlertNoMessage", "No additional patient message was recorded.")}</p>
        <p className="m-0 flex flex-wrap items-center gap-x-3 gap-y-1 text-paragraph-xs text-muted-foreground">
          {item.created_at ? (
            <time className="tabular-nums" dateTime={item.created_at}>
              {formatDateTime(lang, item.created_at, WHEN)}
            </time>
          ) : null}
          <span className="inline-flex items-center gap-2">
            <span aria-hidden="true" className={cn("size-1.5 shrink-0 rounded-full", acknowledged ? "bg-success" : "bg-warning")} />
            {acknowledged ? t("gpAlertAcknowledged", "Acknowledged by the clinical team") : t("gpAlertAwaitingReview", "Awaiting clinical-team review")}
          </span>
        </p>
      </div>
      <Badge dot tone={severityTone(key)} className="shrink-0 max-sm:hidden">
        {severityText(t, key)}
      </Badge>
    </li>
  );
}
