"use client";

import type { ReactNode } from "react";
import { RiIcon } from "@/components/uz/align";
import { Clin } from "@/components/uz/plan-doc-lang";

/** One disclosure owns the plan's safety/review material. Its summary never
 * substitutes a client assessment for the supplied current acute concerns. */
export function PlanSafetyBar({ title, summary, total, acute, children }: {
  title: string;
  summary: string;
  total?: number;
  acute: readonly string[];
  children: ReactNode;
}) {
  return (
    <details className="plan-safety-bar" data-plan-safety-bar="" data-current-acute={acute.length ? "true" : "false"} id="plan-safety-bar">
      <summary data-plan-safety-toggle="">
        <RiIcon aria-hidden="true" name={acute.length ? "alarm-warning-line" : "shield-check-line"} />
        <span className="plan-safety-bar-title">{title}</span>
        <span className="plan-safety-bar-status" data-plan-attention-count={total}>{summary}</span>
        <RiIcon aria-hidden="true" className="plan-safety-bar-chevron" name="arrow-down-s-line" />
        {acute.length ? <span className="plan-current-acute" data-plan-current-acute="" role="alert">{acute.map((value, index) => <span key={index}><Clin>{value}</Clin></span>)}</span> : null}
      </summary>
      <div className="plan-safety-bar-content" data-plan-safety-content="">{children}</div>
    </details>
  );
}
