"use client";

/**
 * Patient teleconsultations — the appointments booked with the care team.
 *
 *   GET /teleconsult/my/sessions?limit=20
 *
 * Nothing is booked from here: the service offers the patient no booking
 * endpoint, so the one action is to ask the care team.
 *
 * LAYOUT (round 4, archetype B with the next appointment beside it). The
 * three counts; then the work grid — every appointment as one list (upcoming
 * first, past after, split by the booked time and the service's own status)
 * with its filter strip inside the card, and beside it the next appointment
 * in full, the card growing to the list's height so both end on one line.
 */
import { useEffect, useMemo, useState } from "react";
import { CalendarClock, History, MessageSquare, Video } from "lucide-react";

import { apiFetch } from "@/lib/api";
import { useSession } from "@/components/uz/session";
import { useLanguage } from "@/lib/i18n";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import { patientPagesCopy } from "@/lib/patient-pages-copy";
import { patientUiCopy } from "@/lib/patient-ui-copy";
import { cn } from "@/lib/utils";
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from "@/components/uz/states";
import { Avatar, Badge, LinkButton } from "@/components/uz/primitives";
import { StatCard, StatStrip } from "@/components/uz/ui/layout";
import { SegmentedControl } from "@/components/uz/ui/choice";
import { WbBody, WbCard, WbFacts, WbFooter, WbHeader, WbList } from "@/components/uz/workbench";

type Session = { id: number; doctor_name?: string | null; title?: string | null; scheduled_at?: string | null; duration_minutes?: number | null; status: string; doctor_notes?: string | null };

type Filter = "upcoming" | "past" | "all";

/** Booked and still ahead: the service's open statuses with a time not yet passed. */
const OPEN = new Set(["scheduled", "pending", "in_progress"]);
const isUpcoming = (session: Session, now: number) =>
  OPEN.has(session.status) && (!session.scheduled_at || Date.parse(session.scheduled_at) >= now - (session.duration_minutes ?? 30) * 60_000);

const STATUS_TONE: Record<string, "brand" | "success" | "warning" | "danger" | "neutral"> = {
  scheduled: "brand",
  pending: "warning",
  in_progress: "success",
  completed: "neutral",
  cancelled: "danger",
  no_show: "warning",
};

export function PatientTeleconsultGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const copy = patientPagesCopy[lang];
  const ui = patientUiCopy[lang].tele;
  const [state, setState] = useState<"loading" | "signed-out" | "forbidden" | "error" | "ready">("loading");
  const [sessions, setSessions] = useState<Session[]>([]);
  const [nonce, setNonce] = useState(0);
  const [filter, setFilter] = useState<Filter>("upcoming");
  // The moment the list was read; upcoming/past are judged against it.
  const [readAt, setReadAt] = useState(0);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        if (session.role !== "patient") return active && setState("forbidden");
        const response = await apiFetch("/teleconsult/my/sessions?limit=20");
        if (response.status === 401) return active && setState("signed-out");
        if (response.status === 403) return active && setState("forbidden");
        if (!response.ok) throw new Error("teleconsult");
        if (active) {
          setSessions(await response.json());
          setReadAt(Date.now());
          setState("ready");
        }
      } catch {
        if (active) setState("error");
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [session.role, nonce]);

  const { upcoming, past } = useMemo(() => {
    const ahead = sessions.filter((item) => isUpcoming(item, readAt)).sort((a, b) => (Date.parse(a.scheduled_at ?? "") || 0) - (Date.parse(b.scheduled_at ?? "") || 0));
    const behind = sessions.filter((item) => !isUpcoming(item, readAt)).sort((a, b) => (Date.parse(b.scheduled_at ?? "") || 0) - (Date.parse(a.scheduled_at ?? "") || 0));
    return { upcoming: ahead, past: behind };
  }, [sessions, readAt]);

  // Loading was Uzbek, every other state English, inside one component.
  if (state === "loading") return <TeleSkeleton label={t("ptTeleLoading", "Loading your appointments")} />;
  if (state === "signed-out") return <SignedOutState description={t("ptTeleSignedOut", "Sign in securely to view appointments with your rehabilitation team.")} />;
  if (state === "forbidden") return <ForbiddenState description={t("ptTeleForbidden", "Your current role cannot open patient teleconsultations.")} />;
  if (state === "error") {
    return (
      <ErrorState
        heading={t("ptTeleErrorTitle", "We could not load consultations.")}
        body={t("ptTeleErrorBody", "Your information was not changed. Try again once the service responds.")}
        onRetry={() => {
          setState("loading");
          setNonce((n) => n + 1);
        }}
      />
    );
  }

  const askTeam = (variant: "primary" | "secondary" = "primary") => (
    <LinkButton href="/dashboard/patient-messages" variant={variant} size="sm">
      <MessageSquare aria-hidden="true" className="size-4" />
      {copy.askCareTeam}
    </LinkButton>
  );

  if (sessions.length === 0) {
    return (
      <EmptyState
        icon={<Video />}
        title={t("ptTeleNoneYet", "No consultations are scheduled yet.")}
        description={t("ptTeleNextDate", "Video visits are not scheduled yet. Your team will enable visits when ready.")}
        action={askTeam()}
      />
    );
  }

  const next = upcoming[0] ?? null;
  const shown = filter === "upcoming" ? upcoming : filter === "past" ? past : [...upcoming, ...past];
  const titleId = "patient-teleconsult-list-title";
  const minutes = (item: Session) => ui.minutesValue(item.duration_minutes || 30);

  return (
    <div className="grid min-w-0 gap-section">
      <StatStrip className="grid-cols-3">
        <StatCard label={t("ptTeleTotal", "Total appointments")} value={<span className="tabular-nums">{formatNumber(lang, sessions.length)}</span>} source="teleconsult/my/sessions.length" />
        <StatCard label={copy.upcoming} value={<span className="tabular-nums">{formatNumber(lang, upcoming.length)}</span>} />
        <StatCard label={t("ptTelePast", "Past consultations")} value={<span className="tabular-nums">{formatNumber(lang, past.length)}</span>} />
      </StatStrip>

      <div className="@container min-w-0">
        <div className="grid min-w-0 gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem]">
          {/* The next appointment first in the DOM: on a phone it is the
              first thing read; from a 56rem container it sits beside the
              list, in the second column. */}
          <WbCard aria-labelledby="patient-teleconsult-next-title" as="aside" className="@4xl:col-start-2 @4xl:row-start-1">
            <WbHeader title={t("ptTeleNext", "Next appointment")} titleId="patient-teleconsult-next-title" />
            {next ? (
              <WbBody className="grid content-start gap-6">
                <div className="flex items-center gap-4">
                  <DateLeaf iso={next.scheduled_at} highlight />
                  <div className="grid min-w-0 gap-1">
                    <p className="text-label-md break-words text-foreground">{next.title || t("ptTeleDefaultTitle", "Rehabilitation consultation")}</p>
                    {next.scheduled_at ? (
                      <time dateTime={next.scheduled_at} className="text-paragraph-sm text-muted-foreground first-letter:uppercase">
                        {formatDateTime(lang, next.scheduled_at, { weekday: "long", hour: "2-digit", minute: "2-digit" })}
                      </time>
                    ) : null}
                  </div>
                </div>
                <WbFacts
                  columns={1}
                  items={[
                    {
                      key: "doctor",
                      label: ui.doctor,
                      value: (
                        <span className="flex min-w-0 items-center gap-2">
                          <Avatar name={next.doctor_name || t("ptTeleYourTeam", "Your care team")} className="size-8" />
                          <span className="min-w-0 break-words" translate="no">{next.doctor_name || t("ptTeleYourTeam", "Your care team")}</span>
                        </span>
                      ),
                    },
                    { key: "length", label: ui.length, value: <span className="tabular-nums">{minutes(next)}</span> },
                    {
                      key: "status",
                      label: ui.status,
                      value: (
                        <Badge tone={STATUS_TONE[next.status] ?? "neutral"} dot>
                          {t(`ptTeleStatus_${next.status}`, next.status)}
                        </Badge>
                      ),
                    },
                  ]}
                />
              </WbBody>
            ) : (
              <WbBody flush className="grid place-content-center">
                <EmptyState size="compact" icon={<CalendarClock />} title={t("ptTeleNoneYet", "No consultations are scheduled yet.")} />
              </WbBody>
            )}
            <WbFooter className="flex-col items-stretch gap-2">
              {askTeam()}
              <p className="text-paragraph-xs text-muted-foreground">{ui.noBooking}</p>
            </WbFooter>
          </WbCard>

          <WbCard aria-labelledby={titleId} className="@4xl:col-start-1 @4xl:row-start-1">
            <WbHeader
              titleId={titleId}
              title={ui.listTitle}
              meta={ui.count(sessions.length)}
              description={t("ptTeleBody", "Confirmed consultation details appear here.")}
            />
            <div className="flex flex-wrap items-center gap-3 border-b border-line px-panel py-3">
              <SegmentedControl<Filter>
                className="w-full sm:w-auto"
                label={copy.showLabel}
                value={filter}
                onChange={setFilter}
                options={[
                  { value: "upcoming", label: `${copy.upcoming} · ${upcoming.length}` },
                  { value: "past", label: `${copy.past} · ${past.length}` },
                  { value: "all", label: copy.all },
                ]}
              />
            </div>
            <WbBody flush>
              {shown.length === 0 ? (
                <EmptyState
                  size="inline"
                  icon={filter === "past" ? <History /> : <CalendarClock />}
                  title={filter === "past" ? t("ptTelePastEmpty", "No past consultations yet.") : t("ptTeleNoneYet", "No consultations are scheduled yet.")}
                  action={filter === "upcoming" ? askTeam("secondary") : undefined}
                />
              ) : (
                <WbList>
                  {shown.map((item) => (
                    <SessionRow key={item.id} session={item} upcoming={isUpcoming(item, readAt)} isNext={item.id === next?.id} minutes={minutes(item)} />
                  ))}
                </WbList>
              )}
            </WbBody>
          </WbCard>
        </div>
      </div>
    </div>
  );
}

/** Day and month, stacked — the calendar leaf a patient reads first. The next
 *  appointment's leaf carries the brand (the current item); the rest are
 *  neutral. */
function DateLeaf({ iso, highlight = false }: { iso?: string | null; highlight?: boolean }) {
  const { lang } = useLanguage();
  const date = iso ? new Date(iso) : null;
  const valid = date && !Number.isNaN(date.getTime());
  return (
    <span
      aria-hidden="true"
      className={cn(
        "grid w-12 shrink-0 place-items-center rounded-lg py-1.5 ring-1 ring-inset",
        highlight ? "text-primary ring-primary" : "text-foreground ring-line",
      )}
    >
      <span className="text-label-lg leading-none tabular-nums">{valid ? formatDateTime(lang, date, { day: "numeric" }) : "—"}</span>
      <span className={cn("mt-1 text-paragraph-xs leading-none", highlight ? "text-primary" : "text-muted-foreground")}>
        {valid ? formatDateTime(lang, date, { month: "short" }).replace(".", "") : ""}
      </span>
    </span>
  );
}

function SessionRow({ session, upcoming, isNext, minutes }: { session: Session; upcoming: boolean; isNext: boolean; minutes: string }) {
  const { lang, t } = useLanguage();
  const copy = patientPagesCopy[lang];
  const status = t(`ptTeleStatus_${session.status}`, session.status);
  return (
    <li className="flex min-h-16 min-w-0 items-center gap-x-4 px-panel py-3" data-session-id={session.id}>
      <DateLeaf iso={session.scheduled_at} highlight={isNext} />
      <div className="grid min-w-0 flex-1 basis-48 gap-0.5">
        <h3 className={cn("flex min-w-0 flex-wrap items-center gap-2 break-words", upcoming ? "text-foreground" : "text-muted-foreground")}>
          {session.title || t("ptTeleDefaultTitle", "Rehabilitation consultation")}
          {/* The brand date leaf marks the next one on screen; the word is for
              assistive technology. */}
          {isNext ? <span className="sr-only">({copy.nextBadge})</span> : null}
        </h3>
        <p className="text-paragraph-xs break-words text-muted-foreground">
          <span translate="no">{session.doctor_name || t("ptTeleYourTeam", "Your care team")}</span>
          {session.scheduled_at ? (
            <>
              <span aria-hidden="true"> · </span>
              <time dateTime={session.scheduled_at} className="tabular-nums">
                {formatDateTime(lang, session.scheduled_at, { day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit" })}
              </time>
            </>
          ) : null}
          <span aria-hidden="true"> · </span>
          <span className="tabular-nums">{minutes}</span>
        </p>
        <Badge className="mt-1 justify-self-start sm:hidden" tone={STATUS_TONE[session.status] ?? "neutral"} dot>
          {status}
        </Badge>
      </div>
      <Badge className="hidden shrink-0 sm:inline-flex" tone={STATUS_TONE[session.status] ?? "neutral"} dot>
        {status}
      </Badge>
    </li>
  );
}

/** The page's shape while the appointments load. */
function TeleSkeleton({ label }: { label: string }) {
  const bone = "uz-shimmer rounded-full bg-weak";
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="grid grid-cols-3 gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line">
        {[0, 1, 2].map((cell) => (
          <div className="grid gap-4 bg-surface-1 p-panel" key={cell}>
            <span className={cn(bone, "h-3 w-24")} />
            <span className="uz-shimmer h-7 w-10 rounded-md bg-weak" />
          </div>
        ))}
      </div>
      <div aria-hidden="true" className="@container min-w-0">
        <div className="grid gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem]">
          <WbCard as="div">
            <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
              <span className={cn(bone, "h-4 w-40")} />
            </div>
            {[0, 1, 2, 3].map((row) => (
              <div className="flex min-h-16 items-center gap-4 border-b border-line px-panel py-3 last:border-b-0" key={row}>
                <span className="uz-shimmer h-12 w-12 rounded-lg bg-weak" />
                <span className="grid flex-1 gap-2">
                  <span className={cn(bone, "h-3.5 w-1/2")} />
                  <span className={cn(bone, "h-3 w-1/3")} />
                </span>
              </div>
            ))}
          </WbCard>
          <WbCard as="div" className="min-h-72">
            <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
              <span className={cn(bone, "h-4 w-32")} />
            </div>
          </WbCard>
        </div>
      </div>
    </div>
  );
}
