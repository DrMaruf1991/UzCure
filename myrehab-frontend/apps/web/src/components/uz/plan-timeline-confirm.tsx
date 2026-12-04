"use client";

/**
 * The programme length the doctor must confirm before approval.
 *
 * The pipeline keeps an authored programme length the verifier did not accept
 * (instead of failing the whole plan, which is what 13 staging jobs did) and
 * marks it `__meta.artifact.timeline.state == "AWAITING_DOCTOR"`. Approval is
 * refused until the doctor confirms it: an ordinary revision-bound edit that
 * carries `plan_metadata.timeline_confirmed: true`, optionally with changed
 * programme weeks and exact multi-phase day counts. The server derives a single
 * phase from programme weeks, retains multi-phase days, and records the
 * confirmation in `__meta.timeline_confirmation` (approval_use_case.py).
 */
import { useState } from "react";

import { Button } from "@/components/uz/primitives";
import { Callout } from "@/components/uz/plan-review-parts";
import { Field, Input } from "@/components/uz/ui/field";
import { useLanguage } from "@/lib/i18n";
import { PLAN_TIMELINE_COPY, timelineDayLabel, timelineWeekLabel } from "@/lib/plan-timeline-copy";

type Dict = Record<string, unknown>;
const MAX_WEEKS = 52;
const MAX_PHASE_DAYS = 3650;

const dict = (value: unknown): Dict => (value && typeof value === "object" && !Array.isArray(value) ? (value as Dict) : {});

/** True while the generated programme length still waits for the doctor. */
export function timelineAwaitingDoctor(result: Dict): boolean {
  const meta = dict(result.__meta);
  return dict(dict(meta.artifact).timeline).state === "AWAITING_DOCTOR" && dict(meta.timeline_confirmation).state !== "CONFIRMED";
}

const stated = (value: unknown): string => typeof value === "number" || typeof value === "string" ? String(value) : "";
const wholeWithin = (value: string, max: number): boolean => value.trim() !== "" && Number.isInteger(Number(value)) && Number(value) >= 1 && Number(value) <= max;

export function TimelineConfirm({
  phases,
  metadata,
  planLanguage,
  busy,
  onConfirm,
}: {
  phases: Dict[];
  metadata: Dict;
  planLanguage: string;
  busy: boolean;
  onConfirm: (mutate: (draft: Dict) => void) => Promise<boolean>;
}) {
  const { t, lang } = useLanguage();
  const copy = PLAN_TIMELINE_COPY[lang];
  const [weeks, setWeeks] = useState(stated(metadata.total_duration_weeks));
  const [phaseDays, setPhaseDays] = useState(phases.map((phase) => stated(phase.duration_days)));
  const multi = phases.length > 1;
  const validWeeks = wholeWithin(weeks, MAX_WEEKS);
  const validDays = phaseDays.every((days) => wholeWithin(days, MAX_PHASE_DAYS));
  const valid = validWeeks && (!multi || validDays);
  const totalDays = multi && validDays ? phaseDays.reduce((sum, days) => sum + Number(days), 0) : null;

  const submit = async () => {
    if (busy || !valid) return;
    await onConfirm((draft) => {
      const meta = dict(draft.plan_metadata);
      draft.plan_metadata = meta;
      meta.total_duration_weeks = Number(weeks);
      const rows = Array.isArray(draft.phases) ? (draft.phases as Dict[]) : [];
      rows.forEach((phase, index) => {
        if (multi && index < phaseDays.length) {
          const days = Number(phaseDays[index]);
          if (days !== Number(phases[index]?.duration_days)) phase.duration = timelineDayLabel(days, planLanguage);
          phase.duration_days = days;
        } else if (!multi && Number(weeks) !== Number(metadata.total_duration_weeks)) {
          // The backend derives a single phase from programme weeks.
          phase.duration = timelineWeekLabel(Number(weeks), planLanguage);
        }
      });
      meta.timeline_confirmed = true;
    });
  };

  return (
    <Callout data-timeline-confirm="" label={t("planTimelineAwaitingTitle", "Programme length awaiting your confirmation")} tone="warning">
      <div className="grid gap-3">
        <p className="m-0">{copy.body}</p>
        <div className="grid gap-3 sm:grid-cols-2">
          <Field error={validWeeks ? undefined : copy.invalidWeeks} label={t("planTimelineWeeks", "Programme length, weeks")}>
            {(control) => <Input {...control} data-timeline-weeks={0} disabled={busy} inputMode="numeric" min={1} max={MAX_WEEKS} step={1} type="number" value={weeks} onChange={(event) => setWeeks(event.target.value)} />}
          </Field>
          {multi ? phaseDays.map((value, index) => (
            <Field key={index} error={wholeWithin(value, MAX_PHASE_DAYS) ? undefined : copy.invalidDays} label={copy.phaseDays.replace("{n}", String(index + 1))}>
              {(control) => <Input {...control} data-timeline-days={index} disabled={busy} inputMode="numeric" min={1} max={MAX_PHASE_DAYS} step={1} type="number" value={value} onChange={(event) => setPhaseDays((current) => current.map((days, i) => i === index ? event.target.value : days))} />}
            </Field>
          )) : null}
        </div>
        {totalDays !== null ? <p className="m-0 text-paragraph-sm text-muted-foreground tabular-nums">{copy.totalDays(totalDays)}</p> : null}
        <div className="flex flex-wrap justify-end gap-2">
          <Button data-timeline-confirm-submit="" disabled={busy || !valid} onClick={submit} size="sm" variant="primary">
            {t("planTimelineConfirm", "Confirm programme length")}
          </Button>
        </div>
      </div>
    </Callout>
  );
}
