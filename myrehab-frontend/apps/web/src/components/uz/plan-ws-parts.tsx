"use client";

/**
 * Two parts of the plan review screen that read records rather than the plan:
 *
 *   ClinicalContext  the case's excerpts and accepted records, under their codes
 *   EditHistory      who changed what, from the server's attributed record
 *
 * Interface text is in the doctor's language; clinical content is tagged with
 * the plan's language (`Clin`) or, for the doctor's own case text, left
 * untagged because its language is whatever they wrote in.
 */
import { useMemo, useState } from "react";

import { RiIcon, Tag } from "@/components/uz/align";
import { Clin } from "@/components/uz/plan-doc-lang";
import { fill, useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { cn } from "@/lib/utils";
import { FACT_CATEGORY_CODES, FACT_CATEGORY_LABELS, OTHER_FACTS, readCaseFact, type CaseFactReading } from "@/lib/fact-categories";

type Dict = Record<string, unknown>;
const text = (value: unknown): string => (typeof value === "string" ? value.trim() : typeof value === "number" ? String(value) : "");
const isDict = (value: unknown): value is Dict => !!value && typeof value === "object" && !Array.isArray(value);

/* --------------------------------------------------- clinical context -- */

/* A quotation that is not prose (a JSON object, a bracketed list, a key:value
   dump) must not be read out as if the doctor had said it: it is shown as a
   record fragment, monospaced and muted, never inside <q> (R12). */
const NON_PROSE = /^\s*[[{]|^\s*"?[a-z_]+"?\s*:\s*["[{\d]|\}\s*$|"\s*:\s*"/;
export function isProseQuote(value: string): boolean {
  return !NON_PROSE.test(value);
}

export function ClinicalContext({ facts }: { facts: ReadonlyArray<unknown> }) {
  const { t } = useLanguage();
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  /* GROUPED BY THE ENGINE'S CODE (lib/fact-categories.ts), named from the
     locale files: the category is a code from a closed list, so nothing here
     guesses a group from words. An excerpt the case assessment filed is shown
     under the code the assessment gave it, and the screen says that reading
     is unverified (readCaseFact): dropping the code would lose the category,
     and showing it as a record's would present an unverified reading as
     verified. A category that is not a code (a plan stored before the codes)
     is shown under Other findings, never dropped. */
  const groups = useMemo(() => {
    const out = new Map<string, { key: string; fallback: string; rows: Array<{ row: Dict; reading: CaseFactReading }> }>();
    for (const raw of facts) {
      if (!isDict(raw) || !text(raw.source_quote)) continue;
      const reading = readCaseFact(raw);
      const id = reading.group;
      const [key, fallback] = id === "other" ? OTHER_FACTS : FACT_CATEGORY_LABELS[id];
      const bucket = out.get(id) ?? { key, fallback, rows: [] };
      if (!bucket.rows.some(({ row }) => text(row.source_quote) === text(raw.source_quote))) bucket.rows.push({ row: raw, reading });
      out.set(id, bucket);
    }
    const order: string[] = [...FACT_CATEGORY_CODES, "other"];
    return [...out.entries()].sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]));
  }, [facts]);
  if (!groups.length) return <p className="m-0 text-paragraph-sm text-muted-foreground">{t("planCtxEmpty", "No source excerpts are stored with this plan.")}</p>;
  const unverified = groups.some(([, group]) => group.rows.some(({ reading }) => !reading.accepted));
  return (
    <div className="grid gap-3" data-clinical-context="">
      <p className="m-0 text-paragraph-sm text-muted-foreground">{t("planCtxLead", "Source wording retained with this plan.")}</p>
      {/* Said once, for every row it covers: the rows of an accepted record
          carry their own mark, so the statement is exact for both kinds. */}
      {unverified ? (
        <p className="m-0 text-paragraph-xs text-muted-foreground" data-context-unverified="">
          {t("planCtxInterpretationUnverified", "Unless marked as an accepted record, each excerpt is checked word for word against the text you submitted, and the heading it is filed under is the case assessment's reading, not independently verified.")}
        </p>
      ) : null}
      {/* One bordered grid, hairlines between the groups (R12): no card per subsection. */}
      <dl className="m-0 grid gap-px overflow-hidden rounded-[10px] bg-line ring-1 ring-line ring-inset @3xl:grid-cols-2">
        {groups.map(([id, group]) => {
          /* Rows past the third are hidden by a class until "Show all", never
             left unmounted: a fold is a presentation, and what is folded is
             still on the page, in the printout and in the screen's own
             statement of its condition (lib/plan-condition.ts). Unmounted,
             live staging plans' later quotes were absent from the page. */
          const folded = (index: number) => !expanded[id] && index >= 3;
          return (
            <div className="grid content-start gap-2 bg-surface-1 px-4 py-3" data-context-group={id} key={id}>
              <dt className="flex items-center justify-between gap-2 text-label-sm text-foreground">
                {t(group.key, group.fallback)}
                <Tag className="tabular-nums">{group.rows.length}</Tag>
              </dt>
              <dd className="m-0 grid gap-2">
                <ul className="m-0 grid list-none gap-1.5 p-0">
                  {group.rows.map(({ row, reading }, index) => {
                    const accepted = reading.accepted;
                    /* Presence, timing and certainty are stated for an accepted
                       record only. The assessment's own qualifiers are not
                       shown: the excerpt says them in the doctor's words, and
                       an unverified "in the past" would read as a finding. */
                    const qualifiers = (accepted ? [
                      reading.presence.toLowerCase() === "absent" ? t("planCtxAbsent", "absent") : "",
                      /^(past|historical|resolved)/i.test(reading.temporality) ? t("planCtxPast", "in the past") : "",
                      /^(uncertain|possible|suspected)/i.test(reading.certainty) ? t("planCtxUncertain", "uncertain") : "",
                    ] : []).filter(Boolean);
                    const quote = text(row.source_quote);
                    return (
                      <li className={cn("grid gap-0.5 border-l-2 border-line pl-2.5 text-paragraph-sm text-foreground print:grid", folded(index) && "hidden")} data-context-authority={accepted ? "accepted_record" : "unverified"} data-context-folded={folded(index) ? "" : undefined} key={index}>
                        {/* The doctor's own sentence, in whatever language they wrote it:
                            lang="" says "unknown", so it is never read as the interface's. */}
                        {isProseQuote(quote) ? (
                          <q lang="">{quote}</q>
                        ) : (
                          <code className="block whitespace-pre-wrap break-words rounded-md bg-weak px-2 py-1 text-paragraph-xs text-muted-foreground" data-context-record="" lang="">
                            {quote}
                          </code>
                        )}
                        {accepted ? (
                          <span className="text-paragraph-xs text-muted-foreground">
                            <span data-context-accepted="">{t("planCtxAcceptedRecord", "Accepted record")}</span>
                            {qualifiers.length ? ` · ${qualifiers.join(" · ")}` : null}
                          </span>
                        ) : null}
                      </li>
                    );
                  })}
                </ul>
                {group.rows.length > 3 ? (
                  <button
                    aria-expanded={!!expanded[id]}
                    className="inline-flex min-h-10 items-center gap-1 justify-self-start rounded-[10px] px-1 text-label-sm text-primary hover:bg-weak"
                    onClick={() => setExpanded((current) => ({ ...current, [id]: !current[id] }))}
                    type="button"
                  >
                    <RiIcon className={cn("text-lg transition-transform", expanded[id] && "rotate-90")} name="arrow-right-s-line" />
                    {expanded[id] ? t("planShowFewer", "Show fewer") : fill(t("planShowAllN", "Show all {n}"), { n: group.rows.length })}
                  </button>
                ) : null}
              </dd>
            </div>
          );
        })}
      </dl>
    </div>
  );
}

/* ------------------------------------------------------ edit history -- */

type Change = { op: "add" | "remove" | "change"; path: string; before?: unknown; after?: unknown };

function valueText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") return String(value);
  if (isDict(value)) {
    const named = ["name", "text", "alert", "title", "label", "medication", "category", "phase_name"].map((key) => text(value[key])).find(Boolean);
    if (named) return named;
  }
  return JSON.stringify(value).slice(0, 160);
}

export function EditHistory({ history, whereOf }: { history: ReadonlyArray<unknown>; whereOf: (path: string) => string }) {
  const { t, lang } = useLanguage();
  const entries = history.filter(isDict).slice().reverse();
  if (!entries.length) return <p className="m-0 text-paragraph-sm text-muted-foreground">{t("planHistoryEmpty", "No doctor edits yet: this is the plan as generated.")}</p>;
  return (
    <ol aria-label={t("planSecHistory", "Change history")} className="m-0 grid list-none gap-3 p-0">
      {entries.map((entry, index) => {
        const changes = (Array.isArray(entry.changes) ? entry.changes : []).filter(isDict) as unknown as Change[];
        return (
          <li className="grid gap-2 rounded-[10px] p-3.5 ring-1 ring-line ring-inset" data-history-entry="" key={`${text(entry.revision)}-${index}`}>
            <p className="m-0 flex items-center gap-2 text-label-sm text-foreground">
              <RiIcon className="text-lg text-soft-foreground" name="history-line" />
              <span>
                {fill(t("planHistoryEntry", "Revision {n} · {who} · {when}"), {
                  n: text(entry.revision) || "—",
                  who: text(entry.doctor_name) || fill(t("planHistoryDoctorId", "Doctor #{id}"), { id: text(entry.doctor_id) }),
                  when: text(entry.at) ? formatDateTime(lang, text(entry.at)) : "—",
                })}
              </span>
            </p>
            <ul className="m-0 grid list-none gap-1.5 p-0">
              {changes.map((change, i) => (
                <li className="flex flex-wrap items-baseline gap-x-2 gap-y-1 text-paragraph-sm" data-change={change.op} key={i}>
                  <Tag className={cn(change.op === "add" && "text-success", change.op === "remove" && "text-danger")}>
                    {change.op === "add" ? t("planHistoryAdded", "Added") : change.op === "remove" ? t("planHistoryRemoved", "Removed") : t("planHistoryChanged", "Changed")}
                  </Tag>
                  <span className="text-muted-foreground">{whereOf(change.path)}</span>
                  {change.op === "change" ? (
                    <span className="flex min-w-0 flex-wrap items-baseline gap-1.5 text-foreground">
                      <del className="text-muted-foreground">
                        <Clin>{valueText(change.before)}</Clin>
                      </del>
                      <span aria-hidden="true">→</span>
                      <ins className="no-underline">
                        <Clin>{valueText(change.after)}</Clin>
                      </ins>
                    </span>
                  ) : (
                    <span className="min-w-0 text-foreground">
                      <Clin>{valueText(change.op === "add" ? change.after : change.before)}</Clin>
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </li>
        );
      })}
    </ol>
  );
}
