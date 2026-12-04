"use client";

/**
 * The parts every family-doctor page is assembled from, on the workbench card
 * grammar (@/components/uz/workbench): the page's access states, the loading
 * rows, the queue navigation, the distribution cards, the caseload row and
 * table, the toolbar strip and the paged footer.
 */
import { useMemo, type ReactNode } from "react";
import Link from "next/link";
import { ArrowLeft, ArrowUpRight, CalendarCheck, ChevronRight, ClipboardCheck, FileHeart, House } from "lucide-react";

import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { gpCopy } from "@/lib/gp-clinic-copy";
import { gpUiCopy } from "@/lib/gp-ui-copy";
import { cn } from "@/lib/utils";
import { Absent, Avatar, Badge, LinkButton } from "../primitives";
import { ErrorState, ForbiddenState, SignedOutState } from "../states";
import { SearchInput, Select } from "../ui/field";
import { StatCard, StatStrip } from "../ui/layout";
import { Pagination } from "../ui/pagination";
import { Table, Td, Th, Tr } from "../ui/table";
import { WbBody, WbCard, WbFooter, WbHeader, WbList } from "../workbench";
import {
  QUEUE_HREF,
  QUEUE_TONE,
  QUEUES,
  STATE_ORDER,
  countByQueue,
  isQueue,
  patientName,
  termFor,
  unique,
  type Filters,
  type LoadState,
  type Queue,
  type TerritorialItem,
} from "./model";

/* ----------------------------------------------------------- page states -- */

/** Signed out and not authorised replace the whole page: nothing was read. */
export function AccessState({ state }: { state: LoadState }) {
  const { t } = useLanguage();
  if (state === "signed-out") return <SignedOutState description={t("gpSignedOutDescription", "Territorial patient access is protected.")} />;
  if (state === "forbidden")
    return (
      <ForbiddenState
        heading={t("gpForbiddenTitle", "Territorial access required")}
        description={t("gpForbiddenDescription", "Your current role is not authorised for this community caseload.")}
      />
    );
  return null;
}

/** Loading, in the geometry of the rows it waits for. */
export function RowsSkeleton({ rows = 5 }: { rows?: number }) {
  const { t } = useLanguage();
  const bone = "uz-shimmer rounded-sm bg-weak";
  return (
    <div role="status" aria-live="polite" aria-busy="true">
      <span className="sr-only">{t("gpLoading", "Loading your protected territorial caseload.")}</span>
      <ul aria-hidden="true" className="m-0 grid list-none divide-y divide-line p-0">
        {Array.from({ length: rows }).map((_, index) => (
          <li key={index} className="flex min-h-16 items-center gap-3 px-panel py-3">
            <span className={cn(bone, "size-10 shrink-0 rounded-full")} />
            <span className="grid flex-1 gap-2">
              <span className={cn(bone, "h-3.5 w-48 max-w-full")} />
              <span className={cn(bone, "h-3 w-72 max-w-full")} />
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** A failed read, stated inside the card it would have filled. */
export function ReadError({ onRetry }: { onRetry: () => void }) {
  const { t } = useLanguage();
  return (
    <ErrorState
      inline
      heading={t("gpErrorTitle", "Territorial service unavailable")}
      body={t("gpErrorDescription", "The authorised caseload could not be loaded. No cached or fabricated patient data is displayed.")}
      onRetry={onRetry}
    />
  );
}

/** Back to the queue hub, for the four routes no sidebar entry leads to. */
export function BackLink() {
  const { t } = useLanguage();
  return (
    <LinkButton variant="ghost" size="sm" href="/dashboard/gp-population" data-testid="gp-back-to-population">
      <ArrowLeft className="size-4" aria-hidden="true" />
      {t("gpBackToPopulation", "Back to territorial patients")}
    </LinkButton>
  );
}

/* ---------------------------------------------------------------- figures -- */

/** The list's total as the service stated it, then each queue counted over the
 *  rows that arrived. Five equal cells; the total spans a row of two on a tablet. */
export function QueueStats({ items, total, label, source, state }: { items: TerritorialItem[]; total: number | null; label: string; source: string; state: LoadState }) {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const term = termFor(t);
  const counts = countByQueue(items);
  const loading = state === "loading";
  // Rows were received (even none): a count over them is a fact. A failed read counted nothing.
  const ready = state === "ready" || state === "empty";
  return (
    // Five columns once the page (a container) is 42rem wide; below that the total
    // takes a row of its own over two rows of queues.
    <StatStrip className="sm:grid-cols-2 @2xl:grid-cols-5">
      <StatCard label={label} hint={copy.serviceTotalHint} value={total} loading={loading} source="summary.total" className="sm:col-span-2 @2xl:col-span-1" />
      {QUEUES.map((queue) => (
        <StatCard key={queue} label={term(queue)} hint={copy.onThisList} value={ready ? counts[queue] : null} loading={loading} source={`${source}.items[].queue`} />
      ))}
    </StatStrip>
  );
}

/** Acknowledgement and first-contact figures over the rows this response carried. */
export function ContactStats({ items, total, label, source, state }: { items: TerritorialItem[]; total: number | null; label: string; source: string; state: LoadState }) {
  const { lang } = useLanguage();
  const copy = gpCopy[lang];
  const loading = state === "loading";
  const ready = state === "ready" || state === "empty";
  return (
    <StatStrip className="sm:grid-cols-3">
      <StatCard label={label} hint={copy.serviceTotalHint} value={total} loading={loading} source="summary.total" />
      <StatCard
        label={copy.notAcknowledged}
        hint={copy.notAcknowledgedHint}
        value={ready ? items.filter((item) => !item.acknowledged_at).length : null}
        loading={loading}
        source={`${source}.items[].acknowledged_at`}
      />
      <StatCard
        label={copy.noFirstContact}
        hint={copy.noFirstContactHint}
        value={ready ? items.filter((item) => !item.first_contact_at).length : null}
        loading={loading}
        source={`${source}.items[].first_contact_at`}
      />
    </StatStrip>
  );
}

/* ------------------------------------------------------------ navigation -- */

const QUEUE_ICON: Record<Exclude<Queue, "first_contact">, ReactNode> = {
  acknowledgement: <ClipboardCheck />,
  handover: <House />,
  follow_up: <CalendarCheck />,
};

/**
 * The four routes no sidebar entry leads to, as a navigation card. The link
 * names are the bare queue names: the reachability specs find them by exact
 * name inside this nav, so nothing else (a count, a hint) joins the link text.
 */
export function QueueNav({ layout = "column", className }: { layout?: "column" | "row"; className?: string }) {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const term = termFor(t);
  const label = t("gpQueueNavLabel", "Territorial queues");
  const links = [
    { href: QUEUE_HREF.acknowledgement, label: term("acknowledgement"), icon: QUEUE_ICON.acknowledgement },
    { href: QUEUE_HREF.handover, label: term("handover"), icon: QUEUE_ICON.handover },
    { href: QUEUE_HREF.follow_up, label: term("follow_up"), icon: QUEUE_ICON.follow_up },
    { href: "/dashboard/gp-care-plans", label: t("gpCarePlansTitle", "Approved continuity plans"), icon: <FileHeart /> },
  ];
  return (
    // overflow-hidden: the link cells reach the card's rounded corners; their focus
    // outline is drawn inside the cell so the clip never hides it.
    // The nav inside carries the name; the card itself is not a second landmark.
    <WbCard as="div" className={cn("overflow-hidden", className)}>
      <WbHeader title={label} description={copy.queuesHint} />
      <WbBody flush>
        <nav aria-label={label} data-testid="gp-queue-nav">
          {/* As a column (a side card) the rows are divided by hairlines; as a row
              (the hub page) the four destinations are equal cells on the line colour. */}
          <ul className={cn("m-0 grid list-none p-0", layout === "row" ? "gap-px bg-line @xl:grid-cols-2 @4xl:grid-cols-4" : "divide-y divide-line")}>
            {links.map((link) => (
              <li key={link.href} className="bg-surface-1">
                <Link
                  href={link.href}
                  prefetch={false}
                  className={cn(
                    "group/queue flex items-center gap-3 px-panel py-3 text-label-sm text-foreground no-underline transition-colors duration-200 hover:bg-weak focus-visible:bg-weak focus-visible:-outline-offset-2",
                    layout === "row" ? "min-h-14" : "min-h-12",
                  )}
                >
                  <span aria-hidden="true" className="grid shrink-0 text-soft-foreground [&_svg]:size-4">
                    {link.icon}
                  </span>
                  <span className="min-w-0 flex-1">{link.label}</span>
                  <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-soft-foreground transition-transform duration-200 group-hover/queue:translate-x-0.5 motion-reduce:transition-none" />
                </Link>
              </li>
            ))}
          </ul>
        </nav>
      </WbBody>
    </WbCard>
  );
}

/* ---------------------------------------------------------- distributions -- */

type Bar = { label: string; value: number; muted?: boolean };

/** Horizontal bars of one hue, each labelled with its exact count; the longest
 *  bar is the largest group on this list. */
function BarList({ bars, label }: { bars: Bar[]; label: string }) {
  const max = Math.max(1, ...bars.map((bar) => bar.value));
  return (
    <ul aria-label={label} className="m-0 grid list-none content-start gap-4 p-0">
      {bars.map((bar) => (
        <li key={bar.label} className="grid gap-2">
          <span className="flex items-baseline justify-between gap-3">
            <span className={cn("min-w-0 text-paragraph-sm", bar.muted ? "text-muted-foreground" : "text-foreground")}>{bar.label}</span>
            <span className="shrink-0 text-label-sm text-foreground tabular-nums">{bar.value}</span>
          </span>
          <span aria-hidden="true" className="block h-2 overflow-hidden rounded-full bg-weak">
            <span className={cn("block h-full rounded-full", bar.muted ? "bg-line-strong" : "bg-primary")} style={{ width: `${(bar.value / max) * 100}%` }} />
          </span>
        </li>
      ))}
    </ul>
  );
}

/** The list counted by each row's own territory name — exact text, no grouping invented. */
export function TerritoryCard({ items, state, className }: { items: TerritorialItem[]; state: LoadState; className?: string }) {
  const { lang } = useLanguage();
  const copy = gpCopy[lang];
  const bars = useMemo(() => {
    const counts = new Map<string, number>();
    let missing = 0;
    for (const item of items) {
      const name = item.territory?.name?.trim();
      if (!name) missing += 1;
      else counts.set(name, (counts.get(name) ?? 0) + 1);
    }
    const ranked: Bar[] = [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([label, value]) => ({ label, value }));
    if (missing) ranked.push({ label: copy.territoryNotRecorded, value: missing, muted: true });
    return ranked;
  }, [items, copy.territoryNotRecorded]);
  return (
    <WbCard aria-labelledby="gp-territory-title" className={className}>
      <WbHeader titleId="gp-territory-title" title={copy.byTerritory} description={copy.byTerritoryHint} />
      <WbBody>
        <ChartBody state={state} empty={!bars.length}>
          <BarList bars={bars} label={copy.byTerritory} />
        </ChartBody>
      </WbBody>
    </WbCard>
  );
}

/** The list counted by persisted handover state, in the order a patient moves through them. */
export function HandoverStateCard({ items, state, className }: { items: TerritorialItem[]; state: LoadState; className?: string }) {
  const { lang, t } = useLanguage();
  const ui = gpUiCopy[lang];
  const term = termFor(t);
  const counts = new Map<string, number>();
  for (const item of items) counts.set(item.handover_state, (counts.get(item.handover_state) ?? 0) + 1);
  const order = (state: string) => {
    const index = (STATE_ORDER as readonly string[]).indexOf(state);
    return index < 0 ? STATE_ORDER.length : index;
  };
  const bars: Bar[] = [...counts.entries()].sort((a, b) => order(a[0]) - order(b[0]) || a[0].localeCompare(b[0])).map(([state, value]) => ({ label: term(state), value }));
  return (
    <WbCard aria-labelledby="gp-state-title" className={className}>
      <WbHeader titleId="gp-state-title" title={ui.byState} description={ui.byStateHint} />
      <WbBody>
        <ChartBody state={state} empty={!bars.length}>
          <BarList bars={bars} label={ui.byState} />
        </ChartBody>
      </WbBody>
    </WbCard>
  );
}

/** How much of the list this practice has acknowledged and reached: two shares of one whole. */
export function ContactCard({ items, state, className }: { items: TerritorialItem[]; state: LoadState; className?: string }) {
  const { lang } = useLanguage();
  const copy = gpCopy[lang];
  const ui = gpUiCopy[lang];
  const total = items.length;
  const meters = [
    { key: "ack", label: ui.acknowledgedCount, value: items.filter((item) => item.acknowledged_at).length },
    { key: "contact", label: ui.contactedCount, value: items.filter((item) => item.first_contact_at).length },
  ];
  return (
    <WbCard aria-labelledby="gp-contact-title" className={className}>
      <WbHeader titleId="gp-contact-title" title={copy.practiceContact} description={ui.contactHint} />
      <WbBody>
        <ChartBody state={state} empty={!total} rows={2}>
          <ul className="m-0 grid list-none content-start gap-6 p-0">
            {meters.map((meter) => (
              <li key={meter.key} className="grid gap-2">
                <span className="text-paragraph-sm text-foreground">{meter.label}</span>
                <span className="text-title-h5 text-foreground tabular-nums">{fill(ui.countOfTotal, { count: meter.value, total })}</span>
                <span aria-hidden="true" className="block h-2 overflow-hidden rounded-full bg-weak">
                  <span className="block h-full rounded-full bg-primary" style={{ width: `${total ? (meter.value / total) * 100 : 0}%` }} />
                </span>
              </li>
            ))}
          </ul>
        </ChartBody>
      </WbBody>
    </WbCard>
  );
}

/** A distribution's body by the read's state: bones while loading, a stated
 *  absence when the read failed or the list holds nobody, else the chart. */
function ChartBody({ state, empty, rows = 3, children }: { state: LoadState; empty: boolean; rows?: number; children: ReactNode }) {
  const { t } = useLanguage();
  if (state === "loading") return <BarsSkeleton rows={rows} />;
  if (state === "error") return <Absent label={t("gpErrorTitle", "Territorial service unavailable")} />;
  if (empty) return <Absent label={t("gpNotRecorded", "not recorded")} />;
  return <>{children}</>;
}

function BarsSkeleton({ rows = 3 }: { rows?: number }) {
  const bone = "uz-shimmer rounded-sm bg-weak";
  return (
    <div aria-hidden="true" className="grid gap-4">
      {Array.from({ length: rows }).map((_, index) => (
        <span key={index} className="grid gap-2">
          <span className={cn(bone, "h-3.5 w-40")} />
          <span className={cn(bone, "h-2 w-full rounded-full")} />
        </span>
      ))}
    </div>
  );
}

/* --------------------------------------------------------------- the rows -- */

function StatusLine({ ok, children }: { ok: boolean; children: ReactNode }) {
  return (
    <span className="flex min-w-0 items-center gap-2">
      <span aria-hidden="true" className={cn("size-1.5 shrink-0 rounded-full", ok ? "bg-success" : "bg-warning")} />
      <span className="min-w-0 sm:whitespace-nowrap">{children}</span>
    </span>
  );
}

/** Whether this practice has acknowledged the assignment and recorded a first
 *  contact, with the day it did — stated as facts, never as deadlines. */
export function PracticeContact({ item, className }: { item: TerritorialItem; className?: string }) {
  const { lang } = useLanguage();
  const copy = gpCopy[lang];
  const day = (value: string | null | undefined) => (value ? formatDateTime(lang, value, { day: "numeric", month: "short" }) : "");
  const ack = day(item.acknowledged_at);
  const contact = day(item.first_contact_at);
  return (
    <span className={cn("grid content-center gap-1 text-paragraph-xs text-muted-foreground", className)}>
      <StatusLine ok={Boolean(item.acknowledged_at)}>{item.acknowledged_at ? [copy.acknowledgedShort, ack].filter(Boolean).join(" · ") : copy.notAcknowledgedShort}</StatusLine>
      <StatusLine ok={Boolean(item.first_contact_at)}>{item.first_contact_at ? [copy.contactedShort, contact].filter(Boolean).join(" · ") : copy.notContactedShort}</StatusLine>
    </span>
  );
}

/** The route that lists the row's queue, as the row's one action. */
export function OpenQueueLink({ item }: { item: TerritorialItem }) {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  if (!isQueue(item.queue)) return null;
  return (
    <LinkButton href={QUEUE_HREF[item.queue]} variant="ghost" size="icon" className="size-10" aria-label={`${copy.openQueue}: ${patientName(t, item)}`} title={copy.openQueue}>
      <ArrowUpRight aria-hidden="true" className="size-5" />
    </LinkButton>
  );
}

/**
 * One assignment as a list row. The list is a container: in a wide card the
 * practice-contact facts take their own column, in a narrow one (a phone, a
 * quarter of the population card) they drop under the name.
 */
export function AssignmentRow({ item, showQueue = false, action }: { item: TerritorialItem; showQueue?: boolean; action?: ReactNode }) {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const term = termFor(t);
  const name = patientName(t, item);
  return (
    <li
      data-assignment-id={item.assignment_id}
      className={cn(
        "grid min-h-16 items-center gap-x-3 gap-y-2 px-panel py-3",
        action
          ? "grid-cols-[2.5rem_minmax(0,1fr)_auto] @xl/rows:grid-cols-[2.5rem_minmax(0,1fr)_minmax(0,14rem)_auto]"
          : "grid-cols-[2.5rem_minmax(0,1fr)] @xl/rows:grid-cols-[2.5rem_minmax(0,1fr)_minmax(0,14rem)]",
      )}
    >
      <Avatar name={name} className="row-span-2 size-10 self-start @xl/rows:row-span-1 @xl/rows:self-center" />
      <div className="grid min-w-0 gap-1">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <span className="text-label-sm text-foreground" translate="no">
            {name}
          </span>
          {showQueue ? (
            <Badge tone={isQueue(item.queue) ? QUEUE_TONE[item.queue] : "neutral"} dot>
              {term(item.queue)}
            </Badge>
          ) : null}
        </div>
        <p className="m-0 text-paragraph-xs text-muted-foreground">
          {term(item.handover_state)}
          {" · "}
          {item.territory?.name ?? copy.territoryNotRecorded}
        </p>
      </div>
      <PracticeContact item={item} className="col-start-2 @xl/rows:col-start-3 @xl/rows:row-start-1" />
      {action ? <div className="col-start-3 row-span-2 row-start-1 @xl/rows:col-start-4 @xl/rows:row-span-1">{action}</div> : null}
    </li>
  );
}

/** A list of assignment rows: the container the rows measure themselves against. */
export function AssignmentList({ children, labelledBy }: { children: ReactNode; labelledBy?: string }) {
  return (
    <div className="@container/rows">
      <WbList aria-labelledby={labelledBy}>{children}</WbList>
    </div>
  );
}

/* ---------------------------------------------------------------- tables -- */

/** A header cell on the workbench table grammar: 40px, surface-2, label-xs. */
export function GpTh({ className, ...props }: Parameters<typeof Th>[0]) {
  return <Th className={cn("h-10 bg-surface-2 py-0 text-label-xs text-muted-foreground", className)} {...props} />;
}

/** The caseload as a table: identity, queue, handover state, territory, practice contact. */
export function AssignmentTable({ rows, caption, showQueue = false, showAction = false }: { rows: TerritorialItem[]; caption: string; showQueue?: boolean; showAction?: boolean }) {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const term = termFor(t);
  // Every row of a single-practice caseload names the same organisation; it is
  // printed only when the list actually spans more than one.
  const showOrganization = unique(rows.map((row) => row.organization?.name)).length > 1;
  return (
    <Table caption={caption} stack>
      <thead>
        <tr>
          <GpTh>{copy.patient}</GpTh>
          {showQueue ? <GpTh>{copy.queue}</GpTh> : null}
          <GpTh>{copy.state}</GpTh>
          <GpTh>{copy.territory}</GpTh>
          <GpTh>{copy.practiceContact}</GpTh>
          {showAction ? (
            <GpTh>
              <span className="sr-only">{copy.actions}</span>
            </GpTh>
          ) : null}
        </tr>
      </thead>
      <tbody>
        {rows.map((item) => {
          const name = patientName(t, item);
          return (
            <Tr key={item.assignment_id} data-assignment-id={item.assignment_id}>
              <Td data-lead="">
                <span className="flex min-w-0 items-center gap-3 md:min-w-48">
                  <Avatar name={name} className="size-10" />
                  <span className="grid min-w-0 gap-0.5">
                    <span className="text-label-sm text-foreground" translate="no">
                      {name}
                    </span>
                    <span className="text-paragraph-xs text-muted-foreground tabular-nums" translate="no">
                      ID {item.patient_id}
                    </span>
                  </span>
                  {/* Stacked on a phone, the row's action heads its card beside the name. */}
                  {showAction ? (
                    <span className="ml-auto md:hidden">
                      <OpenQueueLink item={item} />
                    </span>
                  ) : null}
                </span>
              </Td>
              {showQueue ? (
                <Td data-label={copy.queue}>
                  <span>
                    <Badge tone={isQueue(item.queue) ? QUEUE_TONE[item.queue] : "neutral"} dot>
                      {term(item.queue)}
                    </Badge>
                  </span>
                </Td>
              ) : null}
              <Td data-label={copy.state}>
                <span className="text-paragraph-sm text-foreground">{term(item.handover_state)}</span>
              </Td>
              <Td data-label={copy.territory}>
                <span className="grid gap-0.5">
                  <span className="text-paragraph-sm text-foreground">{item.territory?.name ?? <Absent label={copy.territoryNotRecorded} />}</span>
                  {showOrganization && item.organization?.name ? <span className="text-paragraph-xs text-muted-foreground">{item.organization.name}</span> : null}
                </span>
              </Td>
              <Td data-label={copy.practiceContact}>
                <PracticeContact item={item} />
              </Td>
              {showAction ? (
                <Td align="end" className="w-14 max-md:hidden!">
                  <OpenQueueLink item={item} />
                </Td>
              ) : null}
            </Tr>
          );
        })}
      </tbody>
    </Table>
  );
}

/* ---------------------------------------------------------------- toolbar -- */

/** The toolbar strip inside a list card: the search grows, the filters keep their width. */
export function ToolbarStrip({ children }: { children: ReactNode }) {
  return <div className="flex flex-wrap items-center gap-3 border-b border-line px-panel py-3">{children}</div>;
}

/**
 * The toolbar's two geometries, by the page's width (the page root is a
 * container): narrow — the search on its own line, the filters sharing the
 * next line equally (each on its own line on a phone); wide — one line, the
 * search growing and the filters at their fixed width. A toolbar with more
 * filters needs a wider page before it goes to one line, so no filter is ever
 * left alone on a second line.
 */
export type ToolbarFit = "one" | "many";
const SEARCH_FIT: Record<ToolbarFit, string> = {
  one: "min-w-[min(100%,16rem)] grow basis-full @2xl:basis-0",
  many: "min-w-[min(100%,16rem)] grow basis-full @5xl:basis-0",
};
const FILTER_FIT: Record<ToolbarFit, Record<"md" | "lg", string>> = {
  one: { md: "grow basis-full @md:basis-0 @2xl:grow-0 @2xl:basis-60", lg: "grow basis-full @md:basis-0 @2xl:grow-0 @2xl:basis-72" },
  many: { md: "grow basis-full @md:basis-0 @5xl:grow-0 @5xl:basis-56", lg: "grow basis-full @md:basis-0 @5xl:grow-0 @5xl:basis-72" },
};
export const filterFit = (fit: ToolbarFit, width: "md" | "lg" = "md") => FILTER_FIT[fit][width];

export function ToolbarSearch({ value, onChange, placeholder, fit = "one" }: { value: string; onChange: (value: string) => void; placeholder: string; fit?: ToolbarFit }) {
  return (
    <div className={SEARCH_FIT[fit]}>
      <SearchInput value={value} onChange={(event) => onChange(event.target.value)} placeholder={placeholder} aria-label={placeholder} />
    </div>
  );
}

/** Search, then the filters the list can actually split on (a filter with one
 *  value would filter nothing, so it is not offered). */
export function AssignmentToolbar({
  rows,
  filters,
  onChange,
  queue = false,
  territory = true,
  state = false,
  counted = false,
}: {
  rows: readonly TerritorialItem[];
  filters: Filters;
  onChange: (next: Filters) => void;
  queue?: boolean;
  territory?: boolean;
  state?: boolean;
  /** Each queue option names how many rows of this list it holds. */
  counted?: boolean;
}) {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const term = termFor(t);
  const counts = countByQueue(rows);
  const withCount = (label: string, count: number) => (counted ? `${label} · ${count}` : label);
  const territories = unique(rows.map((row) => row.territory?.name)).sort((a, b) => a.localeCompare(b));
  const states = unique(rows.map((row) => row.handover_state));
  const showTerritory = territory && territories.length > 1;
  const showState = state && states.length > 1;
  const fit: ToolbarFit = [queue, showTerritory, showState].filter(Boolean).length > 1 ? "many" : "one";
  return (
    <ToolbarStrip>
      <ToolbarSearch value={filters.query} onChange={(query) => onChange({ ...filters, query })} placeholder={copy.search} fit={fit} />
      {queue ? (
        <Select
          aria-label={copy.queue}
          className={filterFit(fit)}
          value={filters.queue}
          onValueChange={(value) => onChange({ ...filters, queue: value })}
          options={[{ value: "", label: withCount(copy.allQueues, rows.length) }, ...QUEUES.map((value) => ({ value, label: withCount(term(value), counts[value]) }))]}
        />
      ) : null}
      {showTerritory ? (
        <Select
          aria-label={copy.territory}
          className={filterFit(fit)}
          value={filters.territory}
          onValueChange={(value) => onChange({ ...filters, territory: value })}
          options={[{ value: "", label: copy.allTerritories }, ...territories.map((value) => ({ value, label: value }))]}
        />
      ) : null}
      {showState ? (
        <Select
          aria-label={copy.state}
          className={filterFit(fit)}
          value={filters.state}
          onValueChange={(value) => onChange({ ...filters, state: value })}
          options={[{ value: "", label: copy.allStates }, ...states.map((value) => ({ value, label: term(value) }))]}
        />
      ) : null}
    </ToolbarStrip>
  );
}

/* ----------------------------------------------------------------- footer -- */

type PagedView = { page: number; totalPages: number; from: number; to: number; total: number; setPage: (page: number) => void };

/** The range shown, left; the pager, right (its "page x of y" stays for a
 *  screen reader — the range already says it on screen). A card's "view all"
 *  link, when it has one, leads the row and the range moves right beside the
 *  pager; with no rows to count, the link is the footer. */
export function ListFooter({ paged, label, lead }: { paged: PagedView | null; label?: string; lead?: ReactNode }) {
  const { lang } = useLanguage();
  const ui = gpUiCopy[lang];
  const range = paged ? <p className="m-0 text-paragraph-xs text-muted-foreground tabular-nums">{fill(ui.range, { from: paged.from, to: paged.to, total: paged.total })}</p> : null;
  const pager = paged ? <Pagination page={paged.page} totalPages={paged.totalPages} onPageChange={paged.setPage} label={label} className="[&>p]:sr-only" /> : null;
  return (
    <WbFooter className="justify-between">
      {lead ?? range}
      {lead ? (
        <div className="ml-auto flex flex-wrap items-center gap-3">
          {range}
          {pager}
        </div>
      ) : (
        pager
      )}
    </WbFooter>
  );
}
