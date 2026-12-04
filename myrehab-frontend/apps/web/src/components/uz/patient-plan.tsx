"use client";

/**
 * Patient "My plan" — the active rehabilitation plan, read by the patient.
 *
 * GET /api/plans/my/current returns { status, plan } where plan is
 * ActivePlanDetail (app/schemas/plan.py): diagnosis, condition_name, phase
 * position, duration, dates and a patient_summary written for the patient.
 *
 * The previous gate fetched this and rendered only "your plan is available",
 * discarding every field — so the patient could not see their diagnosis, which
 * phase they were in, or how long the plan runs.
 *
 * LAYOUT (round 4, the workbench grammar). A delivered plan opens with what
 * the patient has to do about it (confirm, choose a start day); the plan
 * starts on the chosen day with no further step. Then the plan: its identity
 * bar, four figures, and the plan in rows of cards that share their height —
 * what it is for, the stages | about this plan — followed by the exercises
 * (each opens to its how-to, its limits and its video) and what to eat. Every
 * section is on the page at once: nothing clinical hides behind a tab.
 */
import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from "react";
import { AlertOctagon, AlertTriangle, ChevronDown, Eye, History, Lock, PlayCircle } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";

import { apiFetch } from "@/lib/api";
import { Badge, Button, LinkButton } from "./primitives";
import { EmptyState, ErrorState, StateCard } from "./states";
import { Alert } from "./ui/alert";
import { DatePicker, Hint, Label } from "./ui/field";
import { StatCard, StatStrip } from "./ui/layout";
import { WbBody, WbCard, WbFacts, WbHeader, WbList, WbStepMark, type WbStepState } from "./workbench";
import { Bullets, Group } from "./plan/parts";
import { fill, useLanguage } from "@/lib/i18n";
import { prescriptionOf, type PrescriptionFact, type PrescriptionLike } from "@/lib/prescription";
import { patientUiCopy } from "@/lib/patient-ui-copy";
import { cn } from "@/lib/utils";
import { ClinicalLanguageDisclosure } from "./clinical-language-disclosure";
import { formatDateTime, formatNumber } from "@/lib/i18n/datetime";
import type { LanguageCode } from "@/lib/i18n";
import { isPlayableVideoSource } from "@/lib/video-source";
import { managedMediaPath } from "@/lib/media-playback";
import { ProtectedVideo } from "./protected-video";

type Exercise = {
  exercise_id?: string | null;
  name?: string | null;
  sets?: number | null;
  reps?: string | number | null;
  hold_seconds?: number | null;
  frequency?: string | null;
  video_url?: string | null;
  precautions?: string | string[] | null;
  stop_if_pain_exceeds?: number | null;
};

type ActivePlan = {
  plan_id?: number;
  is_approved?: boolean;
  is_current_version?: boolean;
  superseded_by_plan_id?: number | null;
  version_number?: number | null;
  approved_at?: string | null;
  approved_by_id?: number | null;
  delivered_at?: string | null;
  planned_start_date?: string | null;
  earliest_start_days?: number | null;
  latest_start_days?: number | null;
  ai_model_version?: string | null;
  ai_provider?: string | null;
  output_language?: string | null;
  diagnosis?: string | null;
  condition_name?: string | null;
  status?: string | null;
  start_date?: string | null;
  expected_end_date?: string | null;
  duration_weeks?: number | null;
  total_phases?: number | null;
  current_phase_number?: number | null;
  patient_summary?: string | null;
  short_term_goals?: unknown[] | null;
  long_term_goals?: unknown[] | null;
  exercises?: Exercise[] | null;
  /* A locked phase also carries the server's English `message` ("Unlocks after
     doctor review"); it is not declared, so it is never shown: the Locked badge
     and the card's own phaseProgression copy say it in the reader's language. */
  phases?: Array<{ phase_number?: number | null; title?: string | null; phase_name?: string | null; locked?: boolean; clinical_goals?: unknown[] | null }> | null;
  diet_recommendations?: {
    tailored_for?: string[] | null;
    recommended_foods?: Array<{ category?: string | null; examples?: string | null; purpose?: string | null }> | null;
    foods_to_avoid?: Array<{ category?: string | null; reason?: string | null }> | null;
    supplements?: Array<{ name?: string | null; reason?: string | null; frequency?: string | null; duration?: string | null }> | null;
    additional_recommendations?: string[] | null;
  } | null;
  guideline_references?: unknown[] | null;
  red_flags?: string[] | null;
};

type ActivePlanResponse = { status?: string; plan?: ActivePlan | null };
type DeliveryStatus = {
  acknowledged_at?: string | null;
  opened_at?: string | null;
};

const DELIVERY_COPY = {
  en: { title: "Review and start your delivered plan", body: "Read the complete clinician-approved plan before acknowledging it. You choose a start date only within the clinician-configured window.", acknowledge: "I have read and understood this plan", acknowledging: "Saving acknowledgement…", start: "Planned start date", schedule: "Save start date", scheduling: "Saving start date…", acknowledged: "Plan acknowledged", scheduled: "Start date saved. Your plan starts on that date.", failed: "The action failed. No substitute state was created.", locked: "Acknowledge the plan before choosing a start date." },
  uz: { title: "Yetkazilgan rejani koʻrib chiqing va boshlang", body: "Tasdiqlashdan oldin shifokor tasdiqlagan rejani toʻliq oʻqing. Boshlash sanasini faqat shifokor belgilagan oraliqda tanlang.", acknowledge: "Rejani oʻqidim va tushundim", acknowledging: "Tasdiq saqlanmoqda…", start: "Rejalashtirilgan boshlash sanasi", schedule: "Boshlash sanasini saqlash", scheduling: "Boshlash sanasi saqlanmoqda…", acknowledged: "Reja oʻqilganligi tasdiqlandi", scheduled: "Boshlash sanasi saqlandi. Rejangiz shu sanada boshlanadi.", failed: "Amal bajarilmadi. Oʻrinbosar holat yaratilmadi.", locked: "Boshlash sanasini tanlashdan oldin rejani oʻqiganingizni tasdiqlang." },
  ru: { title: "Проверьте и начните переданный план", body: "Перед подтверждением полностью прочитайте утверждённый врачом план. Дату начала можно выбрать только в заданном врачом интервале.", acknowledge: "Я прочитал(а) и понял(а) этот план", acknowledging: "Сохранение подтверждения…", start: "Планируемая дата начала", schedule: "Сохранить дату начала", scheduling: "Сохранение даты…", acknowledged: "Прочтение плана подтверждено", scheduled: "Дата начала сохранена. Ваш план начнётся в этот день.", failed: "Действие не выполнено. Подменное состояние не создавалось.", locked: "Подтвердите прочтение плана до выбора даты начала." },
  "uz-Cyrl": { title: "Етказилган режани кўриб чиқинг ва бошланг", body: "Тасдиқлашдан олдин шифокор тасдиқлаган режани тўлиқ ўқинг. Бошлаш санасини фақат шифокор белгилаган оралиқда танланг.", acknowledge: "Режани ўқидим ва тушундим", acknowledging: "Тасдиқ сақланмоқда…", start: "Режалаштирилган бошлаш санаси", schedule: "Бошлаш санасини сақлаш", scheduling: "Бошлаш санаси сақланмоқда…", acknowledged: "Режа ўқилганлиги тасдиқланди", scheduled: "Бошлаш санаси сақланди. Режангиз шу санада бошланади.", failed: "Амал бажарилмади. Ўринбосар ҳолат яратилмади.", locked: "Бошлаш санасини танлашдан олдин режани ўқиганингизни тасдиқланг." }
} as const;

/** Render a backend date without inventing precision it does not carry. */
function formatDate(value: string | null | undefined, locale: LanguageCode): string | null {
  return formatDateTime(locale, value) || null;
}

function readable(value: unknown): string | null {
  if (typeof value === "string") return value;
  if (typeof value === "number") return String(value);
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    for (const key of ["text", "goal", "title", "description", "source", "name"]) {
      if (typeof record[key] === "string") return record[key] as string;
    }
  }
  return null;
}

const strings = (values: unknown[] | null | undefined): string[] => (values ?? []).map(readable).filter((value): value is string => Boolean(value));

/* A prescription's safety rules, one line each: the icon carries the tone. */
function SafetyFacts({ facts }: { facts: PrescriptionFact[] }) {
  if (!facts.length) return null;
  return (
    <ul className="grid gap-2">
      {facts.map((fact) => {
        const Icon = fact.tone === "danger" ? AlertOctagon : fact.tone === "watch" ? Eye : AlertTriangle;
        return (
          <li key={fact.field} className={cn("flex min-w-0 items-start gap-2 text-paragraph-sm", fact.tone === "danger" ? "font-medium text-danger" : "text-foreground")}>
            <Icon aria-hidden="true" className={cn("mt-0.5 size-4 shrink-0", fact.tone === "danger" ? "text-danger" : fact.tone === "watch" ? "text-muted-foreground" : "text-warning")} />
            <span className="min-w-0 break-words">{fact.field === "stop_if_pain_exceeds" ? fact.value : `${fact.label}: ${fact.value}`}</span>
          </li>
        );
      })}
    </ul>
  );
}

/* The demonstration: the file itself when the plan links a video file, a
   link out otherwise (a hosted player the page cannot embed safely). */
function ExerciseVideo({ url, name }: { url: string; name: string }) {
  const { t } = useLanguage();
  const managed = managedMediaPath(url);
  if (managed)
    return (
      <ProtectedVideo action={t("watchVideo", "Watch demonstration")} className="aspect-video w-full rounded-lg border border-line bg-weak object-contain" contentPath={managed} name={name} />
    );
  if (isPlayableVideoSource(url))
    return (
      <video
        aria-label={`${t("watchVideo", "Watch demonstration")}: ${name}`}
        className="aspect-video w-full rounded-lg border border-line bg-weak object-contain"
        controls
        playsInline
        preload="metadata"
        src={url}
      />
    );
  return (
    <LinkButton aria-label={`${t("watchVideo", "Watch demonstration")}: ${name}`} className="justify-self-start" href={url} rel="noreferrer" size="sm" target="_blank" variant="secondary">
      <PlayCircle aria-hidden="true" className="size-4" />
      {t("watchVideo", "Watch demonstration")}
    </LinkButton>
  );
}

/** One exercise as an accordion row (the WAI-ARIA pattern: the heading holds
 *  the button). Shut, it is the name and the dose; open, the how-to and the
 *  video on the left and the setup and the limits on the right. The body
 *  stays in the document when shut, so it is still found by search. */
function ExerciseRow({ exercise, index, open, onToggle }: { exercise: Exercise; index: number; open: boolean; onToggle: () => void }) {
  const { lang, t } = useLanguage();
  const copy = patientUiCopy[lang];
  /* One projection for every surface (src/lib/prescription.ts): the dose with
     duration, rest and days a week; side, weight-bearing and assistance;
     every safety rule the physician signed. */
  const rx = prescriptionOf(exercise as PrescriptionLike, t, lang);
  const name = exercise.name ?? t("ptPlanExercises", "Exercise");
  const bodyId = `pt-plan-ex-${index}`;
  const facts = [...rx.setup, ...rx.guidance];
  return (
    <li className="min-w-0" data-exercise-id={exercise.exercise_id ?? undefined}>
      <h3 className="m-0">
        <button
          aria-controls={bodyId}
          aria-expanded={open}
          className="flex min-h-14 w-full min-w-0 items-center gap-3 px-panel py-3 text-left transition-colors duration-200 hover:bg-weak focus-visible:bg-weak"
          onClick={onToggle}
          type="button"
        >
          <span aria-hidden="true" className="w-5 shrink-0 text-center text-label-sm text-soft-foreground tabular-nums">{formatNumber(lang, index + 1)}</span>
          <span className="grid min-w-0 flex-1 gap-0.5">
            <span className="text-label-sm break-words text-foreground">{name}</span>
            {rx.dose ? <span className="text-paragraph-xs font-normal text-muted-foreground tabular-nums">{rx.dose}</span> : null}
          </span>
          {exercise.video_url ? (
            <Badge className="shrink-0" tone="neutral">
              <PlayCircle aria-hidden="true" className="size-3.5" />
              {copy.plan.videoBadge}
            </Badge>
          ) : null}
          <ChevronDown aria-hidden="true" className={cn("size-5 shrink-0 text-soft-foreground transition-transform duration-200 motion-reduce:transition-none", open && "rotate-180")} />
        </button>
      </h3>
      {/* Indented under the number (20px + 12px), one text edge from the name down. */}
      <div className="@container px-panel pb-4" hidden={!open} id={bodyId}>
        <div className="grid min-w-0 gap-4 pl-8 @3xl:grid-cols-2 @3xl:gap-x-8">
          <div className="grid min-w-0 content-start gap-4">
            {rx.instruction ? (
              <div className="grid gap-1">
                <p className="text-paragraph-xs text-muted-foreground">{copy.today.howTo}</p>
                <p className="text-paragraph-sm text-pretty text-foreground">{rx.instruction}</p>
              </div>
            ) : null}
            {exercise.video_url ? <ExerciseVideo name={name} url={exercise.video_url} /> : null}
          </div>
          <div className="grid min-w-0 content-start gap-4">
            {facts.length ? <WbFacts columns={2} items={facts.map((fact) => ({ key: fact.field, label: fact.label, value: fact.value }))} /> : null}
            <SafetyFacts facts={rx.safety} />
          </div>
        </div>
      </div>
    </li>
  );
}

function ExercisesCard({ exercises }: { exercises: Exercise[] }) {
  const { lang, t } = useLanguage();
  const copy = patientUiCopy[lang].plan;
  const [open, setOpen] = useState<Set<number>>(() => new Set([0]));
  const allOpen = open.size === exercises.length;
  return (
    <WbCard aria-labelledby="pt-plan-exercises-title">
      <WbHeader
        title={t("ptPlanExercises", "Prescribed exercises")}
        titleId="pt-plan-exercises-title"
        meta={copy.exerciseCount(exercises.length)}
        description={copy.exercisesDescription}
        actions={
          <Button onClick={() => setOpen(allOpen ? new Set() : new Set(exercises.map((_, index) => index)))} size="sm" variant="ghost" className="-mr-3">
            <ChevronDown aria-hidden="true" className={cn("size-4 transition-transform duration-200 motion-reduce:transition-none", allOpen && "rotate-180")} />
            {allOpen ? copy.closeAll : copy.openAll}
          </Button>
        }
      />
      <WbBody flush>
        <WbList>
          {exercises.map((exercise, index) => (
            <ExerciseRow
              exercise={exercise}
              index={index}
              key={exercise.exercise_id ?? `${exercise.name}-${index}`}
              onToggle={() =>
                setOpen((current) => {
                  const next = new Set(current);
                  if (next.has(index)) next.delete(index);
                  else next.add(index);
                  return next;
                })
              }
              open={open.has(index)}
            />
          ))}
        </WbList>
      </WbBody>
    </WbCard>
  );
}

/** Two cards side by side from a 56rem container, sharing the row height; one
 *  card alone takes the row. */
function CardRow({ main, side }: { main: ReactNode; side: ReactNode }) {
  if (!main && !side) return null;
  return (
    <div className="@container min-w-0">
      <div className={cn("grid min-w-0 gap-section", main && side && "@4xl:grid-cols-[minmax(0,1fr)_22.5rem]")}>
        {main}
        {side}
      </div>
    </div>
  );
}

export function PatientPlan() {
  const { lang, t } = useLanguage();
  const deliveryCopy = DELIVERY_COPY[lang];
  const copy = patientUiCopy[lang].plan;
  const queryPlanId = useSearchParams().get("plan");
  const [nonce, setNonce] = useState(0);
  // `replacedBy`: the latest plan id when the ?plan= requested here is an older,
  // replaced version (FLOW-012). An old plan notice must not open a replaced plan
  // as if it were current, nor record "opened" or accept actions against it.
  const [result, setResult] = useState<{ nonce: number; data: ActivePlanResponse | null; failed: boolean; queryPlanId?: string | null; replacedBy?: number | null }>({
    nonce: -1,
    data: null,
    failed: false,
  });
  const [delivery, setDelivery] = useState<DeliveryStatus | null>(null);
  const [deliveryBusy, setDeliveryBusy] = useState<"" | "acknowledge" | "schedule">("");
  const [deliveryMessage, setDeliveryMessage] = useState("");
  const [startDate, setStartDate] = useState("");
  const retry = useCallback(() => setNonce((n) => n + 1), []);
  const router = useRouter();


  useEffect(() => {
    let active = true;
    const request = nonce;
    (async () => {
      try {
        // ?plan=<id> from the documents list opens that plan; without it, the latest.
        const requested = Number(queryPlanId);
        const query = Number.isInteger(requested) && requested > 0 ? `?plan_id=${requested}` : "";
        const response = await apiFetch(`/plans/my/current${query}`);
        if (!response.ok) throw new Error(`plans/my/current ${response.status}`);
        const payload = (await response.json()) as ActivePlanResponse;
        let replacedBy: number | null = payload.plan?.superseded_by_plan_id ?? null;
        // Batch 1 carries version identity. Only legacy responses need a second
        // request; history remains readable if the current-plan endpoint fails.
        if (query && typeof payload.plan?.is_current_version !== "boolean") {
          const latestResponse = await apiFetch("/plans/my/current");
          if (!latestResponse.ok) throw new Error(`plans/my/current ${latestResponse.status}`);
          const latest = (await latestResponse.json()) as ActivePlanResponse;
          // The server serves an explicit older version with no "current" flag
          // (coord/requests/backend-o1-superseded-plan-served-as-current.md), so
          // the web compares it with the patient's latest plan.
          if (payload.plan?.plan_id && latest.plan?.plan_id && latest.plan.plan_id !== payload.plan.plan_id) {
            replacedBy = latest.plan.plan_id;
          }
        }
        if (active) {
          setDelivery(null); setStartDate(""); setDeliveryMessage("");
          setResult({ nonce: request, queryPlanId, data: payload, failed: false, replacedBy });
        }
      } catch {
        if (active) setResult({ nonce: request, queryPlanId, data: null, failed: true });
      }
    })();
    return () => {
      active = false;
    };
  }, [nonce, queryPlanId]);

  useEffect(() => {
    const plan = result.data?.plan;
    if (result.nonce !== nonce || result.queryPlanId !== queryPlanId || result.replacedBy || plan?.is_current_version === false || plan?.status !== "delivered" || !plan.plan_id) return;
    let active = true;
    void (async () => {
      const opened = await apiFetch(`/plans/${plan.plan_id}/delivery/opened`, {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
      });
      if (!opened.ok) return;
      const response = await apiFetch(`/plans/${plan.plan_id}/delivery`);
      if (response.ok && active) setDelivery((await response.json()) as DeliveryStatus);
    })();
    return () => { active = false; };
  }, [nonce, queryPlanId, result]);

  async function acknowledgePlan() {
    const planId = result.data?.plan?.plan_id;
    if (!planId || result.nonce !== nonce || result.queryPlanId !== queryPlanId || result.replacedBy || result.data?.plan?.is_current_version === false || result.data?.plan?.status !== "delivered") return;
    setDeliveryBusy("acknowledge");
    setDeliveryMessage("");
    try {
      const response = await apiFetch(`/plans/${planId}/delivery/acknowledge`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({}),
      });
      if (!response.ok) throw new Error();
      const statusResponse = await apiFetch(`/plans/${planId}/delivery`);
      if (!statusResponse.ok) throw new Error();
      const authoritative = (await statusResponse.json()) as DeliveryStatus;
      if (!authoritative.acknowledged_at) throw new Error();
      setDelivery(authoritative);
      setDeliveryMessage(deliveryCopy.acknowledged);
    } catch { setDeliveryMessage(deliveryCopy.failed); }
    finally { setDeliveryBusy(""); }
  }

  async function scheduleStart(event: FormEvent) {
    event.preventDefault();
    const planId = result.data?.plan?.plan_id;
    if (!planId || result.nonce !== nonce || result.queryPlanId !== queryPlanId || result.replacedBy || result.data?.plan?.is_current_version === false || result.data?.plan?.status !== "delivered" || !delivery?.acknowledged_at || !startDate) return;
    setDeliveryBusy("schedule");
    setDeliveryMessage("");
    try {
      const response = await apiFetch(`/plans/${planId}/set-start-date`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({ start_date: `${startDate}T00:00:00Z` }),
      });
      if (!response.ok) throw new Error();
      setDeliveryMessage(deliveryCopy.scheduled);
      setNonce((current) => current + 1);
    } catch { setDeliveryMessage(deliveryCopy.failed); }
    finally { setDeliveryBusy(""); }
  }

  const settled = result.nonce === nonce && result.queryPlanId === queryPlanId;
  if (!settled) return <PlanSkeleton label={copy.loading} />;
  if (result.failed || !result.data) return <ErrorState onRetry={retry} />;

  const plan = result.data.plan;
  if (!plan) {
    const requested = typeof window !== "undefined" && /[?&]plan=\d+/.test(window.location.search);
    return (
      <EmptyState
        title={requested ? t("ptPlanNotOpenable", "This plan is not currently active.") : t("statNoPlan", "You do not have an active plan yet.")}
        description={requested ? t("ptPlanNotOpenableBody", "Only a delivered or active plan can be opened here. Your documents list shows each plan's status.") : t("ptEmptyTasksBody", "Your care team has not published a rehabilitation plan.")}
      />
    );
  }

  const historical = plan.is_current_version === false || plan.status === "expired";
  const replacementId = plan.superseded_by_plan_id;
  const hasReplacement = typeof replacementId === "number" && Number.isSafeInteger(replacementId) && replacementId > 0 && replacementId !== plan.plan_id;
  if (result.replacedBy && !historical) {
    return (
      <StateCard
        tone="warning"
        role="status"
        title={t("ptPlanReplacedTitle", "This plan was replaced by a newer version.")}
        description={t("ptPlanReplacedBody", "Your care team updated your plan. Follow the current plan; this older version is no longer in use.")}
        icon={<History className="size-5" />}
        action={<Button variant="primary" data-current-plan-id={result.replacedBy} onClick={() => { router.replace("/dashboard/patient-plan"); }}>{t("ptPlanOpenCurrent", "Open my current plan")}</Button>}
      />
    );
  }

  const phase = plan.current_phase_number ?? null;
  const phases = plan.total_phases ?? null;
  const start = formatDate(plan.start_date, lang);
  const end = formatDate(plan.expected_end_date, lang);
  const endShort = plan.expected_end_date ? formatDateTime(lang, plan.expected_end_date, { day: "numeric", month: "short" }) || null : null;
  const diet = plan.diet_recommendations;
  const hasDiet = Boolean(
    diet?.tailored_for?.length || diet?.recommended_foods?.length || diet?.foods_to_avoid?.length ||
    diet?.supplements?.length || diet?.additional_recommendations?.length,
  );
  const deliveredBase = plan.delivered_at ? new Date(plan.delivered_at) : null;
  const startBoundary = (days: number) => {
    if (!deliveredBase || Number.isNaN(deliveredBase.getTime())) return undefined;
    const date = new Date(deliveredBase);
    date.setUTCDate(date.getUTCDate() + days);
    return date.toISOString().slice(0, 10);
  };
  const earliestStart = startBoundary(plan.earliest_start_days ?? 0);
  const latestStart = startBoundary(plan.latest_start_days ?? 14);
  // The API status is an internal enum. Both badges must use the same
  // localized clinical lifecycle label; exposing the raw value made a
  // delivered plan say "delivered" even in the Cyrillic workspace.
  const planStatusLabel = plan.status === "delivered"
    ? t("planLifecycle_delivered", "Approved and delivered")
    : plan.status === "active"
      ? t("planLifecycle_active", "Approved and active")
      : plan.status === "expired"
        ? t("docStatusExpired")
        : t("planLifecycle_unknown", "Status unknown — treat as not approved");

  const title = plan.condition_name ?? plan.diagnosis ?? t("ptPlanTitle", "Your rehabilitation plan");
  const approvedAt = formatDate(plan.approved_at, lang);
  /* Provider name and model version are deliberately NOT shown to the patient.
     What a patient needs from provenance is that a clinician approved this
     plan, which version it is, and when — all three are below. "Generation
     provider: openai" and "Model version: gpt-5.6-terra" tell them nothing
     they can act on, invite a judgement about their care based on a vendor
     name, and are exactly the developer-facing detail the canonical spec bars
     from a patient-facing surface. The values remain in the record and in
     `plan_generation_jobs` for audit and cost governance. */
  const facts = [
    plan.condition_name ? { key: "condition", label: t("condition", "Condition"), value: plan.condition_name } : null,
    plan.diagnosis && plan.diagnosis !== plan.condition_name ? { key: "diagnosis", label: t("diagnosis", "Diagnosis"), value: plan.diagnosis } : null,
    start ? { key: "start", label: t("startDate", "Started"), value: <span className="tabular-nums">{start}</span> } : null,
    end ? { key: "end", label: t("endDate", "Expected finish"), value: <span className="tabular-nums">{end}</span> } : null,
    plan.is_approved ? { key: "approval", label: t("ptPlanApproval", "Clinical approval"), value: t("ptPlanApproved", "Approved") } : null,
    approvedAt ? { key: "approved-at", label: t("ptPlanApprovedAt", "Approved on"), value: <span className="tabular-nums">{approvedAt}</span> } : null,
    plan.version_number != null ? { key: "version", label: t("ptPlanVersion", "Plan version"), value: <span className="tabular-nums">{`v${plan.version_number}`}</span> } : null,
  ];
  const references = strings(plan.guideline_references);
  const nearGoals = strings(plan.short_term_goals);
  const longGoals = strings(plan.long_term_goals);
  const exercises = plan.exercises ?? [];
  const phaseList = plan.phases ?? [];
  const plannedStart = formatDate(plan.planned_start_date, lang);

  const deliveryMessageRegion = (
    /* The live region stays mounted so the outcome is announced; the Alert
       inside it is only the look. */
    <div className={deliveryMessage ? "border-t border-line px-panel py-3" : undefined} role={deliveryMessage === deliveryCopy.failed ? "alert" : "status"}>
      {deliveryMessage ? <Alert status={deliveryMessage === deliveryCopy.failed ? "error" : "success"}>{deliveryMessage}</Alert> : null}
    </div>
  );

  const acknowledged = Boolean(delivery?.acknowledged_at);
  const acknowledgedOn = delivery?.acknowledged_at ? formatDate(delivery.acknowledged_at, lang) : null;
  const windowText = earliestStart && latestStart
    ? fill(copy.windowHint, { from: formatDate(earliestStart, lang) ?? earliestStart, to: formatDate(latestStart, lang) ?? latestStart })
    : null;
  const stepRow = "grid min-w-0 grid-cols-[1.25rem_minmax(0,1fr)] gap-x-3 gap-y-3 px-panel py-4";

  const redFlags = strings(plan.red_flags);
  const aboutCard = plan.patient_summary || nearGoals.length || longGoals.length || redFlags.length ? (
    <WbCard aria-labelledby="pt-plan-about-title">
      <WbHeader title={copy.aboutTitle} titleId="pt-plan-about-title" />
      <WbBody className="grid content-start gap-6">
        {plan.patient_summary ? <p className="max-w-3xl text-body-patient text-pretty text-foreground">{plan.patient_summary}</p> : null}
        {nearGoals.length || longGoals.length ? (
          <section aria-labelledby="pt-plan-goals-title" className="grid gap-3">
            <div className="grid gap-0.5">
              <h3 className="text-foreground" id="pt-plan-goals-title">{t("goals", "Your approved goals")}</h3>
              <p className="text-paragraph-xs text-muted-foreground">{t("goalsDesc", "The outcomes your care team is working toward with you.")}</p>
            </div>
            <div className="grid gap-4 @2xl:grid-cols-2">
              {([[t("shortTerm", "Near-term"), nearGoals], [t("longTerm", "Long-term"), longGoals]] as const).map(([label, goals]) =>
                goals.length ? (
                  <div className="grid content-start gap-2 rounded-lg border border-line p-4" key={label}>
                    <p className="text-label-sm text-foreground">{label}</p>
                    <Bullets items={[...goals]} />
                  </div>
                ) : null,
              )}
            </div>
          </section>
        ) : null}
        {redFlags.length ? (
          <section aria-labelledby="pt-plan-redflags-title" className="grid gap-3" data-patient-red-flags="">
            <h3 className="text-foreground" id="pt-plan-redflags-title">{t("patientRedFlagsTitle", "When to stop and contact your care team")}</h3>
            <Bullets items={redFlags} />
          </section>
        ) : null}
      </WbBody>
    </WbCard>
  ) : null;

  const phasesCard = phaseList.length ? (
    <WbCard aria-labelledby="pt-plan-phases-title">
      <WbHeader
        title={t("phases", "Rehabilitation phases")}
        titleId="pt-plan-phases-title"
        meta={copy.phaseCount(phaseList.length)}
        description={t("phaseProgression", "Progression happens after clinical review.")}
      />
      <WbBody flush>
        <WbList>
          {phaseList.map((item, index) => {
            const number = item.phase_number ?? index + 1;
            const isCurrent = phase !== null && number === phase;
            const mark: WbStepState = phase !== null && number < phase ? "done" : isCurrent ? "current" : "todo";
            const goals = strings(item.clinical_goals);
            return (
              <li className="grid min-w-0 grid-cols-[1.25rem_minmax(0,1fr)_auto] items-start gap-x-3 gap-y-2 px-panel py-4" key={`${item.phase_number}-${index}`}>
                <WbStepMark className="mt-0.5" index={number} state={mark} />
                <div className="grid min-w-0 gap-1">
                  <h3 className="break-words text-foreground">{item.title ?? item.phase_name ?? `${t("phase", "Phase")} ${number}`}</h3>
                </div>
                {item.locked ? (
                  <Badge className="mt-px" tone="neutral">
                    <Lock aria-hidden="true" className="size-3.5" />
                    {t("locked", "Locked")}
                  </Badge>
                ) : (
                  <Badge className="mt-px" dot tone={isCurrent ? "brand" : "success"}>{isCurrent ? t("current", "Current") : t("available", "Available")}</Badge>
                )}
                {goals.length ? <Bullets className="col-start-2 col-end-4" items={goals} /> : null}
              </li>
            );
          })}
        </WbList>
      </WbBody>
    </WbCard>
  ) : null;

  const aboutPlanCard = facts.some(Boolean) || references.length ? (
    <WbCard aria-labelledby="pt-plan-facts-title">
      <WbHeader title={copy.aboutPlanTitle} titleId="pt-plan-facts-title" />
      <WbBody className="grid content-start gap-6">
        <WbFacts columns={1} items={facts} />
        {references.length ? (
          <Group title={t("ptPlanReferences", "Evidence references")} titleId="pt-plan-references">
            <Bullets className="text-paragraph-xs text-muted-foreground" items={references} />
          </Group>
        ) : null}
      </WbBody>
    </WbCard>
  ) : null;

  return (
    <div className="grid min-w-0 gap-section" data-plan-id={plan.plan_id ?? undefined} data-testid="patient-plan">
      <ClinicalLanguageDisclosure outputLanguage={plan.output_language} />
      {historical ? (
        <div data-plan-history={true}>
          <StateCard
            tone="warning"
            role="status"
            title={t("ptPlanHistoryTitle")}
            description={t("ptPlanHistoryBody")}
            icon={<History className="size-5" />}
            action={hasReplacement ? <LinkButton variant="primary" data-current-plan-id={replacementId} href={`/dashboard/patient-plan?plan=${replacementId}`}>{t("ptPlanOpenCurrent")}</LinkButton> : undefined}
          />
        </div>
      ) : null}

      {/* WHAT TO DO ABOUT A DELIVERED PLAN, first: confirm it was read, then
          choose the start day inside the doctor's window. */}
      {!historical && plan.status === "delivered" ? (
        <WbCard aria-labelledby="pt-plan-delivery-title" className="@container">
          <WbHeader
            title={deliveryCopy.title}
            titleId="pt-plan-delivery-title"
            description={deliveryCopy.body}
            actions={<Badge data-delivery-status="" tone="warning">{planStatusLabel}</Badge>}
          />
          <WbBody flush>
            <ol className="m-0 grid list-none divide-y divide-line p-0">
              <li className={stepRow}>
                <WbStepMark className="mt-0.5" index={1} state={acknowledged ? "done" : "current"} />
                <div className="grid min-w-0 gap-3 @2xl:grid-cols-[minmax(0,1fr)_auto] @2xl:items-center">
                  <div className="grid min-w-0 gap-0.5">
                    <p className="text-label-sm text-foreground">{copy.ackStep}</p>
                    {acknowledgedOn ? <p className="text-paragraph-xs text-muted-foreground tabular-nums">{fill(copy.acknowledgedOn, { date: acknowledgedOn })}</p> : null}
                  </div>
                  <Button variant="primary" className="h-auto min-h-11 py-2.5 whitespace-normal @2xl:justify-self-end" disabled={deliveryBusy !== "" || acknowledged} onClick={() => void acknowledgePlan()}>
                    {deliveryBusy === "acknowledge" ? deliveryCopy.acknowledging : deliveryCopy.acknowledge}
                  </Button>
                </div>
              </li>
              <li className={stepRow}>
                <WbStepMark className="mt-0.5" index={2} state={plan.planned_start_date ? "done" : acknowledged ? "current" : "todo"} />
                <form className="grid min-w-0 gap-3 @2xl:grid-cols-[minmax(0,1fr)_16rem_auto] @2xl:items-end" onSubmit={(event) => void scheduleStart(event)}>
                  <div className="grid min-w-0 gap-0.5 @2xl:self-center">
                    <p className="text-label-sm text-foreground">{copy.dateStep}</p>
                    {windowText ? <p className="text-paragraph-xs text-muted-foreground tabular-nums">{windowText}</p> : null}
                    {plannedStart ? (
                      <p className="text-paragraph-xs text-foreground tabular-nums" data-planned-start="">
                        {deliveryCopy.start}: {plannedStart}
                      </p>
                    ) : null}
                  </div>
                  <div className="grid min-w-0 gap-1">
                    <Label htmlFor="plan-start-date">{deliveryCopy.start}</Label>
                    <DatePicker id="plan-start-date" min={earliestStart} max={latestStart} value={startDate} onChange={(event) => setStartDate(event.target.value)} disabled={!acknowledged || deliveryBusy !== ""} required aria-describedby={!acknowledged ? "plan-start-date-locked" : undefined} />
                  </div>
                  <Button variant="secondary" size="sm" type="submit" disabled={!acknowledged || !startDate || deliveryBusy !== ""}>
                    {deliveryBusy === "schedule" ? deliveryCopy.scheduling : deliveryCopy.schedule}
                  </Button>
                  {!acknowledged ? <Hint id="plan-start-date-locked" className="@2xl:col-span-3">{deliveryCopy.locked}</Hint> : null}
                </form>
              </li>
            </ol>
            {deliveryMessageRegion}
          </WbBody>

        </WbCard>
      ) : null}

      {/* The plan's identity bar: what it is, its state, the diagnosis. */}
      <WbCard as="header" aria-labelledby="pt-plan-title" className="min-h-16 flex-row flex-wrap items-center gap-3 px-panel py-3">
        <div className="grid min-w-[min(100%,12rem)] flex-1 gap-0.5">
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1">
            <h2 className="min-w-0 break-words text-foreground" id="pt-plan-title">{title}</h2>
            {plan.status ? <Badge dot tone={plan.status === "active" ? "success" : "neutral"}>{planStatusLabel}</Badge> : null}
          </div>
          {plan.diagnosis && plan.diagnosis !== title ? (
            <p className="m-0 min-w-0 text-paragraph-xs text-pretty break-words text-muted-foreground">{plan.diagnosis}</p>
          ) : null}
        </div>
      </WbCard>

      <StatStrip aria-label={t("ptPlanTitle", "Plan details")} className="grid-cols-2 xl:grid-cols-4">
        <StatCard label={copy.phaseFigure} value={phase && phases ? <span className="tabular-nums">{fill(copy.phaseValue, { c: phase, t: phases })}</span> : null} />
        <StatCard label={copy.durationFigure} value={plan.duration_weeks ? <span className="tabular-nums">{copy.weeksValue(plan.duration_weeks)}</span> : null} />
        <StatCard label={copy.exercisesFigure} value={exercises.length ? <span className="tabular-nums">{formatNumber(lang, exercises.length)}</span> : null} />
        {/* Day and month: the full date, with its year, is in "About this plan". */}
        <StatCard label={copy.finishFigure} value={endShort ? <span className="tabular-nums">{endShort}</span> : null} />
      </StatStrip>

      {aboutCard}
      <CardRow main={phasesCard} side={aboutPlanCard} />

      {exercises.length ? <ExercisesCard exercises={exercises} /> : null}

      {hasDiet && diet ? (
        <WbCard aria-labelledby="pt-plan-nutrition-title" className="@container">
          <WbHeader title={t("ptPlanNutrition", "Approved nutrition and supplements")} titleId="pt-plan-nutrition-title" description={t("ptPlanNutritionDesc", "Shown only because it is included in your clinician-approved plan.")} />
          <WbBody className="grid gap-x-8 gap-y-6 @3xl:grid-cols-2 @6xl:grid-cols-3">
            {diet.tailored_for?.length ? (
              <Group title={t("ptPlanIndications", "Why this applies to you")} titleId="pt-plan-diet-why">
                <Bullets items={diet.tailored_for} />
              </Group>
            ) : null}
            {diet.recommended_foods?.length ? (
              <Group title={t("ptPlanRecommendedFoods", "Recommended foods")} titleId="pt-plan-diet-foods">
                <ul className="m-0 grid list-none gap-3 p-0">
                  {diet.recommended_foods.map((food, index) => (
                    <li className="grid min-w-0 gap-0.5" key={`${food.category}-${index}`}>
                      <p className="text-label-sm break-words text-foreground">{food.category}</p>
                      {food.examples ? <p className="text-paragraph-sm break-words text-foreground">{food.examples}</p> : null}
                      {food.purpose ? <p className="text-paragraph-xs break-words text-muted-foreground">{food.purpose}</p> : null}
                    </li>
                  ))}
                </ul>
              </Group>
            ) : null}
            {diet.foods_to_avoid?.length ? (
              <Group title={t("ptPlanFoodsToAvoid", "Foods to limit or avoid")} titleId="pt-plan-diet-avoid">
                <ul className="m-0 grid list-none gap-3 p-0">
                  {diet.foods_to_avoid.map((food, index) => (
                    <li className="grid min-w-0 gap-0.5" key={`${food.category}-${index}`}>
                      <p className="text-label-sm break-words text-foreground">{food.category}</p>
                      {food.reason ? <p className="text-paragraph-xs break-words text-muted-foreground">{food.reason}</p> : null}
                    </li>
                  ))}
                </ul>
              </Group>
            ) : null}
            {diet.supplements?.length ? (
              <Group title={t("ptPlanSupplements", "Approved supplements")} titleId="pt-plan-diet-supplements">
                <ul className="m-0 grid list-none gap-3 p-0">
                  {diet.supplements.map((supplement, index) => (
                    <li className="grid min-w-0 gap-0.5" key={`${supplement.name}-${index}`}>
                      <p className="text-label-sm break-words text-foreground">{supplement.name}</p>
                      {supplement.frequency || supplement.duration ? <p className="text-paragraph-sm break-words text-foreground">{[supplement.frequency, supplement.duration].filter(Boolean).join(" · ")}</p> : null}
                      {supplement.reason ? <p className="text-paragraph-xs break-words text-muted-foreground">{supplement.reason}</p> : null}
                    </li>
                  ))}
                </ul>
              </Group>
            ) : null}
            {diet.additional_recommendations?.length ? (
              <Group title={t("ptPlanAdditionalNutrition", "Additional approved guidance")} titleId="pt-plan-diet-more">
                <Bullets items={diet.additional_recommendations} />
              </Group>
            ) : null}
          </WbBody>
        </WbCard>
      ) : null}
    </div>
  );
}

/** The plan's shape while it loads: the identity bar, the figures and the
 *  first row of cards. */
function PlanSkeleton({ label }: { label: string }) {
  const bone = "uz-shimmer rounded-full bg-weak";
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      <WbCard aria-hidden="true" as="div" className="min-h-16 flex-row items-center gap-3 px-panel py-3">
        <span className="grid flex-1 gap-2">
          <span className={cn(bone, "h-4 w-72 max-w-full")} />
          <span className={cn(bone, "h-3 w-48 max-w-full")} />
        </span>
      </WbCard>
      <div aria-hidden="true" className="grid grid-cols-2 gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line xl:grid-cols-4">
        {[0, 1, 2, 3].map((cell) => (
          <div className="grid gap-4 bg-surface-1 p-panel" key={cell}>
            <span className={cn(bone, "h-3 w-24")} />
            <span className="uz-shimmer h-7 w-16 rounded-md bg-weak" />
          </div>
        ))}
      </div>
      <div aria-hidden="true" className="@container min-w-0">
        <div className="grid gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem]">
          {[0, 1].map((card) => (
            <WbCard as="div" className="min-h-72" key={card}>
              <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
                <span className={cn(bone, "h-4 w-40")} />
              </div>
              <div className="grid gap-3 p-panel">
                <span className={cn(bone, "h-3 w-full")} />
                <span className={cn(bone, "h-3 w-5/6")} />
                <span className={cn(bone, "h-3 w-2/3")} />
              </div>
            </WbCard>
          ))}
        </div>
      </div>
    </div>
  );
}
