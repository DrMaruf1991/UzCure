"use client";

import { useEffect, useMemo, useState, type ReactNode } from "react";

import { auditCopy } from "@/lib/audit-copy";
import { useLanguage } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { cn } from "@/lib/utils";
import { AuditNotReady, MoneyValue, useAuditData } from "./doctor-audit-shared";
import { LedgerTable, money, type LedgerRow } from "./doctor-earnings-section";
import { Divider, ProgressCircle, RiIcon } from "./uz/align";
import { useAuditState } from "./uz/audit/audit-state";
import { EarningsChart } from "./uz/audit/earnings-chart";
import { ALIGN_TABLE, ExportIconButton, StatStrip, StateWidget, Widget, WidgetFoot, WidgetHead } from "./uz/audit/widgets";
import { DataTable } from "./uz/table/data-table";
import { moneySortValue, type ColumnSpec } from "./uz/table/column-spec";
import { Pagination } from "./uz/ui/pagination";

type Money = string;
type Figures = { new_patients: number; paying_patients: number; brought_in: Money; earned: Money; reversed: Money };
type Period = Figures & { from: string; to: string; closing_balance: Money };
type Finance = {
  range: { from: string; to: string; timezone: string };
  period: "daily" | "weekly";
  currency: string;
  currencies: string[];
  policy: { rate: string; rate_percent: string; effective_from: string; calculation_basis: string } | null;
  totals: Figures & { opening_balance: Money; closing_balance: Money };
  periods: Period[];
  ledger: { items: LedgerRow[]; total: number; page: number; limit: number; total_pages: number };
};

const DAY = { day: "numeric", month: "short", year: "numeric" } as const;

/**
 * Money attributed to the doctor, from the reward ledger, by day or week.
 *
 * Every figure is the server's decimal string printed as sent; nothing is
 * added or re-signed here (FINAL ledger DATA-005). The chart's bar heights and
 * the share ring are the only places a string is read as a number, and only to
 * draw them to scale; the table under the chart lists every figure as the
 * ledger holds it. Payouts, pending payments and renewals are absent because
 * the platform does not record them yet; the definitions say so in plain words.
 *
 * The grouping and currency are chosen in the page head (audit-state); this
 * panel reports back which currencies the server holds.
 */
export function DoctorAuditFinance({ range }: { range: string }) {
  const { t, lang } = useLanguage();
  const copy = auditCopy[lang];
  const { groupBy: period, currency, setFinance, setRange } = useAuditState();
  const view = new URLSearchParams(range);
  view.set("period", period);
  if (currency) view.set("currency", currency);
  const viewQuery = view.toString();
  const [paging, setPaging] = useState({ view: viewQuery, page: 1 });
  const page = paging.view === viewQuery ? paging.page : 1;
  const load = useAuditData<Finance>(`/doctor/audit/finance?${viewQuery}&page=${page}`);
  const day = (value: string) => formatDateTime(lang, value, DAY);

  const ready = load.state === "ready" ? load.data : null;
  useEffect(() => {
    if (!ready) return;
    setRange(ready.range);
    setFinance({ currency: ready.currency, currencies: ready.currencies, period: ready.period });
  }, [ready, setFinance, setRange]);

  const periodColumns = useMemo<ColumnSpec<Period>[]>(() => {
    const count = (id: "new_patients" | "paying_patients", labelKey: string, labelFallback: string): ColumnSpec<Period> => ({
      id, labelKey, labelFallback, sourceField: `doctor/audit/finance → periods[].${id}`, type: "count",
      sortValue: (p) => p[id], format: (p) => String(p[id]), unit: null, align: "end", width: "7rem",
      priority: 2, hideable: true, importance: "operational",
    });
    const cash = (id: "brought_in" | "earned" | "reversed" | "closing_balance", labelKey: string, labelFallback: string, priority: 1 | 2): ColumnSpec<Period> => ({
      id, labelKey, labelFallback, sourceField: `doctor/audit/finance → periods[].${id}`, type: "money",
      sortValue: (p) => moneySortValue(p[id]), format: (p) => money(p[id], null), unit: null, align: "end", width: "9rem",
      priority, hideable: priority === 2, importance: "operational",
    });
    return [
      {
        id: "period", labelKey: "adtColPeriod", labelFallback: "Period", sourceField: "doctor/audit/finance → periods[].from/to",
        type: "text", sortValue: (p) => p.from,
        format: (p, ctx) => (
          <span className="flex items-center gap-2 whitespace-nowrap text-foreground">
            <RiIcon className="text-lg text-soft-foreground" name="calendar-line" />
            {p.from === p.to ? formatDateTime(ctx.lang, p.from, DAY) : `${formatDateTime(ctx.lang, p.from, DAY)} – ${formatDateTime(ctx.lang, p.to, DAY)}`}
          </span>
        ),
        unit: null, align: "start", width: "11rem", priority: 1, hideable: false, importance: "identifying",
      },
      count("new_patients", "adtNewPatients", "New patients"),
      count("paying_patients", "adtPayingPatients", "Paying patients"),
      cash("brought_in", "adtBroughtIn", "Brought in", 2),
      cash("earned", "adtEarned", "Earned share", 1),
      cash("reversed", "adtReversed", "Reversed", 2),
      cash("closing_balance", "adtClosing", "Closing balance", 1),
    ];
  }, []);

  const frame = (body: ReactNode) => (
    <section aria-label={t("adtFinanceTitle", "Money attributed to you")} className="grid min-w-0 gap-section" data-testid="doctor-audit-finance">
      {body}
    </section>
  );

  if (load.state !== "ready") return frame(<AuditNotReady kind="finance" load={load} />);

  const { data } = load;
  const c = data.currency;
  const tot = data.totals;

  const policy = data.policy ? <SharePolicy day={day} policy={data.policy} /> : null;

  if (!data.currencies.length) {
    return frame(
      <div className="grid min-w-0 grid-cols-12 gap-section">
        <Widget aria-labelledby="doctor-audit-money-title" className="col-span-12 xl:col-span-8">
          <WidgetHead icon="hand-coin-line" title={t("adtFinanceTitle", "Money attributed to you")} titleId="doctor-audit-money-title" />
          <StateWidget
            bare
            className="flex-1 py-14"
            description={copy.moneyEmptyBody}
            icon="wallet-3-line"
            state="empty"
            title={t("adtNoMoney", "No payment has been attributed to you yet, so there is nothing to total.")}
          />
          <WidgetFoot>
            <dl aria-label={t("adtSummary", "Summary")} className="m-0 flex flex-wrap items-center gap-x-2 text-paragraph-sm">
              <dt className="flex items-center gap-1.5 text-muted-foreground">
                <RiIcon className="text-lg text-soft-foreground" name="user-add-line" />
                {t("adtNewPatients", "New patients")}
              </dt>
              <dd className="tabular m-0 text-label-sm text-foreground">{formatNumber(lang, tot.new_patients)}</dd>
            </dl>
          </WidgetFoot>
        </Widget>
        {policy ? <div className="col-span-12 grid content-start xl:col-span-4">{policy}</div> : null}
      </div>,
    );
  }

  const chartTitle = data.period === "weekly" ? copy.chartWeekly : copy.chartDaily;
  const hasMoney = data.periods.some((p) => Number.parseFloat(p.earned) > 0 || Number.parseFloat(p.reversed) > 0);

  return frame(
    <div className="grid min-w-0 grid-cols-12 gap-section">
      <StatStrip
        className="col-span-12"
        items={[
          { key: "new", icon: "user-add-line", label: t("adtNewPatients", "New patients"), value: formatNumber(lang, tot.new_patients), caption: copy.capAssigned },
          { key: "paying", icon: "bank-card-line", label: t("adtPayingPatients", "Paying patients"), value: formatNumber(lang, tot.paying_patients), caption: copy.capPeriod },
          { key: "in", icon: "funds-line", label: t("adtBroughtIn", "Brought in"), value: <MoneyValue currency={c} value={tot.brought_in} />, money: true, caption: copy.capBasis },
          { key: "earned", icon: "hand-coin-line", tone: "primary", label: t("adtEarned", "Earned share"), value: <MoneyValue currency={c} value={tot.earned} />, money: true, caption: copy.capShare },
          { key: "reversed", icon: "arrow-go-back-line", tone: "danger", label: t("adtReversed", "Reversed"), value: <MoneyValue currency={c} value={tot.reversed} />, money: true, caption: copy.capReversed },
          { key: "closing", icon: "safe-2-line", label: t("adtClosing", "Closing balance"), value: <MoneyValue currency={c} value={tot.closing_balance} />, money: true, caption: copy.capClosing },
        ]}
        label={t("adtSummary", "Summary")}
        layout="six"
      />

      <Widget aria-labelledby="doctor-audit-chart-title" className={cn("col-span-12 min-h-[22rem]", policy ? "xl:col-span-8 xl:row-span-2 min-[120rem]:col-span-6 min-[120rem]:row-span-1" : "xl:col-span-8 min-[120rem]:col-span-8")}>
        <WidgetHead
          icon="bar-chart-2-line"
          title={chartTitle}
          titleId="doctor-audit-chart-title"
        />
        {hasMoney ? (
          <div className="flex flex-1 flex-col gap-3 px-4 pt-5 pb-4 sm:px-5">
            <ul aria-label={copy.chartLegend} className="m-0 flex list-none flex-wrap items-center justify-end gap-x-4 gap-y-1 p-0 text-paragraph-xs text-muted-foreground">
              <li className="flex items-center gap-1.5"><span aria-hidden="true" className="size-2.5 rounded-[3px] bg-primary" />{t("adtEarned", "Earned share")}</li>
              <li className="flex items-center gap-1.5"><span aria-hidden="true" className="size-2.5 rounded-[3px] bg-danger-solid" />{t("adtReversed", "Reversed")}</li>
            </ul>
            <EarningsChart
              earnedLabel={t("adtEarned", "Earned share")}
              label={copy.chartAria(data.periods.length, { title: chartTitle })}
              money={(value) => money(value, c)}
              periods={data.periods}
              reversedLabel={t("adtReversed", "Reversed")}
            />
            <p className="m-0 flex items-start gap-1.5 text-paragraph-xs text-soft-foreground">
              <RiIcon className="mt-px text-base" name="information-line" />
              {copy.chartNote}
            </p>
          </div>
        ) : (
          <StateWidget bare className="flex-1" icon="bar-chart-2-line" state="empty" title={copy.chartEmpty} />
        )}
      </Widget>

      <Widget aria-labelledby="doctor-audit-balance-title" className={cn("col-span-12", policy ? "md:col-span-6 xl:col-span-4 min-[120rem]:col-span-3" : "xl:col-span-4")}>
        <WidgetHead icon="scales-3-line" title={t("adtBalanceLine", "Balance")} titleId="doctor-audit-balance-title" />
        <dl aria-label={t("adtBalanceLine", "Balance")} className="m-0 grid flex-1 content-start px-4 py-2 sm:px-5" data-testid="audit-balance-line">
          {[
            { key: "opening", sign: "", label: t("adtOpening", "Opening balance"), value: tot.opening_balance },
            { key: "earned", sign: "+", label: t("adtEarned", "Earned share"), value: tot.earned },
            { key: "reversed", sign: "−", label: t("adtReversed", "Reversed"), value: tot.reversed },
            { key: "closing", sign: "=", label: t("adtClosing", "Closing balance"), value: tot.closing_balance },
          ].map((row) => (
            <div
              className={cn(
                "flex min-h-12 flex-wrap items-center justify-between gap-x-3 gap-y-0.5 border-b border-line py-2 last:border-b-0",
                row.key === "closing" && "mt-1 border-t border-b-0 border-line-strong pt-3",
              )}
              key={row.key}
            >
              <dt className={cn("flex items-center gap-2.5 text-paragraph-sm", row.key === "closing" ? "text-label-sm text-foreground" : "text-muted-foreground")}>
                <span aria-hidden={!row.sign || undefined} className="tabular grid size-6 place-content-center rounded-md text-label-sm text-soft-foreground ring-1 ring-line ring-inset">
                  {row.sign}
                </span>
                {row.label}
              </dt>
              <dd className={cn("tabular m-0 text-foreground", row.key === "closing" ? "text-title-h6" : "text-label-md")}>
                <MoneyValue currency={c} value={row.value} />
              </dd>
            </div>
          ))}
        </dl>
      </Widget>

      {policy ? <div className="col-span-12 grid md:col-span-6 xl:col-span-4 min-[120rem]:col-span-3">{policy}</div> : null}

      <Widget aria-labelledby="doctor-audit-periods-title" className="col-span-12 grid grid-cols-[minmax(0,1fr)_auto] content-start">
        <WidgetHead
          actions={<ExportIconButton filename={`doctor-finance-${data.period}.csv`} path={`/doctor/audit/finance/export.csv?${viewQuery}&kind=periods`} />}
          className="col-start-1 row-start-1 border-b-0"
          count={data.periods.length ? formatNumber(lang, data.periods.length) : undefined}
          icon="calendar-2-line"
          title={t("adtPeriodsCaption", "By period")}
          titleId="doctor-audit-periods-title"
        />
        <Divider className="col-span-full row-start-2" />
        <DataTable
          caption={t("adtPeriodsCaption", "By period")}
          className={cn(ALIGN_TABLE, "[&>[role=region]]:max-h-[26rem]")}
          columns={periodColumns}
          empty={
            <div className="col-span-full">
              <StateWidget bare icon="calendar-2-line" state="empty" title={t("adtNoActivity", "Nothing was recorded for you in this period.")} />
            </div>
          }
          rowKey={(p) => p.from}
          rows={data.periods.slice().reverse()}
          tableId="doctor-audit-periods"
        />
      </Widget>

      <Widget aria-labelledby="doctor-audit-ledger-title" className="col-span-12 grid grid-cols-[minmax(0,1fr)_auto] content-start" data-testid="audit-finance-ledger">
        <WidgetHead
          actions={<ExportIconButton filename="doctor-ledger.csv" path={`/doctor/audit/finance/export.csv?${viewQuery}&kind=ledger`} />}
          className="col-start-1 row-start-1 border-b-0"
          count={data.ledger.total ? copy.rows(data.ledger.total) : undefined}
          icon="file-list-3-line"
          title={t("earnLedger", "Ledger rows")}
          titleId="doctor-audit-ledger-title"
        />
        <Divider className="col-span-full row-start-2" />
        <LedgerTable className={ALIGN_TABLE} currency={c} rows={data.ledger.items} />
        {data.ledger.total_pages > 1 ? (
          <WidgetFoot className="col-span-full">
            <Pagination className="w-full" label={t("adtPages", "Pages")} onPageChange={(next) => setPaging({ view: viewQuery, page: next })} page={page} totalPages={data.ledger.total_pages} />
          </WidgetFoot>
        ) : null}
      </Widget>
    </div>,
  );
}

/** The rate in force, as a ring and the server's own percent, with the definitions one click away. */
function SharePolicy({ policy, day }: { policy: NonNullable<Finance["policy"]>; day: (value: string) => string }) {
  const { t, lang } = useLanguage();
  const copy = auditCopy[lang];
  /* The ring's arc only; the printed percent is the server's string. */
  const percent = Number.parseFloat(policy.rate_percent);
  return (
    <Widget aria-labelledby="doctor-audit-policy-title">
      <WidgetHead icon="percent-line" title={copy.policyTitle} titleId="doctor-audit-policy-title" />
      <div className="grid flex-1 content-start gap-4 px-4 py-4 sm:px-5">
        <div className="flex items-center gap-4">
          <ProgressCircle max={100} size={72} value={Number.isFinite(percent) ? percent : 0}>
            <span className="text-label-md">{policy.rate_percent}%</span>
          </ProgressCircle>
          <div className="grid min-w-0 gap-1">
            <p className="m-0 text-paragraph-sm text-foreground">{t("adtRateBanner", "Your share of every eligible subscription payment: {rate}%").replace("{rate}", policy.rate_percent)}</p>
            <p className="m-0 flex items-center gap-1.5 text-paragraph-xs text-soft-foreground">
              <RiIcon className="text-base" name="calendar-event-line" />
              {t("adtRateSince", "In force since {date}").replace("{date}", day(policy.effective_from))}
            </p>
          </div>
        </div>
        <details className="group/def rounded-[10px] ring-1 ring-line ring-inset">
          <summary className="flex min-h-10 cursor-pointer list-none items-center justify-between gap-2 rounded-[10px] px-3 text-label-sm text-muted-foreground hover:bg-weak hover:text-foreground [&::-webkit-details-marker]:hidden">
            <span className="flex items-center gap-2">
              <RiIcon className="text-lg text-soft-foreground" name="book-open-line" />
              {t("adtPolicyButton", "Policy & definitions")}
            </span>
            <RiIcon className="text-lg text-soft-foreground transition-transform duration-200 group-open/def:rotate-180" name="arrow-down-s-line" />
          </summary>
          <ul className="m-0 grid list-none gap-2.5 border-t border-line px-3 py-3 text-paragraph-xs text-muted-foreground">
            <li>{t("adtDefEarned", "Earned share: your share of each eligible payment, on the day the ledger recorded it.")}</li>
            <li>{t("adtDefReversed", "Reversed: refunds and chargebacks, shown as a positive amount. The original payment is never edited.")}</li>
            <li>{t("adtDefBalance", "Closing balance: opening balance + earned − reversed. Payouts are not recorded in the platform yet, so nothing is subtracted for them.")}</li>
            <li>{t("adtDefBroughtIn", "Brought in: the subscription revenue your share was calculated on.")}</li>
            <li>{t("adtDefNewPatients", "New patients: patients assigned to you in this period.")}</li>
            <li>{t("adtDefNotShown", "Pending or failed payments, renewals and payouts are not shown, because the platform does not record them yet.")}</li>
          </ul>
        </details>
      </div>
    </Widget>
  );
}
