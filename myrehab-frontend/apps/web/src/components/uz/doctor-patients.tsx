"use client";

/**
 * Doctor "Patients" — the assigned patient directory (DD-§7).
 *
 * Reads TWO existing backend contracts, joined client-side by `patient_id`:
 *
 *  - GET /doctor/patients (app/api/endpoints/doctor/patients.py) — the
 *    registry: plan_status filter, roster-wide metrics, rehab status,
 *    progress and last-activity per patient. This endpoint has no ID search
 *    and no per-row assignment metadata.
 *  - GET /doctor-patient/my (app/api/endpoints/doctor_patient.py) — the same
 *    active-assignment, clinic-scoped caseload (verified: both filter on
 *    `active_assignment_filter(doctor_id, clinic_id)` + `enrollment_status ==
 *    "active"`), unpaged up to 500 rows, carrying `assignment_role` and
 *    `assigned_at` — data DD-§7 asks for (Role, Assigned since) that the
 *    registry endpoint does not return.
 *
 * ROUND-2 REWRITE (root-truth review of the round-1 build, 2026-09-14):
 *
 * 1. Search is now client-side over the FULL roster for the current
 *    plan_status filter, not a per-keystroke server request. Round 1 fired a
 *    debounced `search=` request 300ms after every keystroke and rendered
 *    <LoadingState> — unmounting the input — for the whole screen while it
 *    was in flight; a request slower than the next keystroke lost focus and
 *    dropped input (reproduced: typing "Aziza" at 350ms/key against a 400ms
 *    mock left `document.activeElement === BODY` and the input at "A").
 *    Fetching every page for the active plan_status filter ONCE (page_size
 *    100, capped at 5 pages / 500 rows — the same ceiling `/doctor-patient/
 *    my` already documents for this exact roster) removes the per-keystroke
 *    request entirely, which removes the failure mode at its root rather
 *    than patching around it. `plan_status` still narrows what the SERVER
 *    computes (which changes roster-wide metrics), so it still is a network
 *    round-trip — see the `refreshing` overlay below for how that stays
 *    non-disruptive.
 * 2. This also restores ID search (round 1 dropped it: the registry endpoint
 *    has no ID parameter to send it to). Client-side filtering matches
 *    name, diagnosis AND `patient_id`, the same three fields the pre-registry
 *    build matched.
 * 3. `last_activity_at` (the ISO timestamp already on the response) is
 *    localized on the client via `relativeTimeLabel`; a null renders
 *    `<Absent>`. Round 1 rendered `last_activity_label`, English text the
 *    server built for humans ("N/A", "3 days ago") verbatim in every locale.
 * 4. Role and Assigned since are restored (round 1 dropped them, incorrectly
 *    reasoning they had no server source — see doctor_patient.py above).
 * 5. "Review active plan" is offered only when `plan_status === "active"`;
 *    round 1 offered it on every row, including patients with no active plan
 *    to review (see `REGISTRY_PLAN_STATUS_VOCAB`'s doc comment in enum.ts for
 *    why "pending" cannot be read as "has a plan, just not this kind").
 *
 * DD-§7's recommended Age/Sex, Attention, GP and Patronage Nurse columns, and
 * its clinic/attention/care-team/GP/nurse filters, still do not exist on
 * either endpoint (verified against DoctorPatientsRegistryItemResponse and
 * PatientSummary, 2026-09-14) — clinic scope itself is one clinic per session
 * (get_current_clinic_id), not a filterable list. This screen shows only what
 * the server actually returns; it invents neither a column nor a filter the
 * backend cannot answer.
 *
 * Ordering is server-owned: the endpoint always returns patients name-then-id
 * ascending and exposes no `sort` parameter, so there is no client-side
 * re-sort control here — one would either silently do nothing or diverge from
 * what the server would return on the next page.
 */
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import Link from "next/link";
import { ArrowRight, MessageSquare, Stethoscope, Activity, ClipboardPlus } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { Absent, ActionLink, Avatar, Badge, Button } from "./primitives";
import { SearchInput } from "./ui/field";
import { StatCard, StatStrip } from "./ui/layout";
import { Table, Td, Th, Tr } from "./ui/table";
import { WbBody, WbCard, WbFooter, WbHeader } from "./workbench";
import { WB_TH, WbToolbar } from "./doctor-wb";
import { EmptyState, ErrorState, LoadingState } from "./states";
import { patientChartHref } from "@/lib/links";
import { useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { doctorTodayCopy, doctorPatientsCopy } from "@/lib/workspace-copy";
import { fill, relativeTimeLabel } from "@/lib/i18n/plural";
import { counted } from "@/lib/i18n/counted";
import { registryPlanStatusLabel, roleLabel } from "@/lib/i18n/enum";

type RegistryPatient = {
  patient_id: number;
  patient_name: string;
  diagnosis?: string | null;
  doctor_name: string;
  plan_status: string;
  plan_status_raw?: string | null;
  progress_percent: number;
  last_activity_at?: string | null;
  last_activity_label: string;
};

type RegistryMetrics = {
  total_patients: number;
  active_plans: number;
  recovery_rate: number;
  active_today: number;
};

type RegistryResponse = {
  metrics: RegistryMetrics;
  patients: RegistryPatient[];
  pagination: { page: number; page_size: number; total: number };
};

type Assignment = { role: string; assignedAt: string | null };

const PAGE_SIZE = 20;
// GET /doctor/patients caps page_size at 100 (patients.py: Query(..., le=100));
// 5 pages is the same 500-row ceiling doctor_patient.py's /my already applies
// to this exact caseload, so a doctor is never silently shown a partial roster
// under either endpoint.
const ROSTER_PAGE_SIZE = 100;
const ROSTER_PAGE_GUARD = 5;

const STATUS_FILTERS = ["active", "completed", "pending"] as const;
type StatusFilter = (typeof STATUS_FILTERS)[number];

function isStatusFilter(value: string | null): value is StatusFilter {
  return !!value && (STATUS_FILTERS as readonly string[]).includes(value);
}

/** URL is the source of truth for search/status/page, so refresh, Back and a
 *  copied link reopen the exact same filtered, paged view. */
function readParamsFromLocation(): { q: string; status: StatusFilter | null; page: number } {
  if (typeof window === "undefined") return { q: "", status: null, page: 1 };
  const url = new URLSearchParams(window.location.search);
  const status = url.get("status");
  const pageRaw = Number.parseInt(url.get("page") ?? "1", 10);
  return {
    q: url.get("q") ?? "",
    status: isStatusFilter(status) ? status : null,
    page: Number.isFinite(pageRaw) && pageRaw > 0 ? pageRaw : 1,
  };
}

function writeParamsToLocation(next: { q: string; status: StatusFilter | null; page: number }) {
  if (typeof window === "undefined") return;
  const url = new URL(window.location.href);
  if (next.q.trim()) url.searchParams.set("q", next.q);
  else url.searchParams.delete("q");
  if (next.status) url.searchParams.set("status", next.status);
  else url.searchParams.delete("status");
  if (next.page > 1) url.searchParams.set("page", String(next.page));
  else url.searchParams.delete("page");
  window.history.replaceState(window.history.state, "", url);
}

/** Every page of the registry for one plan_status filter, plus the roster-wide
 *  metrics (identical on every page of the same filter — computed server-side
 *  from the pre-search, post-status-filter id set — so page 1's copy is all
 *  that is needed). */
async function fetchFullRegistry(status: StatusFilter | null): Promise<RegistryResponse> {
  let page = 1;
  let metrics: RegistryMetrics | null = null;
  const patients: RegistryPatient[] = [];
  let total = 0;
  for (let guard = 0; guard < ROSTER_PAGE_GUARD; guard += 1) {
    const params = new URLSearchParams();
    if (status) params.set("plan_status", status);
    params.set("page", String(page));
    params.set("page_size", String(ROSTER_PAGE_SIZE));
    const response = await apiFetch(`/doctor/patients?${params.toString()}`);
    if (!response.ok) throw new Error(`doctor/patients ${response.status}`);
    const payload = (await response.json()) as RegistryResponse;
    if (!metrics) metrics = payload.metrics;
    patients.push(...payload.patients);
    total = payload.pagination.total;
    if (patients.length >= total || payload.patients.length === 0) break;
    page += 1;
  }
  return {
    metrics: metrics ?? { total_patients: 0, active_plans: 0, recovery_rate: 0, active_today: 0 },
    patients,
    pagination: { page: 1, page_size: patients.length, total },
  };
}

/** The doctor's full caseload with assignment metadata, for the Role /
 *  Assigned-since join. A failure here degrades those two columns to
 *  `<Absent>` rather than failing the whole screen — it is a join, not the
 *  screen's primary data source. */
async function fetchAssignmentMap(): Promise<Map<number, Assignment>> {
  const response = await apiFetch("/doctor-patient/my?limit=500");
  if (!response.ok) throw new Error(`doctor-patient/my ${response.status}`);
  const rows = (await response.json()) as Array<{
    patient_id: number;
    assignment_role: string;
    assigned_at: string | null;
  }>;
  const map = new Map<number, Assignment>();
  for (const row of rows) map.set(row.patient_id, { role: row.assignment_role, assignedAt: row.assigned_at });
  return map;
}

export function DoctorPatients() {
  const { lang, t } = useLanguage();
  const copy = doctorTodayCopy[lang];
  const pc = doctorPatientsCopy[lang];

  const initial = useMemo(() => readParamsFromLocation(), []);
  const [queryInput, setQueryInput] = useState(initial.q);
  const [status, setStatus] = useState<StatusFilter | null>(initial.status);
  const [page, setPage] = useState(initial.page);

  const [nonce, setNonce] = useState(0);
  const retry = useCallback(() => setNonce((n) => n + 1), []);

  const [registry, setRegistry] = useState<{ key: string; data: RegistryResponse | null; failed: boolean }>({
    key: "",
    data: null,
    failed: false,
  });
  const [assignments, setAssignments] = useState<Map<number, Assignment>>(new Map());

  const requestKey = `${status ?? ""}|${nonce}`;

  // The full roster for the current plan_status filter — a network request
  // per status change (and per retry), never per keystroke. Previous data
  // and the toolbar stay mounted while a refetch is in flight (`refreshing`,
  // derived below by comparing the settled key to the in-flight one, not a
  // synchronous setState at the top of this effect); only a genuine first
  // load (no data yet) shows the full-panel LoadingState.
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const data = await fetchFullRegistry(status);
        if (active) setRegistry({ key: requestKey, data, failed: false });
      } catch {
        if (active) setRegistry((prev) => ({ key: requestKey, data: prev.data, failed: prev.data === null }));
      }
    })();
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [requestKey]);

  const refreshing = registry.key !== requestKey;

  // The assignment join loads once (and on retry); it never blocks or
  // re-triggers the registry fetch above.
  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const map = await fetchAssignmentMap();
        if (active) setAssignments(map);
      } catch {
        // Degrade silently: Role / Assigned since render <Absent> below.
      }
    })();
    return () => {
      active = false;
    };
  }, [nonce]);

  const trimmedQuery = queryInput.trim().toLowerCase();
  const registryData = registry.data;

  const filteredRows = useMemo(() => {
    const allRows = registryData?.patients ?? [];
    if (!trimmedQuery) return allRows;
    return allRows.filter((row) => {
      const name = (row.patient_name || "").toLowerCase();
      const diagnosis = (row.diagnosis || "").toLowerCase();
      const idText = String(row.patient_id);
      return name.includes(trimmedQuery) || diagnosis.includes(trimmedQuery) || idText.includes(trimmedQuery);
    });
  }, [registryData, trimmedQuery]);

  const totalFiltered = filteredRows.length;
  const totalPages = Math.max(1, Math.ceil(totalFiltered / PAGE_SIZE));
  const clampedPage = Math.min(Math.max(page, 1), totalPages);
  const rows = filteredRows.slice((clampedPage - 1) * PAGE_SIZE, clampedPage * PAGE_SIZE);

  // Page resets to 1 whenever the query or status actually changes — but NOT
  // on mount, so a copied `?page=2` link still opens on page 2 (round-1
  // regression: the debounce effect unconditionally called setPage(1) on
  // every mount, including the very first).
  const skipNextReset = useRef(true);
  useEffect(() => {
    if (skipNextReset.current) {
      skipNextReset.current = false;
      return;
    }
    setPage(1);
  }, [trimmedQuery, status]);

  useEffect(
    () => writeParamsToLocation({ q: queryInput, status, page: clampedPage }),
    [queryInput, status, clampedPage],
  );

  // Keyboard navigation across rows: ArrowUp/ArrowDown/Home/End move focus
  // between each row's primary ("Open Patient 360") link.
  const rowRefs = useRef<Array<HTMLAnchorElement | null>>([]);
  const onRowKeyDown = useCallback(
    (event: KeyboardEvent<HTMLAnchorElement>, index: number) => {
      const refs = rowRefs.current;
      if (event.key === "ArrowDown") {
        event.preventDefault();
        refs[Math.min(index + 1, refs.length - 1)]?.focus();
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        refs[Math.max(index - 1, 0)]?.focus();
      } else if (event.key === "Home") {
        event.preventDefault();
        refs[0]?.focus();
      } else if (event.key === "End") {
        event.preventDefault();
        refs[refs.length - 1]?.focus();
      }
    },
    [],
  );

  if (registryData === null && refreshing) return <LoadingState label={copy.assigned} rows={4} />;
  if (registry.failed || !registryData) return <ErrorState onRetry={retry} />;

  const data = registryData;

  if (data.metrics.total_patients === 0 && !status && rows.length === 0 && !trimmedQuery) {
    return (
      <EmptyState
        title={copy.empty}
        description={t("wl2QueueEmpty", "Assigned patients appear here once your clinic links them to you.")}
      />
    );
  }

  const rosterTitleId = "doctor-patients-roster-title";
  const STICKY_TH = `${WB_TH} md:sticky md:top-0 md:z-[var(--uz-z-sticky-local)]`;
  const iconAction = "grid size-10 place-content-center rounded-[10px] text-muted-foreground ring-1 ring-line-strong ring-inset hover:bg-weak hover:text-foreground";

  return (
    <div className="@container grid min-w-0 gap-section">
      <StatStrip className="grid-cols-2 xl:grid-cols-4">
        <StatCard label={pc.metricMatching} source="metrics.total_patients" value={data.metrics.total_patients} />
        <StatCard label={t("clinicStatActivePlans", "Active plans")} source="metrics.active_plans" value={data.metrics.active_plans} />
        <StatCard label={pc.metricTaskCompletion} source="metrics.recovery_rate" value={`${Math.round(data.metrics.recovery_rate)}%`} />
        <StatCard label={pc.activeToday} source="metrics.active_today" value={data.metrics.active_today} />
      </StatStrip>

      <WbCard aria-labelledby={rosterTitleId}>
        <WbHeader
          title={t("menuAssignedPatients", "Assigned patient roster")}
          titleId={rosterTitleId}
          meta={counted(t, lang, "patientRosterCount", totalFiltered)}
        />
        <WbToolbar>
          <SearchInput
            aria-label={pc.searchAria}
            value={queryInput}
            onChange={(event) => setQueryInput(event.target.value)}
            placeholder={pc.searchPlaceholder}
            wrapperClassName="min-w-[min(100%,16rem)] flex-1"
          />
          <label className="flex items-center">
            <span className="sr-only">{pc.statusFilterLabel}</span>
            <select
              data-status-filter=""
              value={status ?? ""}
              onChange={(event) => {
                const next = event.target.value;
                setStatus(isStatusFilter(next) ? next : null);
              }}
              className="h-10 min-w-44 rounded-[10px] border border-line-strong bg-surface-1 px-3 text-sm text-foreground"
            >
              <option value="">{pc.statusFilterAll}</option>
              {STATUS_FILTERS.map((value) => (
                <option key={value} value={value}>
                  {registryPlanStatusLabel(value, t)}
                </option>
              ))}
            </select>
          </label>
        </WbToolbar>
        <p aria-live="polite" className="sr-only" role="status">
          {fill(t("inboxShowingOfCount", "Showing {shown} of {total}."), {
            shown: rows.length,
            total: totalFiltered,
          })}
        </p>
        <WbBody flush aria-busy={refreshing}>
          {rows.length === 0 ? (
            <EmptyState size="inline" title={pc.noResults} variant="no-results" />
          ) : (
            <div className={refreshing ? "opacity-60 transition-opacity" : "transition-opacity"}>
              {/* The table scrolls in its own region, the page does not scroll
                  sideways: at 1366x768 this table needs 1385px in uz-Cyrl.
                  role=region and tabIndex=0 keep that region reachable and
                  scrollable from the keyboard. */}
              <div className="doctor-table-wrap" role="region" tabIndex={0} aria-label={copy.caption}>
                <Table caption={copy.caption} stack>
                  <thead>
                    <tr>
                      <Th className={STICKY_TH}>{copy.patient}</Th>
                      <Th className={STICKY_TH}>{copy.diagnosis}</Th>
                      <Th className={STICKY_TH}>{pc.statusFilterLabel}</Th>
                      <Th className={STICKY_TH}>{pc.colProgress}</Th>
                      <Th className={STICKY_TH}>{pc.colLastActivity}</Th>
                      <Th className={STICKY_TH}>{pc.colAssigned}</Th>
                      <Th className={STICKY_TH}>
                        <span className="sr-only">{copy.actions}</span>
                      </Th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((row, index) => {
                      const name = row.patient_name || `${t("patientIdLabelPrefix", "Patient #")}${row.patient_id}`;
                      const statusTone =
                        row.plan_status === "active" ? "success" : row.plan_status === "completed" ? "neutral" : "warning";
                      const assignment = assignments.get(row.patient_id) ?? null;
                      const relActivity = relativeTimeLabel(t, lang, row.last_activity_at);
                      return (
                        <Tr key={row.patient_id} className="uz-row" data-patient-row={row.patient_id}>
                          <Td data-lead="">
                            <span className="flex min-w-0 items-center gap-3">
                              <Avatar name={name} className="size-8" />
                              <span className="grid min-w-0 gap-0.5">
                                <Link
                                  data-patient-link=""
                                  ref={(el) => {
                                    rowRefs.current[index] = el;
                                  }}
                                  href={patientChartHref(row.patient_id)}
                                  prefetch={false}
                                  onKeyDown={(event) => onRowKeyDown(event, index)}
                                  className="block truncate text-label-sm text-foreground no-underline underline-offset-4 hover:underline focus-visible:underline"
                                >
                                  {name}
                                </Link>
                                <span className="tabular text-paragraph-xs text-muted-foreground">
                                  ID {row.patient_id}
                                  {assignment ? ` · ${roleLabel(assignment.role, t)}` : null}
                                </span>
                              </span>
                            </span>
                          </Td>
                          <Td data-label={copy.diagnosis} className="max-w-[10rem] truncate text-paragraph-sm text-muted-foreground">
                            {row.diagnosis ?? <Absent label={copy.notRecorded} />}
                          </Td>
                          <Td data-label={pc.statusFilterLabel}>
                            <Badge tone={statusTone}>{registryPlanStatusLabel(row.plan_status, t)}</Badge>
                          </Td>
                          <Td data-label={pc.colProgress} className="tabular text-paragraph-sm text-muted-foreground">
                            {row.progress_percent.toFixed(0)}%
                          </Td>
                          <Td data-label={pc.colLastActivity} className="text-paragraph-sm text-muted-foreground">
                            {relActivity ?? <Absent label={copy.notRecorded} />}
                          </Td>
                          <Td data-label={pc.colAssigned} className="tabular text-paragraph-sm whitespace-nowrap text-muted-foreground">
                            {assignment?.assignedAt ? formatDateTime(lang, assignment.assignedAt) : <Absent label={copy.notRecorded} />}
                          </Td>
                          <Td data-label={copy.actions}>
                            <div className="flex flex-wrap items-center justify-end gap-2">
                              <ActionLink
                                href={patientChartHref(row.patient_id)}
                                title={pc.actionOpen360}
                                aria-label={`${pc.actionOpen360}: ${name}`}
                                className={`${iconAction} min-h-0 gap-0 px-0`}
                              >
                                <ArrowRight aria-hidden="true" className="size-4" />
                              </ActionLink>
                              <Link href="/dashboard/inbox" prefetch={false} title={pc.actionMessage} aria-label={`${pc.actionMessage}: ${name}`} className={iconAction}>
                                <MessageSquare aria-hidden="true" className="size-4" />
                              </Link>
                              {row.plan_status === "active" ? (
                                <Link
                                  href={`${patientChartHref(row.patient_id)}#p360-plans`}
                                  prefetch={false}
                                  title={pc.actionReviewPlan}
                                  aria-label={`${pc.actionReviewPlan}: ${name}`}
                                  className={iconAction}
                                >
                                  <ClipboardPlus aria-hidden="true" className="size-4" />
                                </Link>
                              ) : null}
                              <Link
                                href={`/dashboard/composer?patient_id=${encodeURIComponent(String(row.patient_id))}`}
                                prefetch={false}
                                title={pc.actionStartGeneration}
                                aria-label={`${pc.actionStartGeneration}: ${name}`}
                                className={iconAction}
                              >
                                <Stethoscope aria-hidden="true" className="size-4" />
                              </Link>
                              <Link
                                href={`${patientChartHref(row.patient_id)}#p360-executions`}
                                prefetch={false}
                                title={pc.actionReviewMonitoring}
                                aria-label={`${pc.actionReviewMonitoring}: ${name}`}
                                className={iconAction}
                              >
                                <Activity aria-hidden="true" className="size-4" />
                              </Link>
                            </div>
                          </Td>
                        </Tr>
                      );
                    })}
                  </tbody>
                </Table>
              </div>
            </div>
          )}
        </WbBody>
        {rows.length > 0 && totalPages > 1 ? (
          <WbFooter className="justify-between">
            <nav className="flex w-full items-center justify-between gap-3" aria-label={pc.paginationLabel}>
              <Button disabled={clampedPage <= 1} onClick={() => setPage((p) => Math.max(1, p - 1))} size="sm" variant="secondary">
                {pc.paginationPrev}
              </Button>
              <span className="tabular text-paragraph-sm text-muted-foreground">{pc.pageOf(clampedPage, totalPages)}</span>
              <Button disabled={clampedPage >= totalPages} onClick={() => setPage((p) => Math.min(totalPages, p + 1))} size="sm" variant="secondary">
                {pc.paginationNext}
              </Button>
            </nav>
          </WbFooter>
        ) : null}
      </WbCard>
    </div>
  );
}
