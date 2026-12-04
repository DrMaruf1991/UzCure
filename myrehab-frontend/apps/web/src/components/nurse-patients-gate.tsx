"use client";

/**
 * The nurse's roster: GET /nurse/patients, each patient beside their own next open
 * visit from GET /nurse-visits/ (the API's access-scoped list).
 *
 * The next-visit cell used to be the page label "Assigned patients" — the same words
 * on every card, telling the nurse nothing about that person. It states the patient's
 * own next open visit, or that none is scheduled. If the schedule cannot be read the
 * cell says so; a failed read is never shown as "no visit".
 *
 * One list card (workbench grammar): header with the count, a toolbar strip
 * (search, next-visit filter), the table, and a footer with the range and pages.
 */
import { useEffect, useMemo, useState } from "react";
import { CalendarClock, MapPin, Users } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { counted } from "@/lib/i18n/counted";
import { communityCareCopy } from "@/lib/community-care-copy";
import { nurseUiCopy } from "@/lib/nurse-ui-copy";
import { cn } from "@/lib/utils";
import { useSession } from "@/components/uz/session";
import { Absent, Avatar, Badge } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, LoadingState, SignedOutState } from "@/components/uz/states";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { SearchInput, Select } from "@/components/uz/ui/field";
import { Alert } from "@/components/uz/ui/alert";
import { Pagination } from "@/components/uz/ui/pagination";
import { Table, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbFooter, WbHeader } from "@/components/uz/workbench";
import { compareVisitSchedule, isOpenVisit, nurseVisitTerms, visitStatusTone, type NurseVisitRow } from "@/components/nurse-visit-terms";

type NursePatient = { patient_id: number; patient_name: string; full_name: string };
type Filter = "all" | "scheduled" | "unscheduled";

const PAGE_SIZE = 10;

/* The table grammar of the workbench: a 40px header row on surface-2 in label-xs. */
const TH = "h-10 bg-surface-2 py-0 text-label-xs";

export function NursePatientsGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const copy = communityCareCopy[lang];
  const ui = nurseUiCopy[lang];
  const [state, setState] = useState<"loading" | "signed-out" | "forbidden" | "error" | "ready">("loading");
  const [patients, setPatients] = useState<NursePatient[]>([]);
  const [visits, setVisits] = useState<NurseVisitRow[] | null>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [page, setPage] = useState(1);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        if (session.role !== "nurse") return active && setState("forbidden");
        const response = await apiFetch("/nurse/patients");
        if (response.status === 401) return active && setState("signed-out");
        if (response.status === 403) return active && setState("forbidden");
        if (!response.ok) throw new Error("nurse-patients");
        const roster = (await response.json()) as NursePatient[];
        let schedule: NurseVisitRow[] | null = null;
        try {
          const visitsResponse = await apiFetch("/nurse-visits/");
          const body = visitsResponse.ok ? ((await visitsResponse.json()) as unknown) : null;
          schedule = Array.isArray(body) ? (body as NurseVisitRow[]).slice().sort(compareVisitSchedule) : null;
        } catch {
          schedule = null;
        }
        if (active) {
          setPatients(roster);
          setVisits(schedule);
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

  /* Each patient's next OPEN visit, in schedule order; null when the schedule is unreadable. */
  const nextById = useMemo(() => {
    if (visits === null) return null;
    const map = new Map<number, NurseVisitRow>();
    for (const visit of visits) if (isOpenVisit(visit) && !map.has(visit.patient_id)) map.set(visit.patient_id, visit);
    return map;
  }, [visits]);

  const rows = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return patients.filter((patient) => {
      if (nextById && filter !== "all" && (filter === "scheduled") !== nextById.has(patient.patient_id)) return false;
      if (!needle) return true;
      return (patient.patient_name || patient.full_name || "").toLocaleLowerCase().includes(needle) || String(patient.patient_id) === needle.replace(/^#/, "");
    });
  }, [patients, nextById, filter, query]);

  const titleId = "nurse-patients-title";
  const title = t("nsDashTitle", "Patronage nurse dashboard");
  const figureLabels = [t("nsAssigned", "Assigned patients"), copy.withOpenVisit, t("nursePatientNoOpenVisit", "No open visit scheduled")];
  const strip = "sm:grid-cols-3";

  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState />;
  if (state === "loading" || state === "error") {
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
              <LoadingState label={t("cgLoading", "Loading…")} rows={4} localized inline />
            ) : (
              <ErrorState inline onRetry={() => setReloadKey((key) => key + 1)} />
            )}
          </WbBody>
        </WbCard>
      </div>
    );
  }

  const terms = nurseVisitTerms(t);
  const unavailableLabel = t("nurseVisitScheduleUnavailable", "Visit schedule could not be loaded");
  const unreadable = <Absent label={unavailableLabel} />;
  const withVisit = nextById ? patients.filter((patient) => nextById.has(patient.patient_id)).length : null;
  const totalPages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const current = Math.min(page, totalPages);
  const shown = rows.slice((current - 1) * PAGE_SIZE, current * PAGE_SIZE);
  const from = rows.length ? (current - 1) * PAGE_SIZE + 1 : 0;
  const day = (visit: NurseVisitRow) =>
    visit.scheduled_date ? formatDateTime(lang, `${visit.scheduled_date}T00:00:00Z`, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" }) : "";
  const noVisit = t("nursePatientNoOpenVisit", "No open visit scheduled");

  return (
    <div className="grid gap-section">
      <StatStrip className={strip}>
        <StatCard label={figureLabels[0]} value={patients.length} source="nurse/patients.length" />
        <StatCard label={figureLabels[1]} value={withVisit === null ? unreadable : withVisit} source="nurse-visits[].status" />
        <StatCard
          label={figureLabels[2]}
          value={withVisit === null ? unreadable : <span className={patients.length - withVisit ? "text-warning" : undefined}>{patients.length - withVisit}</span>}
          source="nurse-visits[].status"
        />
      </StatStrip>

      <WbCard aria-labelledby={titleId}>
        <WbHeader titleId={titleId} title={title} meta={counted(t, lang, "patientRosterCount", patients.length)} />
        {patients.length ? (
          <>
            <div className="flex flex-wrap items-center gap-3 border-b border-line px-panel py-3" data-toolbar="">
              <div className="min-w-[min(100%,16rem)] flex-1">
                <SearchInput
                  value={query}
                  onChange={(event) => {
                    setQuery(event.target.value);
                    setPage(1);
                  }}
                  placeholder={copy.searchPatients}
                  aria-label={copy.searchPatients}
                />
              </div>
              {nextById ? (
                <Select
                  className="w-full sm:w-64"
                  icon={<CalendarClock />}
                  aria-label={t("nurseNextVisit", "Next visit")}
                  value={filter}
                  onValueChange={(next) => {
                    setFilter(next as Filter);
                    setPage(1);
                  }}
                  options={[
                    { value: "all", label: t("nurseFilterAll", "All") },
                    { value: "scheduled", label: copy.filterScheduled },
                    { value: "unscheduled", label: copy.filterUnscheduled },
                  ]}
                />
              ) : null}
            </div>
            {visits === null ? (
              <div className="border-b border-line px-panel py-3">
                <Alert status="warning" role="status">
                  {unavailableLabel}
                </Alert>
              </div>
            ) : null}
            <WbBody flush>
              {rows.length ? (
                <Table stack aria-labelledby={titleId}>
                  <thead>
                    <tr>
                      <Th className={cn(TH, "min-w-[12rem] xl:w-[28%]")}>{t("cgSelectPatient", "Patient")}</Th>
                      <Th className={TH}>{t("nurseNextVisit", "Next visit")}</Th>
                      <Th className={TH}>{t("nsVisitType", "Visit type")}</Th>
                      <Th className={TH}>{copy.status}</Th>
                      {/* Below xl the address moves under the patient's name, so the
                          table keeps four columns and never scrolls sideways. */}
                      <Th className={cn(TH, "w-[30%] max-xl:hidden")}>{t("adminRegAddress", "Address")}</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {shown.map((patient) => {
                      const next = nextById?.get(patient.patient_id) ?? null;
                      const name = patient.patient_name || patient.full_name || `#${patient.patient_id}`;
                      return (
                        <Tr key={patient.patient_id} data-patient-id={patient.patient_id}>
                          <Td data-lead="true">
                            <span className="flex min-w-0 items-center gap-3">
                              <Avatar name={name} />
                              <span className="grid min-w-0 gap-0.5">
                                <span className="text-label-sm text-foreground" translate="no">
                                  {name}
                                </span>
                                <span className="text-paragraph-xs text-muted-foreground tabular-nums">ID {patient.patient_id}</span>
                                {next ? (
                                  <span className="flex items-start gap-1 text-paragraph-xs text-muted-foreground xl:hidden">
                                    <MapPin aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
                                    <span className="sr-only">{t("adminRegAddress", "Address")}:</span>
                                    {next.patient_address || <Absent label={t("nurseAddressNotRecorded", "No address recorded")} />}
                                  </span>
                                ) : null}
                              </span>
                            </span>
                          </Td>
                          <Td data-label={t("nurseNextVisit", "Next visit")}>
                            {/* The cell states this patient's own next visit — or, in words, that there is none. */}
                            <span data-testid="nurse-patient-next-visit" className={next ? "whitespace-nowrap text-foreground tabular-nums" : "text-muted-foreground"}>
                              {nextById === null
                                ? unavailableLabel
                                : next
                                  ? [day(next), next.scheduled_time].filter(Boolean).join(" · ") || <Absent label={t("nurseWhenNotRecorded", "No date recorded")} />
                                  : noVisit}
                            </span>
                          </Td>
                          <Td data-label={t("nsVisitType", "Visit type")}>
                            {nextById === null ? unreadable : next ? terms.visitType(next.visit_type) ?? <Absent label={t("nurseVitalNotRecorded", "Not recorded")} /> : <Absent label={noVisit} />}
                          </Td>
                          <Td data-label={copy.status}>
                            {next?.status ? (
                              <span>
                                <Badge tone={visitStatusTone(next.status)} dot>
                                  {terms.status(next.status)}
                                </Badge>
                              </span>
                            ) : (
                              <Absent label={nextById === null ? unavailableLabel : noVisit} />
                            )}
                          </Td>
                          {/* `!`: the phone's stacked-table rules would otherwise show it again. */}
                          <Td data-label={t("adminRegAddress", "Address")} className="text-muted-foreground max-xl:hidden!">
                            {next?.patient_address ? (
                              <span className="inline-flex items-start gap-1">
                                <MapPin aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
                                {next.patient_address}
                              </span>
                            ) : (
                              <Absent label={t("nurseAddressNotRecorded", "No address recorded")} />
                            )}
                          </Td>
                        </Tr>
                      );
                    })}
                  </tbody>
                </Table>
              ) : (
                <EmptyState
                  size="inline"
                  variant="no-results"
                  onClearFilters={() => {
                    setQuery("");
                    setFilter("all");
                    setPage(1);
                  }}
                />
              )}
            </WbBody>
            {rows.length ? (
              <WbFooter className="justify-between">
                <p className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(ui.range, { from, to: from + shown.length - 1, total: rows.length })}</p>
                <Pagination page={current} totalPages={totalPages} onPageChange={setPage} label={copy.listPages} className="ml-auto" />
              </WbFooter>
            ) : null}
          </>
        ) : (
          <WbBody flush>
            <EmptyState size="inline" icon={<Users />} title={t("nursePatientsEmptyTitle", "No assigned patients")} description={t("nsTerritoryDesc", "Territory and roster appear once available.")} />
          </WbBody>
        )}
      </WbCard>
    </div>
  );
}
