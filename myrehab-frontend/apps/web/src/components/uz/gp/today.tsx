"use client";

/**
 * Today (GET /territory/today): the day's territorial work — patients newly
 * assigned to this practice, those returning home from a treatment centre,
 * and follow-ups now due.
 *
 * Role home (APP-SPEC archetype A): the figures, then the work grid — the
 * day's list, filtered by queue, on the left; the queue navigation and the
 * territory breakdown on the right, the last card growing so both columns end
 * on one line.
 */
import { useState } from "react";
import { ArrowRight, UsersRound } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { gpCopy } from "@/lib/gp-clinic-copy";
import { LinkButton } from "../primitives";
import { EmptyState } from "../states";
import { WbBody, WbCard, WbHeader } from "../workbench";
import { NO_FILTERS, filterAssignments, filterKey, usePaged, useTerritory, type Filters, type TerritorialItem } from "./model";
import { AccessState, AssignmentList, AssignmentRow, AssignmentToolbar, ListFooter, OpenQueueLink, QueueNav, QueueStats, ReadError, RowsSkeleton, TerritoryCard } from "./parts";

const TODAY_PAGE = 8;

export function GpToday() {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const read = useTerritory<TerritorialItem>("/territory/today", "GP gp-today");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const items = read.items;
  const rows = filterAssignments(items, filters);
  const paged = usePaged(rows, TODAY_PAGE, filterKey(filters));
  const titleId = "gp-caseload-title";

  if (read.state === "signed-out" || read.state === "forbidden") return <AccessState state={read.state} />;

  return (
    // A container: the work grid splits by the width the shell leaves it, not by the viewport.
    <div className="@container grid gap-section">
      <QueueStats items={items} total={read.total} label={copy.todayWork} source="territory/today" state={read.state} />

      <div className="grid gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem]">
        <WbCard aria-labelledby={titleId}>
          <WbHeader
            titleId={titleId}
            title={t("gpCaseloadTitle", "Authorised territorial caseload")}
            meta={read.state === "ready" ? (rows.length === items.length ? items.length : `${rows.length} / ${items.length}`) : undefined}
            description={t("gpPurposeToday", "Today's territorial work: newly assigned patients, people returning home from a treatment centre, and follow-ups now due.")}
          />
          {read.state === "ready" ? <AssignmentToolbar rows={items} filters={filters} onChange={setFilters} queue counted territory={false} /> : null}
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
            {read.state === "ready" && rows.length ? (
              <AssignmentList>
                {paged.rows.map((item) => (
                  <AssignmentRow key={item.assignment_id} item={item} showQueue={!filters.queue} action={<OpenQueueLink item={item} />} />
                ))}
              </AssignmentList>
            ) : null}
            {read.state === "ready" && !rows.length ? <EmptyState size="inline" variant="no-results" onClearFilters={() => setFilters(NO_FILTERS)} /> : null}
          </WbBody>
          {/* The day's list is part of the practice caseload: "view all" leads the
              footer in every state, so an empty day still has its next step. */}
          <ListFooter
            paged={read.state === "ready" && rows.length ? paged : null}
            lead={
              <LinkButton href="/dashboard/gp-population" size="sm" variant="ghost" className="-ml-3">
                {t("gpTodayLinkPopulation", "View practice caseload")}
                <ArrowRight aria-hidden="true" className="size-4" />
              </LinkButton>
            }
          />
        </WbCard>

        <div className="grid gap-section @xl:grid-cols-2 @4xl:grid-cols-1 @4xl:grid-rows-[auto_minmax(0,1fr)]">
          <QueueNav />
          <TerritoryCard items={items} state={read.state} />
        </div>
      </div>
    </div>
  );
}
