"use client";

/**
 * The nurse's overview: what is scheduled today, what is next, and the
 * caseload behind it. Today's detailed schedule stays on
 * /dashboard/nurse-today; this page says where to go first.
 *
 *   figures          today's visits, open visits, assigned patients
 *   where to go first the next open visit (the work list)
 *   shift progress   completed of total and today's visits in time order (side)
 *   assigned patients the head of the roster beside each patient's visits today
 *
 * Built on the workbench card grammar (uz/workbench): one StatStrip, then the
 * work grid (list | 22.5rem side card of the same height), then the roster.
 */
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import { ArrowRight, CalendarCheck, CheckCircle2, MapPin, Navigation, Users } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import { EmptyState, ErrorState, ForbiddenState, LoadingState, SignedOutState } from "@/components/uz/states";
import { Absent, Avatar, Badge, LinkButton } from "@/components/uz/primitives";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { Table, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbFooter, WbHeader, WbList, WbListRow } from "@/components/uz/workbench";
import { fill, useLanguage } from "@/lib/i18n";
import { counted } from "@/lib/i18n/counted";
import { cn } from "@/lib/utils";
import { communityCareCopy } from "@/lib/community-care-copy";
import { nurseUiCopy } from "@/lib/nurse-ui-copy";
import {
  isOpenVisit,
  localVisitDay,
  nurseVisitTerms,
  visitStatusTone,
  type NurseVisitRow,
} from "@/components/nurse-visit-terms";

type State = "loading" | "signed-out" | "forbidden" | "ready" | "empty" | "error";
type NursePatient = { patient_id: number; patient_name?: string | null; full_name?: string | null };
type Terms = ReturnType<typeof nurseVisitTerms>;

/** The overview shows the head of the roster; the full list is /dashboard/nurse-patients. */
const ROSTER_PREVIEW = 8;

/* The table grammar of the workbench: a 40px header row on surface-2 in label-xs. */
const TH = "h-10 bg-surface-2 py-0 text-label-xs";

export function NurseDashboardGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const copy = communityCareCopy[lang];
  const [state, setState] = useState<State>("loading");
  const [patients, setPatients] = useState<NursePatient[]>([]);
  const [visits, setVisits] = useState<NurseVisitRow[]>([]);
  const [visitsUnavailable, setVisitsUnavailable] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);

  useEffect(() => {
    let active = true;
    const load = async () => {
      if (session.role !== "nurse") {
        if (active) setState("forbidden");
        return;
      }
      const roster = await apiFetch("/nurse/patients");
      if (roster.status === 401) {
        if (active) setState("signed-out");
        return;
      }
      if (roster.status === 403) {
        if (active) setState("forbidden");
        return;
      }
      if (!roster.ok) throw new Error("patients");
      const payload = (await roster.json()) as unknown;
      const items = Array.isArray(payload) ? (payload as NursePatient[]) : [];
      // The schedule is the second source; if it fails the roster still
      // renders and the page says the schedule is unavailable rather than
      // showing zero visits as if the day were empty.
      let dayVisits: NurseVisitRow[] = [];
      let unavailable = false;
      try {
        const schedule = await apiFetch(`/nurse-visits/?date_filter=${encodeURIComponent(localVisitDay())}`);
        const list = schedule.ok ? ((await schedule.json()) as unknown) : null;
        // A 200 that is not a list is not "no visits"; it is an unreadable schedule.
        if (Array.isArray(list)) dayVisits = list as NurseVisitRow[];
        else unavailable = true;
      } catch {
        unavailable = true;
      }
      if (!active) return;
      setPatients(items);
      setVisits(dayVisits.slice().sort((a, b) => String(a.scheduled_time ?? "99:99").localeCompare(String(b.scheduled_time ?? "99:99"))));
      setVisitsUnavailable(unavailable);
      // An empty roster with an unreadable schedule is not an empty day: the
      // page must say the schedule failed, never "no assigned patients".
      setState(items.length || dayVisits.length || unavailable ? "ready" : "empty");
    };
    load().catch(() => {
      if (active) setState("error");
    });
    return () => {
      active = false;
    };
  }, [session.role, reloadKey]);

  const day = useMemo(() => {
    const open = visits.filter(isOpenVisit);
    return { open, completed: visits.filter((visit) => visit.status === "completed").length, next: open[0] ?? null };
  }, [visits]);

  if (state === "signed-out") return <SignedOutState description={t("nurseDashSignedOut", "Sign in before any patient or visit information is requested.")} />;
  if (state === "forbidden") return <ForbiddenState description={t("nurseDashForbidden", "Your account does not have nurse access. No patient data was displayed.")} />;

  const terms = nurseVisitTerms(t);
  const figureLabels = [t("nsVisits", "Home visits"), t("nsActive", "Open visits"), t("nsAssigned", "Assigned patients")];
  const strip = "sm:grid-cols-3";

  if (state === "loading") {
    // Shaped like the page it becomes: the figures, then the work grid.
    return (
      <div className="grid gap-section">
        <StatStrip className={strip}>
          {figureLabels.map((label) => (
            <StatCard key={label} label={label} value={null} loading />
          ))}
        </StatStrip>
        <div className="grid gap-section xl:grid-cols-[minmax(0,1fr)_22.5rem]">
          <WbCard aria-labelledby="nurse-hub-day-title">
            <WbHeader titleId="nurse-hub-day-title" title={t("nurseHubDayTitle", "Where to go first")} />
            <WbBody flush className="py-3">
              <LoadingState label={t("loading", "Loading…")} rows={3} localized inline />
            </WbBody>
          </WbCard>
          <WbCard aria-hidden="true">
            <WbHeader title={copy.shiftProgress} />
            <WbBody className="grid content-start gap-3">
              <span className="uz-shimmer block h-3 w-40 rounded-full bg-weak" />
              <span className="uz-shimmer block h-2 w-full rounded-full bg-weak" />
            </WbBody>
          </WbCard>
        </div>
      </div>
    );
  }
  if (state === "error") {
    return (
      <WbCard aria-labelledby="nurse-hub-day-title">
        <WbHeader titleId="nurse-hub-day-title" title={t("nurseHubDayTitle", "Where to go first")} />
        <WbBody flush>
          <ErrorState inline onRetry={() => setReloadKey((key) => key + 1)} />
        </WbBody>
      </WbCard>
    );
  }
  if (state === "empty") {
    return (
      <WbCard aria-labelledby="nurse-overview-roster-title">
        <WbHeader titleId="nurse-overview-roster-title" title={t("nsAssigned", "Assigned patients")} />
        <WbBody flush>
          <EmptyState size="inline" icon={<Users />} title={t("nursePatientsEmptyTitle", "No assigned patients")} description={t("nsTerritoryDesc", "Territory and roster appear once available.")} />
        </WbBody>
      </WbCard>
    );
  }

  const patientName = (patient: NursePatient) => patient.patient_name || patient.full_name || `${t("cgSelectPatient", "Patient")} ${patient.patient_id}`;
  /* When the schedule could not be read, three of these four figures do not
     exist. `Absent` keeps the dash for the eye and says the words for the
     machine, so an unreadable schedule is never an empty figure. */
  const unreadableLabel = t("nurseScheduleUnreadable", "Today's schedule could not be read");
  const unreadable = <Absent label={unreadableLabel} />;
  const shown = patients.slice(0, ROSTER_PREVIEW);
  const percent = visits.length ? Math.round((day.completed / visits.length) * 100) : 0;
  const priority = day.next ? [day.next] : [];

  return (
    <div className="grid gap-section">
      <StatStrip className={strip}>
        <StatCard label={figureLabels[0]} source="nurse-visits.length" value={visitsUnavailable ? unreadable : visits.length} href="/dashboard/nurse-today" />
        <StatCard label={figureLabels[1]} source="nurse-visits[].status" value={visitsUnavailable ? unreadable : day.open.length} href="/dashboard/nurse-home-visits" />
        <StatCard label={figureLabels[2]} source="nurse/patients.length" value={patients.length} href="/dashboard/nurse-patients" />
      </StatStrip>

      <div className="grid gap-section xl:grid-cols-[minmax(0,1fr)_22.5rem]">
        <WbCard aria-labelledby="nurse-hub-day-title">
          <WbHeader
            titleId="nurse-hub-day-title"
            title={t("nurseHubDayTitle", "Where to go first")}
            meta={visitsUnavailable ? undefined : priority.length}
            description={visitsUnavailable ? t("nurseHubScheduleUnavailable", "Today's schedule could not be loaded; the roster below is current.") : t("nurseHubDayDesc", "Flagged vitals lead; then the next scheduled visit.")}
          />
          <WbBody flush>
            {visitsUnavailable ? (
              <EmptyState size="inline" variant="not-reported" icon={<CalendarCheck />} title={unreadableLabel} />
            ) : priority.length ? (
              <WbList>
                {priority.map((visit) => (
                  <PriorityRow key={`next-${visit.id}`} visit={visit} headline={t("nurseNextVisit", "Next visit")} terms={terms} />
                ))}
              </WbList>
            ) : (
              <EmptyState
                size="inline"
                tone="success"
                icon={<CheckCircle2 />}
                title={t("nurseTodayDoneTitle", "All caught up")}
                description={t("nurseTodayDoneBody", "No open visits remaining today.")}
              />
            )}
          </WbBody>
          <WbFooter className="justify-end">
            <LinkButton variant="ghost" size="sm" className="-mr-3 text-primary" href="/dashboard/nurse-today">
              {t("nsSchedule", "Today's home visit schedule")}
              <ArrowRight aria-hidden="true" className="size-4" />
            </LinkButton>
          </WbFooter>
        </WbCard>

        {/* A grid item: it shares the row's height with the work list, and
            whichever body is shorter grows, so both cards end on one line.
            The whole day stays on screen — nothing scrolls inside the card. */}
        <WbCard aria-labelledby="nurse-hub-progress-title">
          <WbHeader
            titleId="nurse-hub-progress-title"
            title={copy.shiftProgress}
            meta={visitsUnavailable || !visits.length ? undefined : <span data-uz-source="nurse-visits[].status">{percent}%</span>}
          />
          {visitsUnavailable ? (
            <WbBody flush>
              <EmptyState size="compact" variant="not-reported" title={unreadableLabel} />
            </WbBody>
          ) : visits.length ? (
            <>
              <div className="grid shrink-0 gap-2 border-b border-line px-panel py-4">
                <p className="text-paragraph-sm text-muted-foreground">{copy.completedOfTotal(visits.length, { done: day.completed })}</p>
                <span className="block h-1.5 overflow-hidden rounded-full bg-weak" aria-hidden="true">
                  <span className="block h-full rounded-full bg-success" style={{ width: `${percent}%` }} />
                </span>
              </div>
              <WbBody flush>
                <ol className="m-0 grid list-none divide-y divide-line p-0">
                  {visits.map((visit) => (
                    <li key={visit.id}>
                      <Link
                        href={`/dashboard/nurse-today?visit=${visit.id}`}
                        prefetch={false}
                        className="grid min-h-12 grid-cols-[3rem_minmax(0,1fr)_auto] items-center gap-3 px-panel py-2 text-paragraph-sm no-underline transition-colors duration-200 hover:bg-weak"
                      >
                        <span className={cn("tabular-nums text-label-sm", visit.status === "cancelled" ? "text-soft-foreground line-through" : "text-foreground")}>
                          {visit.scheduled_time ?? <Absent label={t("nurseTimeNotRecorded", "No time recorded")} />}
                        </span>
                        <span className={cn("min-w-0 truncate", isOpenVisit(visit) ? "text-foreground" : "text-muted-foreground")} translate="no">
                          {visit.patient_name}
                        </span>
                        {visit.status ? (
                          <Badge tone={visitStatusTone(visit.status)} dot>
                            {terms.status(visit.status)}
                          </Badge>
                        ) : (
                          <Absent label={t("nurseVitalNotRecorded", "Not recorded")} />
                        )}
                      </Link>
                    </li>
                  ))}
                </ol>
              </WbBody>
            </>
          ) : (
            <WbBody flush>
              <EmptyState size="compact" icon={<CalendarCheck />} title={t("nurseTodayEmptyTitle", "No visits today")} />
            </WbBody>
          )}
        </WbCard>
      </div>

      {/* A roster with nobody on it is an empty state, not a header row over
          nothing; the roster link stays so the route is still one step away. */}
      <WbCard aria-labelledby="nurse-overview-roster-title">
        <WbHeader
          titleId="nurse-overview-roster-title"
          title={t("nsAssigned", "Assigned patients")}
          meta={counted(t, lang, "patientRosterCount", patients.length)}
        />
        {patients.length ? (
          <WbBody flush>
            <Table stack aria-labelledby="nurse-overview-roster-title">
              <thead>
                <tr>
                  <Th className={cn(TH, "w-[36%]")}>{t("cgSelectPatient", "Patient")}</Th>
                  <Th className={TH}>{t("nsTime", "Time")}</Th>
                  <Th className={TH}>{t("nsVisitType", "Visit type")}</Th>
                  <Th className={TH}>{copy.status}</Th>
                  {/* Between md and xl the row action shows its arrow only. */}
                  <Th className={cn(TH, "w-14 xl:w-40")}>
                    <span className="sr-only">{t("inboxColAction", "Action")}</span>
                  </Th>
                </tr>
              </thead>
              <tbody>
                {shown.map((patient) => {
                  const todays = visits.filter((visit) => visit.patient_id === patient.patient_id);
                  const name = patientName(patient);
                  const none = visitsUnavailable ? unreadable : <Absent label={t("nurseNoVisitToday", "No visit scheduled today")} />;
                  return (
                    <Tr key={patient.patient_id}>
                      <Td data-lead="true">
                        <span className="flex min-w-0 items-center gap-3">
                          <Avatar name={name} />
                          <span className="grid min-w-0 gap-0.5">
                            <span className="text-label-sm text-foreground" translate="no">
                              {name}
                            </span>
                            <span className="text-paragraph-xs text-muted-foreground tabular-nums">ID {patient.patient_id}</span>
                          </span>
                        </span>
                      </Td>
                      <Td data-label={t("nsTime", "Time")}>
                        {todays.length && !visitsUnavailable ? (
                          <span className="grid gap-1 tabular-nums">
                            {todays.map((visit) => (
                              <span key={visit.id}>{visit.scheduled_time ?? <Absent label={t("nurseTimeNotRecorded", "No time recorded")} />}</span>
                            ))}
                          </span>
                        ) : (
                          none
                        )}
                      </Td>
                      <Td data-label={t("nsVisitType", "Visit type")}>
                        {todays.length && !visitsUnavailable ? (
                          <span className="grid gap-1">
                            {todays.map((visit) => (
                              <span key={visit.id}>{terms.visitType(visit.visit_type) ?? <Absent label={t("nurseVitalNotRecorded", "Not recorded")} />}</span>
                            ))}
                          </span>
                        ) : (
                          none
                        )}
                      </Td>
                      <Td data-label={copy.status}>
                        {todays.length && !visitsUnavailable ? (
                          <span className="grid justify-items-start gap-1">
                            {todays.map((visit) =>
                              visit.status ? (
                                <Badge key={visit.id} tone={visitStatusTone(visit.status)} dot>
                                  {terms.status(visit.status)}
                                </Badge>
                              ) : (
                                <Absent key={visit.id} label={t("nurseVitalNotRecorded", "Not recorded")} />
                              ),
                            )}
                          </span>
                        ) : (
                          none
                        )}
                      </Td>
                      <Td align="end">
                        {todays[0] && !visitsUnavailable ? (
                          <span>
                            <LinkButton
                              href={`/dashboard/nurse-today?visit=${todays[0].id}`}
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
                })}
              </tbody>
            </Table>
          </WbBody>
        ) : (
          <WbBody flush>
            <EmptyState size="inline" icon={<Users />} title={t("nursePatientsEmptyTitle", "No assigned patients")} description={t("nsTerritoryDesc", "Territory and roster appear once available.")} />
          </WbBody>
        )}
        <WbFooter className="justify-between">
          <p className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(copy.showing, { shown: shown.length, total: patients.length })}</p>
          <LinkButton variant="ghost" size="sm" className="-mr-3 text-primary" href="/dashboard/nurse-patients">
            {t("nurseOpenRoster", "Open roster")}
            <ArrowRight aria-hidden="true" className="size-4" />
          </LinkButton>
        </WbFooter>
      </WbCard>
    </div>
  );
}

/** One place to go: the next open visit. */
function PriorityRow({ visit, headline, terms }: { visit: NurseVisitRow; headline: string; terms: Terms }) {
  const { lang, t } = useLanguage();
  const ui = nurseUiCopy[lang];
  return (
    <WbListRow className="flex-wrap items-start gap-y-2 sm:flex-nowrap">
      <Navigation aria-hidden="true" className="mt-0.5 size-4 shrink-0 text-primary" />
      <div className="grid min-w-0 flex-1 basis-56 gap-1">
        <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
          <p className="text-label-sm text-foreground" translate="no">
            {visit.patient_name}
          </p>
          {visit.status ? (
            <Badge tone={visitStatusTone(visit.status)} dot>
              {terms.status(visit.status)}
            </Badge>
          ) : null}
        </div>
        <p className="text-paragraph-sm text-primary">{headline}</p>
        {/* Inline text: wraps between words, a separator never sits alone on a line. */}
        <p className="text-paragraph-xs text-muted-foreground">
          <span className="text-label-xs text-foreground tabular-nums">{visit.scheduled_time ?? <Absent label={t("nurseTimeNotRecorded", "No time recorded")} />}</span>
          <span aria-hidden="true"> · </span>
          <span>{terms.visitType(visit.visit_type) ?? <Absent label={t("nurseVitalNotRecorded", "Not recorded")} />}</span>
          {visit.priority === "high" ? (
            <>
              <span aria-hidden="true"> · </span>
              <span className="text-danger">{ui.highPriority}</span>
            </>
          ) : null}
        </p>
        <p className="flex min-w-0 items-start gap-1 text-paragraph-xs text-muted-foreground">
          <MapPin aria-hidden="true" className="mt-0.5 size-3.5 shrink-0" />
          <span className="sr-only">{t("adminRegAddress", "Address")}:</span>
          {visit.patient_address || <Absent label={t("nurseAddressNotRecorded", "No address recorded")} />}
        </p>
      </div>
      <LinkButton variant="secondary" size="sm" className="max-sm:ml-7" href={`/dashboard/nurse-today?visit=${visit.id}`} aria-label={`${t("nurseHubOpenVisit", "Open visit")}: ${visit.patient_name ?? ""}`}>
        {t("nurseHubOpenVisit", "Open visit")}
        <ArrowRight aria-hidden="true" className="size-4" />
      </LinkButton>
    </WbListRow>
  );
}
