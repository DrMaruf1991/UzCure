"use client";

/**
 * The governed administrative audit trail: who did what to which resource,
 * when, and whether it succeeded.
 *
 * Source: GET /api/admin/audit/admin-events (backend b24ff3f1), which reads the
 * `audit_logs` table written by record_admin_action, sign-in and PHI-read
 * recorders. Before that endpoint existed no API returned these rows, and this
 * page could only say the trail was not shown.
 *
 * What the page never shows: the IP address (the endpoint does not return it)
 * and raw detail text; `detail_redacted` carries only allow-listed key=value
 * tokens (clinic_id, role, approved, …), so free text such as a refusal reason
 * cannot reach this screen. Nothing here edits or deletes a record.
 *
 * LAYOUT (list page). One card: how many events are recorded (or match), what
 * the trail is; the filter strip (event type, who, outcome); the table; the
 * range and the pager. Filters and page live in the URL.
 */

import { useCallback, useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { ListFooter, ListToolbar, RangeText, TD, TH } from "@/components/admin-ui-parts";
import { Badge, Button } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState, TableLoadingState } from "@/components/uz/states";
import { SearchInput, Select } from "@/components/uz/ui/field";
import { Pagination } from "@/components/uz/ui/pagination";
import { Table, TableFrame, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbHeader } from "@/components/uz/workbench";

export type GovernedEvent = {
  id: number;
  timestamp: string;
  event_type: string;
  actor_id: number | null;
  actor_role: string | null;
  resource_type: string | null;
  resource_id: string | null;
  action: string | null;
  success: boolean | null;
  clinic_id: number | null;
  detail_redacted?: Record<string, unknown> | null;
};

type Payload = { total: number; page: number; limit: number; events: GovernedEvent[] };
type Filters = { page: number; event_type: string; actor_role: string; success: "" | "true" | "false" };
type ViewState = "loading" | "signed-out" | "forbidden" | "ready" | "error";

const PAGE_SIZE = 50;
const dash = "—";
const ROLES = ["admin", "clinic_admin", "doctor", "gp", "nurse", "caregiver", "patient"] as const;
const ROLE_KEYS: Record<string, [string, string]> = {
  admin: ["umRoleAdmin", "System admin"],
  clinic_admin: ["umRoleClinicAdmin", "Clinic admin"],
  doctor: ["umRoleDoctor", "Doctor"],
  gp: ["umRoleGp", "Family doctor"],
  nurse: ["umRoleNurse", "Nurse"],
  caregiver: ["umRoleCaregiver", "Caregiver"],
  patient: ["umRolePatient", "Patient"],
};

function readFilters(): Filters {
  if (typeof window === "undefined") return { page: 1, event_type: "", actor_role: "", success: "" };
  const params = new URLSearchParams(window.location.search);
  const success = params.get("success");
  return {
    page: Math.max(1, Number.parseInt(params.get("page") ?? "1", 10) || 1),
    event_type: params.get("event_type") ?? "",
    actor_role: ROLES.find((role) => role === params.get("actor_role")) ?? "",
    success: success === "true" || success === "false" ? success : "",
  };
}

/** `admin.clinic.update` -> "Admin · clinic · update": the recorded identifier, legible, not paraphrased. */
export function governedEventLabel(value: string | null | undefined): string {
  if (!value) return dash;
  return value.split(".").map((part) => part.replaceAll("_", " ")).join(" · ");
}

export function GovernedAuditTrail() {
  const { t, lang } = useLanguage();
  const [filters, setFilters] = useState<Filters>(() => readFilters());
  const [draftType, setDraftType] = useState(filters.event_type);
  const [state, setState] = useState<ViewState>("loading");
  const [payload, setPayload] = useState<Payload | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const onPop = () => { const next = readFilters(); setFilters(next); setDraftType(next.event_type); };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const navigate = useCallback((next: Filters) => {
    const params = new URLSearchParams(window.location.search);
    for (const [key, value] of Object.entries({ page: next.page === 1 ? "" : String(next.page), event_type: next.event_type, actor_role: next.actor_role, success: next.success })) {
      if (value) params.set(key, value); else params.delete(key);
    }
    const search = params.toString();
    window.history.pushState(null, "", `${window.location.pathname}${search ? `?${search}` : ""}`);
    setFilters(next);
  }, []);

  useEffect(() => {
    let current = true;
    (async () => {
      setState("loading");
      try {
        const params = new URLSearchParams({ page: String(filters.page), limit: String(PAGE_SIZE) });
        if (filters.event_type) params.set("event_type", filters.event_type);
        if (filters.actor_role) params.set("actor_role", filters.actor_role);
        if (filters.success) params.set("success", filters.success);
        const response = await apiFetch(`/admin/audit/admin-events?${params.toString()}`);
        if (!current) return;
        if (response.status === 401) { setState("signed-out"); return; }
        if (response.status === 403) { setState("forbidden"); return; }
        if (!response.ok) throw new Error(String(response.status));
        const next = (await response.json()) as Payload;
        if (!current) return;
        setPayload({ ...next, events: Array.isArray(next.events) ? next.events : [] });
        setState("ready");
      } catch {
        if (current) setState("error");
      }
    })();
    return () => { current = false; };
  }, [filters, version]);

  const role = (value: string | null) => {
    if (!value) return dash;
    const key = ROLE_KEYS[value];
    return key ? t(key[0], key[1]) : value.replaceAll("_", " ");
  };
  const detail = (event: GovernedEvent) => {
    const entries = Object.entries(event.detail_redacted ?? {});
    return entries.length ? entries.map(([k, v]) => `${k.replaceAll("_", " ")}: ${String(v)}`).join(" · ") : dash;
  };

  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState />;

  const total = payload?.total ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const events = payload?.events ?? [];
  const filtered = Boolean(filters.event_type || filters.actor_role || filters.success);
  const first = (filters.page - 1) * PAGE_SIZE;
  const clear = () => { setDraftType(""); navigate({ page: 1, event_type: "", actor_role: "", success: "" }); };

  return <WbCard aria-labelledby="audit-governed-title">
    <WbHeader
      description={t("adAuditGovernedDesc", "Administrative actions, sign-ins and patient-record reads, with the account that performed them. Times are UTC. Records cannot be changed from this page, and free-text details are withheld.")}
      meta={payload ? formatNumber(lang, total) : dash}
      title={filtered ? t("adAuditMatching", "Matching events") : t("adAuditTotalRecorded", "Events recorded")}
      titleId="audit-governed-title"
    />
    <ListToolbar
      actions={<Button size="sm" type="submit" variant="secondary">{t("umSearchAction", "Search")}</Button>}
      filters={<>
        <Select aria-label={t("adAuditActorRole", "Performed by")} className="w-48" onChange={(event) => navigate({ ...filters, actor_role: event.target.value, page: 1 })} size="sm" value={filters.actor_role}>
          <option value="">{t("umFilterAll", "All roles")}</option>
          {ROLES.map((value) => <option key={value} value={value}>{role(value)}</option>)}
        </Select>
        <Select aria-label={t("adAuditOutcome", "Outcome")} className="w-44" onChange={(event) => navigate({ ...filters, success: event.target.value as Filters["success"], page: 1 })} size="sm" value={filters.success}>
          <option value="">{t("adAuditOutcomeAll", "All outcomes")}</option>
          <option value="true">{t("adAuditOutcomeSuccess", "Succeeded")}</option>
          <option value="false">{t("adAuditOutcomeFailure", "Failed")}</option>
        </Select>
      </>}
      onSubmit={(event) => { event.preventDefault(); navigate({ ...filters, event_type: draftType.trim(), page: 1 }); }}
      role="search"
      search={<SearchInput aria-label={t("adAuditEventType", "Event type (exact)")} onChange={(event) => setDraftType(event.target.value)} placeholder={`${t("adAuditEventType", "Event type (exact)")}: admin.clinic.update`} title={t("adAuditEventType", "Event type (exact)")} value={draftType} />}
    />
    <WbBody flush>
      {state === "error"
        ? <ErrorState heading={t("adAuditError", "We could not load the audit log.")} inline onRetry={() => setVersion((value) => value + 1)} />
        : state === "loading" || !payload
          ? <TableLoadingState label={t("adAuditLoading", "Loading audit log.")} cols={7} rows={PAGE_SIZE} />
          : events.length === 0
            ? filtered
              ? <EmptyState onClearFilters={clear} size="inline" title={t("adAuditNoMatch", "No events match this filter on this page.")} variant="no-results" />
              : <EmptyState size="inline" title={t("adAuditGovernedEmpty", "No administrative events have been recorded yet.")} />
            : <TableFrame className="rounded-none border-0 shadow-none" labelledBy="audit-governed-title">
              <Table caption={t("adAuditGovernedTitle", "Administrative actions and sign-ins")}>
                <thead><tr>
                  <Th className={TH}>{t("adAuditColTime", "Time (UTC)")}</Th>
                  <Th className={TH}>{t("adAuditColEvent", "Event")}</Th>
                  <Th className={TH}>{t("adAuditActorRole", "Performed by")}</Th>
                  <Th className={TH}>{t("adAuditColResource", "Resource")}</Th>
                  <Th className={TH}>{t("adAuditColClinic", "Clinic")}</Th>
                  <Th className={TH}>{t("adAuditOutcome", "Outcome")}</Th>
                  <Th className={TH}>{t("adAuditDetails", "Details")}</Th>
                </tr></thead>
                <tbody>{events.map((event) => <Tr key={event.id}>
                  <Td className={`${TD} tabular-nums`}>
                    <span className="flex flex-col gap-0.5 whitespace-nowrap">
                      <span>{when(event.timestamp, lang, "date")}</span>
                      <span className="text-paragraph-xs text-muted-foreground">{when(event.timestamp, lang, "time")}</span>
                    </span>
                  </Td>
                  <Td className={TD}>
                    <span className="flex flex-col gap-0.5">
                      <code className="font-mono text-xs whitespace-nowrap text-foreground">{event.event_type}</code>
                      <span className="text-paragraph-xs text-muted-foreground">{governedEventLabel(event.event_type)}</span>
                    </span>
                  </Td>
                  <Td className={`${TD} whitespace-nowrap`}>{role(event.actor_role)}{event.actor_id != null ? <span className="tabular-nums">{` #${event.actor_id}`}</span> : ""}</Td>
                  <Td className={`${TD} whitespace-nowrap`}>{event.resource_type ? `${event.resource_type.replaceAll("_", " ")}${event.resource_id ? ` #${event.resource_id}` : ""}` : dash}</Td>
                  <Td className={`${TD} tabular-nums`}>{event.clinic_id != null ? `#${event.clinic_id}` : dash}</Td>
                  <Td className={TD}>{event.success === true
                    ? <Badge dot tone="success">{t("adAuditOutcomeSuccess", "Succeeded")}</Badge>
                    : event.success === false ? <Badge dot tone="danger">{t("adAuditOutcomeFailure", "Failed")}</Badge> : dash}</Td>
                  <Td className={`${TD} min-w-40 text-paragraph-xs text-muted-foreground`}>{detail(event)}</Td>
                </Tr>)}</tbody>
              </Table>
            </TableFrame>}
    </WbBody>
    {state !== "error" && events.length ? (
      <ListFooter pager={<Pagination disabled={state === "loading"} label={t("adAuditPagination", "Audit log pages")} onPageChange={(next) => navigate({ ...filters, page: next })} page={filters.page} totalPages={pages} />}>
        <RangeText from={first + 1} to={first + events.length} total={total} />
      </ListFooter>
    ) : null}
  </WbCard>;
}

/** The UTC date, or its time to the second; the time column prints them on two lines. */
function when(value: unknown, lang: LanguageCode, part: "date" | "time"): string {
  if (typeof value !== "string") return dash;
  return formatDateTime(
    lang,
    value,
    part === "date" ? { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" } : { hour: "2-digit", minute: "2-digit", second: "2-digit", timeZone: "UTC" },
  ) || dash;
}
