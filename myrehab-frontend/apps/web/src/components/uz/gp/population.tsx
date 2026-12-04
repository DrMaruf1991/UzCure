"use client";

/**
 * Territorial patients (GET /territory/patients): patients in this practice's
 * registered home catchment, presented through the authorised territorial
 * queues. It is the hub of the queue routes and shows the caseload BY QUEUE;
 * the Patients page stays the flat table. They never render the same thing.
 *
 * Figures, the queue navigation as one row of four destinations, three
 * equal cards distributing the same caseload (handover state, practice
 * contact, territory), then the caseload grouped by queue in one card — each
 * queue a titled region with its own pager.
 */
import { useState } from "react";
import { ArrowUpRight, UsersRound } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { gpCopy } from "@/lib/gp-clinic-copy";
import { LinkButton } from "../primitives";
import { EmptyState } from "../states";
import { Pagination } from "../ui/pagination";
import { WbBody, WbCard, WbHeader } from "../workbench";
import { NO_FILTERS, QUEUE_HREF, QUEUES, filterAssignments, filterKey, filtersActive, termFor, usePaged, useTerritory, type Filters, type Queue, type TerritorialItem } from "./model";
import { AccessState, AssignmentList, AssignmentRow, AssignmentToolbar, ContactCard, HandoverStateCard, QueueNav, QueueStats, ReadError, RowsSkeleton, TerritoryCard } from "./parts";

const QUEUE_PAGE = 5;

export function GpPopulation() {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const read = useTerritory<TerritorialItem>("/territory/patients", "GP gp-population");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const items = read.items;
  const filtered = filterAssignments(items, filters);
  const titleId = "gp-caseload-title";

  if (read.state === "signed-out" || read.state === "forbidden") return <AccessState state={read.state} />;

  return (
    <div className="@container grid gap-section">
      <QueueStats items={items} total={read.total} label={copy.caseload} source="territory/patients" state={read.state} />

      <QueueNav layout="row" />

      <div className="grid gap-section @4xl:auto-rows-fr @4xl:grid-cols-3">
        <HandoverStateCard items={items} state={read.state} />
        <ContactCard items={items} state={read.state} />
        <TerritoryCard items={items} state={read.state} />
      </div>

      <WbCard aria-labelledby={titleId}>
        <WbHeader
          titleId={titleId}
          title={t("gpCaseloadTitle", "Authorised territorial caseload")}
          meta={read.state === "ready" ? (filtered.length === items.length ? items.length : `${filtered.length} / ${items.length}`) : undefined}
          description={t("gpPurposePopulation", "Patients in this practice's registered home catchment, presented through authorised territorial queues.")}
        />
        {read.state === "ready" ? <AssignmentToolbar rows={items} filters={filters} onChange={setFilters} state /> : null}
        <WbBody flush>
          {read.state === "loading" ? <RowsSkeleton rows={6} /> : null}
          {read.state === "error" ? <ReadError onRetry={read.retry} /> : null}
          {read.state === "empty" ? (
            <EmptyState
              size="inline"
              icon={<UsersRound />}
              title={t("gpEmptyTitle", "No active territorial assignments")}
              description={t("gpEmptyDescription", "There are no current patient assignments authorised for this account. No substitute data has been shown.")}
            />
          ) : null}
          {read.state === "ready" ? (
            <div className="grid gap-px bg-line @2xl:grid-cols-2">
              {QUEUES.map((queue) => (
                <QueueSection
                  key={queue}
                  queue={queue}
                  rows={filtered.filter((item) => item.queue === queue)}
                  filtered={filtersActive(filters) && items.some((item) => item.queue === queue)}
                  resetKey={filterKey(filters)}
                  onClear={() => setFilters(NO_FILTERS)}
                />
              ))}
            </div>
          ) : null}
        </WbBody>
      </WbCard>
    </div>
  );
}

/** One queue of the caseload: a titled region (the specs find it by the queue's
 *  name), its rows five at a time, and the route that lists the whole queue. */
function QueueSection({ queue, rows, filtered, resetKey, onClear }: { queue: Queue; rows: TerritorialItem[]; filtered: boolean; resetKey: string; onClear: () => void }) {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const term = termFor(t);
  const paged = usePaged(rows, QUEUE_PAGE, resetKey);
  const titleId = `gp-queue-${queue}`;
  return (
    <section aria-labelledby={titleId} className="flex min-w-0 flex-col bg-surface-1">
      <div className="flex min-h-10 items-center gap-2 border-b border-line bg-surface-2 pr-2 pl-panel">
        <h3 id={titleId} className="min-w-0 text-label-sm text-foreground">
          {term(queue)}
        </h3>
        <span className="text-paragraph-xs text-muted-foreground tabular-nums">{rows.length}</span>
        {queue !== "first_contact" ? (
          <LinkButton href={QUEUE_HREF[queue]} variant="ghost" size="icon" className="ml-auto size-10" aria-label={`${copy.openQueue}: ${term(queue)}`} title={copy.openQueue}>
            <ArrowUpRight aria-hidden="true" className="size-5" />
          </LinkButton>
        ) : null}
      </div>
      {rows.length ? (
        <>
          <AssignmentList>
            {paged.rows.map((item) => (
              <AssignmentRow key={item.assignment_id} item={item} />
            ))}
          </AssignmentList>
          {paged.totalPages > 1 ? (
            <div className="mt-auto border-t border-line px-panel py-3">
              <Pagination page={paged.page} totalPages={paged.totalPages} onPageChange={paged.setPage} label={term(queue)} />
            </div>
          ) : null}
        </>
      ) : filtered ? (
        <EmptyState size="compact" variant="no-results" onClearFilters={onClear} />
      ) : (
        <EmptyState size="compact" title={t("gpQueueEmpty", "Nobody in this queue.")} />
      )}
    </section>
  );
}
