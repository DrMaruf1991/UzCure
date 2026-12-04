"use client";

/**
 * Patients (GET /territory/patients): the practice caseload as one flat list,
 * scoped to the patients this GP is authorised to see. The population page
 * shows the same caseload BY QUEUE; this one is the table to search.
 *
 * List page (APP-SPEC archetype B): the contact figures, then one card —
 * header, toolbar strip, the table, the paged footer.
 */
import { useState } from "react";
import { UsersRound } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { gpCopy } from "@/lib/gp-clinic-copy";
import { EmptyState } from "../states";
import { WbBody, WbCard, WbHeader } from "../workbench";
import { NO_FILTERS, PAGE_SIZE, filterAssignments, filterKey, usePaged, useTerritory, type Filters, type TerritorialItem } from "./model";
import { AccessState, AssignmentTable, AssignmentToolbar, ContactStats, ListFooter, ReadError, RowsSkeleton } from "./parts";

export function GpCaseload() {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const read = useTerritory<TerritorialItem>("/territory/patients", "GP gp-patients");
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const items = read.items;
  const rows = filterAssignments(items, filters);
  const paged = usePaged(rows, PAGE_SIZE, filterKey(filters));
  const titleId = "gp-caseload-title";
  const title = t("gpCaseloadTitle", "Authorised territorial caseload");

  if (read.state === "signed-out" || read.state === "forbidden") return <AccessState state={read.state} />;

  return (
    <div className="@container grid gap-section">
      <ContactStats items={items} total={read.total} label={copy.caseload} source="territory/patients" state={read.state} />
      <WbCard aria-labelledby={titleId}>
        <WbHeader
          titleId={titleId}
          title={title}
          meta={read.state === "ready" ? (rows.length === items.length ? items.length : `${rows.length} / ${items.length}`) : undefined}
          description={t("gpPurposePatients", "The practice caseload, scoped to patients this GP is authorised to see.")}
        />
        {read.state === "ready" ? <AssignmentToolbar rows={items} filters={filters} onChange={setFilters} queue state /> : null}
        <WbBody flush>
          {read.state === "loading" ? <RowsSkeleton rows={8} /> : null}
          {read.state === "error" ? <ReadError onRetry={read.retry} /> : null}
          {read.state === "empty" ? (
            <EmptyState
              size="inline"
              icon={<UsersRound />}
              title={t("gpEmptyTitle", "No active territorial assignments")}
              description={t("gpEmptyDescription", "There are no current patient assignments authorised for this account. No substitute data has been shown.")}
            />
          ) : null}
          {read.state === "ready" && rows.length ? <AssignmentTable rows={paged.rows} caption={title} showQueue showAction /> : null}
          {read.state === "ready" && !rows.length ? <EmptyState size="inline" variant="no-results" onClearFilters={() => setFilters(NO_FILTERS)} /> : null}
        </WbBody>
        {read.state === "ready" && rows.length ? <ListFooter paged={paged} /> : null}
      </WbCard>
    </div>
  );
}
