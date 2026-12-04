"use client";

/**
 * The monitoring list: the six views as tabs, a search / filter / sort row,
 * and one row per patient/parameter in the DD-10 columns (Patient ·
 * Parameter/event · Current value/state · Trend · Clinical context · Last
 * update · Action).
 *
 * The rows are an ARIA table laid out on one shared CSS grid, not a <table>:
 * the card reads as columns when it is wide enough for them (a container
 * query, so the answer is the card's width, not the viewport's), and each row
 * folds into a small card when it is not — the page never scrolls sideways
 * and a row never needs a horizontal scrollbar to be read.
 */
import type { MouseEvent, ReactNode, Ref } from "react";
import { ArrowUpRight, Clock, PanelRightOpen } from "lucide-react";

import { cn } from "@/lib/utils";
import type { LanguageCode } from "@/lib/i18n";
import { formatNumber } from "@/lib/i18n/datetime";
import type { MonitoringCopy } from "@/lib/monitoring-copy";
import { patientChartHref } from "@/lib/links";
import { Avatar, Badge, Button, LinkButton } from "../primitives";
import { SearchInput } from "../ui/field";
import { Select, type SelectOption } from "../ui/select";
import { Tabs } from "../ui/tabs";
import { EmptyState, ErrorState } from "../states";
import { WbCard, WbHeader } from "../workbench";
import { WbRowsSkeleton, WbToolbar } from "../doctor-wb";
import type { FetchState, Filter, Row, Sort, View } from "./model";

/** One template for the header and every row, from the @4xl container up. */
const COLUMNS =
  "@4xl:grid-cols-[minmax(10rem,1.3fr)_minmax(7rem,1fr)_minmax(9rem,1.15fr)_minmax(8.5rem,1fr)_minmax(10rem,1.7fr)_minmax(6.5rem,0.75fr)_5.5rem]";

export const VIEW_ORDER: View[] = ["all", "attention", "today", "trends", "missing", "resolved"];

export function MonitoringList({
  copy,
  lang,
  view,
  onView,
  counts,
  rows,
  totalRows,
  lazyStatus,
  onRetry,
  empty,
  query,
  onQuery,
  filter,
  onFilter,
  filterOptions,
  sort,
  onSort,
  reviewingTask,
  onReview,
  onOpen,
  openable,
  selectedId,
  loadingLabel,
  listRef,
}: {
  copy: MonitoringCopy;
  lang: LanguageCode;
  view: View;
  onView: (view: View) => void;
  counts: Partial<Record<View, number>>;
  rows: Row[];
  totalRows: number;
  lazyStatus: FetchState<unknown>["status"] | undefined;
  onRetry?: () => void;
  empty: { title: string; body: string };
  query: string;
  onQuery: (value: string) => void;
  filter: Filter;
  onFilter: (value: Filter) => void;
  filterOptions: SelectOption[];
  sort: Sort;
  onSort: (value: Sort) => void;
  reviewingTask: number | null;
  onReview: (row: Row) => void;
  onOpen: (patientId: number) => void;
  openable: (patientId: number) => boolean;
  selectedId: number | null;
  loadingLabel: string;
  listRef?: Ref<HTMLElement>;
}) {
  const num = (value: number) => formatNumber(lang, value);
  const filtered = query.trim() !== "" || filter !== "all";

  let body: ReactNode;
  if (lazyStatus === "loading" || lazyStatus === "idle") {
    body = <WbRowsSkeleton label={loadingLabel} rows={4} />;
  } else if (lazyStatus === "error") {
    body = <ErrorState inline onRetry={onRetry} />;
  } else if (totalRows === 0) {
    body = <EmptyState description={empty.body} size="inline" title={empty.title} />;
  } else if (rows.length === 0) {
    body = (
      <EmptyState
        onClearFilters={() => {
          onQuery("");
          onFilter("all");
        }}
        size="inline"
        title={copy.list.noResults}
        variant="no-results"
      />
    );
  } else {
    body = (
      <div aria-label={copy.list.title} className="@container min-w-0" role="table">
        <div role="rowgroup">
          <div
            className={cn("hidden h-10 items-center gap-x-3 border-b border-line bg-surface-2 px-panel text-label-xs text-muted-foreground @4xl:grid", COLUMNS)}
            role="row"
          >
            <span role="columnheader">{copy.columns.patient}</span>
            <span role="columnheader">{copy.columns.parameter}</span>
            <span role="columnheader">{copy.columns.state}</span>
            <span role="columnheader">{copy.columns.trend}</span>
            <span role="columnheader">{copy.columns.context}</span>
            <span role="columnheader">{copy.columns.updated}</span>
            <span role="columnheader">
              <span className="sr-only">{copy.columns.action}</span>
            </span>
          </div>
        </div>
        <div className="divide-y divide-line" role="rowgroup">
          {rows.map((row) => (
            <MonitoringRow
              copy={copy}
              key={row.key}
              onOpen={onOpen}
              onReview={onReview}
              openable={openable(row.patientId)}
              reviewingTask={reviewingTask}
              row={row}
              selected={selectedId === row.patientId}
            />
          ))}
        </div>
      </div>
    );
  }

  const sortOptions: SelectOption[] = (Object.keys(copy.sorts) as Sort[]).map((value) => ({ value, label: copy.sorts[value] }));

  return (
    <WbCard aria-labelledby="mon-list-title" ref={listRef} className="scroll-mt-4">
      <WbHeader
        meta={lazyStatus === "ready" || lazyStatus === undefined ? copy.list.rows(rows.length) : undefined}
        title={copy.list.title}
        titleId="mon-list-title"
      />
      <div className="border-b border-line px-panel">
        {/* The six views. Base UI draws role=tab/aria-selected and the arrow
            keys; the count appears once a view's data is actually known. */}
        <Tabs
          className="-mb-px"
          items={VIEW_ORDER.map((value) => ({ value, label: copy.tabs[value], count: counts[value] }))}
          label={copy.pageLabel}
          onValueChange={onView}
          value={view}
        />
      </div>
      <WbToolbar>
        <SearchInput
          aria-label={copy.list.search}
          onChange={(event) => onQuery(event.target.value)}
          placeholder={copy.list.search}
          value={query}
          wrapperClassName="min-w-[min(100%,16rem)] flex-1"
        />
        <div className="grid min-w-[min(100%,13rem)] flex-1 sm:max-w-64">
          <Select
            aria-label={copy.list.filterLabel}
            onValueChange={(value) => onFilter(value as Filter)}
            options={filterOptions}
            value={filter}
          />
        </div>
        <div className="grid min-w-[min(100%,13rem)] flex-1 sm:max-w-60">
          <Select aria-label={copy.list.sortLabel} onValueChange={(value) => onSort(value as Sort)} options={sortOptions} value={sort} />
        </div>
      </WbToolbar>
      {filtered && lazyStatus !== "loading" ? (
        <p aria-live="polite" className="sr-only" role="status">
          {copy.list.showing(num(rows.length), num(totalRows))}
        </p>
      ) : null}
      <div className="min-w-0 flex-1">{body}</div>
    </WbCard>
  );
}

function MonitoringRow({
  row,
  copy,
  openable,
  selected,
  reviewingTask,
  onReview,
  onOpen,
}: {
  row: Row;
  copy: MonitoringCopy;
  openable: boolean;
  selected: boolean;
  reviewingTask: number | null;
  onReview: (row: Row) => void;
  onOpen: (patientId: number) => void;
}) {
  const busy = row.reviewFlag ? reviewingTask === row.reviewFlag.taskId : false;
  const open = () => onOpen(row.patientId);
  /* The whole row opens the patient's panel for a pointer; the keyboard and
     assistive technology reach the same action through the name button. */
  const onRowClick = (event: MouseEvent<HTMLDivElement>) => {
    if (!openable) return;
    if ((event.target as HTMLElement).closest("a,button,input,[role='button']")) return;
    open();
  };
  return (
    <div
      className={cn(
        "grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-2 px-panel py-3 transition-colors duration-200 @4xl:items-center @4xl:gap-y-0",
        COLUMNS,
        openable && "cursor-pointer hover:bg-weak",
        selected && "bg-weak",
      )}
      data-row-key={row.key}
      onClick={onRowClick}
      role="row"
    >
      <div className="order-1 col-span-2 flex min-w-0 items-center gap-3 @xl:col-span-1 @4xl:order-none" role="cell">
        <Avatar className="size-8" name={row.patientName} />
        {openable ? (
          <button
            aria-haspopup="dialog"
            className="grid min-h-10 min-w-0 content-center rounded-sm text-left focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
            data-monitoring-open=""
            onClick={open}
            type="button"
          >
            <span className="truncate text-label-sm text-foreground underline-offset-4 hover:underline" translate="no">
              {row.patientName}
            </span>
            <span className="text-paragraph-xs text-muted-foreground tabular-nums">{copy.patientId(row.patientId)}</span>
          </button>
        ) : (
          <span className="grid min-w-0">
            <span className="truncate text-label-sm text-foreground" translate="no">
              {row.patientName}
            </span>
            <span className="text-paragraph-xs text-muted-foreground tabular-nums">{copy.patientId(row.patientId)}</span>
          </span>
        )}
      </div>
      <div className="order-3 col-span-2 min-w-0 text-paragraph-sm text-foreground @4xl:order-none @4xl:col-span-1" role="cell">
        {row.parameter}
      </div>
      <div className="order-2 col-span-2 min-w-0 justify-self-start @xl:col-span-1 @xl:justify-self-end @4xl:order-none @4xl:justify-self-start" role="cell">
        <Badge className="h-auto min-h-6 py-1 text-left leading-tight whitespace-normal" dot tone={row.state.tone}>
          {row.state.label}
        </Badge>
      </div>
      <div className="order-4 col-span-2 min-w-0 text-paragraph-sm text-muted-foreground @4xl:order-none @4xl:col-span-1 @4xl:pr-3" role="cell">
        {row.trend}
      </div>
      <div className="order-5 col-span-2 grid min-w-0 content-start gap-1 text-paragraph-sm text-muted-foreground @4xl:order-none @4xl:col-span-1" role="cell">
        {row.context}
        {row.reviewFlag ? (
          <Button
            className="mt-1 h-auto min-h-10 justify-self-start py-2 text-left whitespace-normal"
            data-monitoring-review=""
            disabled={busy}
            onClick={() => onReview(row)}
            size="sm"
            variant="secondary"
          >
            {busy ? copy.concern.reviewing : copy.concern.review}
          </Button>
        ) : null}
      </div>
      <div className="order-6 flex min-w-0 items-center gap-1.5 self-center text-paragraph-xs text-muted-foreground tabular-nums @4xl:order-none" role="cell">
        <Clock aria-hidden="true" className="size-3.5 shrink-0 text-soft-foreground @4xl:hidden" />
        <span>{row.updated}</span>
      </div>
      <div className="order-7 flex items-center justify-end gap-1 @4xl:order-none" role="cell">
        {openable ? (
          <Button
            aria-label={`${copy.list.openDetails}: ${row.patientName}`}
            className="size-10 px-0"
            onClick={open}
            size="sm"
            title={copy.list.openDetails}
            variant="ghost"
          >
            <PanelRightOpen aria-hidden="true" className="size-4" />
          </Button>
        ) : null}
        <LinkButton
          aria-label={`${copy.openChart}: ${row.patientName}`}
          className="size-10 px-0"
          href={patientChartHref(row.patientId)}
          size="sm"
          title={copy.openChart}
          variant="secondary"
        >
          <ArrowUpRight aria-hidden="true" className="size-4" />
        </LinkButton>
      </div>
    </div>
  );
}
