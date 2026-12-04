"use client";

import { useEffect, useState } from "react";
import { useLanguage } from "@/lib/i18n";
import { formatDateTime } from "@/lib/i18n/datetime";
import { generationDeadlineState } from "@/lib/generation-deadline";
import { monotonicNow, type ClockAnchor } from "@/lib/poll-clock";

/** `2:42` from whole seconds, the elapsed clock's shape. */
function remainingLabel(seconds: number): string {
  const whole = Math.max(0, seconds);
  return `${Math.floor(whole / 60)}:${String(whole % 60).padStart(2, "0")}`;
}

/* THE SERVER'S TIME LIMIT FOR THIS GENERATION (OBS-01; lib/generation-deadline.ts).
   It re-renders itself each second and nothing else; the deadline and the
   clock it is counted against are both the server's. */
export function GenerationDeadline({ deadlineAt, running, anchor, confirmed }: {
  deadlineAt: string | null | undefined;
  running: boolean;
  anchor: ClockAnchor | null;
  /** False while the last status read did not reach the server. */
  confirmed: boolean;
}) {
  const { t, lang } = useLanguage();
  /* The monotonic clock the anchor was taken on (OBS-01), never the wall clock. */
  const [now, setNow] = useState(() => monotonicNow());
  useEffect(() => {
    if (!running) return;
    const timer = setInterval(() => setNow(monotonicNow()), 1000);
    return () => clearInterval(timer);
  }, [running]);
  const view = generationDeadlineState({ generation_deadline_at: deadlineAt }, anchor, now, { running, confirmed });
  if (view.kind === "absent" || view.kind === "settled") return null;
  if (view.kind === "unreadable") {
    return <p className="m-0 text-center text-paragraph-xs text-muted-foreground" data-generation-deadline="unreadable">{t("prog.deadline.unreadable", "The server's time limit for this generation could not be read.")}</p>;
  }
  const unconfirmed = view.confirmed ? null : <span className="block" data-generation-deadline-unconfirmed="">{t("prog.deadline.unconfirmed", "Not confirmed: the last status check did not reach the server.")}</span>;
  const deadlineClock = formatDateTime(lang, view.deadline, { hour: "2-digit", minute: "2-digit", second: "2-digit" });
  return (
    <p className="m-0 grid justify-items-center gap-0.5 text-center text-paragraph-xs text-muted-foreground" data-generation-deadline={view.kind} data-generation-deadline-at={view.deadline}>
      <span className="text-foreground tabular-nums">
        {view.kind === "remaining"
          ? t("prog.deadline.remaining", "Time limit: {time} left").replace("{time}", remainingLabel(view.seconds))
          : view.kind === "passed"
            ? t("prog.deadline.passed", "The time limit for this generation has passed. Waiting for the server to record how it ended.")
            : t("prog.deadline.until", "Time limit: until {time}").replace("{time}", deadlineClock)}
      </span>
      {view.kind === "passed" ? null : <span>{t("prog.deadline.note", "The limit is when the server stops this generation; it is not a promise that a plan will be ready.")}</span>}
      {unconfirmed}
    </p>
  );
}
