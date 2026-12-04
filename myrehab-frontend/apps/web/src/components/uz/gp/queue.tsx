"use client";

/**
 * The three queue pages no sidebar entry leads to — new assignments
 * (GET /territory/queues/acknowledgement), hospital to home (…/handover) and
 * community follow-up (…/follow_up). Each is the caseload filtered by its
 * persisted queue, so an empty queue says "nobody in this queue", never "no
 * assignments": other queues may still hold patients.
 *
 * List page (APP-SPEC archetype B): the contact figures, then the queue's card
 * (the way back to the queue hub in its header). Hospital to home adds the
 * handover packets the practice has received, for the organisations of the
 * assignments the server already authorised — never an address-derived or
 * typed organisation.
 */
import { useState } from "react";

import { useLanguage } from "@/lib/i18n";
import { gpCopy } from "@/lib/gp-clinic-copy";
import { GpHandoverInbox } from "@/components/gp-handover-inbox";
import { EmptyState } from "../states";
import { WbBody, WbCard, WbHeader } from "../workbench";
import {
  NO_FILTERS,
  PAGE_SIZE,
  QUEUE_SOURCE,
  filterAssignments,
  filterKey,
  patientName,
  termFor,
  usePaged,
  useTerritory,
  type Filters,
  type Queue,
  type TerritorialItem,
} from "./model";
import { AccessState, AssignmentTable, AssignmentToolbar, BackLink, ContactStats, ListFooter, ReadError, RowsSkeleton } from "./parts";

const PURPOSE: Record<Exclude<Queue, "first_contact">, [string, string]> = {
  acknowledgement: ["gpPurposeNewlyEnrolled", "Active territorial assignments this practice has not yet acknowledged. No enrolment date or clinical detail is inferred."],
  handover: ["gpPurposeReturningHome", "Active hospital-to-home handovers authorised for this practice, using the persisted transition state and responsible territorial team."],
  follow_up: ["gpPurposeFollowUps", "Patients whose persisted territorial assignment has reached active community follow-up. No schedule or overdue status is inferred."],
};

export function GpQueue({ queue }: { queue: Exclude<Queue, "first_contact"> }) {
  const { lang, t } = useLanguage();
  const copy = gpCopy[lang];
  const term = termFor(t);
  const read = useTerritory<TerritorialItem>(`/territory/queues/${queue}`, `GP queue ${queue}`);
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const items = read.items;
  const rows = filterAssignments(items, filters);
  const paged = usePaged(rows, PAGE_SIZE, filterKey(filters));
  const titleId = "gp-caseload-title";

  if (read.state === "signed-out" || read.state === "forbidden") return <AccessState state={read.state} />;

  const organizationIds = [...new Set(items.map((item) => item.organization?.id).filter((id): id is number => typeof id === "number"))];

  return (
    <div className="@container grid gap-section">
      <ContactStats items={items} total={read.total} label={copy.inQueue} source={QUEUE_SOURCE[queue]} state={read.state} />
      <WbCard aria-labelledby={titleId}>
        <WbHeader
          titleId={titleId}
          title={term(queue)}
          meta={read.state === "ready" ? (rows.length === items.length ? items.length : `${rows.length} / ${items.length}`) : undefined}
          description={t(...PURPOSE[queue])}
          actions={<BackLink />}
        />
        {read.state === "ready" ? <AssignmentToolbar rows={items} filters={filters} onChange={setFilters} state={queue === "handover"} /> : null}
        <WbBody flush>
          {read.state === "loading" ? <RowsSkeleton rows={6} /> : null}
          {read.state === "error" ? <ReadError onRetry={read.retry} /> : null}
          {read.state === "empty" ? (
            <EmptyState
              size="inline"
              title={t("gpQueueEmpty", "Nobody in this queue.")}
              description={t("gpQueueEmptyDescription", "No assignment in your authorised territorial caseload is in this queue now. Other queues may still hold patients.")}
            />
          ) : null}
          {read.state === "ready" && rows.length ? <AssignmentTable rows={paged.rows} caption={term(queue)} /> : null}
          {read.state === "ready" && !rows.length ? <EmptyState size="inline" variant="no-results" onClearFilters={() => setFilters(NO_FILTERS)} /> : null}
        </WbBody>
        {read.state === "ready" && rows.length ? <ListFooter paged={paged} label={term(queue)} /> : null}
      </WbCard>

      {queue === "handover" && read.state === "ready" && organizationIds.length ? (
        <GpHandoverInbox
          organizationIds={organizationIds}
          patientName={(patientId) => {
            const match = items.find((item) => item.patient_id === patientId);
            return match ? patientName(t, match) : `${t("gpPatient", "Patient")} #${patientId}`;
          }}
        />
      ) : null}
    </div>
  );
}
