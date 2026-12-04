"use client";

/**
 * The read-only operations routes: the system dashboard, platform analytics,
 * and the clinic administrator's dashboard and reports. Each route names a
 * preset in operations-endpoints.ts; this gate reads it and lays the page out
 * on the workbench grammar (@/components/uz/workbench):
 *
 *   figures      one StatStrip, equal columns, "—" for a figure not sent
 *   breakdowns   one overview card, each breakdown a column of bars against
 *                its whole; beside it (when the route gives next steps) a
 *                card of quick links of the same height
 *   weekly data  a chart card and the table it is drawn from, side by side
 *                and the same height; the table carries every value
 */
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import Link from "next/link";
import { ArrowRight, ChevronRight } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import { fill, useLanguage } from "@/lib/i18n";
import { formatNumber } from "@/lib/i18n/datetime";
import { adminPagesCopy, type AdminPagesCopy } from "@/lib/admin-pages-copy";
import { adminUiCopy, type AdminUiCopy } from "@/lib/admin-ui-copy";
import { OPERATIONS_ENDPOINTS } from "@/components/operations-endpoints";
import type { LanguageCode } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { AdminSkeleton, stripColumns, TD, TH, WorkGrid } from "@/components/admin-ui-parts";
import { Absent, LinkButton } from "@/components/uz/primitives";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { StatCard, StatStrip, type StatTone } from "@/components/uz/ui/layout";
import { Table, TableFrame, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbFooter, WbHeader, WbList } from "@/components/uz/workbench";

export type Role = "admin" | "system_admin" | "clinic_admin";
type GateState = "loading" | "signed-out" | "forbidden" | "ready" | "empty" | "error";
type Translate = (key: string, fallback: string) => string;
type Words = AdminPagesCopy & AdminUiCopy;

/**
 * One column of a record table.
 *
 * `labelKey` names a key in the audited locale corpus; the header falls back to
 * `label` only if that key is absent, so a column never invents a translation.
 * `cell` maps the row to display text. It receives the translator, because the
 * values these endpoints return are backend vocabulary — `role: "doctor"`,
 * `assignment_status: "active"`, `is_verified: true` — and printing them raw is
 * the same defect in a new place. Every enum resolves through the corpus.
 */
export type Column = {
  labelKey?: string;
  label: string;
  cell: (row: Record<string, unknown>, t: Translate, lang: LanguageCode) => string;
};

/**
 * One figure of an aggregate endpoint. `value` is the service's number or
 * null, which renders "—" and never a substituted 0. `href` is where the
 * figure is acted on; `tone` is kept for callers that still dress a figure.
 */
export type StatDef = {
  labelKey?: string;
  label: string;
  value: number | string | null;
  tone?: StatTone;
  href?: string;
  /** The response field the figure was read from (data-uz-source). */
  source?: string;
};

export type BarTone = "brand" | "violet" | "success" | "warning" | "danger" | "neutral";

/**
 * Figures of one payload read against the whole they belong to — "5 pending
 * of 73 doctors". The bar is the only thing drawn; no share or remainder is
 * computed or printed.
 */
export type BreakdownDef = {
  id: string;
  titleCopy: keyof AdminPagesCopy;
  descriptionCopy: keyof AdminPagesCopy;
  total: { labelKey?: string; label: string; value: number | null };
  parts: { labelKey?: string; label: string; value: number | null; tone: BarTone }[];
  /** Where the breakdown is acted on. */
  link?: { href: string; copy: keyof Words };
};

/** A weekly table's series drawn as paired bars beside the same table. */
export type ChartDef = {
  series: { field: string; labelKey?: string; label: string; tone: BarTone }[];
};

export type Endpoint = {
  path: string;
  label: string;
  labelKey?: string;
  summary?: (payload: unknown) => number | string;
  /** Where the records live in this payload. Omit for a summary-only endpoint. */
  rows?: (payload: unknown) => Record<string, unknown>[];
  columns?: Column[];
  /**
   * Named figures for an endpoint that returns an aggregate rather than a list.
   * /clinic/stats returns eleven of them; defaultSummary picked whichever one it
   * found first and the other ten were dropped, so a clinic dashboard read
   * "Clinic statistics 72" and said nothing about the 71 unassigned patients
   * sitting in the same payload.
   */
  stats?: (payload: unknown) => StatDef[];
  breakdowns?: (payload: unknown) => BreakdownDef[];
  /** The overview card's title on a route that declares no ready title. */
  overviewTitle?: keyof AdminUiCopy;
  chart?: ChartDef;
  /**
   * What the figures mean and when they were counted, read from the payload.
   * An aggregate without its definition and freshness invites the wrong
   * reading (PAGE-002/PAGE-020: "definitions, denominator and freshness").
   */
  note?: (payload: unknown, t: Translate, lang: LanguageCode) => string | null;
};

type OperationsRouteGateProps = {
  eyebrow: string;
  loadingTitle: string;
  signedOutTitle: string;
  forbiddenTitle: string;
  errorTitle: string;
  emptyTitle: string;
  readyTitle?: string;
  readyDescription: string;
  eyebrowKey?: string;
  loadingTitleKey?: string;
  signedOutTitleKey?: string;
  forbiddenTitleKey?: string;
  errorTitleKey?: string;
  emptyTitleKey?: string;
  readyTitleKey?: string;
  readyDescriptionKey?: string;
  allowedRoles: Role[];
  /**
   * Name of a definition in OPERATIONS_ENDPOINTS. Routes pass a string rather
   * than the array because they are server components and the table definitions
   * contain functions, which cannot cross into a client component.
   */
  preset: string;
  /**
   * Optional next-action links shown beside the page's summary once it has
   * loaded. A stats-only route (clinic-dashboard's /clinic/stats) has nothing
   * else to give the reader without these — the figures alone do not say
   * where "6 unverified doctors" or "3 pending requests" are handled.
   */
  quickLinks?: { href: string; label: string; labelKey?: string }[];
};

type EndpointResult = {
  label: string;
  value: number | string;
  rows: Record<string, unknown>[];
  columns: Column[];
  stats: StatDef[];
  breakdowns: BreakdownDef[];
  overviewTitle: keyof AdminUiCopy | null;
  chart: ChartDef | null;
  note: string | null;
};

function objectSize(payload: unknown): number {
  if (Array.isArray(payload)) return payload.length;
  if (payload && typeof payload === "object") return Object.keys(payload as Record<string, unknown>).length;
  return payload == null ? 0 : 1;
}

function defaultSummary(payload: unknown): number | string {
  if (Array.isArray(payload)) return payload.length;
  if (payload && typeof payload === "object") {
    const record = payload as Record<string, unknown>;
    for (const key of ["total", "total_count", "total_users", "total_patients", "total_doctors", "total_events"]) {
      const value = record[key];
      if (typeof value === "number" || typeof value === "string") return value;
    }
    for (const key of ["users", "patients", "doctors", "clinics", "clinic_admins", "events", "requests", "weeks"]) {
      const value = record[key];
      if (Array.isArray(value)) return value.length;
    }
    const summary = record.summary;
    if (summary && typeof summary === "object") return objectSize(summary);
  }
  return objectSize(payload);
}

export function OperationsRouteGate({
  eyebrow,
  loadingTitle,
  // signedOutTitle/signedOutTitleKey: no longer read here. Every one of the 11
  // callers passes the same "Sign in to continue." copy SignedOutState's own
  // title already renders; forwarding it as `description` produced that
  // sentence twice and discarded the shared assurance line (ROOT-TRUTH
  // review). Left in the prop type so existing callers need no change.
  forbiddenTitle,
  errorTitle,
  emptyTitle,
  readyTitle,
  readyDescription,
  allowedRoles,
  preset,
  eyebrowKey,
  loadingTitleKey,
  forbiddenTitleKey,
  errorTitleKey,
  emptyTitleKey,
  readyTitleKey,
  readyDescriptionKey,
  quickLinks,
}: OperationsRouteGateProps) {
  const session = useSession();
  const { t, lang } = useLanguage();
  const words: Words = { ...adminPagesCopy[lang], ...adminUiCopy[lang] };
  // Memoised so the effect below can depend on it honestly: an unmemoised
  // lookup returns a fresh array each render and would re-fetch forever.
  const endpoints = useMemo(() => OPERATIONS_ENDPOINTS[preset] ?? [], [preset]);
  const copy = useCallback((key: string | undefined, fallback: string) => (key ? t(key, fallback) : fallback), [t]);
  const [state, setState] = useState<GateState>("loading");
  const [payloads, setPayloads] = useState<unknown[]>([]);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        // WorkspaceShell resolves the session before mounting this gate. Read
        // that same authority rather than issuing a second network decision.
        if (!session.role || !allowedRoles.includes(session.role as Role)) {
          if (active) setState("forbidden");
          return;
        }
        if (active) setState("loading");
        const responses = await Promise.all(endpoints.map((endpoint) => apiFetch(endpoint.path)));
        if (responses.some((response) => response.status === 401)) {
          if (active) setState("signed-out");
          return;
        }
        if (responses.some((response) => response.status === 403)) {
          if (active) setState("forbidden");
          return;
        }
        if (responses.some((response) => !response.ok)) throw new Error("operations-route");

        const next = await Promise.all(responses.map((response) => response.json() as Promise<unknown>));
        const values = endpoints.map((endpoint, index) => (endpoint.summary ? endpoint.summary(next[index]) : defaultSummary(next[index])));
        if (active) {
          setPayloads(next);
          setState(values.some((value) => String(value) !== "0") ? "ready" : "empty");
        }
      } catch {
        if (active) setState("error");
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [allowedRoles, endpoints, session.role, nonce]);

  /* The payloads are kept and read in render, so switching language re-labels
     the page instead of requesting it again. */
  const results = useMemo<EndpointResult[]>(
    () =>
      payloads.length === endpoints.length
        ? endpoints.map((endpoint, index) => ({
            label: copy(endpoint.labelKey, endpoint.label),
            value: endpoint.summary ? endpoint.summary(payloads[index]) : defaultSummary(payloads[index]),
            // The records were always in this payload; the gate used to read its
            // length and drop it. A page whose whole purpose is a roster was
            // rendering "Patients 72" above nothing.
            rows: endpoint.rows ? (endpoint.rows(payloads[index]) ?? []) : [],
            columns: endpoint.columns ?? [],
            stats: endpoint.stats ? (endpoint.stats(payloads[index]) ?? []) : [],
            breakdowns: endpoint.breakdowns ? (endpoint.breakdowns(payloads[index]) ?? []) : [],
            overviewTitle: endpoint.overviewTitle ?? null,
            chart: endpoint.chart ?? null,
            note: endpoint.note ? endpoint.note(payloads[index], t, lang) : null,
          }))
        : [],
    [copy, endpoints, lang, payloads, t],
  );

  const links = quickLinks?.map((link) => ({ href: link.href, label: copy(link.labelKey, link.label) })) ?? [];
  const weekly = endpoints.some((endpoint) => endpoint.rows);

  if (state === "loading") {
    return weekly ? (
      <AdminSkeleton label={copy(loadingTitleKey, loadingTitle)} layout="grid" />
    ) : (
      <AdminSkeleton figures={6} label={copy(loadingTitleKey, loadingTitle)} layout={links.length ? "grid" : "wide"} />
    );
  }
  if (state === "signed-out") {
    // signedOutTitleKey/signedOutTitle hold this route's own copy of "Sign in
    // to continue." — the same string SignedOutState's own title already
    // renders. No route configures distinct description copy, so the shared
    // default is what should show here.
    return <SignedOutState />;
  }
  if (state === "forbidden") {
    // accessRestrictedNotice is real route-specific copy (distinct from
    // ForbiddenState's own title), but passing it alone as `description`
    // replaced rather than joined ForbiddenState's default reassurance line
    // ("No clinical data was displayed"). Show both: what is restricted, and
    // that nothing was leaked.
    const restricted = copy(forbiddenTitleKey, forbiddenTitle);
    const assurance = t("sharedStateForbiddenDescription", "Your account does not have access here. No clinical data was displayed.");
    return <ForbiddenState description={restricted && restricted !== assurance ? `${restricted} ${assurance}` : undefined} />;
  }
  if (state === "error") {
    return (
      <ErrorState
        heading={copy(errorTitleKey, errorTitle)}
        body={t("sharedStateLoadErrorDescription", "The information is unavailable right now. Please try again.")}
        onRetry={() => setNonce((value) => value + 1)}
      />
    );
  }
  if (state === "empty") {
    /* An empty clinic still gets the page's purpose, not a bare title: with
       the demo workspace cleared, every operations route read as one line. */
    return (
      <EmptyState
        title={copy(emptyTitleKey, emptyTitle)}
        description={copy(readyDescriptionKey, readyDescription)}
        action={
          links.length ? (
            <>
              {links.map((link) => (
                <LinkButton key={link.href} variant="secondary" size="sm" href={link.href}>
                  {link.label}
                  <ArrowRight aria-hidden="true" className="size-4" />
                </LinkButton>
              ))}
            </>
          ) : undefined
        }
      />
    );
  }

  const tables = results.filter((result) => result.columns.length > 0 && result.rows.length > 0);
  /* Figures that describe a table sit on that table's card; the figures of
     an aggregate endpoint are the page's strip. */
  const stripStats = results
    .filter((result) => !tables.includes(result))
    .flatMap((result): StatDef[] => (result.stats.length ? result.stats : [{ label: result.label, value: result.value }]));
  const breakdowns = results.flatMap((result) => result.breakdowns);
  const overviewKey = results.find((result) => result.overviewTitle)?.overviewTitle ?? null;
  const description = copy(readyDescriptionKey, readyDescription);
  // WorkspaceShell already rendered this route's eyebrow and h1 from the same
  // corpus key; the cards below carry their own titles and the route's
  // description, never a second page heading.
  const overviewTitle = readyTitle ? copy(readyTitleKey, readyTitle) : overviewKey ? words[overviewKey] : copy(eyebrowKey, eyebrow);

  const overview = breakdowns.length ? <OperationsOverviewCard breakdowns={breakdowns} description={description} title={overviewTitle} /> : null;
  const linksCard = links.length ? <QuickLinksCard links={links} /> : null;

  return (
    <div className="grid min-w-0 gap-section">
      {stripStats.length ? <OperationsStatStrip stats={stripStats} label={copy(eyebrowKey, eyebrow)} /> : null}

      {overview && linksCard ? (
        <WorkGrid>
          {overview}
          {linksCard}
        </WorkGrid>
      ) : (
        (overview ?? linksCard)
      )}

      {tables.map((result) => (
        <WeeklyReport key={`table-${result.label}`} result={result} />
      ))}
    </div>
  );
}

/* ---------------------------------------------------------------- figures -- */

export function OperationsStatStrip({ stats, label }: { stats: StatDef[]; label: string }) {
  const { t, lang } = useLanguage();
  return (
    <StatStrip className={stripColumns(stats.length)} aria-label={label}>
      {stats.map((stat) => {
        const text = stat.labelKey ? t(stat.labelKey, stat.label) : stat.label;
        return (
          <StatCard
            key={`${stat.labelKey ?? stat.label}-${stat.source ?? ""}`}
            label={text}
            value={typeof stat.value === "number" ? formatNumber(lang, stat.value) : stat.value}
            href={stat.href}
            source={stat.source}
          />
        );
      })}
    </StatStrip>
  );
}

const barTone: Record<BarTone, string> = {
  brand: "bg-primary",
  violet: "bg-caution",
  success: "bg-success",
  warning: "bg-warning",
  danger: "bg-danger",
  neutral: "bg-soft-foreground",
};

/** The width a value takes of its whole; a present, non-zero value is never drawn invisible. */
function share(value: number, total: number): string {
  if (!(total > 0) || value <= 0) return "0%";
  return `max(0.25rem, ${Math.min(100, (value / total) * 100)}%)`;
}

/**
 * The figures read against their wholes, in one card: each breakdown is a
 * column (a hairline between them), its bars on top and the place it is
 * acted on pinned to the column's foot, so the links of two columns share a
 * line. The Overview and the dashboards use it with their own titles.
 */
export function OperationsOverviewCard({
  breakdowns,
  title,
  description,
  meta,
  actions,
  titleId = "ops-overview-title",
  className,
}: {
  breakdowns: BreakdownDef[];
  title: string;
  description?: ReactNode;
  /** Quiet text on the title's line (when the figures were read). */
  meta?: ReactNode;
  actions?: ReactNode;
  titleId?: string;
  className?: string;
}) {
  return (
    <WbCard aria-labelledby={titleId} className={className}>
      <WbHeader actions={actions} description={description} meta={meta} title={title} titleId={titleId} />
      {/* Each column is a subgrid of the body's four rows (title, total, bars,
          link), so two columns keep their totals and bars on one line even
          when one description wraps and the other does not. */}
      <WbBody className={cn("grid divide-y divide-line", breakdowns.length > 1 && "sm:grid-cols-2 sm:grid-rows-[auto_auto_auto_1fr] sm:divide-x sm:divide-y-0")} flush>
        {breakdowns.map((breakdown) => (
          <BreakdownColumn breakdown={breakdown} key={breakdown.id} />
        ))}
      </WbBody>
    </WbCard>
  );
}

function BreakdownColumn({ breakdown }: { breakdown: BreakdownDef }) {
  const { t, lang } = useLanguage();
  const words: Words = { ...adminPagesCopy[lang], ...adminUiCopy[lang] };
  const titleId = `ops-breakdown-${breakdown.id}`;
  const total = breakdown.total.value;
  const label = (item: { labelKey?: string; label: string }) => (item.labelKey ? t(item.labelKey, item.label) : item.label);
  const number = (value: number | null) => (value === null ? <Absent label={t("commonNotProvided", "Not provided")} /> : formatNumber(lang, value));
  return (
    <section aria-labelledby={titleId} className="flex min-w-0 flex-col gap-4 p-panel sm:row-span-4 sm:grid sm:grid-rows-subgrid">
      <div className="grid content-start gap-1">
        <h3 className="text-label-sm text-foreground" id={titleId}>
          {words[breakdown.titleCopy]}
        </h3>
        <p className="text-paragraph-xs text-muted-foreground">{words[breakdown.descriptionCopy]}</p>
      </div>
      <div className="flex items-baseline justify-between gap-3 border-b border-line pb-3 sm:self-start">
        <p className="text-paragraph-sm text-muted-foreground">{label(breakdown.total)}</p>
        <p className="text-label-md text-foreground tabular-nums">{number(total)}</p>
      </div>
      <ul className="m-0 grid list-none content-start gap-4 p-0">
        {breakdown.parts.map((part) => (
          <li key={part.labelKey ?? part.label} className="grid gap-2">
            <div className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
              <span className="inline-flex min-w-0 items-center gap-2 text-paragraph-sm text-foreground">
                <span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", barTone[part.tone])} />
                {label(part)}
              </span>
              <span className="text-paragraph-sm text-foreground tabular-nums">
                {part.value === null || total === null
                  ? number(part.value)
                  : fill(words.valueOfTotal, { value: formatNumber(lang, part.value), total: formatNumber(lang, total) })}
              </span>
            </div>
            <div aria-hidden="true" className="h-2 overflow-hidden rounded-full bg-weak">
              {part.value !== null && total !== null ? <div className={cn("h-full rounded-full", barTone[part.tone])} style={{ width: share(part.value, total) }} /> : null}
            </div>
          </li>
        ))}
      </ul>
      {breakdown.link ? (
        <div className="mt-auto pt-2 sm:self-end">
          <LinkButton className="-ml-3 text-primary" href={breakdown.link.href} size="sm" variant="ghost">
            {words[breakdown.link.copy]}
            <ArrowRight aria-hidden="true" className="size-4" />
          </LinkButton>
        </div>
      ) : null}
    </section>
  );
}

/** Where the figures are acted on: one 56px row per destination. */
function QuickLinksCard({ links }: { links: { href: string; label: string }[] }) {
  const { lang } = useLanguage();
  const words = adminUiCopy[lang];
  return (
    <WbCard aria-labelledby="ops-links-title">
      <WbHeader description={words.quickLinksDescription} title={words.quickLinksTitle} titleId="ops-links-title" />
      <WbBody flush>
        <WbList>
          {links.map((link) => (
            <li key={link.href}>
              <Link
                className="group/link flex min-h-14 items-center gap-3 px-panel py-3 text-label-sm text-foreground no-underline transition-colors duration-200 hover:bg-weak"
                href={link.href}
                prefetch={false}
              >
                <span className="min-w-0 flex-1">{link.label}</span>
                <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-soft-foreground transition-transform duration-200 group-hover/link:translate-x-0.5" />
              </Link>
            </li>
          ))}
        </WbList>
      </WbBody>
    </WbCard>
  );
}

/* ---------------------------------------------------------- weekly report -- */

/**
 * The weekly timeseries: the chart (main) and the table it is drawn from
 * (side), one row, the same height. The chart is decorative — the table
 * carries every value, in the same order, for every reader — and the
 * definition and freshness of the counts sit under the chart as a note.
 */
function WeeklyReport({ result }: { result: EndpointResult }) {
  const { t, lang } = useLanguage();
  const words = adminPagesCopy[lang];
  const copy = (key: string | undefined, fallback: string) => (key ? t(key, fallback) : fallback);
  const tableTitleId = `ops-table-${result.label.replace(/\W+/g, "-").toLowerCase()}`;
  const figures = result.stats.length
    ? result.stats.map((stat) => (
        <span key={stat.labelKey ?? stat.label}>
          <span data-uz-metric-label="">{copy(stat.labelKey, stat.label)}</span>{" "}
          <span className="text-foreground" data-uz-metric-value="">
            {stat.value === null ? <Absent label={t("commonNotProvided", "Not provided")} /> : typeof stat.value === "number" ? formatNumber(lang, stat.value) : stat.value}
          </span>
        </span>
      ))
    : null;
  /* The request asks for a page of 100; a full page says so instead of posing
     as the whole record set (board final round, defect 9). */
  const capped = result.rows.length >= 100;

  const tableCard = (
    <WbCard aria-labelledby={tableTitleId}>
      <WbHeader meta={figures} title={result.chart ? words.byWeek : result.label} titleId={tableTitleId} />
      <WbBody flush>
        <TableFrame className="rounded-none border-0 shadow-none" labelledBy={tableTitleId}>
          <Table caption={result.label}>
            <thead>
              <tr>
                {result.columns.map((column, index) => (
                  <Th align={index === 0 ? "start" : "end"} className={cn(TH, "whitespace-normal")} key={column.label}>
                    {copy(column.labelKey, column.label)}
                  </Th>
                ))}
              </tr>
            </thead>
            <tbody>
              {result.rows.map((row, rowIndex) => (
                <Tr key={String(row.id ?? row.clinic_id ?? row.doctor_user_id ?? row.audit_id ?? rowIndex)}>
                  {result.columns.map((column, index) => (
                    <Td align={index === 0 ? "start" : "end"} className={cn(TD, index === 0 && "whitespace-nowrap")} key={column.label}>
                      {column.cell(row, t, lang)}
                    </Td>
                  ))}
                </Tr>
              ))}
            </tbody>
          </Table>
        </TableFrame>
      </WbBody>
      {capped || (!result.chart && result.note) ? (
        <WbFooter>
          <div className="grid gap-1">
            {!result.chart && result.note ? (
              <p className="text-paragraph-xs text-muted-foreground" role="note">
                {result.note}
              </p>
            ) : null}
            {capped ? (
              <p className="text-paragraph-xs text-muted-foreground" role="note">
                {t("opsShowingFirst", "Showing the first 100 records. Narrow the view or contact the administrator for the complete list.")}
              </p>
            ) : null}
          </div>
        </WbFooter>
      ) : null}
    </WbCard>
  );

  if (!result.chart) return tableCard;

  return (
    <WorkGrid>
      <WbCard aria-labelledby="ops-chart-title">
        <WbHeader meta={<ChartLegend chart={result.chart} />} title={words.weeklyChart} titleId="ops-chart-title" />
        <WbBody className="flex flex-col">
          <WeeklyChart chart={result.chart} rows={result.rows} weekLabel={(row) => result.columns[0]?.cell(row, t, lang) ?? ""} />
        </WbBody>
        {result.note ? (
          <WbFooter>
            <p className="text-paragraph-xs text-muted-foreground" role="note">
              {result.note}
            </p>
          </WbFooter>
        ) : null}
      </WbCard>
      {tableCard}
    </WorkGrid>
  );
}

/* ------------------------------------------------------------------ chart -- */

/** The series, named on the chart card's title line: an 8px swatch and the label. */
function ChartLegend({ chart }: { chart: ChartDef }) {
  const { t } = useLanguage();
  return (
    <span className="inline-flex flex-wrap items-center gap-x-4 gap-y-1">
      {chart.series.map((series) => (
        <span key={series.field} className="inline-flex items-center gap-1.5">
          <span aria-hidden="true" className={cn("size-2 rounded-full", barTone[series.tone])} />
          {series.labelKey ? t(series.labelKey, series.label) : series.label}
        </span>
      ))}
    </span>
  );
}

/** A round ceiling for the axis, so its ticks read as whole numbers. */
function axisMax(value: number): number {
  if (value <= 10) return Math.max(2, Math.ceil(value / 2) * 2);
  const magnitude = 10 ** Math.floor(Math.log10(value));
  const step = [1, 1.2, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find((candidate) => candidate * magnitude >= value) ?? 10;
  return step * magnitude;
}

const isCount = (value: unknown): value is number => typeof value === "number" && Number.isFinite(value);

/**
 * Paired weekly bars. The design system ships no bar chart, so this is drawn
 * from tokens here; it is decorative (aria-hidden) because the table beside it
 * carries every value, in the same order, for every reader. A week the
 * service did not count draws no bar — never a zero-height one posing as 0.
 */
function WeeklyChart({ rows, chart, weekLabel }: { rows: Record<string, unknown>[]; chart: ChartDef; weekLabel: (row: Record<string, unknown>) => string }) {
  const { lang } = useLanguage();
  const values = rows.flatMap((row) => chart.series.map((series) => row[series.field])).filter(isCount);
  const max = axisMax(Math.max(0, ...values));
  const ticks = [max, max / 2, 0];
  return (
    <>
      <div aria-hidden="true" className="grid min-h-64 flex-1 grid-cols-[2.5rem_minmax(0,1fr)] grid-rows-[minmax(0,1fr)_auto] gap-x-2">
        <div className="relative">
          {ticks.map((tick, index) => (
            <span
              key={tick}
              className={cn(
                "absolute right-0 text-paragraph-xs text-soft-foreground tabular-nums",
                index === 0 ? "top-0 -translate-y-1/2" : index === 1 ? "top-1/2 -translate-y-1/2" : "bottom-0 translate-y-1/2",
              )}
            >
              {formatNumber(lang, tick)}
            </span>
          ))}
        </div>
        <div className="relative">
          <div className="absolute inset-0 flex flex-col justify-between">
            {ticks.map((tick, index) => (
              <div key={tick} className={cn("border-t border-line", index < ticks.length - 1 && "border-dashed")} />
            ))}
          </div>
          <div className="absolute inset-0 flex items-end gap-1 sm:gap-2">
            {rows.map((row, index) => (
              <div key={index} className="flex h-full min-w-0 flex-1 items-end justify-center gap-0.5 sm:gap-1">
                {chart.series.map((series) => {
                  const value = row[series.field];
                  if (!isCount(value)) return <div key={series.field} className="w-full max-w-4" />;
                  return (
                    <div
                      key={series.field}
                      className={cn("w-full max-w-4 rounded-t-xs", barTone[series.tone], value === 0 && "opacity-40")}
                      style={{ height: value === 0 ? "2px" : `${(value / max) * 100}%` }}
                    />
                  );
                })}
              </div>
            ))}
          </div>
        </div>
        <div />
        <div className="flex gap-1 pt-2 sm:gap-2">
          {rows.map((row, index) => (
            <span key={index} className={cn("min-w-0 flex-1 truncate text-center text-paragraph-xs text-soft-foreground", index % 2 === 1 && "max-md:invisible")}>
              {weekLabel(row)}
            </span>
          ))}
        </div>
      </div>
    </>
  );
}
