"use client";
import { useCallback, useEffect, useRef, type ReactNode } from "react";
import { RiIcon } from "@/components/uz/align";
import { cn } from "@/lib/utils";

/** THE STICKY DOCTOR REVIEW PANEL (owner directive 2026-10-17, "Desktop
 * workstation"): beside the plan at ≥ 1440 px, a drawer below. Every line is
 * drawn from the server's own records (the review contract, the presentation
 * states, the revision, the gate's blockers); an absent record is stated as
 * unavailable, never filled in. Decisions are NOT taken here: an item jumps to
 * its place in the plan, or opens the safety bar where it is decided. */

export type RailTask = {
  id: string;
  title: string;
  severity: "critical" | "attention" | "none";
  severityLabel: string;
  /** Why it matters, in the server's words for the task (its code, localized). */
  why: string;
  blocks: boolean;
  /** The plan path the item points at, when the screen can show it. */
  jumpable: boolean;
};

export type RailCopy = {
  title: string; status: string; attention: string; attentionNone: string; jump: string; resolve: string;
  completeness: string; languages: string; evidence: string; evidenceNone: string;
  saved: string; saving: string; unsaved: string; readiness: string; ready: string; blocked: string;
  unavailable: string; open: string; close: string; blocksApproval: string;
};

export function PlanReviewRail({
  copy, stateBadge, revisionLabel, tasks, onJump, onResolve, decided, total, languages, stateLabels, evidence, saveState, approvable, blockers, onBlocker, open, onToggle, className,
}: {
  copy: RailCopy;
  stateBadge: ReactNode;
  revisionLabel: string | null;
  tasks: readonly RailTask[];
  onJump: (task: RailTask) => void;
  onResolve: (task: RailTask) => void;
  decided: number | null;
  total: number | null;
  /** locale → READY | MISSING | ... as the job read states them; null when the record has none. */
  /** Presentation state words by state code, in the interface language (Astra F-7). */
  stateLabels?: Readonly<Record<string, string>>;
  languages: ReadonlyArray<{ code: string; label: string; state: string }> | null;
  evidence: { claims: number; references: number } | null;
  saveState: "saved" | "saving" | "unsaved" | null;
  approvable: boolean | null;
  blockers: ReadonlyArray<{ id: string; label: string; target: string; more?: ReadonlyArray<{ target: string; label: string }> }>;
  onBlocker: (target: string) => void;
  /** Drawer state below the workstation breakpoint; ignored (always shown) beside the plan. */
  open: boolean;
  onToggle: (next: boolean) => void;
  className?: string;
}) {
  const unresolved = tasks.filter((task) => task.severity !== "none" || task.blocks);
  const panel = useRef<HTMLElement>(null);
  /* The drawer closes on Escape or Close and hands focus back to the control that opened
     it (WCAG 2.4.3) — from wherever focus was, inside the drawer included (Astra K-2b:
     Escape from inside dropped focus to the body). */
  const close = useCallback(() => {
    onToggle(false);
    requestAnimationFrame(() => document.querySelector<HTMLElement>("[data-plan-rail-toggle]")?.focus({ preventScroll: true }));
  }, [onToggle]);
  useEffect(() => {
    if (!open) return;
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") { event.preventDefault(); close(); } };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, [open, close]);
  return (
    <aside
      aria-label={copy.title}
      className={cn("plan-review-rail", className)}
      data-plan-rail-open={open ? "true" : "false"}
      data-plan-review-panel=""
      data-rail-unresolved={unresolved.length}
      id="plan-review-rail"
      ref={panel}
    >
      <div className="plan-rail-head">
        <h2 className="plan-rail-title">{copy.title}</h2>
        <button aria-label={copy.close} className="plan-rail-close" data-plan-rail-close="" onClick={close} type="button">
          <RiIcon aria-hidden="true" name="close-line" />
        </button>
      </div>
      <dl className="plan-rail-facts">
        <div data-rail-fact="status">
          <dt>{copy.status}</dt>
          <dd className="plan-rail-status" data-rail-value="">{stateBadge}{revisionLabel ? <span className="tabular-nums" data-rail-revision="">{revisionLabel}</span> : null}</dd>
        </div>
        <div data-rail-fact="completeness">
          <dt>{copy.completeness}</dt>
          <dd className="tabular-nums" data-rail-value="" data-rail-completeness={total === null ? "unavailable" : `${decided}/${total}`}>
            {total === null ? copy.unavailable : `${decided} / ${total}`}
          </dd>
        </div>
        <div data-rail-fact="languages">
          <dt>{copy.languages}</dt>
          <dd data-rail-value="">
            {languages ? (
              <span className="plan-rail-languages">
                {languages.map((row) => (
                  <span className="plan-rail-language" data-rail-language={row.code} data-rail-language-state={row.state} key={row.code}>
                    <RiIcon aria-hidden="true" className={row.state === "READY" ? "text-success" : "text-warning-soft-foreground"} name={row.state === "READY" ? "checkbox-circle-fill" : "error-warning-line"} />
                    {row.label}
                    {/* The state in words, not by icon and colour alone (Astra F-7). */}
                    <span className="sr-only" data-rail-language-state-label="">{": " + (stateLabels?.[row.state] ?? row.state)}</span>
                  </span>
                ))}
              </span>
            ) : copy.unavailable}
          </dd>
        </div>
        <div data-rail-fact="evidence">
          <dt>{copy.evidence}</dt>
          <dd className="tabular-nums" data-rail-value="" data-rail-evidence={evidence ? `${evidence.claims}/${evidence.references}` : "none"}>
            {evidence && (evidence.claims || evidence.references) ? `${evidence.claims} · ${evidence.references}` : copy.evidenceNone}
          </dd>
        </div>
        <div data-rail-fact="save">
          <dt>{copy.saved}</dt>
          <dd data-rail-value="" data-rail-save={saveState ?? "unavailable"}>
            {saveState === "saved" ? <><RiIcon aria-hidden="true" className="text-success" name="checkbox-circle-fill" /> {copy.saved}</>
              : saveState === "saving" ? copy.saving
                : saveState === "unsaved" ? copy.unsaved
                  : copy.unavailable}
          </dd>
        </div>
        <div data-rail-fact="readiness">
          <dt>{copy.readiness}</dt>
          <dd data-rail-value="" data-rail-readiness={approvable === null ? "unavailable" : approvable ? "ready" : "blocked"}>
            {approvable === null ? copy.unavailable : approvable ? (
              <><RiIcon aria-hidden="true" className="text-success" name="checkbox-circle-fill" /> {copy.ready}</>
            ) : (
              <span className="plan-rail-blockers">
                <span>{copy.blocked}</span>
                {blockers.map((blocker) => (
                  <span className="plan-rail-blocker" data-rail-blocker-targets={1 + (blocker.more?.length ?? 0)} key={blocker.id}>
                    <button className="plan-rail-link" data-rail-blocker={blocker.id} onClick={() => onBlocker(blocker.target)} type="button">
                      <RiIcon aria-hidden="true" name="lock-line" />{blocker.label}
                    </button>
                    {blocker.more?.map((extra) => (
                      <button className="plan-rail-link plan-rail-link-more" data-rail-blocker={blocker.id} data-rail-blocker-target={extra.target} key={extra.target} onClick={() => onBlocker(extra.target)} type="button">
                        <RiIcon aria-hidden="true" name="arrow-right-s-line" />{extra.label}
                      </button>
                    ))}
                  </span>
                ))}
              </span>
            )}
          </dd>
        </div>
      </dl>
      <section aria-labelledby="plan-rail-attention-title" className="plan-rail-attention" data-rail-attention={unresolved.length}>
        <h3 className="plan-rail-subtitle" id="plan-rail-attention-title">
          {copy.attention}
          <span className="plan-rail-count tabular-nums" data-rail-attention-count="">{unresolved.length}</span>
        </h3>
        {unresolved.length ? (
          <ol className="plan-rail-items">
            {unresolved.map((task) => (
              <li className="plan-rail-item" data-rail-task={task.id} data-rail-task-severity={task.severity} key={task.id}>
                <span className="plan-rail-item-head">
                  <RiIcon aria-hidden="true" className={task.severity === "critical" ? "text-danger" : "text-warning-soft-foreground"} name={task.severity === "critical" ? "alarm-warning-line" : "error-warning-line"} />
                  <span className="plan-rail-item-title">{task.title}</span>
                  <span className="plan-rail-item-severity">{task.severityLabel}</span>
                </span>
                <span className="plan-rail-item-why">{task.why}{task.blocks ? ` · ${copy.blocksApproval}` : ""}</span>
                <span className="plan-rail-item-actions">
                  {task.jumpable ? (
                    <button className="plan-rail-link" data-rail-jump={task.id} onClick={() => onJump(task)} type="button">
                      <RiIcon aria-hidden="true" name="arrow-right-line" />{copy.jump}
                    </button>
                  ) : null}
                  <button className="plan-rail-link" data-rail-resolve={task.id} onClick={() => onResolve(task)} type="button">
                    <RiIcon aria-hidden="true" name="checkbox-line" />{copy.resolve}
                  </button>
                </span>
              </li>
            ))}
          </ol>
        ) : (
          <p className="plan-rail-empty" data-rail-attention-empty="">{copy.attentionNone}</p>
        )}
      </section>
    </aside>
  );
}

/** The drawer toggle shown in the section strip below the workstation breakpoint. */
export function PlanReviewRailToggle({ label, count, open, onToggle }: { label: string; count: number; open: boolean; onToggle: (next: boolean) => void }) {
  return (
    <button aria-controls="plan-review-rail" aria-expanded={open} className="plan-rail-toggle" data-plan-rail-toggle="" onClick={() => onToggle(!open)} type="button">
      <RiIcon aria-hidden="true" name="layout-right-line" />
      <span>{label}</span>
      {count ? <span className="plan-rail-count tabular-nums" data-plan-rail-toggle-count="">{count}</span> : null}
    </button>
  );
}
