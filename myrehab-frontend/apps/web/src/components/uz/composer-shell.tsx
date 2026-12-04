"use client";

/**
 * The plan composer's frame, shared by its three screens (case input,
 * generation, plan review), drawn the Align UI way: a rail on the left with
 * the flow's vertical stepper and whatever that screen keeps beside its work,
 * and one panel on the right holding the work itself.
 *
 * On a wide screen both fill the workspace height and scroll inside
 * themselves; below xl the panel comes first, the stepper shrinks to the
 * inline one at the panel's head, and the rail follows the panel.
 */
import type { HTMLAttributes, ReactNode, Ref } from "react";

import { useLanguage, type LanguageCode } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { Divider, KeyIcon, VerticalStepper, type StepState } from "./align";
import { RehabWorkflowSteps, WORKFLOW_STEPS_COPY } from "./rehab-workflow-steps";

const SHELL_COPY: Record<LanguageCode, { title: string; subtitle: string; descriptions: readonly [string, string, string] }> = {
  en: { title: "New plan", subtitle: "Rehabilitation plan in three steps", descriptions: ["Patient and case history", "Clinical stages, one by one", "Confirm and send to the patient"] },
  uz: { title: "Yangi reja", subtitle: "Reabilitatsiya rejasi uch qadamda", descriptions: ["Bemor va kasallik tarixi", "Klinik bosqichlar birma-bir", "Tasdiqlash va bemorga yuborish"] },
  ru: { title: "Новый план", subtitle: "План реабилитации в три шага", descriptions: ["Пациент и история болезни", "Клинические этапы по порядку", "Подтверждение и отправка пациенту"] },
  "uz-Cyrl": { title: "Янги режа", subtitle: "Реабилитация режаси уч қадамда", descriptions: ["Бемор ва касаллик тарихи", "Клиник босқичлар бирма-бир", "Тасдиқлаш ва беморга юбориш"] },
};

const STAGES = ["input", "progress", "plan"] as const;

export function ComposerShell({
  current,
  rail,
  children,
  className,
  panelClassName,
  compact = false,
  ref,
  ...props
}: HTMLAttributes<HTMLDivElement> & {
  ref?: Ref<HTMLDivElement>;
  current: (typeof STAGES)[number];
  /** What this screen keeps beside its work, under the stepper. */
  rail?: ReactNode;
  panelClassName?: string;
  /** The plan's frame: the workflow pane is the ONE scroller, so the frame
   *  takes its natural height, with steps and section navigation above the
   *  full-width panel. The panel never scrolls inside itself. The input
   *  and progression screens keep the height-filling frame (they are sized
   *  from the viewport by design, rehab-generation.css). */
  compact?: boolean;
  "data-screen"?: string;
}) {
  const { lang } = useLanguage();
  const copy = SHELL_COPY[lang] ?? SHELL_COPY.en;
  const steps = WORKFLOW_STEPS_COPY[lang as keyof typeof WORKFLOW_STEPS_COPY] ?? WORKFLOW_STEPS_COPY.en;
  const active = STAGES.indexOf(current);
  return (
    <div
      ref={ref}
      data-plan-frame={compact ? "" : undefined}
      className={cn(
        "grid min-w-0 gap-section",
        /* Plan review uses the full content width. Its workflow and section
           navigation share a horizontal bar above the document. */
        compact ? "plan-composer-frame grid-cols-[minmax(0,1fr)]" : "xl:grid-cols-[17.5rem_minmax(0,1fr)] xl:h-full xl:min-h-[38rem]",
        className,
      )}
      {...props}
    >
      {/* The plan's frame without a rail draws no aside: its head carries the
          screen's place in the flow (UI-R5: the first exercise above the fold). */}
      {compact && !rail ? null : <aside
        aria-label={copy.title}
        className={cn(
          "order-2 min-w-0 flex-col gap-4 rounded-xl bg-surface-1 p-2.5 pb-4 shadow-regular-xs ring-1 ring-line ring-inset",
          compact
            ? "plan-composer-outline order-none flex"
            : "flex xl:order-none xl:min-h-0 xl:overflow-y-auto",
        )}
        data-composer-rail=""
        /* The rail scrolls on its own from xl (overflow-y-auto), so it must take
           keyboard focus to be scrolled without a pointer (WCAG 2.1.1, axe
           scrollable-region-focusable); it is already named by aria-label. */
        tabIndex={compact ? undefined : 0}
      >
        <div data-plan-workflow-steps={compact ? "" : undefined} className={compact ? "plan-composer-steps hidden shrink-0 md:block" : "hidden gap-3 xl:grid"}>
          {compact ? null : (
          <div className="flex items-center gap-3 px-1.5 pt-1.5">
            <KeyIcon name="file-add-line" tone="primary" />
            <div className="grid min-w-0 gap-0.5">
              <p className="m-0 truncate text-label-md text-foreground">{copy.title}</p>
              <p className="m-0 line-clamp-2 text-paragraph-xs text-muted-foreground">{copy.subtitle}</p>
            </div>
          </div>
          )}
          {compact ? (
            <div className="rounded-[10px] bg-weak px-2.5 py-2">
              <RehabWorkflowSteps compact current={current} variant="inline" />
            </div>
          ) : (
          <div className="rounded-[10px] bg-weak p-1.5">
            <VerticalStepper
              label={steps.label}
              steps={STAGES.map((stage, index) => ({
                id: stage,
                title: steps.steps[index],
                description: copy.descriptions[index],
                state: (index < active ? "completed" : index === active ? "active" : "default") as StepState,
              }))}
            />
          </div>
          )}
        </div>
        {rail ? (
          <>
            {!compact ? <Divider className="hidden xl:block" /> : null}
            {rail}
          </>
        ) : null}
      </aside>}

      <div
        data-plan-document-panel={compact ? "" : undefined}
        className={cn(
          "order-1 flex min-w-0 flex-col rounded-xl bg-surface-1 shadow-regular-xs ring-1 ring-line ring-inset",
          "xl:order-none",
          !compact && "xl:min-h-0",
          /* The plan's frame fills the viewport below the top bar, so its
             decision bar sits at the foot of the screen even on a short tab
             (owner reference: the bottom bar is always at the bottom). */
          compact && "relative min-h-[calc(100dvh-var(--uz-topbar-height,4rem)-1rem)]",
          panelClassName,
        )}
      >
        <div className={cn("px-5 pt-4 sm:px-6", compact ? "md:hidden" : "xl:hidden")}>
          <RehabWorkflowSteps current={current} variant="inline" />
        </div>
        {children}
      </div>
    </div>
  );
}
