"use client";

import { auditCopy } from "@/lib/audit-copy";
import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { DoctorAuditClinical } from "./doctor-audit-clinical";
import { DoctorAuditFinance } from "./doctor-audit-finance";
import { DoctorEarningsSection } from "./doctor-earnings-section";
import { RiIcon } from "./uz/align";
import { useAuditState, useAuditUrl, usePeriod } from "./uz/audit/audit-state";
import { useCsvExport } from "./uz/audit/widgets";
import { Button } from "./uz/primitives";
import { SegmentedControl } from "./uz/ui/choice";
import { DatePicker } from "./uz/ui/date-picker";
import { DropdownItem, DropdownMenu } from "./uz/ui/menu";
import { Select } from "./uz/ui/select";
import { Tabs } from "./uz/ui/tabs";

const DAY = { day: "numeric", month: "short", year: "numeric" } as const;

/**
 * The route head's controls, on the right of the page title: the period every
 * figure is read over (7 / 30 / 90 days or Custom — the dates themselves open
 * beside the tabs), the finance grouping and currency when the finance tab
 * holds money, and the export for the open tab.
 */
export function DoctorAuditHeadActions() {
  const { t, lang } = useLanguage();
  const copy = auditCopy[lang];
  const { tab, rangeQuery } = useAuditUrl();
  const { preset, choose } = usePeriod();
  const { groupBy, setGroupBy, setCurrency, currency, finance } = useAuditState();
  const { save, busy } = useCsvExport();
  const money = tab === "finance" && finance && finance.currencies.length > 0;

  const view = new URLSearchParams(rangeQuery);
  view.set("period", groupBy);
  if (currency) view.set("currency", currency);
  const viewQuery = view.toString();

  const exportIcon = <RiIcon className={busy ? "animate-pulse text-lg" : "text-lg"} name="download-2-line" />;

  return (
    <>
      <SegmentedControl
        className="w-fit max-w-full"
        label={copy.periodLabel}
        onChange={choose}
        options={[
          { value: "7", label: copy.preset7 },
          { value: "30", label: copy.preset30 },
          { value: "90", label: copy.preset90 },
          { value: "custom", label: copy.presetCustom },
        ]}
        value={preset}
      />
      {money ? (
        <SegmentedControl
          className="w-fit"
          label={t("adtPeriodLabel", "Group by")}
          onChange={setGroupBy}
          options={[
            { value: "daily", label: t("adtDaily", "Daily") },
            { value: "weekly", label: t("adtWeekly", "Weekly") },
          ]}
          value={groupBy}
        />
      ) : null}
      {money && finance.currencies.length > 1 ? (
        <Select
          aria-label={t("adtCurrency", "Currency")}
          className="w-28"
          onValueChange={setCurrency}
          options={finance.currencies.map((code) => ({ value: code, label: code }))}
          value={finance.currency}
        />
      ) : null}
      {tab === "clinical" ? (
        <Button aria-busy={busy || undefined} onClick={() => save(`/doctor/audit/activity/export.csv?${rangeQuery}`, "doctor-activity.csv")} variant="secondary">
          {exportIcon}
          {copy.exportLabel}
        </Button>
      ) : money ? (
        <DropdownMenu
          trigger={
            <Button aria-busy={busy || undefined} variant="secondary">
              {exportIcon}
              {copy.exportLabel}
              <RiIcon className="-mr-1 text-lg text-soft-foreground" name="arrow-down-s-line" />
            </Button>
          }
        >
          <DropdownItem icon={<RiIcon className="text-lg text-soft-foreground" name="calendar-2-line" />} onClick={() => save(`/doctor/audit/finance/export.csv?${viewQuery}&kind=periods`, `doctor-finance-${groupBy}.csv`)}>
            {copy.exportPeriods}
          </DropdownItem>
          <DropdownItem icon={<RiIcon className="text-lg text-soft-foreground" name="file-list-3-line" />} onClick={() => save(`/doctor/audit/finance/export.csv?${viewQuery}&kind=ledger`, "doctor-ledger.csv")}>
            {copy.exportLedger}
          </DropdownItem>
        </DropdownMenu>
      ) : null}
    </>
  );
}

/** Beside the tabs: the range the server answered for, or the two date fields while Custom is open. */
function RangeLine() {
  const { t, lang } = useLanguage();
  const copy = auditCopy[lang];
  const { preset, from, to, update } = usePeriod();
  const { range } = useAuditState();
  if (preset === "custom") {
    return (
      <div className="flex min-w-0 flex-wrap items-center gap-2 pb-2 xl:pb-0">
        <DatePicker
          align="end"
          aria-label={t("adtFrom", "From")}
          className="w-[11.5rem]"
          max={to || undefined}
          onValueChange={(value) => update({ from: value })}
          placeholder={t("adtFrom", "From")}
          value={from}
        />
        <span aria-hidden="true" className="text-soft-foreground">
          –
        </span>
        <DatePicker
          align="end"
          aria-label={t("adtTo", "To")}
          className="w-[11.5rem]"
          min={from || undefined}
          onValueChange={(value) => update({ to: value })}
          placeholder={t("adtTo", "To")}
          value={to}
        />
      </div>
    );
  }
  if (!range) return <span aria-hidden="true" className="hidden h-10 xl:block" />;
  return (
    <p className="m-0 flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5 pb-2 text-paragraph-sm text-muted-foreground sm:pb-0">
      <RiIcon className="text-lg text-soft-foreground" name="calendar-line" />
      <span className="tabular text-label-sm text-foreground">
        {t("adtShowing", "Showing {from} – {to}").replace("{from}", formatDateTime(lang, range.from, DAY)).replace("{to}", formatDateTime(lang, range.to, DAY))}
      </span>
      {range.timezone ? <span className="text-soft-foreground">· {fill(copy.rangeZone, { tz: range.timezone })}</span> : null}
    </p>
  );
}

/**
 * The doctor's Audit: two tabs over one period. Tab and range live in the URL,
 * so a link, a reload and the back button all land where the doctor was. An
 * empty range means the server's default, the last 30 clinic days.
 * Spec: myrehab-backend docs/superpowers/specs/2026-09-23-doctor-audit-page-design.md
 */
export function DoctorAuditPage() {
  const { t } = useLanguage();
  const { tab, update, rangeQuery } = useAuditUrl();

  const labels = {
    clinical: t("adtTabClinical", "Clinical & operational"),
    finance: t("adtTabFinance", "Financial & enrollment"),
  };

  return (
    <div className="grid min-w-0 gap-section">
      <div className="flex min-w-0 flex-col-reverse gap-x-6 border-b border-line xl:flex-row xl:items-center xl:justify-between">
        <Tabs
          className="min-w-0 [&_[role=tablist]]:border-b-0"
          items={[
            { value: "clinical", label: labels.clinical, icon: <RiIcon className="text-xl text-soft-foreground group-data-active/tab:text-primary" name="stethoscope-line" /> },
            { value: "finance", label: labels.finance, icon: <RiIcon className="text-xl text-soft-foreground group-data-active/tab:text-primary" name="wallet-3-line" /> },
          ]}
          label={t("adtTabsLabel", "Audit category")}
          onValueChange={(key) => update({ tab: key === "finance" ? "finance" : "" })}
          value={tab}
        />
        <RangeLine />
      </div>
      <div aria-label={labels[tab]} className="grid min-w-0 gap-section" id="doctor-audit-panel" role="tabpanel">
        {tab === "finance" ? (
          <>
            <DoctorAuditFinance range={rangeQuery} />
            <DoctorEarningsSection />
          </>
        ) : (
          <DoctorAuditClinical range={rangeQuery} />
        )}
      </div>
    </div>
  );
}
