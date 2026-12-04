"use client";

/**
 * A doctor's attributable subscription earnings, inside the doctor's Audit
 * section (USER-ADDENDUM 2026-09-17 ADD-EARN-001: no new page, no sidebar item).
 *
 * SOURCE AND AUTHORITY. Everything here is GET /api/doctor/rewards/audit
 * (app/api/endpoints/doctor/rewards.py → doctor_rewards_service.aggregate_doctor_audit),
 * scoped by the server to the calling verified doctor and their current clinic.
 * Money values arrive as decimal strings and are printed exactly as sent, with
 * the currency the server names. Nothing is added, multiplied, rounded or
 * re-signed in the browser (FINAL ledger DATA-005: a frontend 33% calculation is
 * not billing authority). The five buckets are the backend's own summary, which
 * it guarantees sums to `total_attributed`; this screen does not re-check that
 * by arithmetic, it shows both.
 *
 * Before this section no screen read the endpoint (F14), so a doctor could not
 * see any of it.
 */

import { useEffect, useMemo, useState, type ReactNode } from "react";

import { apiFetch } from "@/lib/api";
import { auditCopy } from "@/lib/audit-copy";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { kitCopy } from "@/lib/kit-copy";
import { cn } from "@/lib/utils";

import { MoneyValue } from "./doctor-audit-shared";
import { KeyIcon, RiIcon, StatusBadge, Tag } from "./uz/align";
import { ALIGN_PLAIN_TABLE, StatStrip, StatStripSkeleton, StateWidget, Widget, WidgetFoot, WidgetHead, WidgetSkeleton } from "./uz/audit/widgets";
import { Absent, Avatar, Button } from "./uz/primitives";
import { DataTable } from "./uz/table/data-table";
import { dateSortValue, moneySortValue, type ColumnSpec } from "./uz/table/column-spec";
import { Table, Td, Th, Tr } from "./uz/ui/table";

type Money = string | null | undefined;
type Bucket = { amount?: Money; count?: number | null };
type HistoryRow = {
  ledger_id: number;
  amount?: Money;
  currency?: string | null;
  state?: string | null;
  reference?: string | null;
  occurred_at?: string | null;
  reward_rate?: string | null;
  calculation_basis?: string | null;
};
export type LedgerRow = {
  recorded_at?: string | null;
  patient?: { id: number; name: string | null } | null;
  id: number;
  event_type?: string | null;
  plan_type?: string | null;
  period_start?: string | null;
  period_end?: string | null;
  gross_subscription_amount?: Money;
  net_eligible_subscription_revenue?: Money;
  allocated_patient_revenue?: Money;
  currency?: string | null;
  reward_rate?: string | null;
  calculated_reward_amount?: Money;
  eligibility_status?: string | null;
  compliance_status?: string | null;
  payout_status?: string | null;
  excluded_reason?: string | null;
  calculation_basis?: string | null;
  updated_at?: string | null;
};
export type DoctorRewardsAudit = {
  audit_status?: string | null;
  currency?: string | null;
  total_attributed?: Money;
  eligible_subscription_contribution?: Money;
  estimated_payout?: Money;
  active_assigned_subscriptions?: number | null;
  excluded_rows?: number | null;
  last_calculated?: string | null;
  reversed_sign_convention?: string | null;
  buckets?: Partial<Record<(typeof BUCKETS)[number], Bucket>> | null;
  reconciliation?: { status?: string | null; unresolved_compliance_rows?: number | null; stalled_pending_rows?: number | null; rows_needing_action?: number | null } | null;
  payment_history?: HistoryRow[] | null;
  ledger_rows?: LedgerRow[] | null;
};

type ViewState = "loading" | "unavailable" | "error" | "ready";
const BUCKETS = ["pending", "earned", "payable", "paid", "reversed"] as const;
/* The colour a payout state wears in the bar and beside its row. */
const BUCKET_TONE: Record<(typeof BUCKETS)[number], string> = {
  pending: "bg-warning-solid",
  earned: "bg-brand-solid",
  payable: "bg-success-solid",
  paid: "bg-soft-foreground",
  reversed: "bg-danger-solid",
};
const dash = "—";
export type Translate = (key: string, fallback: string) => string;

/** A decimal string and its currency, exactly as the server sent them. */
export function money(value: Money, currency: string | null | undefined): string {
  if (value === null || value === undefined || value === "") return dash;
  return currency ? `${value} ${currency}` : String(value);
}

/** A backend status word through the corpus; an unknown one is de-snaked, not invented. */
export function enumLabel(t: Translate, prefix: string, value: string | null | undefined): string {
  if (!value) return dash;
  const fallback = value.replaceAll("_", " ");
  return t(`${prefix}${value}`, fallback.charAt(0).toUpperCase() + fallback.slice(1));
}

export function DoctorEarningsSection() {
  const { t, lang } = useLanguage();
  const copy = auditCopy[lang];
  const [state, setState] = useState<ViewState>("loading");
  const [data, setData] = useState<DoctorRewardsAudit | null>(null);
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    (async () => {
      const response = await apiFetch("/doctor/rewards/audit", { signal: controller.signal });
      /* 403: the endpoint serves verified doctors only (require_verified_doctor).
         That is a fact about access, not an empty ledger, and is said as such. */
      if (response.status === 401 || response.status === 403) {
        setState("unavailable");
        return;
      }
      if (!response.ok) throw new Error(String(response.status));
      const payload = (await response.json()) as DoctorRewardsAudit;
      setData(payload);
      setState("ready");
    })().catch(() => {
      // Only this effect's own cleanup is silent; a timeout is a failure.
      if (controller.signal.aborted) return;
      setState("error");
    });
    return () => controller.abort();
  }, [nonce]);

  /* The section is a region of the Audit page: its title row, then widgets on
     the page's 12-column grid. A state that is not the ledger (loading, no
     access, failed, nothing attributed) is one designed surface saying so. */
  const region = (body: ReactNode) => (
    <section aria-labelledby="doctor-earnings-title" className="grid min-w-0 gap-4 pt-2" data-testid="doctor-earnings">
      <div className="flex min-w-0 items-start gap-3">
        <KeyIcon name="hand-coin-line" tone="primary" />
        <div className="grid min-w-0 gap-0.5">
          <h2 className="text-label-lg! text-foreground" id="doctor-earnings-title">
            {t("earnTitle", "Subscription earnings")}
          </h2>
          <p className="m-0 max-w-[80ch] text-paragraph-sm text-muted-foreground">
            {t("earnIntro", "Your attributable share of patient subscriptions in this clinic, as recorded in the platform ledger. Amounts are shown exactly as the ledger holds them.")}
          </p>
        </div>
      </div>
      {body}
    </section>
  );

  if (state === "loading")
    return region(
      <div aria-busy="true" className="grid min-w-0 grid-cols-12 gap-section" role="status">
        <span className="sr-only">{t("earnLoading", "Loading earnings…")}</span>
        <div className="col-span-12">
          <StatStripSkeleton count={6} layout="six" />
        </div>
        <WidgetSkeleton className="col-span-12 xl:col-span-8" rows={5} />
        <WidgetSkeleton className="col-span-12 xl:col-span-4" rows={2} />
      </div>,
    );
  if (state === "unavailable")
    return region(
      <StateWidget
        icon="shield-keyhole-line"
        role="status"
        state="unavailable"
        title={t("earnUnavailable", "Earnings are shown to verified doctors with an active clinic membership.")}
        tone="primary"
      />,
    );
  if (state === "error" || !data) {
    return region(
      <StateWidget
        action={
          <Button
            onClick={() => {
              setState("loading");
              setNonce((v) => v + 1);
            }}
            variant="secondary"
          >
            <RiIcon className="text-lg" name="refresh-line" />
            {t("sharedStateRetry", "Try again")}
          </Button>
        }
        icon="wifi-off-line"
        role="alert"
        state="error"
        title={t("earnError", "Earnings could not be loaded. Nothing was calculated or substituted.")}
        tone="danger"
      />,
    );
  }

  const currency = data.currency ?? null;

  if (data.audit_status === "no_data") {
    return region(<StateWidget description={copy.earningsEmptyBody} icon="wallet-3-line" state="empty" title={t("earnNoData", "No subscription has been attributed to you in this clinic yet, so there are no earnings to show.")} />);
  }

  const history = Array.isArray(data.payment_history) ? data.payment_history : [];
  const reconciliation = data.reconciliation ?? null;
  const absent = <Absent label={kitCopy[lang].noFigure} />;
  const valueOrAbsent = (value: number | null | undefined) => (typeof value === "number" ? value : absent);
  /* Bar widths only: each bucket's printed amount is the ledger's own string. */
  const bucketScale = BUCKETS.map((bucket) => {
    const parsed = Number.parseFloat(data.buckets?.[bucket]?.amount ?? "");
    return Number.isFinite(parsed) && parsed > 0 ? parsed : 0;
  });
  const bucketSum = bucketScale.reduce((total, value) => total + value, 0);
  const reconBadge =
    reconciliation?.status === "clean"
      ? { status: "success" as const, icon: "checkbox-circle-fill" }
      : reconciliation?.status === "action_required"
        ? { status: "warning" as const, icon: "error-warning-fill" }
        : { status: "neutral" as const, icon: undefined };

  return region(
    <div className="grid min-w-0 grid-cols-12 gap-section">
      <StatStrip
        className="col-span-12"
        items={[
          { key: "total", icon: "hand-coin-line", tone: "primary", label: t("earnTotalAttributed", "Total attributed"), value: <MoneyValue currency={currency} value={data.total_attributed} />, money: true, caption: copy.capAttributed },
          { key: "eligible", icon: "funds-line", label: t("earnEligibleContribution", "Eligible subscription contribution"), value: <MoneyValue currency={currency} value={data.eligible_subscription_contribution} />, money: true, caption: copy.capEligible },
          { key: "payout", icon: "safe-2-line", label: t("earnEstimatedPayout", "Estimated payout"), value: <MoneyValue currency={currency} value={data.estimated_payout} />, money: true, caption: copy.capPayout },
          { key: "subscriptions", icon: "user-follow-line", label: t("earnActiveSubscriptions", "Attributed subscriptions"), value: valueOrAbsent(data.active_assigned_subscriptions), caption: copy.capSubscriptions },
          { key: "excluded", icon: "indeterminate-circle-line", label: t("earnExcludedRows", "Excluded ledger rows"), value: valueOrAbsent(data.excluded_rows), caption: copy.capExcluded },
          { key: "calculated", icon: "time-line", label: t("earnLastCalculated", "Last calculated"), value: <span className="text-label-lg">{when(data.last_calculated, lang)}</span>, caption: copy.capCalculated },
        ]}
        label={t("earnSummary", "Earnings summary")}
        layout="six"
      />

      <Widget aria-labelledby="earn-buckets" className="col-span-12 xl:col-span-8 min-[120rem]:col-span-5">
        <WidgetHead icon="exchange-funds-line" level={3} title={t("earnBuckets", "Payout states")} titleId="earn-buckets" />
        {bucketSum ? (
          <div aria-hidden="true" className="px-4 pt-5 sm:px-5">
            <div className="flex h-2 gap-1">
              {BUCKETS.map((bucket, index) =>
                bucketScale[index] ? <span className={cn("h-full rounded-full", BUCKET_TONE[bucket])} key={bucket} style={{ width: `${(bucketScale[index] / bucketSum) * 100}%` }} /> : null,
              )}
            </div>
          </div>
        ) : null}
        <div className={cn("px-4 pb-2 sm:px-5", bucketSum ? "pt-4" : "pt-3")}>
          <Table caption={t("earnBuckets", "Payout states")} className={ALIGN_PLAIN_TABLE}>
            <thead>
              <tr>
                <Th className="pl-3!">{t("earnColState", "State")}</Th>
                <Th align="end">{t("earnColAmount", "Amount")}</Th>
                <Th align="end" className="pr-3!">{t("earnColRows", "Ledger rows")}</Th>
              </tr>
            </thead>
            <tbody>
              {BUCKETS.map((bucket) => (
                <Tr data-bucket={bucket} key={bucket}>
                  <Td className="pl-3! text-paragraph-sm">
                    <span className="flex items-center gap-2.5">
                      <span aria-hidden="true" className={cn("size-2 shrink-0 rounded-full", BUCKET_TONE[bucket])} />
                      {enumLabel(t, "earnBucket_", bucket)}
                    </span>
                  </Td>
                  <Td align="end" className="text-label-sm whitespace-nowrap">{money(data.buckets?.[bucket]?.amount, currency)}</Td>
                  <Td align="end" className="pr-3! text-paragraph-sm text-muted-foreground">{data.buckets?.[bucket]?.count ?? dash}</Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        </div>
        {data.reversed_sign_convention ? (
          <WidgetFoot>
            <p className="m-0 flex items-start gap-1.5 text-paragraph-xs text-soft-foreground" role="note">
              <RiIcon className="mt-px text-base" name="information-line" />
              {t("earnReversedNote", "Reversed amounts are shown as positive amounts; the ledger stores them as negative.")}
            </p>
          </WidgetFoot>
        ) : null}
      </Widget>

      <Widget aria-labelledby="earn-reconciliation" className="col-span-12 xl:col-span-4 min-[120rem]:col-span-5">
        <WidgetHead
          actions={reconciliation?.status ? <StatusBadge icon={reconBadge.icon} status={reconBadge.status}>{enumLabel(t, "earnRecon_", reconciliation.status)}</StatusBadge> : null}
          icon="scales-3-line"
          level={3}
          title={t("earnReconciliation", "Reconciliation")}
          titleId="earn-reconciliation"
        />
        <dl className="m-0 grid flex-1 content-start px-4 py-2 sm:px-5">
          {[
            /* The state itself is the badge in the header. */
            !reconciliation?.status && { key: "state", icon: "question-line", label: t("earnColState", "State"), value: dash },
            { key: "compliance", icon: "file-shield-2-line", label: t("earnUnresolvedCompliance", "Rows with an open compliance check"), value: reconciliation?.unresolved_compliance_rows ?? dash },
            { key: "stalled", icon: "time-line", label: t("earnStalledPending", "Pending rows past their period"), value: reconciliation?.stalled_pending_rows ?? dash },
            { key: "action", icon: "error-warning-line", label: copy.rowsNeedingAction, value: reconciliation?.rows_needing_action ?? dash },
          ]
            .filter((row): row is { key: string; icon: string; label: string; value: string | number } => Boolean(row))
            .map((row) => (
              <div className="flex min-h-14 items-center justify-between gap-3 border-b border-line py-2 last:border-b-0" key={row.key}>
                <dt className="flex min-w-0 items-center gap-2.5 text-paragraph-sm text-muted-foreground">
                  <RiIcon className="text-lg text-soft-foreground" name={row.icon} />
                  {row.label}
                </dt>
                <dd className="tabular m-0 text-label-md text-foreground">{row.value}</dd>
              </div>
            ))}
        </dl>
      </Widget>

      <Widget aria-labelledby="earn-history" className="col-span-12 min-[120rem]:col-span-7 min-[120rem]:col-start-6 min-[120rem]:row-span-2 min-[120rem]:row-start-2">
        <WidgetHead count={history.length || undefined} icon="receipt-line" level={3} title={t("earnPaymentHistory", "Payment history")} titleId="earn-history" />
        {history.length ? (
          <div className="px-4 pt-3 pb-2 sm:px-5">
            <Table caption={t("earnPaymentHistory", "Payment history")} className={ALIGN_PLAIN_TABLE}>
              <thead>
                <tr>
                  <Th className="pl-3!">{t("earnColDate", "Date")}</Th>
                  <Th>{t("earnColState", "State")}</Th>
                  <Th align="end">{t("earnColAmount", "Amount")}</Th>
                  <Th>{t("earnColReference", "Subscription reference")}</Th>
                  <Th align="end">{t("earnColRate", "Rate")}</Th>
                  <Th className="pr-3!">{t("earnColBasis", "Calculation basis")}</Th>
                </tr>
              </thead>
              <tbody>
                {history.map((row) => (
                  <Tr key={row.ledger_id}>
                    <Td className="tabular pl-3! text-paragraph-sm whitespace-nowrap text-muted-foreground">{when(row.occurred_at, lang)}</Td>
                    <Td className="text-paragraph-sm">
                      {row.state ? <StatusBadge {...payoutBadge(row.state)} className="whitespace-nowrap">{enumLabel(t, "earnBucket_", row.state)}</StatusBadge> : dash}
                    </Td>
                    <Td align="end" className="text-label-sm whitespace-nowrap">{money(row.amount, row.currency ?? currency)}</Td>
                    <Td>{row.reference ? <Tag className="font-mono">{row.reference}</Tag> : dash}</Td>
                    <Td align="end" className="text-paragraph-sm">{row.reward_rate || dash}</Td>
                    <Td className="pr-3! text-paragraph-sm whitespace-nowrap text-muted-foreground">{enumLabel(t, "earnBasis_", row.calculation_basis)}</Td>
                  </Tr>
                ))}
              </tbody>
            </Table>
          </div>
        ) : (
          <StateWidget bare className="flex-1 py-10" icon="receipt-line" state="empty" title={t("earnNoPayments", "No payment or reversal has been recorded yet.")} titleLevel={3} />
        )}
      </Widget>
    </div>,
  );
}

/** The stroke badge a payout state wears: the colour on its icon, the word neutral. */
function payoutBadge(state: string | null | undefined): { status: "neutral" | "success" | "warning" | "danger" | "information"; icon?: string } {
  if (state === "reversed") return { status: "danger", icon: "arrow-go-back-line" };
  if (state === "paid" || state === "payable") return { status: "success", icon: "checkbox-circle-fill" };
  if (state === "pending") return { status: "warning", icon: "time-fill" };
  if (state) return { status: "information", icon: "hand-coin-line" };
  return { status: "neutral" };
}

/**
 * The attribution ledger, on the declared column contract (uz/table/column-spec).
 *
 * WHAT CHANGED AND WHY IT IS NOT COSMETIC. This table shipped with ten columns,
 * no sort of any kind, and money rendered by `money()` as "1000.00 UZS". A
 * doctor asking "which entry paid me the most" had to read every row. The
 * obvious fix — sorting the cells — is the trap: sorted as text, "1000.00 UZS"
 * comes BELOW "999.00 UZS", and "2026-01-09" below "2025-12-31" is only right by
 * accident of ISO. So every column here declares a `sortValue` that returns the
 * RAW value — a number for money, an epoch for the date — while `format` keeps
 * printing the server's own decimal string unchanged. Nothing about the money is
 * recalculated, re-rounded or re-signed in the browser; the ledger remains the
 * only authority (FINAL ledger DATA-005).
 *
 * Ten columns do not fit a 1180px laptop. They are not collapsed into a card
 * list — a clinician reading exact amounts needs the column structure — so each
 * one declares a priority and whether it may be hidden, and the region scrolls
 * horizontally with a keyboard-reachable container.
 *
 * It no longer uses `.doctor-priority-table` / `.doctor-table-wrap`, the class
 * pair declared in globals.css on the legacy light-only palette and restated in
 * uzcure-theme.css to survive dark mode. No rule was added anywhere to replace
 * them: the renderer is built from utilities on the themed tokens, so this
 * conversion removes a dependant from the duplicated pair without adding a third.
 */
export function LedgerTable({ rows, currency, className }: { rows: LedgerRow[]; currency: string | null; /** On the DataTable wrapper (e.g. set flush in a card). */ className?: string }) {
  const { t } = useLanguage();

  const columns = useMemo<ColumnSpec<LedgerRow>[]>(
    () => [
      {
        id: "updated-at",
        labelKey: "earnColDate",
        labelFallback: "Date",
        sourceField: "doctor/audit/finance → ledger.items[].recorded_at",
        type: "date",
        sortValue: (row) => dateSortValue(row.recorded_at ?? row.updated_at),
        format: (row, ctx) => when(row.recorded_at ?? row.updated_at, ctx.lang),
        unit: null,
        align: "start",
        width: "10rem",
        priority: 1,
        hideable: false,
        importance: "identifying",
      },
      {
        id: "patient",
        labelKey: "adtColPatient",
        labelFallback: "Patient",
        sourceField: "doctor/audit/finance → ledger.items[].patient",
        type: "text",
        sortValue: (row) => row.patient?.name ?? null,
        format: (row) => {
          const name = row.patient?.name || (row.patient ? `#${row.patient.id}` : null);
          if (!name) return dash;
          return (
            <span className="flex min-w-0 items-center gap-2.5">
              <Avatar className="size-8 text-[0.6875rem]" name={name} />
              <span className="min-w-0 truncate" translate="no">{name}</span>
            </span>
          );
        },
        unit: null,
        align: "start",
        width: "12rem",
        priority: 1,
        hideable: false,
        importance: "identifying",
      },
      {
        id: "event-type",
        labelKey: "earnColEvent",
        labelFallback: "Event",
        sourceField: "doctor/audit/finance → ledger.items[].event_type",
        type: "enum",
        sortValue: (row) => row.event_type ?? null,
        format: (row, ctx) => enumLabel(ctx.t, "earnEvent_", row.event_type),
        unit: null,
        align: "start",
        width: "9rem",
        priority: 1,
        hideable: false,
        importance: "identifying",
      },
      {
        id: "plan-type",
        labelKey: "earnColPlan",
        labelFallback: "Plan",
        sourceField: "doctor/audit/finance → ledger.items[].plan_type",
        type: "text",
        sortValue: (row) => row.plan_type ?? null,
        format: (row) => (row.plan_type ? row.plan_type.replaceAll("_", " ") : dash),
        unit: null,
        align: "start",
        width: "8rem",
        priority: 3,
        hideable: true,
        importance: "contextual",
      },
      {
        id: "gross",
        labelKey: "earnColGross",
        labelFallback: "Gross subscription",
        sourceField: "doctor/audit/finance → ledger.items[].gross_subscription_amount",
        type: "money",
        sortValue: (row) => moneySortValue(row.gross_subscription_amount),
        format: (row) => money(row.gross_subscription_amount, row.currency ?? currency),
        unit: currency,
        align: "end",
        width: "11rem",
        priority: 3,
        hideable: true,
        importance: "operational",
      },
      {
        id: "net-eligible",
        labelKey: "earnColNetEligible",
        labelFallback: "Net eligible revenue",
        sourceField: "doctor/audit/finance → ledger.items[].net_eligible_subscription_revenue",
        type: "money",
        sortValue: (row) => moneySortValue(row.net_eligible_subscription_revenue),
        format: (row) => money(row.net_eligible_subscription_revenue, row.currency ?? currency),
        unit: currency,
        align: "end",
        width: "12rem",
        priority: 2,
        hideable: true,
        importance: "operational",
      },
      {
        id: "reward-rate",
        labelKey: "earnColRate",
        labelFallback: "Rate",
        sourceField: "doctor/audit/finance → ledger.items[].reward_rate",
        type: "ratio",
        sortValue: (row) => moneySortValue(row.reward_rate),
        format: (row) => row.reward_rate || dash,
        unit: null,
        align: "end",
        width: "6rem",
        priority: 2,
        hideable: true,
        importance: "operational",
      },
      {
        id: "reward-amount",
        labelKey: "earnColReward",
        labelFallback: "Your share",
        sourceField: "doctor/audit/finance → ledger.items[].calculated_reward_amount",
        type: "money",
        sortValue: (row) => moneySortValue(row.calculated_reward_amount),
        format: (row) => money(row.calculated_reward_amount, row.currency ?? currency),
        unit: currency,
        align: "end",
        width: "11rem",
        priority: 1,
        hideable: false,
        importance: "operational",
      },
      {
        id: "eligibility",
        labelKey: "earnColEligibility",
        labelFallback: "Eligibility",
        sourceField: "doctor/audit/finance → ledger.items[].eligibility_status + excluded_reason",
        type: "enum",
        sortValue: (row) => row.eligibility_status ?? null,
        format: (row, ctx) =>
          row.eligibility_status ? (
            <span className="grid justify-items-start gap-0.5">
              <StatusBadge
                className="whitespace-nowrap"
                icon={row.eligibility_status === "eligible" ? "checkbox-circle-fill" : row.eligibility_status === "excluded" ? "indeterminate-circle-fill" : undefined}
                status={row.eligibility_status === "eligible" ? "success" : row.eligibility_status === "excluded" ? "neutral" : "information"}
              >
                {enumLabel(ctx.t, "earnEligibility_", row.eligibility_status)}
              </StatusBadge>
              {row.excluded_reason ? <span className="text-paragraph-xs text-soft-foreground">{row.excluded_reason.replaceAll("_", " ")}</span> : null}
            </span>
          ) : (
            dash
          ),
        unit: null,
        align: "start",
        width: "10rem",
        priority: 1,
        hideable: false,
        importance: "operational",
      },
      {
        id: "payout-status",
        labelKey: "earnColPayout",
        labelFallback: "Payout",
        sourceField: "doctor/audit/finance → ledger.items[].payout_status",
        type: "enum",
        sortValue: (row) => row.payout_status ?? null,
        format: (row, ctx) => (row.payout_status ? <StatusBadge {...payoutBadge(row.payout_status)} className="whitespace-nowrap">{enumLabel(ctx.t, "earnBucket_", row.payout_status)}</StatusBadge> : dash),
        unit: null,
        align: "start",
        width: "9.5rem",
        priority: 2,
        hideable: true,
        importance: "operational",
      },
      {
        id: "compliance-status",
        labelKey: "earnColCompliance",
        labelFallback: "Compliance",
        sourceField: "doctor/audit/finance → ledger.items[].compliance_status",
        type: "enum",
        sortValue: (row) => row.compliance_status ?? null,
        format: (row, ctx) => enumLabel(ctx.t, "earnCompliance_", row.compliance_status),
        unit: null,
        align: "start",
        width: "9rem",
        priority: 2,
        hideable: true,
        importance: "operational",
      },
    ],
    [currency],
  );

  return (
    <DataTable
      caption={t("earnLedger", "Ledger rows")}
      className={className}
      columns={columns}
      empty={
        <div className="col-span-full">
          <StateWidget bare className="py-10" icon="file-list-3-line" state="empty" title={t("earnNoLedger", "No ledger rows.")} />
        </div>
      }
      rowKey={(row) => row.id}
      rows={rows}
      tableId="doctor-earnings-ledger"
    />
  );
}

function when(value: unknown, lang: LanguageCode): string {
  if (typeof value !== "string") return dash;
  return formatDateTime(lang, value, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" }) || dash;
}
