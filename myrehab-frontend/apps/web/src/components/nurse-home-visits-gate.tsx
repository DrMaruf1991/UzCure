"use client";

/**
 * Home visit coordination (PAGE-038): today, upcoming, earlier-still-open and
 * completed visits from ONE server-scoped list (GET /nurse-visits/, filtered by the
 * API's own access predicate). The page used to ask only for the UTC day and then
 * say "No visits — Visits assigned to you appear here" while a visit was assigned
 * for tomorrow; an absent day is not an absent caseload.
 *
 * One list card (workbench grammar): the search strip, then ONE table whose
 * groups are row groups (`<tbody data-visit-group>`, each opened by a 40px h3
 * row), one row per visit (`data-visit-id`), the visit type named through the
 * corpus (`data-visit-type`). One table keeps every group on the same columns.
 */
import { useEffect, useMemo, useState } from "react";
import { ArrowRight, CalendarDays, MapPin } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import { EmptyState, ErrorState, ForbiddenState, LoadingState, SignedOutState } from "@/components/uz/states";
import { Absent, Avatar, Badge, LinkButton } from "@/components/uz/primitives";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { SearchInput } from "@/components/uz/ui/field";
import { Table, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbFooter, WbHeader } from "@/components/uz/workbench";
import { formatDateTime } from "@/lib/i18n/datetime";
import { fill, useLanguage } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { communityCareCopy } from "@/lib/community-care-copy";
import { nurseUiCopy } from "@/lib/nurse-ui-copy";
import { compareVisitSchedule, isOpenVisit, localVisitDay, nurseVisitTerms, visitStatusTone, type NurseVisitRow } from "@/components/nurse-visit-terms";

type GroupKey = "today" | "earlier-open" | "upcoming" | "closed";

/* The table grammar of the workbench: a 40px header row on surface-2 in label-xs. */
const TH = "h-10 bg-surface-2 py-0 text-label-xs";
const COLUMNS = 6;

export function NurseHomeVisitsGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const copy = communityCareCopy[lang];
  const ui = nurseUiCopy[lang];
  const [state, setState] = useState<"loading" | "signed-out" | "forbidden" | "error" | "ready">("loading");
  const [visits, setVisits] = useState<NurseVisitRow[]>([]);
  const [reloadKey, setReloadKey] = useState(0);
  const [query, setQuery] = useState("");

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        if (session.role !== "nurse") return active && setState("forbidden");
        const response = await apiFetch("/nurse-visits/");
        if (response.status === 401) return active && setState("signed-out");
        if (response.status === 403) return active && setState("forbidden");
        if (!response.ok) throw new Error("nurse-visits");
        const payload = (await response.json()) as unknown;
        if (!Array.isArray(payload)) throw new Error("nurse-visits-shape");
        if (active) {
          setVisits((payload as NurseVisitRow[]).slice().sort(compareVisitSchedule));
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

  const groups = useMemo(() => {
    const today = localVisitDay();
    return {
      today: visits.filter((visit) => visit.scheduled_date === today),
      upcoming: visits.filter((visit) => (visit.scheduled_date ?? "") > today && isOpenVisit(visit)),
      earlierOpen: visits.filter((visit) => visit.scheduled_date && visit.scheduled_date < today && isOpenVisit(visit)),
      closed: visits.filter((visit) => visit.scheduled_date !== today && !isOpenVisit(visit)),
    };
  }, [visits]);

  const needle = query.trim().toLocaleLowerCase();
  const matches = (visit: NurseVisitRow) =>
    !needle || [visit.patient_name, visit.patient_address].some((value) => (value ?? "").toLocaleLowerCase().includes(needle));

  const terms = nurseVisitTerms(t);
  const titleId = "nurse-visits-title";
  const figureLabels = [t("nsScheduled", "Scheduled"), t("nurseStatToday", "Today"), t("nurseVisitsEarlierOpenTitle", "Earlier visits not yet closed"), t("nurseVisitsCompletedTitle", "Completed or cancelled")];
  const strip = "sm:grid-cols-2 xl:grid-cols-4";

  if (state === "signed-out") return <SignedOutState description={t("nurseVisitsSignedOut", "Sign in securely to view home visits assigned to your nursing caseload.")} />;
  if (state === "forbidden") return <ForbiddenState description={t("nurseVisitsForbidden", "Your current role cannot open nurse home visits.")} />;
  if (state === "loading" || state === "error" || !visits.length) {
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
          <WbHeader titleId={titleId} title={ui.allVisits} />
          <WbBody flush className={state === "loading" ? "py-3" : undefined}>
            {state === "loading" ? (
              <LoadingState label={t("nurseLoading", "Loading…")} rows={4} localized inline />
            ) : state === "error" ? (
              <ErrorState inline onRetry={() => setReloadKey((key) => key + 1)} />
            ) : (
              <EmptyState size="inline" icon={<CalendarDays />} title={t("nurseVisitsEmptyTitle", "No visits")} description={t("nurseVisitsNoneAssigned", "No visits are assigned to you.")} />
            )}
          </WbBody>
        </WbCard>
      </div>
    );
  }

  // A date-only value is a calendar day, not an instant: format it in UTC so no device
  // offset can move it to the neighbouring day.
  const dayOf = (visit: NurseVisitRow) =>
    visit.scheduled_date ? formatDateTime(lang, `${visit.scheduled_date}T00:00:00Z`, { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" }) : null;

  const sections: Array<{ key: GroupKey; title: string; rows: NurseVisitRow[]; empty: string | null }> = [
    { key: "today", title: t("nsSchedule", "Today's home visit schedule"), rows: groups.today, empty: t("nurseTodayEmptyTitle", "No visits today") },
    { key: "earlier-open", title: t("nurseVisitsEarlierOpenTitle", "Earlier visits not yet closed"), rows: groups.earlierOpen, empty: null },
    { key: "upcoming", title: t("nurseVisitsUpcomingTitle", "Upcoming visits"), rows: groups.upcoming, empty: null },
    { key: "closed", title: t("nurseVisitsCompletedTitle", "Completed or cancelled"), rows: groups.closed, empty: null },
  ];
  /* A group shows when it holds visits, or — for today, without a search — to
     say the day is empty. A search hides the groups it matches nothing in. */
  const shownSections = sections
    .map((section) => ({ ...section, visible: section.rows.filter(matches) }))
    .filter((section) => (needle ? section.visible.length > 0 : section.rows.length > 0 || section.empty !== null));
  const visibleCount = shownSections.reduce((sum, section) => sum + section.visible.length, 0);

  const scheduled = groups.today.length + groups.upcoming.length + groups.earlierOpen.length;
  const closed = groups.closed.length + groups.today.filter((visit) => !isOpenVisit(visit)).length;
  return (
    <div className="grid gap-section">
      <StatStrip aria-label={t("nsVisits", "Home visits")} className={strip}>
        <StatCard label={figureLabels[0]} value={scheduled} source="nurse-visits[].scheduled_date" />
        <StatCard label={figureLabels[1]} value={groups.today.length} source="nurse-visits[].scheduled_date" />
        <StatCard
          label={figureLabels[2]}
          value={<span className={groups.earlierOpen.length ? "text-warning" : undefined}>{groups.earlierOpen.length}</span>}
          source="nurse-visits[].status"
        />
        <StatCard label={figureLabels[3]} value={closed} source="nurse-visits[].status" />
      </StatStrip>

      <WbCard aria-labelledby={titleId}>
        <WbHeader titleId={titleId} title={ui.allVisits} meta={visits.length} />
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-panel py-3" data-toolbar="">
          <div className="min-w-[min(100%,16rem)] flex-1">
            <SearchInput value={query} onChange={(event) => setQuery(event.target.value)} placeholder={copy.searchVisits} aria-label={copy.searchVisits} />
          </div>
        </div>
        <WbBody flush>
          {shownSections.length ? (
            <Table stack aria-labelledby={titleId}>
              <thead>
                <tr>
                  <Th className={cn(TH, "w-28")}>{copy.when}</Th>
                  <Th className={cn(TH, "min-w-[10rem]")}>{t("cgSelectPatient", "Patient")}</Th>
                  <Th className={cn(TH, "min-w-[8rem]")}>{t("nsVisitType", "Visit type")}</Th>
                  {/* Below xl the address moves under the patient's name and the
                      row action shows its arrow only, so the table never scrolls
                      sideways inside the card. */}
                  <Th className={cn(TH, "min-w-[13rem] max-xl:hidden")}>{t("adminRegAddress", "Address")}</Th>
                  <Th className={cn(TH, "w-36")}>{copy.status}</Th>
                  <Th className={cn(TH, "w-14 xl:w-40")}>
                    <span className="sr-only">{t("inboxColAction", "Action")}</span>
                  </Th>
                </tr>
              </thead>
              {shownSections.map((section) => {
                const groupTitleId = `nurse-visits-${section.key}`;
                return (
                  <tbody key={section.key} data-visit-group={section.key} aria-labelledby={groupTitleId} className="border-b border-line last:border-b-0">
                    {/* `!`: under 768px the stacked-table rules pad every row and
                        zero every cell; a group row stays a full-bleed band. */}
                    <tr className="border-b border-line max-md:p-0!">
                      <td colSpan={COLUMNS} className="h-10 bg-surface-2 px-panel! py-2!">
                        <span className="flex flex-wrap items-baseline gap-x-2">
                          <h3 id={groupTitleId} className="text-label-sm text-foreground">
                            {section.title}
                          </h3>
                          <span className={cn("text-paragraph-xs tabular-nums", section.key === "earlier-open" && section.rows.length ? "text-warning" : "text-muted-foreground")}>
                            {section.rows.length}
                          </span>
                        </span>
                      </td>
                    </tr>
                    {section.visible.length ? (
                      section.visible.map((visit) => {
                        const name = visit.patient_name || `${t("cgSelectPatient", "Patient")} #${visit.patient_id}`;
                        const date = dayOf(visit);
                        const isToday = section.key === "today";
                        return (
                          <Tr key={visit.id} data-visit-id={visit.id}>
                            {/* The time leads the row: on a phone the stacked card opens with it. */}
                            <Td data-lead="true" className="whitespace-nowrap">
                              <span className="grid gap-0.5 tabular-nums">
                                {!isToday && date ? <span className="text-label-sm text-foreground first-letter:uppercase">{date}</span> : null}
                                <span className={isToday ? "text-label-sm text-foreground" : "text-paragraph-xs text-muted-foreground"}>
                                  {visit.scheduled_time ?? (isToday || !date ? <Absent label={t("nurseWhenNotRecorded", "No date recorded")} /> : null)}
                                </span>
                              </span>
                            </Td>
                            <Td data-label={t("cgSelectPatient", "Patient")}>
                              <span className="flex min-w-0 items-center gap-3">
                                <Avatar name={name} className="size-8" />
                                <span className="grid min-w-0 gap-0.5">
                                  <span className="text-label-sm text-foreground" translate="no">
                                    {name}
                                  </span>
                                  <span className="flex items-start gap-1 text-paragraph-xs text-muted-foreground xl:hidden">
                                    <MapPin aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
                                    <span className="sr-only">{t("adminRegAddress", "Address")}:</span>
                                    {visit.patient_address || <Absent label={t("nurseAddressNotRecorded", "No address recorded")} />}
                                  </span>
                                </span>
                              </span>
                            </Td>
                            {/* Priority is a word under the type, not a second badge: only the server's `high` is coloured. */}
                            <Td data-label={t("nsVisitType", "Visit type")}>
                              <span className="grid gap-0.5">
                                <span data-visit-type="">{terms.visitType(visit.visit_type) ?? <Absent label={t("nurseVitalNotRecorded", "Not recorded")} />}</span>
                                <span className={cn("text-paragraph-xs", visit.priority === "high" ? "text-danger" : "text-muted-foreground")}>
                                  {copy.priority}: {terms.priority(visit.priority) ?? <Absent label={t("nurseVitalNotRecorded", "Not recorded")} />}
                                </span>
                              </span>
                            </Td>
                            {/* `!`: the phone's stacked-table rules would otherwise show it again. */}
                            <Td data-label={t("adminRegAddress", "Address")} className="text-muted-foreground max-xl:hidden!">
                              {visit.patient_address ? (
                                <span className="inline-flex items-start gap-1">
                                  <MapPin aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
                                  {visit.patient_address}
                                </span>
                              ) : (
                                <Absent label={t("nurseAddressNotRecorded", "No address recorded")} />
                              )}
                            </Td>
                            <Td data-label={copy.status}>
                              {visit.status ? (
                                <span>
                                  <Badge tone={visitStatusTone(visit.status)} dot>
                                    {terms.status(visit.status)}
                                  </Badge>
                                </span>
                              ) : (
                                <Absent label={t("nurseVitalNotRecorded", "Not recorded")} />
                              )}
                            </Td>
                            <Td align="end">
                              {isToday ? (
                                <span>
                                  <LinkButton
                                    href={`/dashboard/nurse-today?visit=${visit.id}`}
                                    variant="ghost"
                                    size="sm"
                                    className="-ml-3 text-primary md:-mr-3 md:ml-0"
                                    aria-label={`${t("nurseHubOpenVisit", "Open visit")}: ${name}`}
                                  >
                                    <span className="md:max-xl:sr-only">{t("nurseHubOpenVisit", "Open visit")}</span>
                                    <ArrowRight aria-hidden="true" className="size-4" />
                                  </LinkButton>
                                </span>
                              ) : null}
                            </Td>
                          </Tr>
                        );
                      })
                    ) : (
                      <tr className="max-md:p-0!">
                        <td colSpan={COLUMNS} className="px-panel! py-4! text-paragraph-sm text-muted-foreground">
                          {section.empty}
                        </td>
                      </tr>
                    )}
                  </tbody>
                );
              })}
            </Table>
          ) : (
            <EmptyState size="inline" variant="no-results" onClearFilters={() => setQuery("")} />
          )}
        </WbBody>
        <WbFooter>
          <p className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(copy.showing, { shown: visibleCount, total: visits.length })}</p>
        </WbFooter>
      </WbCard>
    </div>
  );
}
