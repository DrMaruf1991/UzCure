"use client";

/**
 * A caregiver's alerts — reminders, red flags — in the workspace's one feed
 * shape (APP-SPEC archetype E): the figures on a StatStrip, then one card
 * whose rows each say what happened, when, how serious, and whether it has
 * been read, grouped by day.
 *
 * Caregiver density (mandate §11): the message is never clamped, because it
 * is the sentence a relative acts on. Severity is a word first and a colour
 * second — the type mark and a Badge, never a tinted row — because roughly one
 * reader in twelve cannot separate these hues, and a caregiver is not a
 * clinician.
 *
 * Also the safety-guidance card the red-flags page keeps beside its feed.
 */
import type { ReactNode } from "react";
import {
  Activity,
  Bell,
  CalendarClock,
  CircleSlash,
  ClipboardList,
  Dumbbell,
  LineChart,
  Pill,
  TriangleAlert,
} from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { cn } from "@/lib/utils";
import { communityCareCopy } from "@/lib/community-care-copy";
import { caregiverUiCopy } from "@/lib/caregiver-ui-copy";
import { Badge } from "./primitives";
import { EmptyState } from "./states";
import { StatCard, StatStrip } from "./ui/layout";
import { WbBody, WbCard, WbHeader } from "./workbench";

export type CareAlertRow = {
  id: number | string;
  title: string;
  message?: string | null;
  whenIso?: string | null;
  /** The read state, in words ("Read", "Needs clinician attention"). */
  state: string;
  unread: boolean;
  severity: string;
  tone: "danger" | "warning" | "neutral";
  /** The backend alert_type: chooses the row's mark, never printed. */
  kind?: string | null;
};

export type CareFigure = { label: string; value: number | null; source: string; hint?: string };

const TONE_TEXT: Record<CareAlertRow["tone"], string> = {
  danger: "text-danger",
  warning: "text-warning",
  neutral: "text-soft-foreground",
};

/** The row's 16px mark: what kind of alert it is. */
function KindIcon({ kind, tone }: { kind?: string | null; tone: CareAlertRow["tone"] }) {
  const value = (kind ?? "").trim().toLowerCase();
  const Icon =
    value === "red_flag"
      ? TriangleAlert
      : value.startsWith("medication")
        ? Pill
        : value.startsWith("exercise")
          ? Dumbbell
          : value.startsWith("vital")
            ? Activity
            : value.startsWith("appointment")
              ? CalendarClock
              : value === "missed_task"
                ? CircleSlash
                : value.startsWith("progress")
                  ? LineChart
                  : value.startsWith("plan")
                    ? ClipboardList
                    : tone === "danger"
                      ? TriangleAlert
                      : Bell;
  return <Icon aria-hidden="true" className={cn("size-4 shrink-0", TONE_TEXT[tone])} />;
}

/** yyyy-mm-dd in the reader's own time zone, or null for an unreadable date. */
function dayKey(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return null;
  return `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, "0")}-${String(date.getDate()).padStart(2, "0")}`;
}

export function CareAlertFeed({
  titleId,
  title,
  description,
  figures,
  rows,
  empty,
  emptyIcon,
  emptyTone,
  actions,
  aside,
}: {
  titleId: string;
  title: string;
  description: string;
  figures: CareFigure[];
  rows: CareAlertRow[];
  /** The empty sentence (the service answered and there is nothing). */
  empty: string;
  emptyIcon?: ReactNode;
  emptyTone?: "neutral" | "success";
  /** Header controls (a filter). */
  actions?: ReactNode;
  /** A side column beside the feed (22.5rem). */
  aside?: ReactNode;
}) {
  const { lang } = useLanguage();
  const ui = caregiverUiCopy[lang];
  const care = communityCareCopy[lang];
  const now = new Date();
  const today = dayKey(now.toISOString());
  const yesterday = dayKey(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1).toISOString());

  /* Day groups in the order the service sent the rows (newest first). */
  const groups: { key: string; label: string; rows: CareAlertRow[] }[] = [];
  for (const row of rows) {
    const key = dayKey(row.whenIso) ?? "none";
    let group = groups.find((item) => item.key === key);
    if (!group) {
      const label =
        key === today
          ? ui.today
          : key === yesterday
            ? care.yesterday
            : key === "none"
              ? ui.noDate
              : formatDateTime(lang, row.whenIso, { day: "numeric", month: "long", year: "numeric" });
      group = { key, label, rows: [] };
      groups.push(group);
    }
    group.rows.push(row);
  }

  const feed = (
    <WbCard aria-labelledby={titleId}>
      <WbHeader actions={actions} description={description} meta={rows.length} title={title} titleId={titleId} />
      <WbBody flush>
        {rows.length ? (
          groups.map((group) => (
            <section aria-labelledby={`${titleId}-${group.key}`} key={group.key}>
              <div className="flex min-h-10 items-center justify-between gap-3 border-b border-line bg-surface-2 px-panel py-2">
                <h3 className="text-foreground" id={`${titleId}-${group.key}`}>
                  {group.label}
                </h3>
                <span className="text-paragraph-xs text-muted-foreground tabular-nums">{group.rows.length}</span>
              </div>
              <ul className="m-0 grid list-none divide-y divide-line border-b border-line p-0">
                {group.rows.map((row) => (
                  <li className="flex min-w-0 gap-3 px-panel py-4" key={row.id}>
                    <span className="grid h-6 shrink-0 place-content-center">
                      <KindIcon kind={row.kind} tone={row.tone} />
                    </span>
                    <div className="grid min-w-0 flex-1 gap-1">
                      <div className="flex min-w-0 flex-wrap items-start justify-between gap-x-3 gap-y-1">
                        <h4 className="min-w-0 flex-1 basis-60 text-paragraph-sm text-foreground">
                          {row.unread ? <span aria-hidden="true" className="mr-2 inline-block size-2 rounded-full bg-primary align-middle" /> : null}
                          {row.title}
                        </h4>
                        <Badge className="shrink-0" dot tone={row.tone}>
                          {row.severity}
                        </Badge>
                      </div>
                      {row.message ? <p className="m-0 max-w-3xl text-paragraph-sm text-foreground">{row.message}</p> : null}
                      <p className="m-0 flex flex-wrap items-center gap-x-2 text-paragraph-xs text-muted-foreground">
                        {row.whenIso && dayKey(row.whenIso) ? (
                          <>
                            <time className="tabular-nums" dateTime={row.whenIso}>
                              {formatDateTime(lang, row.whenIso, { hour: "2-digit", minute: "2-digit" })}
                            </time>
                            <span aria-hidden="true">·</span>
                          </>
                        ) : null}
                        <span className={row.unread ? "text-foreground" : undefined}>{row.state}</span>
                      </p>
                    </div>
                  </li>
                ))}
              </ul>
            </section>
          ))
        ) : (
          <EmptyState icon={emptyIcon} size="inline" title={empty} tone={emptyTone} />
        )}
      </WbBody>
    </WbCard>
  );

  return (
    <div className="grid min-w-0 gap-section">
      <StatStrip className={figures.length > 2 ? "sm:grid-cols-3" : "sm:grid-cols-2"}>
        {figures.map((figure) => (
          <StatCard hint={figure.hint} key={figure.label} label={figure.label} source={figure.source} value={figure.value} />
        ))}
      </StatStrip>
      {aside ? (
        <div className="@container min-w-0">
          <div className="grid min-w-0 gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem]">
            {feed}
            {aside}
          </div>
        </div>
      ) : (
        feed
      )}
    </div>
  );
}

/**
 * Beside the live red-flag feed. This used to be a static emergency list ("call an ambulance now if you see"
 * chest pain, weakness, breathing, consciousness, bleeding; a tel:103 button) and a static "message the care
 * team if" list (fever above 38°C, ...): hardcoded clinical red-flag content, removed by owner decision
 * 2026-10-08. No caregiver-scoped API returns clinician-recorded safety guidance, so the page says so instead
 * of inventing any.
 */
export function NoClinicianSafetyGuidance() {
  const { t } = useLanguage();
  return (
    <aside aria-labelledby="caregiver-rf-guidance" className="grid min-w-0 content-start">
      <WbCard aria-labelledby="caregiver-rf-guidance">
        <WbHeader title={t("cgRfEyebrow", "Safety guidance")} titleId="caregiver-rf-guidance" />
        <WbBody>
          <p className="m-0 text-paragraph-sm text-muted-foreground" data-safety-guidance="none-recorded">
            {t("cgRfNoGuidance", "No clinician-recorded safety guidance is available on this page.")}
          </p>
        </WbBody>
      </WbCard>
    </aside>
  );
}
