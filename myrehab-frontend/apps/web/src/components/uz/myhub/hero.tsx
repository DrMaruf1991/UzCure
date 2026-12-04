"use client";

/**
 * MyHub's identity band, its loading skeleton and the two states that hold
 * the feed back (no recorded specialty, specialty awaiting confirmation).
 *
 * The band is the `Professional specialty` region the specs name: what the
 * platform believes the doctor's specialty is and where its verification
 * stands, then — only when /doctor/education/stats sent them — the learning
 * figures: streak, accuracy (correct ÷ answered) and the last activity. It is
 * built as the workbench identity bar, so MyHub opens like every detail
 * screen in the workspace.
 */

import type { ReactNode } from "react";
import { Clock, GitPullRequestArrow, ShieldCheck } from "lucide-react";

import { useLanguage } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { myhubCopy } from "@/lib/myhub-copy";
import { cn } from "@/lib/utils";
import { Badge } from "../primitives";
import { WbBody, WbCard, WbFooter, WbHeader } from "../workbench";
import type { HubTone } from "./parts";

export type HeroStatus = "verified" | "pending" | "change" | "none";

export type StudyStats = {
  questions_answered?: number;
  correct_answers?: number;
  streak_days?: number;
  last_activity_at?: string | null;
};

const figure = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

const STATUS_TONE: Record<HeroStatus, HubTone> = { verified: "success", pending: "warning", change: "violet", none: "neutral" };
const STATUS_ICON: Record<HeroStatus, ReactNode> = {
  verified: <ShieldCheck aria-hidden="true" className="size-3.5" />,
  pending: <Clock aria-hidden="true" className="size-3.5" />,
  change: <GitPullRequestArrow aria-hidden="true" className="size-3.5" />,
  none: null,
};

export function MyhubHero({ specialty, status, stats }: { specialty: string | null; status: HeroStatus; stats?: StudyStats | null }) {
  const { lang, t } = useLanguage();
  const copy = myhubCopy[lang];
  const statusText = status === "change" ? copy.change : status === "verified" ? copy.verified : status === "pending" ? copy.pending : t("myhubSpecialtyNotRecorded", "Not recorded");

  /* Evidence boundary: a figure the service did not send is not drawn. */
  const streak = figure(stats?.streak_days);
  const answered = figure(stats?.questions_answered);
  const correct = figure(stats?.correct_answers);
  const accuracy = answered !== null && correct !== null && answered > 0 ? Math.round((correct / answered) * 100) : null;
  const last = stats?.last_activity_at ? formatDateTime(lang, stats.last_activity_at, { day: "numeric", month: "short" }) : "";
  const facts = [
    streak !== null ? { key: "streak", value: formatNumber(lang, streak), label: copy.streak } : null,
    accuracy !== null ? { key: "accuracy", value: `${accuracy}%`, label: copy.accuracy, hint: `${correct} / ${answered}` } : null,
    last ? { key: "last", value: last, label: copy.lastActivity } : null,
  ].filter((fact): fact is NonNullable<typeof fact> => fact !== null);

  /* The identity bar of the workbench (a detail screen's person bar, here the
     doctor's specialty): the recorded specialty and its verification on the
     left, the learning figures the service sent on the right, one line on
     what MyHub holds under a hairline. Neutral: no wash, no icon disc. */
  return (
    <WbCard aria-label={copy.specialty}>
      <div className="flex min-h-16 flex-wrap items-center gap-x-8 gap-y-3 px-panel py-3">
        <div className="grid min-w-[min(100%,16rem)] flex-1 gap-0.5">
          <p className="text-paragraph-xs text-muted-foreground">{copy.specialty}</p>
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <h2 className={cn("min-w-0", specialty ? "text-foreground" : "text-muted-foreground")}>{specialty || copy.none}</h2>
            <Badge className="h-auto min-h-6 py-1 whitespace-normal" tone={STATUS_TONE[status]}>
              {STATUS_ICON[status]}
              {statusText}
            </Badge>
          </div>
        </div>
        {facts.length ? (
          /* Rows on a phone (label left, figure right), cells beside each
             other from sm up, divided by hairlines. */
          <dl aria-label={copy.progressLabel} className="m-0 grid w-full divide-y divide-line sm:w-auto sm:auto-cols-fr sm:grid-flow-col sm:divide-x sm:divide-y-0" role="group">
            {facts.map((fact) => (
              <div className="flex min-w-0 items-center justify-between gap-3 py-2 sm:grid sm:content-start sm:justify-normal sm:gap-1 sm:px-6 sm:py-0 sm:first:pl-0 sm:last:pr-0" key={fact.key}>
                <dt className="text-paragraph-xs text-muted-foreground">{fact.label}</dt>
                <dd className="tabular m-0 text-label-lg text-foreground">
                  {fact.value}
                  {"hint" in fact && fact.hint ? <span className="ml-2 text-paragraph-xs text-muted-foreground">{fact.hint}</span> : null}
                </dd>
              </div>
            ))}
          </dl>
        ) : null}
      </div>
      <p className="border-t border-line px-panel py-3 text-paragraph-xs text-muted-foreground">{copy.description}</p>
    </WbCard>
  );
}

/** The state that stands in for the feed: a card with its title, the sentence (role="note") and an action. */
export function MyhubGateCard({ icon, tone, title, sentence, action }: { icon: ReactNode; tone: "info" | "warning"; title: string; sentence: string; action?: ReactNode }) {
  return (
    <WbCard>
      <WbHeader
        leading={<span aria-hidden="true" className={cn("inline-flex [&_svg]:size-4", tone === "info" ? "text-primary" : "text-warning")}>{icon}</span>}
        title={title}
      />
      <WbBody>
        <p className="max-w-3xl text-paragraph-sm text-muted-foreground" role="note">
          {sentence}
        </p>
      </WbBody>
      {action ? <WbFooter className="justify-end">{action}</WbFooter> : null}
    </WbCard>
  );
}

/** Loading, shaped like the page it becomes: identity bar, figures, tabs, cards. */
export function MyhubSkeleton() {
  const { lang } = useLanguage();
  const copy = myhubCopy[lang];
  const bone = "uz-shimmer rounded-sm bg-weak";
  return (
    <div aria-busy="true" aria-live="polite" className="grid gap-section" role="status">
      <span className="sr-only">{copy.loadingTitle}</span>
      <WbCard as="div">
        <div className="flex min-h-16 flex-wrap items-center gap-x-8 gap-y-3 px-panel py-3">
          <span className="grid flex-1 gap-2">
            <span className={cn(bone, "h-3 w-32")} />
            <span className={cn(bone, "h-4 w-48")} />
          </span>
          <span className="flex gap-6">
            {[0, 1, 2].map((i) => (
              <span className="grid gap-2" key={i}>
                <span className={cn(bone, "h-3 w-20")} />
                <span className={cn(bone, "h-4 w-12")} />
              </span>
            ))}
          </span>
        </div>
        <span className="block border-t border-line px-panel py-3">
          <span className={cn(bone, "block h-3 w-2/3")} />
        </span>
      </WbCard>
      <div className="grid gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line sm:grid-cols-2 xl:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <div className="grid gap-4 bg-surface-1 p-panel" key={i}>
            <span className={cn(bone, "h-3 w-28")} />
            <span className={cn(bone, "h-7 w-14")} />
          </div>
        ))}
      </div>
      <div className="flex h-12 items-center gap-6 overflow-hidden border-b border-line">
        {[16, 24, 28, 26, 30, 20].map((w, i) => (
          <span className={cn(bone, "h-3 shrink-0")} key={i} style={{ width: `${w * 4}px` }} />
        ))}
      </div>
      <div className="grid gap-section sm:grid-cols-2 xl:grid-cols-3 2xl:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <WbCard as="div" className={cn(i === 3 && "hidden 2xl:flex")} key={i}>
            <div className="grid gap-3 p-panel">
              <span className="flex items-center gap-2">
                <span className={cn(bone, "size-4")} />
                <span className={cn(bone, "h-3 w-24")} />
              </span>
              <span className={cn(bone, "h-4 w-full")} />
              <span className={cn(bone, "h-4 w-4/5")} />
              <span className={cn(bone, "h-3 w-2/3")} />
            </div>
            <div className="flex min-h-14 items-center justify-between border-t border-line px-panel py-2">
              <span className={cn(bone, "h-6 w-20")} />
              <span className={cn(bone, "h-4 w-14")} />
            </div>
          </WbCard>
        ))}
      </div>
    </div>
  );
}
