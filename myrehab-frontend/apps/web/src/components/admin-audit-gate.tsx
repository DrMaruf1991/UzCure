"use client";

/**
 * The system administrator's audit page, stating which audit it shows.
 *
 * TWO TRAILS, NAMED. The governed trail (GET /admin/audit/admin-events, backend
 * b24ff3f1) is the default view; the plan-generation audit is the second. The
 * history of why both exist follows.
 *
 * WHAT THE PAGE SAID VS WHAT IT READ. The route promised "Governed access,
 * approvals, changes, and safety events recorded for accountability" and, with
 * nothing to list, "No governed audit events have been recorded yet." It read
 * GET /admin/audit/events, which queries `ai_audit_logs` only
 * (admin.py:1229) — the plan-generation audit. The governed trail the sentence
 * described is `audit_logs`, written by record_admin_action for every
 * privileged administrative mutation and by sign-in (admin_audit.py:161). On
 * the local stack on 17 September 2026 that table held 52 rows while the page
 * declared that nothing had been recorded. No API endpoint reads `audit_logs`
 * (repository search: only writers and the hash-chain verifier import the
 * model), so the frontend cannot show it; that is filed as a backend
 * dependency. Until it exists this page names its real source and says the
 * administrative trail is not shown, instead of implying it is empty.
 *
 * READ ONLY BY DESIGN. An audit record is evidence. The page offers filtering
 * and inspection and no control that edits, deletes or re-reviews a record.
 * The list payload carries no input or output summaries, and the page never
 * requests the detail endpoint that does (audit.py:249 returns the clinical
 * text of the generated plan), so patient content cannot reach this screen.
 *
 * LAYOUT. The two trails are underline tabs; each is one list card (what is
 * counted, the filter strip, the table, the pager), the same grammar as every
 * other administrator list.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { cn } from "@/lib/utils";
import { useSession } from "@/components/uz/session";
import { GovernedAuditTrail } from "@/components/admin-governed-audit-trail";
import { ListFooter, ListToolbar, TD, TH } from "@/components/admin-ui-parts";
import { Badge, Button } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, LoadingState, SignedOutState, TableLoadingState } from "@/components/uz/states";
import { Select } from "@/components/uz/ui/field";
import { Table, TableFrame, Td, Th, Tr } from "@/components/uz/ui/table";
import { TabPanel, Tabs } from "@/components/uz/ui/tabs";
import { WbBody, WbCard, WbFacts, WbHeader } from "@/components/uz/workbench";

type AuditEvent = {
  audit_id: string;
  timestamp: string;
  action_type: string;
  status: string;
  severity: string;
  model_name?: string | null;
  requires_review: boolean;
  latency_seconds?: number | null;
};

type AuditPayload = {
  total_events: number;
  critical_events: number;
  warnings_on_page: number;
  page: number;
  limit: number;
  events: AuditEvent[];
};

type ViewState = "loading" | "signed-out" | "forbidden" | "ready" | "error";
const severities = ["all", "critical", "warning", "info"] as const;
type Severity = (typeof severities)[number];
const PAGE_SIZE = 50;
const dash = "—";

/** A backend identifier made legible without paraphrasing what was recorded. */
export function auditIdentifier(value: unknown): string {
  const raw = value === null || value === undefined ? "" : String(value).trim();
  if (!raw) return dash;
  const words = raw.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function readQuery(): { severity: Severity; page: number } {
  if (typeof window === "undefined") return { severity: "all", page: 1 };
  const params = new URLSearchParams(window.location.search);
  const severity = severities.find((value) => value === params.get("severity")) ?? "all";
  const page = Math.max(1, Number.parseInt(params.get("page") ?? "1", 10) || 1);
  return { severity, page };
}

type Trail = "admin" | "ai";

function readTrail(): Trail {
  if (typeof window === "undefined") return "admin";
  return new URLSearchParams(window.location.search).get("trail") === "ai" ? "ai" : "admin";
}

export function AdminAuditGate() {
  const session = useSession();
  const { t } = useLanguage();
  const [trail, setTrail] = useState<Trail>(() => readTrail());

  useEffect(() => {
    const onPop = () => setTrail(readTrail());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  if (session.status === "signed-out") return <SignedOutState />;
  if (session.status !== "ready") return <LoadingState label={t("adAuditLoading", "Loading audit log.")} localized />;
  const role = String(session.role ?? "");
  if (role !== "admin" && role !== "system_admin") return <ForbiddenState heading={t("accessRestrictedNotice", "This page is restricted.")} />;

  /* Switching trail starts that trail's filters fresh: the two share no fields. */
  const choose = (next: Trail) => {
    if (next === trail) return;
    window.history.pushState(null, "", `${window.location.pathname}${next === "ai" ? "?trail=ai" : ""}`);
    setTrail(next);
  };

  /* Only the selected trail is mounted (TabPanel unmounts the other), so each
     trail reads its own filters from the URL when it opens. */
  return <Tabs
    items={[
      { value: "admin", label: t("adAuditGovernedTitle", "Administrative actions and sign-ins") },
      { value: "ai", label: t("adAuditAiTitle", "Plan generation") },
    ]}
    label={t("adAuditTitle", "Audit log")}
    onValueChange={choose}
    value={trail}
  >
    <TabPanel className="pt-section" value="admin"><GovernedAuditTrail key="admin" /></TabPanel>
    <TabPanel className="pt-section" value="ai"><AiAuditTrail key="ai" /></TabPanel>
  </Tabs>;
}

function AiAuditTrail() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const [state, setState] = useState<ViewState>("loading");
  const [payload, setPayload] = useState<AuditPayload | null>(null);
  const [query, setQuery] = useState<{ severity: Severity; page: number } | null>(() => (typeof window === "undefined" ? null : readQuery()));
  const [open, setOpen] = useState<string | null>(null);
  const [version, setVersion] = useState(0);

  /* Filter and page live in the URL (no patient data in either), so a refresh,
     a shared link or browser back returns to the same view. */
  useEffect(() => {
    const onPop = () => setQuery(readQuery());
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const navigate = useCallback((next: { severity: Severity; page: number }) => {
    const params = new URLSearchParams(window.location.search);
    if (next.severity === "all") params.delete("severity"); else params.set("severity", next.severity);
    if (next.page === 1) params.delete("page"); else params.set("page", String(next.page));
    const search = params.toString();
    window.history.pushState(null, "", `${window.location.pathname}${search ? `?${search}` : ""}`);
    setOpen(null);
    setQuery(next);
  }, []);

  useEffect(() => {
    if (!query) return;
    let current = true;
    (async () => {
      if (session.status === "signed-out") { setState("signed-out"); return; }
      if (session.status !== "ready") return;
      const role = String(session.role ?? "");
      if (role !== "admin" && role !== "system_admin") { setState("forbidden"); return; }
      setState("loading");
      try {
        const params = new URLSearchParams({ page: String(query.page), limit: String(PAGE_SIZE) });
        if (query.severity !== "all") params.set("severity", query.severity);
        const response = await apiFetch(`/admin/audit/events?${params.toString()}`);
        if (!current) return;
        if (response.status === 401) { setState("signed-out"); return; }
        if (response.status === 403) { setState("forbidden"); return; }
        if (!response.ok) throw new Error(String(response.status));
        const next = (await response.json()) as AuditPayload;
        if (!current) return;
        setPayload({ ...next, events: Array.isArray(next.events) ? next.events : [] });
        setState("ready");
      } catch {
        if (current) setState("error");
      }
    })();
    return () => { current = false; };
  }, [query, session.role, session.status, version]);

  const severityLabel = useMemo(() => ({
    all: t("adAuditSeverityAll", "All severities"),
    critical: t("adAuditSeverityCritical", "Failed or rejected"),
    warning: t("adAuditSeverityWarning", "Needs review"),
    info: t("adAuditSeverityInfo", "Completed"),
  }), [t]);

  if (state === "signed-out") return <SignedOutState />;
  if (state === "forbidden") return <ForbiddenState heading={t("accessRestrictedNotice", "This page is restricted.")} />;

  const events = payload?.events ?? [];
  const page = query?.page ?? 1;
  const severity = query?.severity ?? "all";
  const hasNext = events.length === PAGE_SIZE;
  /* Severity lives in the badge's tone; the words stay the audit service's. */
  const tone = (value: string): "danger" | "warning" | "neutral" => (value === "critical" ? "danger" : value === "warning" ? "warning" : "neutral");

  return <WbCard aria-labelledby="audit-ai-title">
    <WbHeader
      actions={payload ? <Badge dot tone={payload.critical_events > 0 ? "danger" : "neutral"}>
        {t("adAuditSeverityCritical", "Failed or rejected")}: <span className="tabular-nums">{formatNumber(lang, payload.critical_events)}</span>
      </Badge> : null}
      description={t("adAuditAiDesc", "Plan-generation events recorded by the AI audit service: what ran, its outcome, and whether clinician review is required. Records cannot be changed from this page.")}
      meta={payload ? formatNumber(lang, payload.total_events) : dash}
      title={t("adAuditTotalRecorded", "Events recorded")}
      titleId="audit-ai-title"
    />
    <ListToolbar
      filters={<Select aria-label={t("adAuditColSeverity", "Severity")} className="w-56" onChange={(event) => navigate({ severity: event.target.value as Severity, page: 1 })} size="sm" value={severity}>
        {severities.map((value) => <option key={value} value={value}>{severityLabel[value]}</option>)}
      </Select>}
      role="search"
    />
    <WbBody flush>
      {state === "error" ? <ErrorState heading={t("adAuditError", "We could not load the audit log.")} inline onRetry={() => setVersion((value) => value + 1)} />
        : state === "loading" || !payload ? <TableLoadingState label={t("adAuditLoading", "Loading audit log.")} cols={6} rows={PAGE_SIZE} />
          : events.length === 0 ? <EmptyState size="inline" title={severity === "all" && page === 1
            ? t("adAuditAiEmpty", "No plan-generation events have been recorded yet.")
            : t("adAuditNoMatch", "No events match this filter on this page.")} />
            : <TableFrame className="rounded-none border-0 shadow-none" labelledBy="audit-ai-title">
              <Table caption={t("adAuditTitle", "Audit log")}>
                <thead><tr>
                  <Th className={TH}>{t("adAuditColTime", "Time (UTC)")}</Th>
                  <Th className={TH}>{t("adAuditColAction", "Action")}</Th>
                  <Th className={TH}>{t("adAuditColStatus", "Status")}</Th>
                  <Th className={TH}>{t("adAuditColSeverity", "Severity")}</Th>
                  <Th align="end" className={TH}>{t("adAuditColLatency", "Latency")}</Th>
                  <Th align="end" className={TH}><span className="sr-only">{t("adAuditDetails", "Details")}</span></Th>
                </tr></thead>
                <tbody>{events.map((event) => {
                  const expanded = open === event.audit_id;
                  const known = event.severity !== "all" && (severities as readonly string[]).includes(event.severity);
                  return [
                    <Tr className={expanded ? "bg-weak" : undefined} key={event.audit_id}>
                      <Td className={cn(TD, "whitespace-nowrap tabular-nums")}>{when(event.timestamp, lang)}</Td>
                      <Td className={TD}>{auditIdentifier(event.action_type)}</Td>
                      <Td className={TD}>{auditIdentifier(event.status)}</Td>
                      <Td className={TD}>{known ? <Badge dot tone={tone(event.severity)}>{severityLabel[event.severity as Severity]}</Badge> : auditIdentifier(event.severity)}</Td>
                      <Td align="end" className={TD}>{typeof event.latency_seconds === "number" ? `${event.latency_seconds} s` : dash}</Td>
                      <Td align="end" className={TD}>
                        <Button aria-controls={`audit-${event.audit_id}`} aria-expanded={expanded} className="-mr-3" onClick={() => setOpen(expanded ? null : event.audit_id)} size="sm" variant="ghost">
                          {t("adAuditDetails", "Details")}
                          <ChevronDown aria-hidden="true" className={cn("size-4 transition-transform duration-200 motion-reduce:transition-none", expanded && "rotate-180")} />
                        </Button>
                      </Td>
                    </Tr>,
                    expanded ? <Tr className="bg-surface-2 hover:bg-surface-2" id={`audit-${event.audit_id}`} key={`${event.audit_id}-detail`}>
                      <Td className="py-4" colSpan={6}>
                        <WbFacts
                          columns={3}
                          items={[
                            { key: "id", label: t("adAuditColId", "Audit ID"), value: <code className="font-mono text-xs break-all">{event.audit_id}</code> },
                            { key: "model", label: t("adAuditColModel", "Model"), value: event.model_name || dash },
                            { key: "review", label: t("adAuditColReview", "Clinician review required"), value: event.requires_review ? t("commonYes", "Yes") : t("commonNo", "No") },
                          ]}
                        />
                      </Td>
                    </Tr> : null,
                  ];
                })}</tbody>
              </Table>
            </TableFrame>}
    </WbBody>
    {/* Prev/next only: this endpoint pages by a full page of rows, not by a
        known total, so a "Page x of y" pager would state a total it does
        not have. */}
    <ListFooter
      pager={<nav aria-label={t("adAuditPagination", "Audit log pages")} className="flex items-center gap-2">
        <Button disabled={page <= 1 || state === "loading"} onClick={() => navigate({ severity, page: page - 1 })} size="sm" variant="secondary">
          <ChevronLeft aria-hidden="true" className="size-4" />
          {t("umPrevious", "Previous")}
        </Button>
        <Button disabled={!hasNext || state === "loading"} onClick={() => navigate({ severity, page: page + 1 })} size="sm" variant="secondary">
          {t("umNext", "Next")}
          <ChevronRight aria-hidden="true" className="size-4" />
        </Button>
      </nav>}
    >
      <p className="text-paragraph-sm text-muted-foreground tabular-nums">{t("adAuditPage", "Page {page}").replace("{page}", String(page))}</p>
    </ListFooter>
  </WbCard>;
}

function when(value: unknown, lang: LanguageCode): string {
  if (typeof value !== "string") return dash;
  return formatDateTime(lang, value, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: "UTC" }) || dash;
}
