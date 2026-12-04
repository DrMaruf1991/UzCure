"use client";

/**
 * Per-claim provenance (GeneratedPlan.claim_provenance, entities.py:537-566):
 * what grounds each consequential statement, whether it applies to this
 * patient, whether its evidence conflicts or is stale, and its PubMed sources.
 * It reached no screen (check-plan-payload-coverage.mjs filed it
 * not-for-display). Ported from draft #206 without its revision-history
 * branch, which reads __meta keys backend be70c935 never writes
 * (clinical_claim_map, doctor_revised_paths, clinical_edit_history).
 *
 * Every claim keeps its own row and anchor. Adjacent claims belonging to the
 * same exact medication record share identical provenance once; differing
 * states and source IDs remain on their individual rows. This is structural
 * grouping, never an inference that different prescriptions are equivalent.
 */
import { Fragment, useId, useState } from "react";

import { WbList, WbListRow } from "@/components/uz/workbench";
import { useLanguage } from "@/lib/i18n";
import { evidenceMatches, isPubMedId, recordedEvidenceIds, type EvidenceViewItem } from "@/lib/plan-evidence-view";
import { PLAN_EVIDENCE_COPY } from "@/lib/plan-evidence-copy";
import { planItemAnchor } from "@/lib/plan-finding-target";
import { isRetiredPlanPath } from "@/lib/retired-plan-fields";
import type { ReactNode } from "react";
import { counted } from "@/lib/i18n/counted";

type Dict = Record<string, unknown>;
export type PlanEvidenceItem = EvidenceViewItem & { key: string; recordedPath: string; pmids: string[] };

const words = (value: unknown) => (typeof value === "string" ? value.trim() : "");

export function planEvidenceOf(result: Dict): PlanEvidenceItem[] {
  const rows = Array.isArray(result.claim_provenance) ? result.claim_provenance : [];
  return rows.flatMap((row, index) => {
    if (!row || typeof row !== "object") return [];
    const claim = row as Dict;
    /* A statement about a field the plan no longer has (a result stored
       before 2026-10-01) quotes retired content: it is not drawn, and the
       screen's condition statement names it as retired (lib/plan-condition). */
    if (isRetiredPlanPath(claim.claim_path)) return [];
    const text = words(claim.claim_text);
    if (!text) return [];
    const sourceIds = recordedEvidenceIds(claim.evidence_pmids);
    const pmids = sourceIds.filter(isPubMedId);
    const states = [claim.grounding_source, claim.applicability, claim.conflict_status, claim.freshness_status].map(words).filter(Boolean);
    return [{ key: `${words(claim.claim_path)}:${index}`, recordedPath: `claim_provenance.${index}`, claimPath: words(claim.claim_path), groundingSource: words(claim.grounding_source), text, states, pmids, sourceIds }];
  });
}

const LABELS: Readonly<Record<string, [string, string]>> = {
  external_evidence: ["planGroundingEvidence", "External evidence"],
  patient_context: ["planGroundingPatient", "Patient record"],
  patient_context_and_evidence: ["planGroundingBoth", "Patient record and evidence"],
  derived_plan_structure: ["planGroundingStructure", "Plan scheduling decision"],
  applicable: ["planApplicabilityYes", "Applicable to this patient"],
  uncertain: ["planApplicabilityUncertain", "Applicability needs review"],
  not_applicable: ["planApplicabilityNo", "Not applicable to this patient"],
  clear: ["planEvidenceNoConflict", "No conflict recorded"],
  conflicting: ["planEvidenceConflict", "Conflicting evidence"],
  unchecked: ["planEvidenceUnchecked", "Conflict check not recorded"],
  current: ["planEvidenceCurrent", "Current source"],
  stale: ["planEvidenceStale", "Source needs updating"],
  unknown: ["planEvidenceDateUnknown", "Source currency not recorded"],
};
const NEEDS_REVIEW = new Set(["uncertain", "not_applicable", "conflicting", "unchecked", "stale", "unknown"]);

const FIELD_LABELS: Readonly<Record<string, [string, string]>> = {
  medication: ["planMedName", "Medication"], dose: ["planMedDose", "Dose"],
  dose_times: ["planMedTimes", "Dose times"], time: ["planMedWhen", "Time of day"],
  duration: ["planAddMedDur", "Duration"], frequency: ["planColFrequency", "Frequency"],
  instructions: ["planMedInstructions", "Instructions"], notes: ["planExNotes", "Notes"],
  evidence_pmids: ["planExEvidence", "Evidence"],
  alert: ["planAddAlertTitle", "Alert title"], detail: ["planAddAlertDetail", "Detail"],
  item: ["planAddDietItem", "Item"], recommendation: ["planDietMore", "Additional recommendations"],
  recommended_foods: ["planFoodsRec", "Recommended foods"], foods_to_avoid: ["planFoodsAvoid", "Foods to avoid"],
  supplements: ["planDietSupplements", "Supplements"], additional_recommendations: ["planDietMore", "Additional recommendations"],
  tailored_for: ["planEvidenceTailoredFor", "Individualized for"],
  reason: ["reason", "Reason"], section: ["planEvidenceFieldSection", "Section"],
  goal: ["planPhaseGoal", "Goal"], entry_criteria: ["planPhaseEntry", "Entry criteria"],
  progression_criteria: ["planPhaseProgress", "Progression criteria"], regression_criteria: ["planPhaseRegress", "Step back or hold if"],
};

/** Display the signed claim itself, never a fresh lookup into a possibly edited plan.
 * Unknown fields, empty values, false and zero stay represented. JSON is data, not HTML. */
function EvidenceClaim({ text, language }: { text: string; language?: string | null }) {
  const { t } = useLanguage();
  let value: unknown = text;
  if (/^\s*[\[{]/.test(text)) {
    try { value = JSON.parse(text); } catch { /* Preserve non-JSON clinical prose verbatim. */ }
  }
  function render(value: unknown): ReactNode {
    if (value === null || value === "") return <span className="plan-evidence-empty">{t("planEvidenceValueMissing", "Not stated")}</span>;
    if (Array.isArray(value)) return value.length
      ? <ol>{value.map((entry, index) => <li key={index}>{render(entry)}</li>)}</ol>
      : <span className="plan-evidence-empty">{t("planEvidenceItemsMissing", "No items recorded")}</span>;
    if (typeof value === "object") {
      const entries = Object.entries(value as Dict);
      return entries.length ? <dl className="plan-evidence-fields">{entries.map(([field, entry]) => {
        const label = Object.hasOwn(FIELD_LABELS, field) ? FIELD_LABELS[field] : undefined;
        /* A field this screen has no label for is named generically in the
           reader's language; its code is never turned into English words. */
        return <div key={field}><dt data-claim-field={field} data-claim-field-label="">{label ? t(label[0], label[1]) : t("planFieldOther", "Other detail")}</dt><dd>{render(entry)}</dd></div>;
      })}</dl> : <span className="plan-evidence-empty">{t("planEvidenceItemsMissing", "No items recorded")}</span>;
    }
    return <span lang={language ?? undefined}>{typeof value === "boolean" ? t(value ? "commonYes" : "commonNo", value ? "Yes" : "No") : String(value)}</span>;
  }
  return <div className="plan-evidence-claim">{render(value)}</div>;
}

export function PlanEvidence({ items, language }: { items: PlanEvidenceItem[]; language?: string | null }) {
  const { t, lang } = useLanguage();
  const copy = PLAN_EVIDENCE_COPY[lang];
  const [query, setQuery] = useState("");
  const [source, setSource] = useState("");
  const [status, setStatus] = useState("");
  const sources = [...new Set(items.map(item => item.groundingSource).filter(Boolean))];
  const statuses = [...new Set(items.flatMap(item => item.states.filter(value => value !== item.groundingSource)))];
  const filter = { query, source, status };
  const visible = items.filter(item => evidenceMatches(item, filter)).length;
  const label = (value: string) => LABELS[value] ? t(LABELS[value][0], LABELS[value][1]) : value;

  const groupPrefix = useId();
  // Adjacency preserves the producer's claim order. A matching drug name,
  // similar text or another phase is never enough to join separate records.
  const groups: Array<{ path: string; items: PlanEvidenceItem[] }> = [];
  for (const item of items) {
    const record = item.claimPath.match(/^medication_schedule\.\d+(?=\.|$)/)?.[0] ?? "";
    const last = groups.at(-1);
    if (record && last?.path === record) last.items.push(item);
    else groups.push({ path: record, items: [item] });
  }
  const renderStates = (states: string[]) => (states.length ? (
                <p className="text-paragraph-xs text-muted-foreground">
                  {states.map((state, index) => (
                    <Fragment key={`${state}-${index}`}>
                      {index ? <span aria-hidden="true"> · </span> : null}
                      <span className={NEEDS_REVIEW.has(state) ? "text-warning-soft-foreground" : undefined}>{label(state)}</span>
                    </Fragment>
                  ))}
                </p>
              ) : null);
  const renderSources = (item: PlanEvidenceItem) => (item.sourceIds.length ? (
              <span className="rg-pmids flex max-w-[40%] shrink-0 flex-wrap justify-end gap-x-3 gap-y-1 break-all" aria-label={copy.identifiers}>
                {item.sourceIds.map((pmid) => isPubMedId(pmid) ? (
                  <a
                    className="rg-pmid text-label-sm text-primary tabular-nums underline-offset-4 hover:underline"
                    href={`https://pubmed.ncbi.nlm.nih.gov/${pmid}/`}
                    key={pmid}
                    rel="noreferrer noopener"
                    target="_blank"
                    title={t("planExOpenPubMed", "Open this study on PubMed")}
                  >
                    {pmid}
                  </a>
                ) : <span className="text-paragraph-xs text-muted-foreground" data-evidence-source-id="" key={pmid}>{pmid.startsWith('fdalabel:') ? copy.fda : copy.recorded}: <code lang="en">{pmid}</code></span>)}
              </span>
            ) : <span className="muted-copy shrink-0 text-paragraph-xs" data-recorded-field={`${item.recordedPath}.evidence_pmids`} data-recorded-state="unavailable">{t("planNoPubMedIds", "No PubMed identifiers recorded")}</span>);
  const renderRow = (item: PlanEvidenceItem, sharedStates = false, sharedSources = false, sharedId?: string) => {
    const matches = evidenceMatches(item, filter);
    return (<WbListRow aria-describedby={sharedId} data-recorded-field={sharedSources && !item.sourceIds.length ? `${item.recordedPath}.evidence_pmids` : undefined} data-recorded-state={sharedSources && !item.sourceIds.length ? "unavailable" : undefined} className={matches ? "items-start" : "hidden items-start print:flex"} data-claim-row="" data-evidence-filtered={!matches || undefined} id={planItemAnchor(item.recordedPath) ?? undefined} data-evidence-review={item.states.some((state) => NEEDS_REVIEW.has(state)) || undefined} key={item.key}>
            <div className="grid min-w-0 flex-1 gap-1">
              <div className="text-paragraph-sm text-foreground"><EvidenceClaim text={item.text} language={language} /></div>
              {item.claimPath ? <p className="m-0 break-all text-paragraph-xs text-muted-foreground" data-evidence-claim-path="">{copy.claim}: <code lang="en">{item.claimPath}</code></p> : null}
              {!sharedStates ? renderStates(item.states) : null}
            </div>
            {!sharedSources ? renderSources(item) : null}
          </WbListRow>);
  };
  return (
    <div className="grid min-w-0 gap-3" data-plan-evidence="">
      <div className="grid gap-2 print:hidden" data-evidence-filters="">
        <label className="grid gap-1 text-label-xs text-muted-foreground">
          {copy.search}
          <input className="min-h-10 w-full min-w-0 rounded-md border border-line bg-surface-1 px-3 text-paragraph-sm text-foreground" type="search" value={query} onChange={event => setQuery(event.target.value)} data-evidence-search="" />
        </label>
        <div className="flex flex-wrap items-end gap-2">
          {([{ title: copy.source, value: source, set: setSource, options: sources, kind: 'source' }, { title: copy.status, value: status, set: setStatus, options: statuses, kind: 'status' }] as const).map(field => (
            <label className="grid min-w-0 flex-1 gap-1 text-label-xs text-muted-foreground" key={field.kind}>
              {field.title}
              <select className="min-h-10 max-w-full rounded-md border border-line bg-surface-1 px-2 text-paragraph-sm text-foreground" value={field.value} onChange={event => field.set(event.target.value)} data-evidence-filter={field.kind}>
                <option value="">{copy.all}</option>
                {field.options.map(value => <option key={value} value={value}>{label(value)}</option>)}
              </select>
            </label>
          ))}
          <button className="min-h-10 rounded-md px-3 text-label-sm text-primary disabled:opacity-50" disabled={!query && !source && !status} onClick={() => { setQuery(""); setSource(""); setStatus(""); }} type="button" data-evidence-clear="">{copy.clear}</button>
        </div>
        <p className="m-0 text-paragraph-xs text-muted-foreground" role="status" data-evidence-count="">{copy.count(items.length, { visible })}</p>
        {!visible ? <p className="m-0 text-paragraph-sm" data-evidence-empty="">{copy.empty}</p> : null}
      </div>
    <WbList>
      {groups.map((group, index) => {
        if (group.items.length === 1) return renderRow(group.items[0]);
        const first = group.items[0];
        const sharedStates = group.items.every(item => JSON.stringify(item.states) === JSON.stringify(first.states));
        const sharedSources = group.items.every(item => JSON.stringify(item.sourceIds) === JSON.stringify(first.sourceIds));
        const sharedId = (sharedStates || sharedSources) ? `${groupPrefix}-record-${index}` : undefined;
        const matches = group.items.some(item => evidenceMatches(item, filter));
        return <WbListRow key={first.key} data-evidence-record-group={group.path} className={matches ? "items-start" : "hidden items-start print:flex"}>
          <div className="grid min-w-0 flex-1 gap-2">
            <div id={sharedId} className="grid min-w-0 gap-1">
              <h3 className="m-0 text-label-sm">{counted(t, lang, "planEvidenceMedicationRecord", group.items.length, { number: Number(group.path.split(".")[1]) + 1 })}</h3>
              {sharedId ? <p className="m-0 text-paragraph-xs text-muted-foreground">{t("planEvidenceSharedProvenance", "Shared provenance applies to every statement in this record. Any differences are shown with the individual statement.")}</p> : null}
              {sharedStates ? renderStates(first.states) : null}
              {sharedSources ? renderSources(first) : null}
            </div>
            <WbList>{group.items.map(item => renderRow(item, sharedStates, sharedSources, sharedId))}</WbList>
          </div>
        </WbListRow>;
      })}
    </WbList>
    </div>
  );
}
