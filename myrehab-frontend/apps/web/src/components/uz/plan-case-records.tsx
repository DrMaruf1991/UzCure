"use client";

/**
 * THE SERVER'S CASE RECORDS, AS THE DOCTOR READS THEM (engine release
 * 2026-10-11). Each record holds ids and states only; the words are the
 * case's own (`case_facts[i].source_quote`, by fact id) and this screen's
 * four-language sentences for each state. Nothing is derived here: a record
 * the read does not carry draws nothing, and a fact id the read does not
 * resolve is named as such.
 *
 *   __meta.artifact.medication_review   medication-review/1 (MED-1/2, R1h, R1i)
 *   __meta.artifact.patient_sex_by_source   {source_id: {sex, quote}} (D1)
 *   __meta.safety.need_closure          need-closure/1 (NEED-1)
 *   __meta.safety.current_function_schedule  (PH)
 *   __meta.safety.case_restrictions     (CON)
 */
import type { ReactNode } from "react";

import { Clin } from "@/components/uz/plan-doc-lang";
import { fill, useLanguage } from "@/lib/i18n";
import { PLAN_CASE_RECORDS_COPY } from "@/lib/plan-case-records-copy";
import { cn } from "@/lib/utils";

type Dict = Record<string, unknown>;
const isDict = (value: unknown): value is Dict => Boolean(value && typeof value === "object" && !Array.isArray(value));
const list = (value: unknown): unknown[] => (Array.isArray(value) ? value : []);
const str = (value: unknown): string => (typeof value === "string" ? value : typeof value === "number" ? String(value) : "");

function meta(result: Dict, part: "artifact" | "safety"): Dict {
  const m = isDict(result.__meta) ? result.__meta : {};
  const value = m[part];
  return isDict(value) ? value : {};
}

/** fact id -> the case's own words for it. */
export function factQuotes(result: Dict): Map<string, string> {
  return new Map(list(result.case_facts).filter(isDict).flatMap((fact) => (str(fact.fact_id) ? [[str(fact.fact_id), str(fact.source_quote)] as const] : [])));
}

function Quote({ id, quotes }: { id: string; quotes: Map<string, string> }) {
  const { lang } = useLanguage();
  const quote = quotes.get(id);
  return quote ? <q className="[overflow-wrap:anywhere]"><Clin>{quote}</Clin></q> : <span className="text-muted-foreground">{PLAN_CASE_RECORDS_COPY[lang].factMissing}</span>;
}

function Block({ id, title, hint, children }: { id: string; title: string; hint?: string; children: ReactNode }) {
  return (
    <section aria-labelledby={`${id}-title`} className="grid min-w-0 gap-2" data-case-record={id}>
      <h3 className="m-0 text-label-md text-foreground" id={`${id}-title`}>{title}</h3>
      {hint ? <p className="m-0 text-paragraph-xs text-muted-foreground">{hint}</p> : null}
      {children}
    </section>
  );
}

const pick = <K extends string>(map: Record<K, string>, key: string, fallback: string) => (Object.hasOwn(map, key) ? map[key as K] : fallback);

/** Medicines tab: medication-review/1. */
export function MedicationReviewRecord({ result }: { result: Dict }) {
  const { lang } = useLanguage();
  const c = PLAN_CASE_RECORDS_COPY[lang];
  const record = meta(result, "artifact").medication_review;
  if (!isDict(record) || record.contract !== "medication-review/1") return null;
  const quotes = factQuotes(result);
  const medicines = list(record.medicines).filter(isDict);
  const pairs = list(record.pairs).filter(isDict);
  if (!medicines.length && !pairs.length) return null;
  return (
    <Block hint={c.medicinesHint} id="medication-review" title={c.medicinesTitle}>
      {medicines.length ? (
        <table className="w-full table-fixed border-collapse text-paragraph-sm" data-medication-review="">
          <thead>
            <tr className="text-left text-label-xs text-muted-foreground">
              <th className="w-1/2 py-1.5 pr-3 font-medium">{c.medicine}</th>
              <th className="py-1.5 pr-3 font-medium">{c.inPlan}</th>
              <th className="py-1.5 font-medium">{c.labelRead}</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-line">
            {medicines.map((row) => {
              const label = isDict(row.label) ? row.label : {};
              const read = Object.values(label).filter(isDict).reduce((n, domain) => n + list(domain.evidence_ids).length, 0);
              const state = str(row.state);
              return (
                <tr data-medicine-fact={str(row.fact_id)} data-medicine-state={state} key={str(row.fact_id)}>
                  <td className="py-1.5 pr-3 align-top"><Quote id={str(row.fact_id)} quotes={quotes} /></td>
                  <td className={cn("py-1.5 pr-3 align-top", state === "not_addressed" && "text-warning-soft-foreground")}>{pick(c.medState, state, c.medUnknown)}</td>
                  <td className="py-1.5 align-top text-muted-foreground tabular-nums">{read ? c.labelSections(read) : c.labelNone}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : null}
      {pairs.length ? (
        <div className="grid gap-1" data-medication-pairs={pairs.length}>
          <h4 className="m-0 text-label-sm text-foreground">{c.pairsTitle}</h4>
          <ul className="m-0 grid list-none gap-1 p-0 text-paragraph-sm">
            {pairs.map((pair, index) => {
              const [a, b] = list(pair.fact_ids).map(str);
              const state = str(pair.state);
              return (
                <li className="grid gap-0.5 border-l-2 border-line pl-2.5" data-pair-state={state} key={`${a}-${b}-${index}`}>
                  <span><Quote id={a ?? ""} quotes={quotes} /> + <Quote id={b ?? ""} quotes={quotes} /></span>
                  <span className={cn("text-paragraph-xs", state === "not_assessed" || state === "reported_without_evidence" ? "text-warning-soft-foreground" : "text-muted-foreground")}>
                    {pick(c.pairState, state, c.pairUnknown)}
                    {list(pair.evidence_ids).length ? ` · ${c.evidenceN(list(pair.evidence_ids).length)}` : ""}
                  </span>
                </li>
              );
            })}
          </ul>
        </div>
      ) : null}
    </Block>
  );
}

/** Overview: the sex each source states (D1); a disagreement is said. */
export function SexBySourceRecord({ result }: { result: Dict }) {
  const { lang } = useLanguage();
  const c = PLAN_CASE_RECORDS_COPY[lang];
  const record = meta(result, "artifact").patient_sex_by_source;
  if (!isDict(record)) return null;
  const rows = Object.entries(record).filter(([, row]) => isDict(row) && (row.sex === "male" || row.sex === "female")) as Array<[string, Dict]>;
  if (!rows.length) return null;
  const disagree = new Set(rows.map(([, row]) => str(row.sex))).size > 1;
  return (
    <Block id="sex-by-source" title={c.sexTitle}>
      <ul className="m-0 grid list-none gap-1 p-0 text-paragraph-sm" data-sex-by-source={rows.length}>
        {rows.map(([source, row], index) => (
          <li className="flex flex-wrap gap-x-2" key={source}>
            <span className="text-muted-foreground">{pick(c.source, source, `${c.sourceOther} ${index + 1}`)}:</span>
            <b className="font-medium">{pick(c.sex, str(row.sex), str(row.sex))}</b>
            {str(row.quote) ? <q className="text-muted-foreground [overflow-wrap:anywhere]"><Clin>{str(row.quote)}</Clin></q> : null}
          </li>
        ))}
      </ul>
      {disagree ? <p className="m-0 text-paragraph-sm text-warning-soft-foreground" data-sex-disagree="" role="note">{c.sexDisagree}</p> : null}
    </Block>
  );
}

/** Evidence & review: need-closure/1 (only the facts the plan does not serve). */
export function NeedClosureRecord({ result }: { result: Dict }) {
  const { lang } = useLanguage();
  const c = PLAN_CASE_RECORDS_COPY[lang];
  const record = meta(result, "safety").need_closure;
  if (!isDict(record) || record.contract !== "need-closure/1") return null;
  const rows = list(record.facts).filter(isDict);
  if (!rows.length) return null;
  const open = rows.filter((row) => str(row.state) !== "served");
  const quotes = factQuotes(result);
  return (
    <Block hint={c.closureHint} id="need-closure" title={c.closureTitle}>
      {open.length ? (
        <ul className="m-0 grid list-none gap-1 p-0 text-paragraph-sm" data-need-closure-open={open.length}>
          {open.map((row) => (
            <li className="grid gap-0.5 border-l-2 border-warning pl-2.5" data-closure-state={str(row.state)} key={str(row.fact_id)}>
              <Quote id={str(row.fact_id)} quotes={quotes} />
              <span className="text-paragraph-xs text-warning-soft-foreground">{pick(c.closureState, str(row.state), c.closureState.not_addressed)}</span>
            </li>
          ))}
        </ul>
      ) : <p className="m-0 text-paragraph-sm text-muted-foreground" data-need-closure-open="0">{c.closureAllServed}</p>}
    </Block>
  );
}

/** Overview: when each documented current function is trained (PH). */
export function CurrentFunctionScheduleRecord({ result }: { result: Dict }) {
  const { lang } = useLanguage();
  const c = PLAN_CASE_RECORDS_COPY[lang];
  const rows = list(meta(result, "safety").current_function_schedule).filter(isDict);
  if (!rows.length) return null;
  const quotes = factQuotes(result);
  return (
    <Block id="current-function-schedule" title={c.scheduleTitle}>
      <ul className="m-0 grid list-none gap-1 p-0 text-paragraph-sm" data-function-schedule={rows.length}>
        {rows.map((row) => (
          <li className="grid gap-0.5 border-l-2 border-line pl-2.5" data-schedule-state={str(row.state)} key={str(row.need_id)}>
            <span>{list(row.fact_ids).map(str).map((id, index) => <span key={id}>{index ? "; " : ""}<Quote id={id} quotes={quotes} /></span>)}</span>
            <span className={cn("text-paragraph-xs tabular-nums", str(row.state) === "deferred" ? "text-warning-soft-foreground" : "text-muted-foreground")}>
              {fill(c.scheduleRow, { phase: str(row.first_phase), day: str(row.first_day) })} · {pick(c.scheduleState, str(row.state), "")}
            </span>
          </li>
        ))}
      </ul>
    </Block>
  );
}

/** Monitoring & safety: each case-wide restriction and the alert that carries it (CON). */
export function CaseRestrictionsRecord({ result }: { result: Dict }) {
  const { lang } = useLanguage();
  const c = PLAN_CASE_RECORDS_COPY[lang];
  const rows = list(meta(result, "safety").case_restrictions).filter(isDict);
  if (!rows.length) return null;
  const quotes = factQuotes(result);
  return (
    <Block id="case-restrictions" title={c.restrictionsTitle}>
      <ul className="m-0 grid list-none gap-1 p-0 text-paragraph-sm" data-case-restrictions={rows.length}>
        {rows.map((row, index) => {
          const bound = str(row.state) === "bound";
          return (
            <li className={cn("grid gap-0.5 border-l-2 pl-2.5", bound ? "border-line" : "border-warning")} data-restriction-state={str(row.state)} key={index}>
              <span>{list(row.fact_ids).map(str).map((id, at) => <span key={id}>{at ? "; " : ""}<Quote id={id} quotes={quotes} /></span>)}</span>
              <span className={cn("text-paragraph-xs", bound ? "text-muted-foreground" : "text-warning-soft-foreground")}>{bound ? c.restrictionBound : c.restrictionNotBound}</span>
            </li>
          );
        })}
      </ul>
    </Block>
  );
}

/** A delivered interaction's own bindings: the patient's facts it concerns and the evidence it cites. */
export function InteractionBindings({ row, result }: { row: Dict; result: Dict }) {
  const { lang } = useLanguage();
  const c = PLAN_CASE_RECORDS_COPY[lang];
  const facts = list(row.patient_fact_ids).map(str).filter(Boolean);
  const evidence = list(row.evidence_ids).map(str).filter(Boolean);
  if (!facts.length && !evidence.length) return null;
  const quotes = factQuotes(result);
  return (
    <span className="grid gap-0.5 text-paragraph-xs text-muted-foreground" data-interaction-bindings="">
      {facts.length ? <span>{c.concerns}: {facts.map((id, index) => <span key={id}>{index ? "; " : ""}<Quote id={id} quotes={quotes} /></span>)}</span> : null}
      {evidence.length ? <span className="tabular-nums" data-interaction-evidence={evidence.length}>{c.evidenceN(evidence.length)}</span> : null}
    </span>
  );
}

/** A safety alert the server marks as binding every exercise (case_restrictions). */
export function EveryExerciseTag({ alert }: { alert: Dict }) {
  const { lang } = useLanguage();
  if (alert.binds_every_exercise !== true) return null;
  return <span className="inline-flex w-fit items-center rounded-md bg-weak px-1.5 text-label-xs text-foreground" data-binds-every-exercise="">{PLAN_CASE_RECORDS_COPY[lang].everyExercise}</span>;
}
