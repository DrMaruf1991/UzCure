"use client";

/**
 * Doctor subscription rewards for the system administrator, on Admin analytics
 * (USER-ADDENDUM 2026-09-17 ADD-EARN-001).
 *
 * Three read-only sources, all require_admin:
 *   GET /api/billing-rules/current  — the commission rule in force now;
 *   GET /api/billing-rules/history  — every rule that has applied (rules are
 *                                     never edited, only succeeded);
 *   GET /api/admin/rewards/ledger   — every attribution row.
 * The rate is printed as the decimal the rule stores ("0.33"), not converted to
 * a percentage, and amounts are the ledger's decimal strings with its currency:
 * this screen reports the ledger, it does not recompute it (DATA-005). No
 * control here changes a rule; scheduling a change is a separate, audited
 * decision (POST /billing-rules/schedule-change) that is not offered.
 * Patient identifiers are not shown — the ledger row's patient_id is omitted.
 *
 * LAYOUT (workbench grammar). The rule in force (main) and the rules that
 * applied before it (side) share one row and one height; the ledger is a list
 * card under them, 25 rows a page of the first 100 the request asks for,
 * newest first as the service orders them.
 */

import { useEffect, useState, type ReactNode } from "react";

import { apiFetch } from "@/lib/api";
import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { cn } from "@/lib/utils";
import { money } from "@/components/doctor-earnings-section";
import { ListFooter, RangeText, TD, TH, WorkGrid } from "@/components/admin-ui-parts";
import { Badge } from "@/components/uz/primitives";
import { EmptyState, ErrorState, LoadingState } from "@/components/uz/states";
import { Alert } from "@/components/uz/ui/alert";
import { Pagination } from "@/components/uz/ui/pagination";
import { Table, TableFrame, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbFacts, WbHeader, WbList } from "@/components/uz/workbench";

type Rule = {
  id: number;
  rate?: string | null;
  currency?: string | null;
  calculation_basis?: string | null;
  eligible_plan_types?: string[] | null;
  excluded_plan_types?: string[] | null;
  effective_from?: string | null;
  effective_to?: string | null;
};
type LedgerItem = {
  id: number;
  clinic_id?: number | null;
  doctor_id?: number | null;
  subscription_reference?: string | null;
  plan_type?: string | null;
  event_type?: string | null;
  gross_subscription_amount?: string | null;
  net_eligible_subscription_revenue?: string | null;
  currency?: string | null;
  calculated_reward_amount?: string | null;
  eligibility_status?: string | null;
  payout_status?: string | null;
  compliance_status?: string | null;
  created_at?: string | null;
};
type Loaded = { current: Rule | null; history: Rule[]; ledgerTotal: number; ledger: LedgerItem[] };
type Tone = "neutral" | "brand" | "success" | "warning" | "danger" | "violet";

const dash = "—";
const LEDGER_PAGE = 25;
/* Status words keep the ledger's own vocabulary; the tone only makes a column
   scannable. An unknown status is neutral, never guessed. */
const ELIGIBILITY_TONE: Record<string, Tone> = { eligible: "success", excluded: "neutral", ineligible: "warning", adjustment: "violet" };
const PAYOUT_TONE: Record<string, Tone> = { paid: "success", payable: "brand", earned: "violet", pending: "neutral", reversed: "danger" };

export function AdminRewardsSection() {
  const { t, lang } = useLanguage();
  const [state, setState] = useState<"loading" | "forbidden" | "error" | "ready">("loading");
  const [data, setData] = useState<Loaded | null>(null);
  const [nonce, setNonce] = useState(0);
  const [page, setPage] = useState(1);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const responses = await Promise.all([
          apiFetch("/billing-rules/current"),
          apiFetch("/billing-rules/history"),
          apiFetch("/admin/rewards/ledger?limit=100"),
        ]);
        if (!active) return;
        if (responses.some((r) => r.status === 401 || r.status === 403)) { setState("forbidden"); return; }
        if (responses.some((r) => !r.ok)) throw new Error("rewards");
        const [current, history, ledger] = (await Promise.all(responses.map((r) => r.json()))) as [
          { rule?: Rule | null },
          { rules?: Rule[] },
          { total?: number; items?: LedgerItem[] },
        ];
        if (!active) return;
        setData({
          current: current.rule ?? null,
          history: Array.isArray(history.rules) ? history.rules : [],
          ledgerTotal: typeof ledger.total === "number" ? ledger.total : 0,
          ledger: Array.isArray(ledger.items) ? ledger.items : [],
        });
        setPage(1);
        setState("ready");
      } catch {
        if (active) setState("error");
      }
    })();
    return () => { active = false; };
  }, [nonce]);

  const label = (prefix: string, value: string | null | undefined) => {
    if (!value) return dash;
    const fallback = value.replaceAll("_", " ");
    return t(`${prefix}${value}`, fallback.charAt(0).toUpperCase() + fallback.slice(1));
  };
  const status = (prefix: string, tones: Record<string, Tone>, value: string | null | undefined) =>
    value ? <Badge dot tone={tones[value] ?? "neutral"}>{label(prefix, value)}</Badge> : dash;
  const plans = (values: string[] | null | undefined) => (values && values.length ? values.map((v) => v.replaceAll("_", " ")).join(", ") : dash);

  const title = t("admRewTitle", "Doctor subscription rewards");
  const intro = t("admRewIntro", "The commission rule that decides a doctor's share of patient subscriptions, and every attribution the ledger has recorded. Values are shown exactly as stored; nothing is recalculated here.");
  const inForce = t("admRewOpenEnded", "Still in force");

  /* A state the whole section is in (loading, no access, failed) is said once,
     in the section's own card. */
  const single = (body: ReactNode) => (
    <WbCard aria-labelledby="admin-rewards-title" className="mt-section" data-testid="admin-rewards">
      <WbHeader description={intro} title={title} titleId="admin-rewards-title" />
      {body}
    </WbCard>
  );
  if (state === "loading") return single(<div className="py-2"><LoadingState label={t("earnLoading", "Loading earnings…")} localized rows={2} inline /></div>);
  if (state === "forbidden") return single(<WbBody><Alert role="note" status="warning">{t("sharedStateForbiddenDescription", "Your account does not have access here. No clinical data was displayed.")}</Alert></WbBody>);
  if (state === "error" || !data) return single(<ErrorState body={t("earnError", "Earnings could not be loaded. Nothing was calculated or substituted.")} inline onRetry={() => { setState("loading"); setNonce((v) => v + 1); }} />);

  const pages = Math.max(1, Math.ceil(data.ledger.length / LEDGER_PAGE));
  const current = Math.min(page, pages);
  const first = (current - 1) * LEDGER_PAGE;
  const shown = data.ledger.slice(first, current * LEDGER_PAGE);
  const rule = data.current;

  return (
    <section aria-labelledby="admin-rewards-title" className="mt-section grid min-w-0 gap-section" data-testid="admin-rewards">
      <WorkGrid>
        {/* The section is the region named by this title; the card is not a second one. */}
        <WbCard>
          <WbHeader title={title} titleId="admin-rewards-title" />
          <WbBody className="grid content-start gap-4">
            {/* In the body, not under the title: the header keeps the 56px of
                the rule history beside it, so the two hairlines are one line. */}
            <p className="text-paragraph-sm text-muted-foreground">{intro}</p>
            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-4">
              <h3 className="text-label-sm text-foreground" id="adm-rule-current">{t("admRewRuleCurrent", "Rule in force")}</h3>
              {rule ? <Badge dot tone="success">{inForce}</Badge> : null}
            </div>
            {rule ? (
              <WbFacts
                columns={3}
                items={[
                  { key: "rate", label: t("admRewRate", "Rate (share of the calculation basis)"), value: <span className="text-label-lg text-foreground tabular-nums" data-testid="rule-rate">{rule.rate ?? dash}</span> },
                  { key: "basis", label: t("earnColBasis", "Calculation basis"), value: label("earnBasis_", rule.calculation_basis) },
                  { key: "currency", label: t("admRewCurrency", "Currency"), value: rule.currency || dash },
                  { key: "from", label: t("admRewEffectiveFrom", "In force from"), value: when(rule.effective_from, lang) },
                  { key: "eligible", label: t("admRewEligiblePlans", "Eligible plans"), value: plans(rule.eligible_plan_types) },
                  { key: "excluded", label: t("admRewExcludedPlans", "Excluded plans"), value: plans(rule.excluded_plan_types) },
                ]}
              />
            ) : (
              <Alert role="note" status="information">{t("admRewNoRule", "No commission rule is in force. The platform does not assume a rate when none is set.")}</Alert>
            )}
          </WbBody>
        </WbCard>

        <WbCard aria-labelledby="adm-rule-history">
          <WbHeader meta={data.history.length ? formatNumber(lang, data.history.length) : null} title={t("admRewRuleHistory", "Rule history")} titleId="adm-rule-history" />
          <WbBody flush>
            {data.history.length ? (
              <WbList>
                {data.history.map((item) => (
                  <li className="grid min-h-12 gap-1 px-panel py-3" data-rule-id={item.id} key={item.id}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <span className="text-label-sm text-foreground tabular-nums">
                        {when(item.effective_from, lang)}
                        {item.effective_to ? ` – ${when(item.effective_to, lang)}` : ""}
                      </span>
                      {item.effective_to ? null : <Badge tone="success">{inForce}</Badge>}
                    </div>
                    <p className="text-paragraph-xs text-muted-foreground">
                      {t("earnColRate", "Rate")} <span className="text-foreground tabular-nums">{item.rate ?? dash}</span> · {label("earnBasis_", item.calculation_basis)}
                    </p>
                    <p className="text-paragraph-xs text-muted-foreground">
                      {t("admRewEligiblePlans", "Eligible plans")}: {plans(item.eligible_plan_types)}
                    </p>
                  </li>
                ))}
              </WbList>
            ) : (
              <EmptyState size="compact" title={t("admRewNoHistory", "No commission rule has ever been recorded.")} />
            )}
          </WbBody>
        </WbCard>
      </WorkGrid>

      <WbCard aria-labelledby="adm-rew-ledger">
        <WbHeader
          meta={
            <>
              {t("earnColRows", "Ledger rows")}: <span className="text-foreground" data-testid="ledger-total">{data.ledgerTotal}</span>
            </>
          }
          title={t("admRewLedger", "Rewards ledger")}
          titleId="adm-rew-ledger"
        />
        {data.ledger.length ? (
          <>
            <WbBody flush>
              <TableFrame className="rounded-none border-0 shadow-none" label={t("admRewLedger", "Rewards ledger")}>
                <Table>
                  <thead>
                    <tr>
                      <Th className={TH}>{t("earnColDate", "Date")}</Th>
                      <Th className={TH}>{t("admRewDoctor", "Doctor")}</Th>
                      <Th className={TH}>{t("earnColReference", "Subscription reference")}</Th>
                      <Th align="end" className={cn(TH, "whitespace-normal")}>{t("earnColGross", "Gross subscription")}</Th>
                      <Th align="end" className={cn(TH, "whitespace-normal")}>{t("earnColNetEligible", "Net eligible revenue")}</Th>
                      <Th align="end" className={cn(TH, "whitespace-normal")}>{t("admRewDoctorShare", "Doctor share")}</Th>
                      <Th className={TH}>{t("earnColEligibility", "Eligibility")}</Th>
                      <Th className={TH}>{t("earnColPayout", "Payout")}</Th>
                    </tr>
                  </thead>
                  <tbody>
                    {/* The doctor's cell names the clinic under the doctor and the
                        reference names the event under it, so eight columns carry
                        what ten did and the ledger fits the card at 1440px. */}
                    {shown.map((row) => (
                      <Tr data-ledger-id={row.id} key={row.id}>
                        <Td className={`${TD} whitespace-nowrap tabular-nums`}>{when(row.created_at, lang)}</Td>
                        <Td className={`${TD} whitespace-nowrap`}>
                          <span className="flex flex-col gap-0.5">
                            <span className="text-foreground tabular-nums">{row.doctor_id != null ? `#${row.doctor_id}` : dash}</span>
                            <span className="text-paragraph-xs text-muted-foreground tabular-nums">{t("adAuditColClinic", "Clinic")} {row.clinic_id != null ? `#${row.clinic_id}` : dash}</span>
                          </span>
                        </Td>
                        <Td className={`${TD} whitespace-nowrap`}>
                          <span className="flex flex-col gap-0.5">
                            <span className="font-mono text-xs text-foreground">{row.subscription_reference || dash}</span>
                            <span className="text-paragraph-xs text-muted-foreground">{label("earnEvent_", row.event_type)}</span>
                          </span>
                        </Td>
                        <Td align="end" className={`${TD} whitespace-nowrap`}>{money(row.gross_subscription_amount, row.currency)}</Td>
                        <Td align="end" className={`${TD} whitespace-nowrap`}>{money(row.net_eligible_subscription_revenue, row.currency)}</Td>
                        <Td align="end" className={`${TD} font-medium whitespace-nowrap`}>{money(row.calculated_reward_amount, row.currency)}</Td>
                        <Td className={TD}>{status("earnEligibility_", ELIGIBILITY_TONE, row.eligibility_status)}</Td>
                        <Td className={TD}>{status("earnBucket_", PAYOUT_TONE, row.payout_status)}</Td>
                      </Tr>
                    ))}
                  </tbody>
                </Table>
              </TableFrame>
            </WbBody>
            <ListFooter
              note={data.ledgerTotal > data.ledger.length ? (
                <>
                  {t("opsShowingFirst", "Showing the first 100 records. Narrow the view or contact the administrator for the complete list.")}{" "}
                  <span className="tabular-nums">({formatNumber(lang, data.ledger.length)} / {formatNumber(lang, data.ledgerTotal)})</span>
                </>
              ) : null}
              pager={<Pagination label={t("admRewLedger", "Rewards ledger")} onPageChange={setPage} page={current} totalPages={pages} />}
            >
              <RangeText from={first + 1} to={first + shown.length} total={data.ledger.length} />
            </ListFooter>
          </>
        ) : (
          <WbBody flush>
            <EmptyState size="inline" title={t("admRewNoLedger", "No subscription has been attributed to any doctor yet.")} />
          </WbBody>
        )}
      </WbCard>
    </section>
  );
}

function when(value: unknown, lang: LanguageCode): string {
  if (typeof value !== "string") return dash;
  return formatDateTime(lang, value, { day: "numeric", month: "short", year: "numeric" }) || dash;
}
