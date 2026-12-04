"use client";

/**
 * THE REVIEW, ONCE (UI-R1, roots ledger 2026-10-11).
 *
 * The server's `review.decision_queue` is the one list of what the doctor
 * must decide. Each task is drawn by exactly one record here, and the
 * decision it allows is made inside that record: the dispositions of its own
 * finding ids, the acute activation note, the confirmations, the media answer.
 *
 * WHAT THIS REPLACES. The plan screen drew this queue AND a list it built
 * itself from `result.findings` (grouped by the client, with its own radios),
 * plus a callout per acute / source / self-check / disclosure task and a
 * standalone evidence-gap list: one review record in up to three places and
 * three counts for one review (stroke, staging 2026-10-11: 30 queue rows,
 * 40 finding rows; index 40, queue 30). Grouping is the server's
 * (`task.finding_ids`); counts are `review.counts`; nothing is re-derived.
 *
 * plan-review/1.2.0 (engine a38225d, UI-R9): `decision_queue` holds the
 * decisions only, each a full record with its control, decided once.
 * `review.notes` holds every other record, read-only: an `editable_field` note
 * is completed where it is in the plan and confirmed by approving (a quiet
 * marker at its place: the exercise row, the phase criteria, the programme
 * length); a `record` note is one line under the collapsed "Evidence notes
 * (n)". There is no media task: the exercise row states its video.
 */
import { useState, type ReactNode } from "react";

import { RiIcon } from "@/components/uz/align";
import { Clin } from "@/components/uz/plan-doc-lang";
import { DisclosureConfirm, PlanSafetyReview, SourcePreparationReview } from "@/components/uz/plan-safety-review";
import { fill, useLanguage } from "@/lib/i18n";
import type { PlanReview, ReviewDecisionItem } from "@/lib/plan-review-contract";
import { planRefusalReasonText } from "@/lib/plan-refusal-copy";
import { PLAN_REVIEW_QUEUE_COPY } from "@/lib/plan-review-queue-copy";
import { queueTaskContext, queueTaskDecision, queueTaskInvalidated } from "@/lib/plan-review-queue";
import { PLAN_REVIEW_TASKS_COPY } from "@/lib/plan-review-tasks-copy";
import { cn } from "@/lib/utils";

type Dict = Record<string, unknown>;

/** One server finding as the screen words it, read by its id (never grouped here). */
export type TaskFinding = {
  finding_id: string;
  headline: string;
  subject: string;
  subjectLang?: string;
  detail: string;
  detailLang?: string;
  claimPath: string;
  /** Set when the server says the exercise this finding is about is not delivered (findings[i].exercise.delivered === false). */
  where?: string;
  /** The external evidence this finding records as not read (result.evidence_gaps by finding_id). */
  gap?: { domain: string; items: string[] };
};

export type PlanReviewTasksProps = {
  review: PlanReview;
  result: Dict;
  editable: boolean;
  busy: boolean;
  findingOf: (id: string) => TaskFinding | null;
  /** The disposition control for the task's own finding ids, or null when the doctor cannot decide here. */
  decision: (task: ReviewDecisionItem, label: string) => ReactNode;
  /** Where a plan path is, in words, or "" when the screen cannot place it. */
  whereOf: (path: string) => string;
  /** Move to a plan path, or false when it is not on this screen. */
  canShow: (path: string) => boolean;
  show: (path: string) => void;
  onConfirm: (mutate: (draft: Dict) => void) => Promise<boolean>;
  /** Bodies only the workspace can draw (its timeline and start-date editors, a draft exercise). */
  bodyFor?: (task: ReviewDecisionItem) => ReactNode | undefined;
  /** The approval form's id, for a task decided there (a critical interaction acknowledgement). */
  decisionFormId?: string;
  /** False when the screen has no place to mark the programme-length note (no duration in the head). */
  timelinePlaced?: boolean;
  /** Whether the plan on screen marks this editable note at its place (else it is read among the notes). */
  isPlaced?: (task: ReviewDecisionItem) => boolean;
};

const DISPOSITION_ACTIONS = ["acknowledged", "amended", "stopped"];
/* Editable notes the screen states in a place of their own: the overview's
   start date and the safety tab's records (acute review, source preparation,
   disclosure). Every other editable note is marked at its row or read here. */
export const OWN_PLACE: ReadonlySet<string> = new Set(["start_date", "acute_review", "source_preparation", "disclosure"]);
const SUBJECTS_SHOWN = 2;

function TaskHead({ task, title, editable }: { task: ReviewDecisionItem; title: string; editable: boolean }) {
  const { lang } = useLanguage();
  const copy = PLAN_REVIEW_QUEUE_COPY[lang];
  const invalidated = queueTaskInvalidated(task);
  const decision = queueTaskDecision(task, lang);
  /* A safety decision states its severity and whether it is decided; an
     editable field is only its title (its group says what it is: each fact
     once, no per-item status boilerplate). */
  /* Only a safety decision is decided here (Astra F-2: an editable_field task that
     blocks approval was headed "Safety decisions" and offered "Decide", an action its
     allowed_actions do not hold); an editable field is completed in the plan. */
  const decides = task.gate === "safety_decision";
  return (
    <div className="grid gap-0.5">
      <h3 className="m-0 flex flex-wrap items-baseline gap-x-2 text-label-sm text-foreground">
        <span>{title}</span>
        {decides ? (
          <span className={cn("text-paragraph-xs font-normal", task.severity === "critical" ? "text-danger" : task.severity === "attention" ? "text-warning-soft-foreground" : "text-muted-foreground")} data-review-task-severity-label="">
            {copy.severity[task.severity]}
          </span>
        ) : null}
        {decides ? <span className="text-paragraph-xs font-normal text-muted-foreground" data-review-task-decision="">{decision}</span> : null}
        {/* Whether a finding blocks approval is said only while the plan can be approved: a
            replaced draft's readiness names only EPISODE_NOT_CURRENT, so every finding read
            "Does not block approval" (staging, 2026-10-21). */}
        {decides && editable ? <span className="text-paragraph-xs font-normal text-muted-foreground" data-review-task-blocks-label="">{task.blocks_approval ? copy.blocks : copy.doesNotBlock}</span> : null}
      </h3>
      {invalidated ? <p className="m-0 text-paragraph-xs text-warning-soft-foreground" data-review-task-invalidated="">{decision === copy.noDecision ? copy.invalidated : copy.invalidatedThenReviewed}</p> : null}
    </div>
  );
}

/* One way to each place: targets that name the same place (a phase's
   duration in weeks and in days) are one link, to the first of them. */
function placesOf(paths: string[], labelOf: (path: string) => string): Array<[string, string]> {
  const places = new Map<string, string>();
  for (const path of paths) {
    const label = labelOf(path);
    if (!places.has(label || path)) places.set(label || path, path);
  }
  return [...places.entries()].map(([key, path]) => [key === path ? "" : key, path]);
}

function ShowLink({ path, label, props }: { path: string; label: string; props: PlanReviewTasksProps }) {
  const { lang } = useLanguage();
  const copy = PLAN_REVIEW_TASKS_COPY[lang];
  if (!props.canShow(path)) return label ? <span className="text-paragraph-xs text-muted-foreground" data-review-task-where="">{label}</span> : null;
  return (
    <button
      className="inline-flex min-h-8 items-center gap-1 rounded-sm text-left text-label-xs text-primary underline-offset-4 hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring print:hidden"
      data-review-task-show={path}
      onClick={() => props.show(path)}
      type="button"
    >
      {label || copy.goTo}
      <RiIcon aria-hidden="true" name="arrow-right-up-line" />
    </button>
  );
}

function FindingTask({ task, props }: { task: ReviewDecisionItem; props: PlanReviewTasksProps }) {
  const { lang } = useLanguage();
  const copy = PLAN_REVIEW_TASKS_COPY[lang];
  const [all, setAll] = useState(false);
  const findings = task.finding_ids.map((id) => props.findingOf(id)).filter((row): row is TaskFinding => row !== null);
  const headlines = [...new Set(findings.map((row) => row.headline).filter(Boolean))];
  const subjects = [...new Map(findings.filter((row) => row.subject).map((row) => [`${row.subjectLang}:${row.subject}`, row])).values()];
  const shown = subjects;
  const details = [...new Map(findings.filter((row) => row.detail).map((row) => [`${row.detailLang}:${row.detail}`, row])).values()];
  const places = [...new Map(findings.map((row) => [row.where ?? props.whereOf(row.claimPath), row.claimPath] as const).filter(([where]) => where)).entries()];
  const gaps = findings.filter((row) => row.gap);
  const label = [headlines[0], subjects[0]?.subject].filter(Boolean).join(" — ");
  return (
    <>
      {/* An editable field is titled by its first headline (TaskHead); it is not repeated. */}
      {(task.gate === "safety_decision" || task.blocks_approval ? headlines : headlines.slice(1)).map((headline) => <p className="m-0 text-paragraph-sm text-foreground" data-review-task-headline="" key={headline}>{headline}</p>)}
      {gaps.map((row) => (
        <div className="grid gap-0.5 text-paragraph-sm" data-evidence-gap={row.finding_id} key={`gap-${row.finding_id}`}>
          <p className="m-0"><span className="text-muted-foreground">{copy.evidenceArea}: </span><Clin>{row.gap!.domain}</Clin></p>
          {row.gap!.items.length ? <p className="m-0"><span className="text-muted-foreground">{copy.evidenceItems}: </span><Clin>{row.gap!.items.join(", ")}</Clin></p> : null}
        </div>
      ))}
      {shown.length ? (
        <ul className="m-0 grid list-none gap-1 p-0">
          {shown.map((row, index) => (
            <li className="text-paragraph-sm text-foreground [overflow-wrap:anywhere]" data-finding={row.finding_id} data-review-task-subject="" hidden={!all && index >= SUBJECTS_SHOWN} key={`${row.subjectLang}:${row.subject}`}>
              <q lang={row.subjectLang}>{row.subject}</q>
            </li>
          ))}
        </ul>
      ) : null}
      {subjects.length > SUBJECTS_SHOWN ? (
        <button aria-expanded={all} className="inline-flex min-h-8 w-fit items-center text-label-xs text-primary print:hidden" data-review-task-more="" onClick={() => setAll(!all)} type="button">
          {all ? copy.showLess : fill(copy.showMore, { n: subjects.length - SUBJECTS_SHOWN })}
        </button>
      ) : null}
      {details.map((row) => (
        <p className="m-0 text-paragraph-xs text-muted-foreground [overflow-wrap:anywhere]" data-review-task-detail="" key={`${row.detailLang}:${row.detail}`} lang={row.detailLang}>{row.detail}</p>
      ))}
      {places.length ? <p className="m-0 flex flex-wrap gap-x-3">{places.map(([where, path]) => <ShowLink key={path} label={where} path={path} props={props} />)}</p> : null}
      {/* A disposition is asked only where the server makes it a decision. */}
      {task.gate === "safety_decision" ? props.decision(task, label || PLAN_REVIEW_QUEUE_COPY[lang].kinds[task.kind]) : null}
    </>
  );
}

/* THE RECORD'S OWN FINDINGS, WORDED (web r9): the acute review is decided on
   the signed safety record above, and the server's findings that make it a
   decision (ACUTE_SIGNAL_PRESENT, ACUTE_RISK_UNRESOLVED, CLINICAL_SAFETY_REVIEW)
   are stated inside the same record, each headline and detail once. */
function TaskFindingDetails({ task, props }: { task: ReviewDecisionItem; props: PlanReviewTasksProps }) {
  const { lang } = useLanguage();
  const findings = task.finding_ids.map((id) => props.findingOf(id)).filter((row): row is TaskFinding => row !== null);
  const lines = [...new Map(findings.map((row) => [`${row.headline}|${row.detailLang}:${row.detail}`, row])).values()].filter((row) => row.headline || row.detail);
  if (!lines.length) return null;
  return (
    <details className="group/findings min-w-0 text-paragraph-sm" data-review-task-findings={lines.length}>
      <summary className="inline-flex min-h-8 cursor-pointer list-none items-center gap-1.5 text-label-xs text-muted-foreground hover:text-foreground print:hidden [&::-webkit-details-marker]:hidden">
        <RiIcon aria-hidden="true" className="text-base transition-transform duration-200 group-open/findings:rotate-90 motion-reduce:transition-none" name="arrow-right-s-line" />
        {PLAN_REVIEW_TASKS_COPY[lang].details}
      </summary>
      <ul className="m-0 mt-1 grid list-none gap-1.5 p-0 pl-6">
        {lines.map((row) => (
          <li className="grid gap-0.5" data-finding={row.finding_id} data-review-task-finding="" key={`${row.headline}|${row.detail}`}>
            {row.headline ? <span className="text-foreground">{row.headline}</span> : null}
            {row.detail ? <span className="text-paragraph-xs text-muted-foreground [overflow-wrap:anywhere]" lang={row.detailLang}>{row.detail}</span> : null}
          </li>
        ))}
      </ul>
    </details>
  );
}

function TaskBody({ task, props }: { task: ReviewDecisionItem; props: PlanReviewTasksProps }) {
  const { lang } = useLanguage();
  const copy = PLAN_REVIEW_TASKS_COPY[lang];
  const custom = props.bodyFor?.(task);
  if (custom !== undefined) return <>{custom}</>;
  const common = { result: props.result, review: props.review, editable: props.editable, busy: props.busy, bare: true } as const;
  switch (task.kind) {
    case "acute_review": return <><PlanSafetyReview {...common} onDecide={props.onConfirm} /><TaskFindingDetails props={props} task={task} /></>;
    case "source_preparation": return <SourcePreparationReview {...common} onConfirm={props.onConfirm} />;
    case "disclosure": return <DisclosureConfirm {...common} onConfirm={props.onConfirm} />;
    case "finding_group":
    case "safety_alert": return <FindingTask props={props} task={task} />;
    case "critical_interaction":
      return (
        <>
          <p className="m-0 flex flex-wrap gap-x-3">{placesOf(task.targets, props.whereOf).map(([label, path]) => <ShowLink key={path} label={label} path={path} props={props} />)}</p>
          {props.decisionFormId ? <a className="text-label-xs text-primary" data-review-task-decide-in-form="" href={`#${props.decisionFormId}`}>{copy.decideInForm}</a> : null}
        </>
      );
    default:
      return (
        <>
          {/* THE REASON, IN WORDS (Astra A-02, 2026-10-16): a required-content
              task (DRAFT_HAS_NO_PLAN, NO_EXERCISE, REQUIRED_SECTION_BLANK) is the
              only place its blocker is shown ("each fact once", the decision bar
              names only blockers without a task), and it showed its targets with
              no reason. The server's own reason sentence, in the interface
              language, is stated here. */}
          {task.kind === "required_content" && task.blocking_reason ? (
            <p className="m-0 text-paragraph-sm text-foreground" data-review-task-reason={task.blocking_reason}>
              {planRefusalReasonText(task.blocking_reason, lang)}
            </p>
          ) : null}
          <p className="m-0 flex flex-wrap gap-x-3">{placesOf(task.targets, (path) => props.whereOf(path) || queueTaskContext(task, lang)).map(([label, path]) => <ShowLink key={path} label={label} path={path} props={props} />)}</p>
        </>
      );
  }
}

/** One read-only line of the collapsed notes: what was recorded, about what. */
type NoteLine = { id: string; task: string; text: string; subject: string; subjectLang?: string; details: Array<{ text: string; lang?: string }>; findingIds: string[] };

/* THE NOTES: every gate=record item, and an editable item the plan has no place
   for, as read-only lines under ONE collapsed line. No control, no status, no
   "open". A subject already said is not said again (case-insensitive: the
   registry's "Effortful Swallow" and the plan's "Effortful swallow" are one). */
export function reviewNoteLines(tasks: readonly ReviewDecisionItem[], findingOf: (id: string) => TaskFinding | null, kindLabel: (task: ReviewDecisionItem) => string): NoteLine[] {
  const lines: NoteLine[] = [];
  const said = new Set<string>();
  for (const task of tasks) {
    const findings = task.finding_ids.map((id) => findingOf(id)).filter((row): row is TaskFinding => row !== null);
    /* A note whose findings have nothing left to say here (their statement is
       already on the screen: the abstention alert states the draft's cause)
       adds no line; a line that read only the task's kind said nothing. */
    if (findings.length && !findings.some((row) => row.headline || row.detail || row.subject)) continue;
    const text = findings.map((row) => row.headline).find(Boolean) || kindLabel(task);
    const subjects = findings.filter((row) => row.subject);
    const fresh = subjects.filter((row) => !said.has(row.subject.trim().toLowerCase()));
    const key = `${text.trim().toLowerCase()}|${fresh.map((row) => row.subject.trim().toLowerCase()).join("|")}`;
    /* The server's detail for the line's findings, each sentence once on the
       list (web r9: a note was read as its headline only, its detail lost). */
    const details = [...new Map(findings.filter((row) => row.detail && !said.has(`detail:${row.detailLang}:${row.detail}`)).map((row) => [`${row.detailLang}:${row.detail}`, { text: row.detail, lang: row.detailLang }])).values()];
    /* Nothing new to say (the same headline about subjects already named, and no new detail): no line. */
    if ((said.has(key) || (subjects.length && !fresh.length)) && !details.length) continue;
    said.add(key);
    for (const row of fresh) said.add(row.subject.trim().toLowerCase());
    for (const detail of details) said.add(`detail:${detail.lang}:${detail.text}`);
    lines.push({ id: task.id, task: task.id, text, subject: fresh.map((row) => row.subject).join("; "), subjectLang: fresh[0]?.subjectLang, details, findingIds: findings.map((row) => row.finding_id) });
  }
  return lines;
}

function ReviewNotes({ lines }: { lines: NoteLine[] }) {
  const { lang } = useLanguage();
  const copy = PLAN_REVIEW_TASKS_COPY[lang];
  if (!lines.length) return null;
  return (
    <details className="group/notes min-w-0 text-paragraph-sm" data-review-notes={lines.length}>
      <summary className="inline-flex min-h-9 cursor-pointer list-none items-center gap-1.5 text-label-sm text-muted-foreground hover:text-foreground print:hidden [&::-webkit-details-marker]:hidden">
        <RiIcon aria-hidden="true" className="text-base transition-transform duration-200 group-open/notes:rotate-90 motion-reduce:transition-none" name="arrow-right-s-line" />
        {fill(copy.notes, { n: lines.length })}
      </summary>
      <ul className="m-0 mt-1 grid list-none gap-1.5 p-0 pl-6">
        {lines.map((line) => (
          <li className="grid min-w-0 gap-0.5 text-paragraph-sm text-foreground [overflow-wrap:anywhere]" data-finding-ids={line.findingIds.join(" ")} data-review-note={line.task} key={line.id}>
            <span>
              {line.text}
              {line.subject ? <span className="text-muted-foreground"> — <q lang={line.subjectLang}>{line.subject}</q></span> : null}
            </span>
            {line.details.map((detail) => <span className="text-paragraph-xs text-muted-foreground" data-review-note-detail="" key={`${detail.lang}:${detail.text}`} lang={detail.lang}>{detail.text}</span>)}
          </li>
        ))}
      </ul>
    </details>
  );
}

/* THE REVIEW PANEL HOLDS THE SERVER'S DECISIONS ONLY (UI-R9, plan-review/1.2.0).
   Every decision_queue item is decided here, once; a review.notes item is
   read: an editable one is completed where it is in the plan and confirmed by
   approving (a quiet marker at its place), a record is one line under
   "Evidence notes (n)". A missing video is never a task: the exercise row
   states it and offers Add video. No count but the decisions. */
export function PlanReviewTasks(props: PlanReviewTasksProps) {
  const { lang } = useLanguage();
  const copy = PLAN_REVIEW_QUEUE_COPY[lang];
  const { review } = props;
  /* plan-review/1.2.0 (engine a38225d, UI-R9): decision_queue holds the
     decisions only; every other record is a read-only note. */
  const decisions = review.decision_queue;
  /* The heading is the gate the server put on these items (safety_decision first when
     mixed); an item of another gate names its own gate (Astra F-2). */
  const headGate: ReviewDecisionItem["gate"] = decisions.some((task) => task.gate === "safety_decision") ? "safety_decision" : (decisions[0]?.gate ?? "safety_decision");
  /* An editable note with no place on this screen is still read, among the notes. */
  const placed = props.isPlaced ?? ((task: ReviewDecisionItem) => task.targets.some((path) => props.canShow(path)));
  /* An editable note the screen marks nowhere is read here, never dropped:
     the programme length when the head states no duration, and any other
     editable note (a finding group, an exercise draft, ...) with no row or
     phase on screen to mark. The start date is the overview's own editor. */
  const placeless = review.notes.filter((task) => task.gate === "editable_field" && (task.kind === "timeline" ? props.timelinePlaced === false : !OWN_PLACE.has(task.kind) && !placed(task)));
  const notes = reviewNoteLines(
    [...review.notes.filter((task) => task.gate === "record"), ...placeless],
    props.findingOf,
    (task) => copy.kinds[task.kind],
  );
  return (
    <section aria-labelledby="plan-review-queue-title" className="grid min-w-0 gap-4 outline-none" data-plan-review-queue="" data-review-decisions={decisions.length} data-review-revision={review.revision} id="plan-review-queue" tabIndex={-1}>
      <h2 className="m-0 text-label-md text-foreground" id="plan-review-queue-title">{copy.gates[headGate]}</h2>
      {decisions.length ? (
        <ol className="m-0 grid list-none divide-y divide-line p-0" data-review-decisions-list="">
          {decisions.map((task) => (
            <li
              className="grid min-w-0 gap-2 py-3"
              data-review-record={task.id}
              data-review-task={task.id}
              data-review-task-blocks={task.blocks_approval}
              data-review-task-gate={task.gate}
              data-review-task-kind={task.kind}
              data-review-task-severity={task.severity}
              key={task.id}
            >
              {task.gate !== headGate ? <p className="m-0 text-paragraph-xs text-muted-foreground" data-review-task-gate-label={task.gate}>{copy.gates[task.gate]}</p> : null}
              <TaskHead editable={props.editable} task={task} title={copy.kinds[task.kind]} />
              <TaskBody props={props} task={task} />
            </li>
          ))}
        </ol>
      ) : (
        <p className="m-0 text-paragraph-sm text-muted-foreground" data-review-nothing="">{copy.nothingToDecide}</p>
      )}
      <ReviewNotes lines={notes} />
    </section>
  );
}

export const TASK_DISPOSITIONS = DISPOSITION_ACTIONS;
