"use client";

/**
 * Completed visits, with what the nurse recorded at them (GET /nurse-visits/?status=completed).
 *
 * The recorded vitals used to be one English string — "BP 182/112 | HR 118 |
 * SpO2 89% | Temp 38.4 | Pain 7/10" — in a `.status` chip: five exact clinical
 * values in a run-on line, English abbreviations no locale file could reach, and
 * figures typed by position. They are table columns now: each vital named in the
 * reader's language, each value tabular with its unit and the field it came from,
 * each absent vital saying so through `Absent`. The full record — outcome and
 * vitals — opens in a drawer.
 *
 * WHAT THIS SCREEN REFUSES TO DO. A recorded value is not coloured, ranked or
 * called abnormal: no clinical policy in the response says so (mandate §6.4).
 * It prints the numbers the nurse wrote down.
 *
 * One list card (workbench grammar): header, toolbar strip (search), the
 * records table, a footer with the range and pages.
 */
import { useEffect, useMemo, useState } from "react";
import { ArrowRight, FileText } from "lucide-react";
import { apiFetch } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import { EmptyState, ErrorState, ForbiddenState, LoadingState, SignedOutState } from "@/components/uz/states";
import { Absent, Avatar, Button } from "@/components/uz/primitives";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { SearchInput } from "@/components/uz/ui/field";
import { Drawer } from "@/components/uz/ui/modal";
import { Pagination } from "@/components/uz/ui/pagination";
import { Table, Td, Th, Tr } from "@/components/uz/ui/table";
import { WbBody, WbCard, WbFooter, WbHeader } from "@/components/uz/workbench";
import { CareFigures, CareValue } from "@/components/uz/care-figures";
import { formatDateTime } from "@/lib/i18n/datetime";
import { fill, useLanguage, type LanguageCode } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { communityCareCopy } from "@/lib/community-care-copy";
import { nurseUiCopy } from "@/lib/nurse-ui-copy";
import { nurseVisitTerms } from "@/components/nurse-visit-terms";

type VisitVitals = { blood_pressure?: string | null; heart_rate?: number | null; oxygen_saturation?: number | null; temperature?: number | null; pain_level?: number | null };
type NurseVisit = { id: number; patient_id: number; patient_name?: string | null; scheduled_date?: string | null; scheduled_time?: string | null; visit_type?: string | null; outcome?: string | null; vitals?: VisitVitals | null; vitals_recorded?: VisitVitals | null };
type State = "loading" | "signed-out" | "forbidden" | "ready" | "empty" | "error";

type Translate = (key: string, fallback: string) => string;
type Vital = { key: string; label: string; value: string | number | null; unit: string; source: string };

const PAGE_SIZE = 10;

/* The table grammar of the workbench: a 40px header row on surface-2 in label-xs. */
const TH = "h-10 bg-surface-2 py-0 text-label-xs";

/**
 * The five vitals a patronage visit records, in the reader's language, each
 * with its unit and the field it was read from. A vital the nurse did not
 * record is `null` — never 0, never an empty cell.
 */
function vitalsOf(vitals: VisitVitals | null | undefined, t: Translate): Vital[] {
  const v = vitals ?? {};
  return [
    { key: "bp", label: t("mobNurseBloodPressure", "Blood pressure"), value: v.blood_pressure?.trim() || null, unit: t("unitMmHg", "mmHg"), source: "vitals.blood_pressure" },
    { key: "hr", label: t("mobNurseHeartRate", "Heart rate"), value: v.heart_rate ?? null, unit: t("unitBpm", "bpm"), source: "vitals.heart_rate" },
    { key: "spo2", label: t("mobNurseOxygen", "Oxygen saturation"), value: v.oxygen_saturation ?? null, unit: "%", source: "vitals.oxygen_saturation" },
    { key: "temp", label: t("mobNurseTemperature", "Temperature"), value: v.temperature ?? null, unit: "°C", source: "vitals.temperature" },
    { key: "pain", label: t("ptPainLevel", "Pain level"), value: v.pain_level ?? null, unit: t("unitOutOfTen", "/10"), source: "vitals.pain_level" },
  ];
}

/* A date-only value is a calendar day, not an instant: it is formatted in UTC so
   no device offset can move it to the neighbouring day. */
function visitWhen(visit: NurseVisit, lang: LanguageCode): string | null {
  if (!visit.scheduled_date) return null;
  const day = formatDateTime(lang, `${visit.scheduled_date}T00:00:00Z`, { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });
  return [day, visit.scheduled_time].filter(Boolean).join(" · ") || null;
}

export function NurseDocumentationGate() {
  const session = useSession();
  const { t, lang } = useLanguage();
  const copy = communityCareCopy[lang];
  const ui = nurseUiCopy[lang];
  const formatVisitType = nurseVisitTerms(t).visitType;
  const [state, setState] = useState<State>("loading");
  const [visits, setVisits] = useState<NurseVisit[]>([]);
  const [reloadKey, setReloadKey] = useState(0);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const [openId, setOpenId] = useState<number | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        if (session.role !== "nurse") return active && setState("forbidden");
        const response = await apiFetch("/nurse-visits/?status=completed");
        if (response.status === 401) return active && setState("signed-out");
        if (response.status === 403) return active && setState("forbidden");
        if (!response.ok) throw new Error("nurse-documentation");
        const payload = await response.json();
        const rows = Array.isArray(payload) ? (payload as NurseVisit[]) : [];
        if (active) {
          setVisits(rows);
          setState(rows.length ? "ready" : "empty");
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

  const rows = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase();
    return visits.filter((visit) => !needle || (visit.patient_name ?? "").toLocaleLowerCase().includes(needle) || String(visit.patient_id) === needle.replace(/^#/, ""));
  }, [visits, query]);

  const titleId = "nurse-doc-records-title";
  const figureLabels = [t("nurseStatusCompleted", "Completed"), copy.withVitals];
  const strip = "sm:grid-cols-2";

  if (state === "signed-out") return <SignedOutState description={t("nurseDocSignedOut", "Sign in securely before completed visits, vitals, or outcomes are requested.")} />;
  if (state === "forbidden") return <ForbiddenState description={t("nurseDocForbidden", "Your current role cannot open nurse visit documentation. No patient data was displayed.")} />;
  if (state === "loading" || state === "error" || state === "empty") {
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
          <WbHeader titleId={titleId} title={copy.recordsTitle} description={t("nurseDocDesc", "Completed visits with recorded outcomes and vital signs.")} />
          <WbBody flush className={state === "loading" ? "py-3" : undefined}>
            {state === "loading" ? (
              <LoadingState label={t("nurseLoading", "Loading…")} rows={4} localized inline />
            ) : state === "error" ? (
              <ErrorState inline onRetry={() => setReloadKey((key) => key + 1)} />
            ) : (
              <EmptyState size="inline" icon={<FileText />} title={t("nurseDocEmptyTitle", "No completed visits")} description={t("nurseDocEmptyBody", "Completed visits with recorded vitals and outcomes appear here.")} />
            )}
          </WbBody>
        </WbCard>
      </div>
    );
  }

  const withVitals = visits.filter((visit) => visit.vitals || visit.vitals_recorded).length;
  const unrecordedOutcome = t("nurseOutcomeNotRecorded", "No outcome was recorded at this visit");
  const unscheduled = t("nurseWhenNotRecorded", "No date recorded");
  const absentVital = t("nurseVitalNotRecorded", "Not recorded");
  const totalPages = Math.max(1, Math.ceil(rows.length / PAGE_SIZE));
  const current = Math.min(page, totalPages);
  const shown = rows.slice((current - 1) * PAGE_SIZE, current * PAGE_SIZE);
  const from = rows.length ? (current - 1) * PAGE_SIZE + 1 : 0;
  const open = openId === null ? null : visits.find((visit) => visit.id === openId) ?? null;
  const nameOf = (visit: NurseVisit) => visit.patient_name || `${t("cgSelectPatient", "Patient")} #${visit.patient_id}`;
  const vitalHeads = vitalsOf(null, t);

  return (
    <div className="grid gap-section">
      <StatStrip aria-label={t("nurseDocDesc", "Completed visits with recorded outcomes and vital signs.")} className={strip}>
        <StatCard label={figureLabels[0]} value={visits.length} source="nurse-visits.length" />
        <StatCard label={figureLabels[1]} value={withVitals} source="vitals" />
      </StatStrip>

      <WbCard aria-labelledby={titleId}>
        <WbHeader titleId={titleId} title={copy.recordsTitle} meta={visits.length} description={t("nurseDocDesc", "Completed visits with recorded outcomes and vital signs.")} />
        <div className="flex flex-wrap items-center gap-3 border-b border-line px-panel py-3" data-toolbar="">
          <div className="min-w-[min(100%,16rem)] flex-1">
            <SearchInput
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
                setPage(1);
              }}
              placeholder={copy.searchRecords}
              aria-label={copy.searchRecords}
            />
          </div>
        </div>
        <WbBody flush>
          {rows.length ? (
            <Table stack aria-labelledby={titleId}>
              <thead>
                <tr>
                  <Th className={cn(TH, "min-w-[11rem]")}>{t("cgSelectPatient", "Patient")}</Th>
                  {/* The unit rides under its column name, so a cell holds the
                      figure alone and five vitals fit beside the patient from
                      768px up. A stacked phone row keeps the unit by its value. */}
                  {vitalHeads.map((vital) => (
                    <Th key={vital.key} align="end" className={cn(TH, "py-2 whitespace-normal")}>
                      <span className="block">{vital.label}</span>
                      <span className="block font-normal text-soft-foreground">{vital.unit}</span>
                    </Th>
                  ))}
                  {/* Between md and xl the row action shows its arrow only. */}
                  <Th className={cn(TH, "w-14 xl:w-40")}>
                    <span className="sr-only">{t("inboxColAction", "Action")}</span>
                  </Th>
                </tr>
              </thead>
              <tbody>
                {shown.map((visit) => {
                  const when = visitWhen(visit, lang);
                  const name = nameOf(visit);
                  return (
                    <Tr key={visit.id} data-visit-id={visit.id}>
                      <Td data-lead="true">
                        <span className="flex min-w-0 items-center gap-3">
                          <Avatar name={name} />
                          <span className="grid min-w-0 gap-0.5">
                            <span className="text-label-sm text-foreground" translate="no">
                              {name}
                            </span>
                            <span className="text-paragraph-xs text-muted-foreground">
                              <span className="tabular-nums">{when ?? unscheduled}</span>
                              <span aria-hidden="true"> · </span>
                              {formatVisitType(visit.visit_type) ?? <Absent label={absentVital} />}
                            </span>
                          </span>
                        </span>
                      </Td>
                      {vitalsOf(visit.vitals_recorded || visit.vitals, t).map((vital) => (
                        <Td key={vital.key} data-label={vital.label} align="end" className="md:whitespace-nowrap md:[&_[data-care-unit]]:hidden">
                          <CareValue value={vital.value} unit={vital.unit} source={vital.source} absentLabel={absentVital} />
                        </Td>
                      ))}
                      <Td align="end">
                        <span>
                          <Button variant="ghost" size="sm" className="-ml-3 text-primary md:-mr-3 md:ml-0" onClick={() => setOpenId(visit.id)} aria-label={`${copy.openRecord}: ${name}`}>
                            <span className="md:max-xl:sr-only">{copy.openRecord}</span>
                            <ArrowRight aria-hidden="true" className="size-4" />
                          </Button>
                        </span>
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
      </WbCard>

      <Drawer
        open={open !== null}
        onClose={() => setOpenId(null)}
        title={open ? nameOf(open) : copy.recordsTitle}
        description={open ? [visitWhen(open, lang) ?? unscheduled, formatVisitType(open.visit_type)].filter(Boolean).join(" · ") : undefined}
        bodyClassName="p-0"
      >
        {open ? (
          <div className="grid divide-y divide-line">
            <section className="grid gap-2 px-5 py-4" aria-labelledby="nurse-doc-outcome">
              <h3 id="nurse-doc-outcome" className="text-label-sm text-foreground">
                {copy.outcome}
              </h3>
              <p className={cn("text-paragraph-sm", open.outcome?.trim() ? "text-foreground" : "text-muted-foreground")}>{open.outcome?.trim() || unrecordedOutcome}</p>
            </section>
            <section className="grid gap-1 px-5 pt-4 pb-1" aria-labelledby="nurse-doc-vitals">
              <h3 id="nurse-doc-vitals" className="text-label-sm text-foreground">
                {t("nurseVitalsLabel", "Vitals")}
              </h3>
              <CareFigures
                figures={vitalsOf(open.vitals_recorded || open.vitals, t).map((vital) => ({
                  label: vital.label,
                  value: vital.value,
                  unit: vital.unit,
                  source: vital.source,
                  absentLabel: absentVital,
                }))}
              />
            </section>
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
