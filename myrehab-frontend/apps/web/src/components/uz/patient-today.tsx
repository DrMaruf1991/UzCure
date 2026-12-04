'use client';

/**
 * Patient "Today" — the day's plan.
 *
 * Data source is GET /api/dashboard/today, served by PlanSlicer.get_patient_today
 * (app/services/plan_slicer.py). That payload carries clinical control flags the
 * previous implementation ignored entirely:
 *
 *   has_plan      no active plan exists
 *   is_paused     the doctor paused the plan, with a reason
 *   safety_hold   a vitals/symptom recalibration blocked today's release, and
 *                 the backend deliberately returns ZERO tasks
 *   day_type      "rest" with a clinician-authored rest_message
 *   ramp_up_*     reduced intensity during the first days of a plan
 *
 * The prior gate rendered a fixed list of exercises and vitals regardless of any
 * of these, so a patient under a safety hold was still shown exercises to
 * perform. Nothing here is rendered that the backend did not send, and a hold or
 * pause suppresses the task list rather than decorating it.
 *
 * LAYOUT (round 4, the workbench grammar). The day's work comes first: the
 * figure strip (from 640px), then one work grid — today's exercises as the
 * main card; beside it the check-in, the help card (SOS) and the contact
 * card, the last growing so both columns end on one line — then the
 * measurements and the medicines as a pair of equal cards. On a phone the
 * grid is one column in the order a patient works through the morning:
 * check in, the help card, exercise, then who to contact. The grid places
 * the cards on a wide screen, so the reading order and the keyboard order
 * stay the day's order at every width.
 */
import { useCallback, useEffect, useId, useState, type FormEvent, type ReactNode } from 'react';
import {
  AlertOctagon,
  AlertTriangle,
  CalendarX,
  ChevronDown,
  ChevronRight,
  Eye,
  MessageSquare,
  Moon,
  PauseCircle,
  PlayCircle,
  ShieldAlert,
  Video,
} from 'lucide-react';

import { apiFetch } from '@/lib/api';
import { Avatar, Badge, Button, LinkButton } from './primitives';
import { ProgressBar } from './chart';
import { EmptyState, ErrorState, StateCard } from './states';
import { Alert } from './ui/alert';
import { Field, Input, Label, Textarea } from './ui/field';
import { StatCard, StatStrip } from './ui/layout';
import { WbBody, WbCard, WbFacts, WbFooter, WbHeader, WbList, WbStepMark } from './workbench';
import { cn } from '@/lib/utils';
import { fill, useLanguage, type LanguageCode, type Translate } from '@/lib/i18n';
import { formatNumber } from '@/lib/i18n/datetime';
import { prescriptionOf, type PrescriptionFact } from '@/lib/prescription';
import { patientUiCopy } from '@/lib/patient-ui-copy';
import { ClinicalLanguageDisclosure } from './clinical-language-disclosure';
import { isPlayableVideoSource } from '@/lib/video-source';
import { managedMediaPath } from '@/lib/media-playback';
import { ProtectedVideo } from './protected-video';

type Task = {
  id: number;
  name?: string | null;
  description?: string | null;
  sets?: number | null;
  reps?: number | null;
  hold_seconds?: number | null;
  duration_minutes?: number | null;
  video_url?: string | null;
  thumbnail_url?: string | null;
  precautions?: string | null;
  stop_if_pain_exceeds?: number | null;
  status?: string | null;
};

/* One entry of `safety_alerts` (plan_slicer.get_execution_hold): the facts of
   a hold as data. Each entry also carries an English `message`; it is not
   declared here, so it cannot be read. */
type SafetyAlert = {
  type?: string | null;
  severity?: string | null;
  value?: number | null;
  threshold?: number | null;
};

/* THE READER'S LANGUAGE (2026-10-08). The server also sends `message`,
   `ramp_up_note` and `safety_hold_reason`: English sentences it composes for
   a human (plan_slicer.py:77, :86, :127 and get_execution_hold), and
   `rest_message` falls back to an English column default
   (plan_visibility.py:76). This page showed them ahead of its own copy, so a
   patient reading Uzbek saw "Faol reja yoʻq" over "No active plan found"
   (measured live on preview). They are deliberately NOT declared: every
   sentence on this page is built from the structured fields below and the
   four corpora. scripts/check-patient-today-reader-language.mjs keeps it so. */
type PatientToday = {
  has_plan?: boolean;
  is_paused?: boolean;
  /** The patient's pause code (plans.py valid_reasons); read only through pauseReasonCode. */
  pause_reason?: string | null;
  pause_reason_code?: string | null;
  date?: string | null;
  day_type?: string | null;
  /** Read only through authoredRestMessage. */
  rest_message?: string | null;
  /** True only when a clinician wrote the rest message (not the column default). */
  rest_message_authored?: boolean | null;
  ramp_up_active?: boolean;
  ramp_up_day?: number | null;
  ramp_up_total?: number | null;
  safety_hold?: boolean;
  safety_alerts?: SafetyAlert[] | null;
  safety_review_update?: {
    task_id: number;
    disposition: 'continue_current_plan';
    reviewed_at: string;
  } | null;
  progress?: { total?: number; completed?: number; percentage?: number } | null;
  doctor_name?: string | null;
  streak?: number | null;
  tasks?: Task[] | null;
};

/* The patient's current plan (GET /plans/my/current), read here only for the
   language its clinical text is written in. */
type ActiveCarePlan = {
  output_language?: string | null;
};

type ActiveCarePlanResponse = { plan?: ActiveCarePlan | null };

type Medication = {
  id: number;
  drug_name: string;
  dose?: string | null;
  frequency?: string | null;
  route?: string | null;
  dose_times?: string[];
  slots_today?: Array<{ slot: string; status: string; taken_at?: string | null }>;
};

type MedicationList = { medications?: Medication[] | null };

type Feedback = { tone: 'success' | 'warning' | 'error'; text: string };

/* ---------------------------------------------- the day's state, in words -- */

/* The codes POST /plans/{id}/pause accepts (backend plans.py valid_reasons).
   Anything else is not a code this page can name. */
const PAUSE_REASON_CODES = new Set(['pain_flare', 'work', 'travel', 'fatigue', 'family', 'mood', 'medical', 'other']);

function pauseReasonCode(data: PatientToday): string | null {
  const code = data.pause_reason_code ?? data.pause_reason ?? null;
  return typeof code === 'string' && PAUSE_REASON_CODES.has(code) ? code : null;
}

/* A rest message is shown only when a clinician wrote it: that is clinical
   content in the plan's language. The column default is the server's English,
   and a payload that does not say who wrote it is treated as the default. */
function authoredRestMessage(data: PatientToday): string | null {
  const text = data.rest_message_authored === true ? data.rest_message?.trim() : '';
  return text ? text : null;
}

const finite = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value);

/* A safety hold in the reader's words, from the alerts' structured facts.
   FAIL CLOSED: an alert this page has no words for — or a hold with no
   alerts at all — adds the generic hold body. The hold itself is never
   dropped and never falls back to the server's English. */
function safetyHoldDescription(alerts: SafetyAlert[] | null | undefined, t: Translate, lang: LanguageCode): string {
  const sentences: string[] = [];
  let unexplained = !alerts || alerts.length === 0;
  for (const alert of alerts ?? []) {
    if (alert?.type === 'pain_over_plan_threshold' && finite(alert.value) && finite(alert.threshold)) {
      sentences.push(
        fill(t('ptHoldPainOverLimit', 'Your pain after exercise ({value}/10) went above the limit in your plan ({threshold}/10). Contact your care team before continuing exercises.'), {
          value: formatNumber(lang, alert.value),
          threshold: formatNumber(lang, alert.threshold),
        }),
      );
    } else if (alert?.type === 'safety_check_unavailable') {
      // The server could not read the safety state and held the day (fail closed).
      // Saying the care team "is reviewing readings" would be untrue.
      sentences.push(t('ptHoldSafetyCheckUnavailable', "Today's safety check could not be completed. Contact your care team before continuing exercises."));
    } else if (alert?.type === 'red_flag' && finite(alert.value) && alert.value > 0) {
      sentences.push(
        fill(t('ptHoldSafetyFlags', 'Safety flags awaiting review: {count}. Your care team needs to review them before you continue.'), {
          count: formatNumber(lang, alert.value),
        }),
      );
    } else {
      unexplained = true;
    }
  }
  if (unexplained) sentences.push(t('ptSafetyHoldBody', 'Your care team is reviewing recent readings. Today\'s exercises will appear once cleared.'));
  return Array.from(new Set(sentences)).join(' ');
}

/* A pause reason a person typed (not a code) is theirs and is shown as
   written, under the reader's own label. A code-shaped value
   (lower_snake_case) is never shown raw: a known code is named in the
   reader's language, an unknown one says only that the plan is paused. */
const CODE_SHAPE = /^[a-z0-9]+(?:_[a-z0-9]+)*$/;

function enteredPauseReason(data: PatientToday): string | null {
  const text = typeof data.pause_reason === 'string' ? data.pause_reason.trim() : '';
  return text && !CODE_SHAPE.test(text) ? text : null;
}

function pausedDescription(data: PatientToday, t: Translate): string {
  const code = pauseReasonCode(data);
  const reason = code ? t(`ptPauseReason.${code}`, '') : '';
  if (reason) return fill(t('ptPausedByYouDesc', 'You paused your plan. Reason: {reason}.'), { reason });
  const entered = enteredPauseReason(data);
  if (entered) return fill(t('ptPauseReasonGiven', 'Reason given: {reason}'), { reason: entered });
  return t('ptPlanPausedDesc', 'Your care team paused your plan.');
}

function rampUpNote(data: PatientToday, t: Translate, lang: LanguageCode): string | null {
  if (data.ramp_up_active !== true || !finite(data.ramp_up_day) || !finite(data.ramp_up_total) || data.ramp_up_day < 1 || data.ramp_up_total < 1) return null;
  return fill(t('ptRampUpNote', "Day {day} of {total} of your gentle start: today's exercises are at reduced intensity."), {
    day: formatNumber(lang, data.ramp_up_day),
    total: formatNumber(lang, data.ramp_up_total),
  });
}

/* ------------------------------------------------------------ medicines -- */

function MedicationSlotActions({
  medication,
  slot,
  onSaved
}: {
  medication: Medication;
  slot: string;
  onSaved: () => void;
}) {
  const { t } = useLanguage();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function log(action: 'take' | 'skip') {
    setBusy(true);
    setError(null);
    try {
      const response = await apiFetch(
        `/patient-medications/${medication.id}/${action}?slot=${encodeURIComponent(slot)}`,
        { method: 'POST' }
      );
      if (!response.ok) throw new Error(`${action} ${response.status}`);
      onSaved();
    } catch {
      setError(t('ptMedicationLogError', 'The dose could not be updated. Nothing was changed.'));
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <div className="flex flex-wrap gap-2">
        <Button
          aria-label={`${t('ptMedicationTakenAction', 'Mark as taken')}: ${medication.drug_name}, ${slot}`}
          disabled={busy}
          size="sm"
          variant="secondary"
          onClick={() => log('take')}
        >
          {t('ptMedicationTakenAction', 'Mark as taken')}
        </Button>
        <Button
          aria-label={`${t('ptMedicationSkippedAction', 'Mark as skipped')}: ${medication.drug_name}, ${slot}`}
          disabled={busy}
          size="sm"
          variant="ghost"
          onClick={() => log('skip')}
        >
          {t('ptMedicationSkippedAction', 'Mark as skipped')}
        </Button>
      </div>
      {error ? (
        <Alert className="basis-full" status="error" role="alert">
          {error}
        </Alert>
      ) : null}
    </>
  );
}

/* The medicine table's cells: stacked blocks in a list, real cells from a
   48rem card (the plan review's table geometry: 40px header on surface-2,
   the first and last cell on the panel inset). */
const MED_TH =
  'h-10 border-b border-line bg-surface-2 px-3 text-left align-middle text-label-xs font-medium text-muted-foreground first:pl-panel last:pr-panel';
const MED_TD = 'block min-w-0 align-top @3xl/med:table-cell @3xl/med:px-3 @3xl/med:py-3 @3xl/med:first:pl-panel @3xl/med:last:pr-panel';

/* Medication timing is independent of the rehabilitation exercise day: a rest
   day, a hold or a pause never suppresses an active prescribed medicine. */
function MedicationCard({
  medications,
  state,
  onRetry,
  className
}: {
  medications: Medication[];
  state: 'loading' | 'ready' | 'error';
  onRetry: () => void;
  className?: string;
}) {
  const { lang, t } = useLanguage();
  const copy = patientUiCopy[lang].today;
  if (state === 'error')
    return (
      <WbCard className={className}>
        <WbHeader title={copy.medicationsTitle} />
        <WbBody flush className="grid place-content-center">
          <StateCard
            size="inline"
            icon={<ShieldAlert className="size-5" />}
            tone="warning"
            role="alert"
            title={t('ptMedsDue', 'Medications')}
            description={t(
              'roleModuleErrorBody',
              'Your medication schedule could not be loaded. Check your connection and try again.'
            )}
            action={
              <Button variant="secondary" size="sm" onClick={onRetry}>
                {t('ui.retry', 'Try again')}
              </Button>
            }
          />
        </WbBody>
      </WbCard>
    );
  if (medications.length === 0) return null;
  const statusLabel = (status: string) =>
    ({
      taken: t('medSlotTaken', 'Taken'),
      skipped: t('medSlotSkipped', 'Skipped'),
      missed: t('medSlotMissed', 'Missed'),
      due: t('medSlotDueNow', 'Due now'),
      future: t('medSlotUpcoming', 'Upcoming')
    })[status] ?? t('ptStatusPending', 'Pending');
  const tone = (status: string) =>
    status === 'taken' ? 'success' : status === 'missed' ? 'danger' : status === 'due' ? 'warning' : 'neutral';

  return (
    <WbCard aria-labelledby="pt-meds-title" className={className}>
      <WbHeader
        title={copy.medicationsTitle}
        titleId="pt-meds-title"
        meta={copy.medicationCount(medications.length)}
        description={copy.medicationsDescription}
      />
      {/* A list of medicines on a phone or in a half-width card; a real table
          (medicine · how to take · today's doses) once the card is 48rem
          wide, where a list would leave most of the row empty. One markup,
          two geometries, like the plan review's tables. */}
      <WbBody flush className="@container/med">
        <table className="block w-full border-collapse text-left @3xl/med:table">
          <caption className="sr-only">{copy.medicationsTitle}</caption>
          <thead className="sr-only @3xl/med:not-sr-only @3xl/med:table-header-group">
            <tr>
              <th className={MED_TH} scope="col">{copy.medicineColumn}</th>
              <th className={MED_TH} scope="col">{copy.howToTakeColumn}</th>
              <th className={MED_TH} scope="col">{copy.todayColumn}</th>
            </tr>
          </thead>
          <tbody className="block divide-y divide-line @3xl/med:table-row-group">
            {medications.map((medication) => (
              <tr key={medication.id} className="grid min-w-0 gap-1 px-panel py-4 @3xl/med:table-row @3xl/med:p-0" data-medication-id={medication.id}>
                <td className={cn(MED_TD, '@3xl/med:w-[32%]')}>
                  <h3 className="text-label-sm break-words text-foreground">{medication.drug_name}</h3>
                  {medication.dose || medication.route ? (
                    <p className="mt-1 text-paragraph-xs break-words text-muted-foreground">
                      {[medication.dose, medication.route].filter(Boolean).join(' · ')}
                    </p>
                  ) : null}
                </td>
                <td className={cn(MED_TD, 'text-paragraph-xs text-muted-foreground empty:hidden @3xl/med:w-[30%] @3xl/med:text-paragraph-sm @3xl/med:text-foreground @3xl/med:empty:table-cell')}>
                  {medication.frequency ?? null}
                </td>
                <td className={cn(MED_TD, 'pt-2 @3xl/med:pt-3')}>
                  {medication.slots_today?.length ? (
                    <ul className="grid min-w-0 gap-2">
                      {medication.slots_today.map((slot) => (
                        <li className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-2" key={slot.slot}>
                          <Badge className="tabular-nums" dot tone={tone(slot.status)}>
                            {slot.slot} · {statusLabel(slot.status)}
                          </Badge>
                          {slot.status === 'due' || slot.status === 'missed' ? (
                            <MedicationSlotActions medication={medication} slot={slot.slot} onSaved={onRetry} />
                          ) : null}
                        </li>
                      ))}
                    </ul>
                  ) : medication.dose_times?.length ? (
                    <p className="text-paragraph-xs break-words text-muted-foreground tabular-nums">
                      <span className="sr-only">{copy.doseTimes}: </span>
                      {medication.dose_times.join(' · ')}
                    </p>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </WbBody>
    </WbCard>
  );
}

/* ------------------------------------------------------------ exercises -- */

function ExerciseMedia({ task }: { task: Task }) {
  const { t } = useLanguage();
  if (!task.video_url) return null;
  const managed = managedMediaPath(task.video_url);
  if (managed) {
    return (
      <ProtectedVideo action={t('watchVideo', 'Watch demonstration')} className="aspect-video w-full rounded-lg border border-line bg-weak object-contain @2xl:max-w-xl"
        contentPath={managed} name={task.name ?? ''} poster={task.thumbnail_url ?? undefined} />
    );
  }
  const directVideo = isPlayableVideoSource(task.video_url);

  if (!directVideo) {
    return (
      <LinkButton className="justify-self-start" href={task.video_url} rel="noreferrer" size="sm" target="_blank" variant="secondary">
        <PlayCircle aria-hidden="true" className="size-4" />
        {t('watchVideo', 'Watch demonstration')}
      </LinkButton>
    );
  }

  return (
    <video
      aria-label={t('watchVideo', 'Watch demonstration')}
      className="aspect-video w-full rounded-lg border border-line bg-weak object-contain @2xl:max-w-xl"
      controls
      playsInline
      poster={task.thumbnail_url ?? undefined}
      preload="metadata"
      src={task.video_url}
    />
  );
}

/* `lead` marks the exercise that is next in the patient's sequence: its Start
   is the page's one 44px action, and primary once today's check-in is done
   (until then the check-in's Save is the primary). The rest wait as 40px
   secondary buttons. */
function ExerciseExecution({ task, onSaved, lead = false, primary = false }: { task: Task; onSaved: () => void; lead?: boolean; primary?: boolean }) {
  const { t } = useLanguage();
  const [started, setStarted] = useState(task.status === 'in_progress');
  const [sets, setSets] = useState('');
  const [reps, setReps] = useState('');
  const [durationMinutes, setDurationMinutes] = useState('');
  const [pain, setPain] = useState('');
  const [difficulty, setDifficulty] = useState('');
  const [notes, setNotes] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function start() {
    setBusy(true);
    setError(null);
    try {
      const response = await apiFetch(`/tasks/${task.id}/start`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({})
      });
      if (!response.ok) throw new Error(`start ${response.status}`);
      setStarted(true);
    } catch {
      setError(
        t('ptExerciseStartError', 'The exercise could not be started. Nothing was changed.')
      );
    } finally {
      setBusy(false);
    }
  }

  async function complete(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const completedSets = task.sets == null ? null : Number(sets);
    const completedReps = task.reps == null ? null : Number(reps);
    const completedDurationMinutes = task.duration_minutes == null ? null : Number(durationMinutes);
    if (
      (completedSets !== null && (!Number.isInteger(completedSets) || completedSets < 0)) ||
      (completedReps !== null && (!Number.isInteger(completedReps) || completedReps < 0)) ||
      (completedDurationMinutes !== null &&
        (!Number.isInteger(completedDurationMinutes) || completedDurationMinutes < 0))
    ) {
      setError(
        t('ptExerciseActualRequired', 'Enter the sets and repetitions you actually completed.')
      );
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const response = await apiFetch(`/tasks/${task.id}/complete`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          completed_sets: completedSets,
          completed_reps: completedReps,
          completed_duration_minutes: completedDurationMinutes,
          pain_level_after: pain === '' ? null : Number(pain),
          difficulty_rating: difficulty === '' ? null : Number(difficulty),
          patient_notes: notes.trim() || null,
          status: 'completed'
        })
      });
      if (!response.ok) throw new Error(`complete ${response.status}`);
      onSaved();
    } catch {
      setError(
        t('ptExerciseCompleteError', 'Completion could not be saved. Your task remains unchanged.')
      );
    } finally {
      setBusy(false);
    }
  }

  if (!started)
    return (
      <div className="grid justify-items-start gap-3">
        <Button variant={lead && primary ? 'primary' : 'secondary'} size={lead && primary ? 'md' : 'sm'} onClick={start} disabled={busy}>
          <PlayCircle aria-hidden="true" className="size-4" />
          {t('ptExerciseStart', 'Start exercise')}
        </Button>
        {error ? (
          <Alert status="error" role="alert">
            {error}
          </Alert>
        ) : null}
      </div>
    );

  return (
    <form className="grid gap-4 rounded-lg border border-line p-4" onSubmit={complete}>
      {/* Labels wrap on a phone, so each field keeps its input on the row's
          baseline rather than sliding under a longer neighbour. */}
      <div className="grid grid-cols-2 items-end gap-3 @xl:grid-cols-3 @4xl:grid-cols-5">
        {task.sets != null ? (
          <Field label={t('ptExerciseActualSets', 'Sets completed')}>
            {(control) => (
              <Input
                {...control}
                min="0"
                max="50"
                inputMode="numeric"
                required
                type="number"
                value={sets}
                onChange={(event) => setSets(event.target.value)}
              />
            )}
          </Field>
        ) : null}
        {task.reps != null ? (
          <Field label={t('ptExerciseActualReps', 'Repetitions completed')}>
            {(control) => (
              <Input
                {...control}
                min="0"
                max="200"
                inputMode="numeric"
                required
                type="number"
                value={reps}
                onChange={(event) => setReps(event.target.value)}
              />
            )}
          </Field>
        ) : null}
        {task.duration_minutes != null ? (
          <Field label={t('ptExerciseActualMinutes', 'Minutes completed')}>
            {(control) => (
              <Input
                {...control}
                min="0"
                max="240"
                inputMode="numeric"
                required
                type="number"
                value={durationMinutes}
                onChange={(event) => setDurationMinutes(event.target.value)}
              />
            )}
          </Field>
        ) : null}
        <Field label={t('ptExercisePainAfter', 'Pain after (0–10)')}>
          {(control) => (
            <Input
              {...control}
              min="0"
              max="10"
              inputMode="numeric"
              type="number"
              value={pain}
              onChange={(event) => setPain(event.target.value)}
            />
          )}
        </Field>
        <Field label={t('ptExerciseDifficulty', 'Difficulty (1–5)')}>
          {(control) => (
            <Input
              {...control}
              min="1"
              max="5"
              inputMode="numeric"
              type="number"
              value={difficulty}
              onChange={(event) => setDifficulty(event.target.value)}
            />
          )}
        </Field>
      </div>
      <Field label={t('ptExerciseNotesLabel', 'Notes (optional)')}>
        {(control) => (
          <Textarea
            {...control}
            rows={3}
            maxLength={500}
            placeholder={t('ptExerciseNotesPlaceholder', 'How it felt, symptoms…')}
            value={notes}
            onChange={(event) => setNotes(event.target.value)}
          />
        )}
      </Field>
      {error ? (
        <Alert status="error" role="alert">
          {error}
        </Alert>
      ) : null}
      <div>
        <Button variant={lead ? 'primary' : 'secondary'} size={lead ? 'md' : 'sm'} type="submit" disabled={busy}>
          {t('ptExerciseComplete', 'Save completion')}
        </Button>
      </div>
    </form>
  );
}

/* A prescription's safety rules, one line each: the icon carries the tone,
   the words stay readable. Contraindications are danger; precautions, the
   pain ceiling and the ease-off rule are warnings; monitoring is a watch. */
function SafetyFacts({ facts }: { facts: PrescriptionFact[] }) {
  if (!facts.length) return null;
  return (
    <ul className="grid gap-2">
      {facts.map((fact) => {
        const Icon = fact.tone === 'danger' ? AlertOctagon : fact.tone === 'watch' ? Eye : AlertTriangle;
        return (
          <li
            key={fact.field}
            className={cn(
              'flex min-w-0 items-start gap-2 text-paragraph-sm',
              fact.tone === 'danger' ? 'font-medium text-danger' : 'text-foreground'
            )}
          >
            <Icon
              aria-hidden="true"
              className={cn(
                'mt-0.5 size-4 shrink-0',
                fact.tone === 'danger' ? 'text-danger' : fact.tone === 'watch' ? 'text-muted-foreground' : 'text-warning'
              )}
            />
            <span className="min-w-0 break-words">{fact.field === 'stop_if_pain_exceeds' ? fact.value : `${fact.label}: ${fact.value}`}</span>
          </li>
        );
      })}
    </ul>
  );
}

function ExerciseItem({
  task,
  index,
  lead,
  primary,
  onSaved
}: {
  task: Task;
  index: number;
  lead: boolean;
  primary: boolean;
  onSaved: () => void;
}) {
  const { lang, t } = useLanguage();
  const copy = patientUiCopy[lang].today;
  const done = task.status === 'completed';
  /* A finished exercise folds to its name and dose; its details open on
     request. An exercise still to do is always whole: its stop conditions
     travel with it and are never collapsed. */
  const [open, setOpen] = useState(!done);
  const titleId = `pt-task-${task.id}-title`;
  const bodyId = `pt-task-${task.id}-body`;
  // The same projection the plan and the caregiver use (src/lib/prescription.ts).
  const rx = prescriptionOf(task, t, lang);
  const facts = [...rx.setup, ...rx.guidance];

  return (
    <li className="px-panel py-4" data-task-id={task.id} data-task-state={done ? 'completed' : lead ? 'next' : 'pending'}>
      <article aria-labelledby={titleId} className="grid min-w-0 gap-4">
        <div className="flex min-w-0 items-start gap-3">
          <WbStepMark className="mt-0.5" index={index + 1} state={done ? 'done' : lead ? 'current' : 'todo'} />
          <div className="grid min-w-0 flex-1 gap-1">
            <h3 className={cn('text-label-sm break-words', done ? 'text-muted-foreground' : 'text-foreground')} id={titleId}>
              {task.name ?? t('ptPlanExercises', 'Exercise')}
            </h3>
            {rx.dose ? <p className="text-paragraph-xs text-muted-foreground tabular-nums">{rx.dose}</p> : null}
          </div>
          {done ? (
            <Badge className="mt-px shrink-0" tone="success">
              {t('ptStatusCompleted', 'Completed')}
            </Badge>
          ) : lead ? (
            <Badge className="mt-px shrink-0" dot tone="brand">
              {copy.nextExercise}
            </Badge>
          ) : (
            <span className="sr-only">{t('ptStatusPending', 'Not yet completed')}</span>
          )}
          {done ? (
            <Button
              aria-controls={bodyId}
              aria-expanded={open}
              aria-label={`${open ? copy.hideDetails : copy.details}: ${task.name ?? ''}`}
              className="-my-2.5 -mr-2 size-10 shrink-0"
              onClick={() => setOpen((value) => !value)}
              size="icon"
              title={open ? copy.hideDetails : copy.details}
              variant="ghost"
            >
              <ChevronDown aria-hidden="true" className={cn('size-5 transition-transform duration-200 motion-reduce:transition-none', open && 'rotate-180')} />
            </Button>
          ) : null}
        </div>

        {/* Indented under the mark (20px mark + 12px gap), so the text column
            is one edge from the name down. */}
        <div className="@container grid min-w-0 gap-4 pl-8" hidden={!open} id={bodyId}>
          {rx.instruction ? (
            <div className="grid gap-1">
              <p className="text-paragraph-xs text-muted-foreground">{copy.howTo}</p>
              <p className="text-paragraph-sm text-pretty text-foreground">{rx.instruction}</p>
            </div>
          ) : null}
          {facts.length ? (
            <WbFacts
              columns={facts.length > 2 ? 3 : 2}
              items={facts.map((fact) => ({ key: fact.field, label: fact.label, value: fact.value }))}
            />
          ) : null}
          {/* Per-task clinical limits travel with the task; they are the
              patient's stop conditions. */}
          <SafetyFacts facts={rx.safety} />
          <ExerciseMedia task={task} />
          {!done ? <ExerciseExecution task={task} onSaved={onSaved} lead={lead} primary={primary} /> : null}
        </div>
      </article>
    </li>
  );
}

/* --------------------------------------------------------------- check-in -- */

type TodayCheckin = {
  pain_score?: number | null;
  mood_score?: number | null;
  completed?: boolean | null;
} | null;

function DailyCheckIn({
  hasExercisesToday,
  onPendingChange,
  className
}: {
  hasExercisesToday: boolean;
  /** true while today's check-in is readable and not yet recorded. */
  onPendingChange?: (pending: boolean) => void;
  className?: string;
}) {
  const { lang, t } = useLanguage();
  const copy = patientUiCopy[lang].today;
  const [existing, setExisting] = useState<TodayCheckin>(null);
  const [loaded, setLoaded] = useState(false);
  /* A read that failed is not "no record": saving over it would post an
     untouched 0/10 pain into today's log (design board, closing round). */
  const [readFailed, setReadFailed] = useState(false);
  const [readToken, setReadToken] = useState(0);
  const [touched, setTouched] = useState(false);
  const [pain, setPain] = useState(0);
  const [mood, setMood] = useState(7);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<Feedback | null>(null);
  const painId = useId();
  const moodId = useId();

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const response = await apiFetch('/checkin/today');
        if (response.status === 404) {
          if (active) { setExisting(null); setReadFailed(false); setLoaded(true); }
          return;
        }
        if (!response.ok) throw new Error(String(response.status));
        const payload = (await response.json()) as TodayCheckin;
        if (active) {
          setExisting(payload);
          setReadFailed(false);
          setLoaded(true);
        }
      } catch {
        if (active) { setReadFailed(true); setLoaded(true); }
      }
    })();
    return () => {
      active = false;
    };
  }, [readToken]);

  async function submit() {
    setSaving(true);
    setMessage(null);
    try {
      const response = await apiFetch('/checkin/daily', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ pain_score: pain, mood_score: mood })
      });
      if (!response.ok) throw new Error(String(response.status));
      setExisting({ pain_score: pain, mood_score: mood, completed: true });
      setMessage({ tone: 'success', text: copy.checkinSaved });
    } catch {
      setMessage({ tone: 'error', text: copy.checkinFailed });
    } finally {
      setSaving(false);
    }
  }

  const recorded = typeof existing?.pain_score === 'number';
  const pending = loaded && !readFailed && !recorded;
  useEffect(() => {
    onPendingChange?.(pending);
  }, [pending, onPendingChange]);

  return (
    <WbCard aria-labelledby="pt-checkin-title" className={className}>
      <WbHeader
        title={copy.checkinTitle}
        titleId="pt-checkin-title"
        description={t('ptCheckinDesc', 'Complete before starting exercises. Takes 30 seconds.')}
      />
      <WbBody className="grid content-start gap-4">
        {!loaded ? (
          /* Content-shaped: the two sliders, so the card does not grow from
             one line when the check-in arrives (Lighthouse read a 0.056
             layout shift on this panel). */
          <div aria-busy="true" role="status" className="grid gap-6">
            <span className="sr-only">{t('loading', 'Loading…')}</span>
            {[0, 1].map((row) => (
              <div className="grid gap-3" key={row}>
                <div className="uz-shimmer h-4 w-40 rounded-full bg-weak" />
                <div className="uz-shimmer h-2 w-full rounded-full bg-weak" />
              </div>
            ))}
          </div>
        ) : readFailed ? (
          <Alert
            role="alert"
            status="error"
            action={
              <Button onClick={() => { setLoaded(false); setReadToken((n) => n + 1); }} size="sm" type="button" variant="secondary">
                {t('ptCheckinRetry', 'Try again')}
              </Button>
            }
          >
            {t('ptCheckinReadFailed', "Today's check-in could not be read, so nothing is shown or saved until it can.")}
          </Alert>
        ) : recorded ? (
          <>
            <WbFacts
              columns={2}
              items={[
                {
                  key: 'pain',
                  label: t('ptCheckinPain', 'Pain level right now'),
                  value: <span className="text-label-md tabular-nums">{existing?.pain_score}/10</span>
                },
                typeof existing?.mood_score === 'number'
                  ? {
                      key: 'mood',
                      label: t('ptCheckinMood', 'Mood'),
                      value: <span className="text-label-md tabular-nums">{existing.mood_score}/10</span>
                    }
                  : null
              ]}
            />
            {!message ? <p className="text-paragraph-xs text-muted-foreground">{copy.checkinRecorded}</p> : null}
          </>
        ) : (
          <>
            <div className="grid min-w-0 gap-1">
              <div className="flex items-baseline justify-between gap-3">
                <label className="text-label-sm text-foreground" htmlFor={painId}>
                  {t('ptCheckinPain', 'Pain level right now')}
                </label>
                <span className="text-label-md text-foreground tabular-nums" aria-hidden="true">{pain}/10</span>
              </div>
              <input
                id={painId}
                type="range"
                min={0}
                max={10}
                value={pain}
                aria-label={t('painSliderAria', 'Pain level from 0 to 10')}
                onChange={(event) => { setPain(Number(event.target.value)); setTouched(true); }}
                className="w-full"
              />
              <div aria-hidden="true" className="flex justify-between gap-3 text-paragraph-xs text-muted-foreground">
                <span>{copy.painLow}</span>
                <span className="text-right">{copy.painHigh}</span>
              </div>
            </div>
            <div className="grid min-w-0 gap-1">
              <div className="flex items-baseline justify-between gap-3">
                <label className="text-label-sm text-foreground" htmlFor={moodId}>
                  {t('ptCheckinMood', 'Mood')}
                </label>
                <span className="text-label-md text-foreground tabular-nums" aria-hidden="true">{mood}/10</span>
              </div>
              <input
                id={moodId}
                type="range"
                min={1}
                max={10}
                value={mood}
                onChange={(event) => setMood(Number(event.target.value))}
                className="w-full"
              />
              <div aria-hidden="true" className="flex justify-between gap-3 text-paragraph-xs text-muted-foreground">
                <span>{copy.moodLow}</span>
                <span className="text-right">{copy.moodHigh}</span>
              </div>
            </div>
          </>
        )}
        {message ? (
          <Alert role={message.tone === 'error' ? 'alert' : 'status'} status={message.tone}>
            {message.text}
          </Alert>
        ) : null}
      </WbBody>
      {pending ? (
        <WbFooter>
          <Button
            variant="primary"
            onClick={submit}
            disabled={saving || !touched}
            title={!touched ? t('ptCheckinAnswerFirst', 'Move the pain slider to answer before saving.') : undefined}
            /* The shared Button base is `shrink-0 ... whitespace-nowrap`. At 390px
               the Russian label ("Сохраните и продолжайте выполнять упражнения")
               can neither shrink nor wrap, so it stretched its column past the
               card — horizontal overflow, in Russian only, on the patient's main
               screen. This one button wraps (cn() is tailwind-merge, so these
               override the base rather than sitting alongside it). */
            className="h-auto min-h-11 w-full min-w-0 py-2.5 whitespace-normal"
          >
            {saving
              ? t('saving', 'Saving…')
              : hasExercisesToday
                ? t('ptCheckinSubmit', 'Save and continue to exercises')
                : t('ptCheckinSubmitNoExercises', 'Save check-in')}
          </Button>
        </WbFooter>
      ) : null}
    </WbCard>
  );
}

/* -------------------------------------------------------------- get help -- */

/** "Need help now?": the one action that raises the alarm (SOS). */
function HelpCard({ className }: { className?: string }) {
  const { lang, t } = useLanguage();
  const copy = patientUiCopy[lang].today;
  const [sending, setSending] = useState(false);
  const [sent, setSent] = useState<Feedback | null>(null);

  async function raiseConcern() {
    setSending(true);
    try {
      const response = await apiFetch('/checkin/something-wrong', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ description: 'Patient raised an urgent concern from Today.' })
      });
      /* The endpoint answers 200 for a RECORDED concern and says separately
         whether a clinician was actually notified (checkin.py: alert_sent).
         A 200 with alert_sent:false used to read "your care team has been
         alerted" — a false reassurance in the one place it must never happen. */
      let alertSent: boolean | null = null;
      try {
        const body = (await response.json()) as { alert_sent?: unknown };
        alertSent = typeof body.alert_sent === 'boolean' ? body.alert_sent : null;
      } catch {
        alertSent = null;
      }
      setSent(
        response.ok && alertSent === true
          ? { tone: 'success', text: t('sosAlertSent', 'Your care team has been alerted.') }
          : response.ok
            ? { tone: 'warning', text: t('sosRecordedNotAlerted', 'Your concern was recorded, but your care team could not be alerted automatically.') }
            : { tone: 'error', text: t('sosAlertFailed', 'We could not alert your care team.') }
      );
    } catch {
      setSent({ tone: 'error', text: t('sosAlertFailed', 'We could not alert your care team.') });
    } finally {
      setSending(false);
    }
  }

  const titleId = 'pt-help-title';
  return (
    <WbCard aria-labelledby={titleId} className={className}>
      <WbHeader title={copy.helpTitle} titleId={titleId} />
      <WbBody className="grid content-start gap-4">
        <p className="text-paragraph-xs text-muted-foreground">
          {t(
            'sosEmergencyDesc',
            'Alerts your care team immediately.'
          )}
        </p>
        {sent ? (
          <Alert role="status" status={sent.tone}>
            {sent.text}
          </Alert>
        ) : null}
      </WbBody>
      <WbFooter>
        <Button variant="danger" size="sm" onClick={raiseConcern} disabled={sending} className="w-full">
          <ShieldAlert aria-hidden="true" className="size-4" />
          {t('sosEmergency', 'SOS Emergency')}
        </Button>
      </WbFooter>
    </WbCard>
  );
}

/** Who looks after the patient and the two ways to reach them. The doctor row
 *  is drawn only when the service names a doctor; nothing is a placeholder. */
function ContactCard({ doctorName, className }: { doctorName?: string | null; className?: string }) {
  const { lang, t } = useLanguage();
  const copy = patientUiCopy[lang].today;
  const row =
    'flex min-h-12 min-w-0 items-center gap-3 px-panel py-3 text-label-sm text-foreground no-underline transition-colors duration-200 hover:bg-weak focus-visible:bg-weak';
  return (
    <WbCard aria-labelledby="pt-contact-title" className={className}>
      <WbHeader title={copy.contactTitle} titleId="pt-contact-title" />
      <WbBody flush>
        {doctorName ? (
          <div className="flex min-h-16 min-w-0 items-center gap-3 border-b border-line px-panel py-3">
            <Avatar name={doctorName} className="size-10" />
            <div className="grid min-w-0 flex-1 gap-0.5">
              <p className="text-label-sm break-words text-foreground" translate="no">{doctorName}</p>
              <p className="text-paragraph-xs text-muted-foreground">{copy.yourDoctor}</p>
            </div>
          </div>
        ) : null}
        <WbList>
          <li>
            <LinkButton href="/dashboard/patient-messages" variant="ghost" className={cn(row, 'h-auto justify-start rounded-none font-medium')}>
              <MessageSquare aria-hidden="true" className="size-4 text-muted-foreground" />
              <span className="min-w-0 flex-1 text-left">{t('ptMsgTitle', 'Messages')}</span>
              <ChevronRight aria-hidden="true" className="size-4 text-soft-foreground" />
            </LinkButton>
          </li>
          <li>
            <LinkButton href="/dashboard/patient-teleconsult" variant="ghost" className={cn(row, 'h-auto justify-start rounded-none font-medium')}>
              <Video aria-hidden="true" className="size-4 text-muted-foreground" />
              <span className="min-w-0 flex-1 text-left">{t('ptTeleTitle', 'Video consultations')}</span>
              <ChevronRight aria-hidden="true" className="size-4 text-soft-foreground" />
            </LinkButton>
          </li>
        </WbList>
      </WbBody>
    </WbCard>
  );
}

/* ----------------------------------------------------------- measurements -- */

/**
 * THE MEASUREMENTS THE VITALS API ACCEPTS (backend patient_vitals
 * VitalSignCreate, keyed by its own field names). The patient records any of
 * them whenever they take one; nothing here is prescribed by the plan, judged
 * against a range or turned into an alert, and the doctor reads the history on
 * the patient's record. Pain is recorded by the daily check-in on this page,
 * and height is not a reading that changes from day to day.
 *
 * The label is the only thing separating two adjacent numeric inputs, so each
 * field has its own. check-distinct-measurement-labels.mjs fails the build if
 * any two share a key or an English label.
 */
const VITALS_LABEL_KEYS: Record<string, [string, string]> = {
  systolic_bp: ['vitalBPSystolic', 'Systolic blood pressure (upper number)'],
  diastolic_bp: ['vitalBPDiastolic', 'Diastolic blood pressure (lower number)'],
  heart_rate: ['vitalHR', 'Heart rate (bpm)'],
  respiratory_rate: ['vitalRespRate', 'Breathing rate (breaths/min)'],
  temperature: ['vitalTemp', 'Temperature (°C)'],
  spo2: ['pvSpO2', 'Oxygen (SpO₂)'],
  blood_glucose: ['vitalGlucose', 'Blood glucose (mg/dL)'],
  weight_kg: ['planWeight', 'Weight (kg)']
};

function VitalsLog({ className }: { className?: string }) {
  const { lang, t } = useLanguage();
  const copy = patientUiCopy[lang].today;
  const [values, setValues] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [feedback, setFeedback] = useState<Feedback | null>(null);
  const fieldId = useId();

  async function save() {
    const body: Record<string, number> = {};
    for (const field of Object.keys(VITALS_LABEL_KEYS)) {
      const value = Number(values[field]);
      if (values[field]?.trim() && Number.isFinite(value)) body[field] = value;
    }
    if (Object.keys(body).length === 0) {
      setFeedback({ tone: 'error', text: t('measurementRequired', 'Enter at least one measurement.') });
      return;
    }
    setSaving(true);
    setFeedback(null);
    try {
      const response = await apiFetch('/patient-vitals/my', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
      });
      if (response.status === 422) {
        setFeedback({ tone: 'error', text: t('measurementInvalid', 'Some values cannot be right. Check the numbers and save again.') });
        return;
      }
      if (!response.ok) throw new Error(String(response.status));
      setFeedback({ tone: 'success', text: copy.measurementSaved });
      setValues({});
    } catch {
      setFeedback({ tone: 'error', text: t('measurementSaveFailed', 'We could not save your measurement. Try again.') });
    } finally {
      setSaving(false);
    }
  }
  return (
    <WbCard aria-labelledby="pt-vitals-title" className={cn('@container', className)} data-vitals-log="">
      <WbHeader
        title={t('ptVitalsTitle', 'Log your vitals')}
        titleId="pt-vitals-title"
        description={t('ptVitalsDesc', 'Record a reading whenever you take one. Your doctor can see what you record.')}
      />
      <WbBody className="grid content-start gap-4">
        <div className="grid gap-x-6 gap-y-4 @lg:grid-cols-2 @4xl:grid-cols-4">
          {Object.entries(VITALS_LABEL_KEYS).map(([field, [key, fallback]]) => {
            const label = t(key, fallback);
            const id = `${fieldId}-${field}`;
            return (
              <div key={field} className="grid min-w-0 content-end gap-y-1">
                <Label htmlFor={id}>{label}</Label>
                <Input
                  data-vital={field}
                  id={id}
                  type="number"
                  inputMode="decimal"
                  value={values[field] ?? ''}
                  onChange={(event) => setValues((current) => ({ ...current, [field]: event.target.value }))}
                />
              </div>
            );
          })}
        </div>
        {feedback ? (
          <Alert role="status" status={feedback.tone}>
            {feedback.text}
          </Alert>
        ) : null}
      </WbBody>
      <WbFooter>
        <Button variant="secondary" size="sm" onClick={save} disabled={saving}>
          {saving ? t('saving', 'Saving…') : t('saveMeasurement', 'Save measurement')}
        </Button>
      </WbFooter>
    </WbCard>
  );
}

/* ------------------------------------------------------------------ shell -- */

/** A day with no exercise list (no plan, a hold, a pause, a rest day, nothing
 *  scheduled): the session card with its state in the body. */
function SessionStateCard({ className, children }: { className?: string; children: ReactNode }) {
  const { lang } = useLanguage();
  const copy = patientUiCopy[lang].today;
  return (
    <WbCard aria-labelledby="pt-session-title" className={className}>
      <WbHeader title={copy.sessionTitle} titleId="pt-session-title" />
      <WbBody flush className="grid place-content-center">
        {children}
      </WbBody>
    </WbCard>
  );
}

/** The day's layout while it loads: the strip, then the session card and the
 *  side column at their real widths. */
function TodaySkeleton({ label }: { label: string }) {
  const bone = 'uz-shimmer rounded-full bg-weak';
  return (
    <div aria-busy="true" aria-live="polite" className="grid min-w-0 gap-section" role="status">
      <span className="sr-only">{label}</span>
      <div aria-hidden="true" className="hidden gap-px overflow-hidden rounded-xl bg-line ring-1 ring-line sm:grid sm:grid-cols-3">
        {[0, 1, 2].map((cell) => (
          <div className="grid gap-4 bg-surface-1 p-panel" key={cell}>
            <span className={cn(bone, 'h-3 w-28')} />
            <span className="uz-shimmer h-7 w-14 rounded-md bg-weak" />
          </div>
        ))}
      </div>
      <div aria-hidden="true" className="@container min-w-0">
        <div className="grid gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem]">
          <WbCard as="div" className="min-h-96">
            <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
              <span className={cn(bone, 'h-4 w-40')} />
            </div>
            {[0, 1, 2, 3].map((row) => (
              <div className="flex items-start gap-3 border-b border-line px-panel py-4 last:border-b-0" key={row}>
                <span className={cn(bone, 'size-5 shrink-0')} />
                <span className="grid flex-1 gap-2">
                  <span className={cn(bone, 'h-3.5 w-1/2')} />
                  <span className={cn(bone, 'h-3 w-1/3')} />
                </span>
              </div>
            ))}
          </WbCard>
          <WbCard as="div" className="min-h-72">
            <div className="flex min-h-14 items-center border-b border-line px-panel py-3">
              <span className={cn(bone, 'h-4 w-48')} />
            </div>
            <div className="grid gap-6 p-panel">
              <span className={cn(bone, 'h-2 w-full')} />
              <span className={cn(bone, 'h-2 w-full')} />
            </div>
          </WbCard>
        </div>
      </div>
    </div>
  );
}

export function PatientToday() {
  const { lang, t } = useLanguage();
  const copy = patientUiCopy[lang].today;
  const [nonce, setNonce] = useState(0);
  const [result, setResult] = useState<{
    nonce: number;
    data: PatientToday | null;
    failed: boolean;
  }>({
    nonce: -1,
    data: null,
    failed: false
  });
  const [activeCarePlan, setActiveCarePlan] = useState<ActiveCarePlan | null>(null);
  // Distinguishes "there is no plan" from "the plan did not load": both are
  // null otherwise, and the page would say nothing about the second.
  const [carePlanFailed, setCarePlanFailed] = useState(false);
  const [medications, setMedications] = useState<Medication[]>([]);
  const [medicationState, setMedicationState] = useState<'loading' | 'ready' | 'error'>('loading');
  // Today's check-in is readable and not recorded yet: its Save is the primary.
  const [checkinPending, setCheckinPending] = useState(false);
  const retry = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    let active = true;
    const request = nonce;
    (async () => {
      setMedicationState('loading');
      try {
        const [today, me, carePlan, medicationList] = await Promise.all([
          apiFetch('/dashboard/today'),
          apiFetch('/patients/me').catch(() => null),
          // /plans/my/current, not /plans/my/active: "active" excludes a
          // DELIVERED plan, which is already the patient's plan. It is read
          // for the language its clinical text is written in.
          apiFetch('/plans/my/current').catch(() => null),
          apiFetch('/patient-medications/my').catch(() => null)
        ]);
        if (!today.ok) throw new Error(`dashboard/today ${today.status}`);
        const payload = (await today.json()) as PatientToday;
        // GET /dashboard/today's response_model (backend schemas/dashboard.py
        // DashboardTodayResponse) strips everything but tasks/completed/total/
        // streak, so has_plan, is_paused and safety_hold never arrive: a patient
        // with no plan, a paused plan or a HELD day all received `tasks: []` and
        // read "No tasks scheduled for today". Measured on the local stack for a
        // patient with no plan: today → {"tasks":[],"completed":0,"total":0,
        // "streak":0}; window → {"has_plan":false,...}. Until the contract carries
        // them (coord/requests/backend-o1-dashboard-today-truncated.md), the
        // plan-level flags come from the window endpoint, which the same slicer
        // serves untruncated. A payload that already states has_plan skips this.
        if (typeof payload.has_plan !== 'boolean') {
          const windowResponse = await apiFetch('/dashboard/window?days=1').catch(() => null);
          if (windowResponse?.ok) {
            const flags = (await windowResponse.json()) as {
              has_plan?: boolean;
              is_paused?: boolean;
              safety_hold?: boolean;
              days?: Array<{ safety_hold?: boolean; safety_alerts?: SafetyAlert[] | null }> | null;
            };
            if (typeof flags.has_plan === 'boolean') payload.has_plan = flags.has_plan;
            if (typeof flags.is_paused === 'boolean') payload.is_paused = flags.is_paused;
            if (flags.safety_hold === true) {
              payload.safety_hold = true;
              // The hold's facts, not its English sentence.
              payload.safety_alerts = flags.days?.find((day) => day.safety_hold)?.safety_alerts ?? null;
            }
          }
        }
        if (me && me.ok) {
          const profile = (await me.json()) as { doctor_name?: string | null };
          if (profile.doctor_name) payload.doctor_name = profile.doctor_name;
        }
        // `/plans/my/current` is fetched with .catch(() => null) above, so a
        // failure arrives here as a null or a non-ok response. It is recorded,
        // never skipped in silence: the render says the approved plan could
        // not be loaded instead of drawing a page that looks complete.
        if (carePlan?.ok) {
          const carePayload = (await carePlan.json()) as ActiveCarePlanResponse;
          if (active) {
            setActiveCarePlan(carePayload.plan ?? null);
            setCarePlanFailed(false);
          }
        } else if (active) {
          setActiveCarePlan(null);
          setCarePlanFailed(true);
        }
        if (medicationList?.ok) {
          const medicationPayload = (await medicationList.json()) as MedicationList;
          if (active) {
            setMedications(medicationPayload.medications ?? []);
            setMedicationState('ready');
          }
        } else if (active) {
          setMedicationState('error');
        }
        if (active) setResult({ nonce: request, data: payload, failed: false });
      } catch {
        if (active) setResult({ nonce: request, data: null, failed: true });
      }
    })();
    return () => {
      active = false;
    };
  }, [nonce]);

  const settled = result.nonce === nonce;
  if (!settled) return <TodaySkeleton label={copy.loadingToday} />;
  if (result.failed || !result.data) return <ErrorState onRetry={retry} />;

  const data = result.data;

  /* A day that carries no exercise list: no plan, a safety hold, a pause. The
     state takes the session card's place; the help and contact cards and the
     medicines stay, because none of them depends on the exercise day. */
  const heldState =
    data.has_plan === false ? (
      <EmptyState
        size="inline"
        icon={<CalendarX />}
        title={t('statNoPlan', 'You do not have an active plan yet.')}
        description={t('ptEmptyTasksBody', 'Your care team has not published a rehabilitation plan.')}
      />
    ) : data.safety_hold ? (
      // A safety hold means the service withheld today's tasks on purpose.
      // Showing anything exercise-shaped here would contradict a clinical
      // decision.
      <StateCard
        size="inline"
        icon={<ShieldAlert className="size-5" />}
        tone="danger"
        role="alert"
        title={t('ptSafetyHoldTitle', "Today's exercises are on hold.")}
        description={safetyHoldDescription(data.safety_alerts, t, lang)}
      />
    ) : data.is_paused ? (
      <StateCard
        size="inline"
        icon={<PauseCircle className="size-5" />}
        tone="warning"
        title={t('ptPlanPaused', 'Your plan is paused.')}
        description={pausedDescription(data, t)}
      />
    ) : null;

  const medicationCard = (className?: string) => (
    <MedicationCard className={className} medications={medications} state={medicationState} onRetry={retry} />
  );

  if (heldState) {
    return (
      <div className="grid min-w-0 gap-section">
        <div className="@container min-w-0">
          <div className="grid min-w-0 gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem] @4xl:grid-rows-[auto_minmax(0,1fr)]">
            <SessionStateCard className="@4xl:col-start-1 @4xl:row-start-1 @4xl:row-span-2">{heldState}</SessionStateCard>
            <HelpCard className="@4xl:col-start-2 @4xl:row-start-2" />
            <ContactCard className="@4xl:col-start-2 @4xl:row-start-1" doctorName={data.doctor_name} />
          </div>
        </div>
        {medicationCard()}
      </div>
    );
  }

  const tasks = data.tasks ?? [];
  const progress = data.progress ?? {};
  const total = typeof progress.total === 'number' ? progress.total : tasks.length;
  const completed =
    typeof progress.completed === 'number'
      ? progress.completed
      : tasks.filter((t) => t.status === 'completed').length;
  // Nothing scheduled is no completion measurement. The figure used to read
  // "0% Complete" beside "No tasks" — a zero for a ratio with no denominator.
  const percentage: number | null =
    total === 0
      ? null
      : typeof progress.percentage === 'number'
        ? progress.percentage
        : Math.round((completed / total) * 100);

  // Only a clinician-authored rest day reads as "Rest day" — day_type is set
  // server-side (plan_slicer) when the plan itself schedules no exercises for
  // today. A plan that simply has no tasks for today for any other reason
  // (day_type absent/other, total === 0) is not a benign rest day: it is
  // rendered as its own "no exercises scheduled" state below, with a next
  // action, instead of being folded into the same reassuring copy.
  const isRestDay = data.day_type === 'rest';
  const noExercisesToday = !isRestDay && total === 0;
  const nextTaskId = tasks.find((candidate) => candidate.status !== 'completed')?.id;
  const showMedications = medicationState === 'error' || medications.length > 0;
  const rampNote = rampUpNote(data, t, lang);

  const sessionCard = isRestDay ? (
    <StateCard
      size="inline"
      icon={<Moon className="size-5" />}
      tone="info"
      title={t('ptRestDay', 'Today is a rest day.')}
      description={
        authoredRestMessage(data) ??
        t('ptRestDayBody', 'Rest is part of your recovery. Your exercises continue on your next scheduled day.')
      }
    />
  ) : noExercisesToday ? (
    // Not a clinician-authored rest day: the schedule simply has no tasks
    // for today. Reading that as "Rest day" would tell the patient a
    // clinical decision was made when none was — this is its own state,
    // with the one action the patient can actually take.
    <StateCard
      size="inline"
      icon={<CalendarX className="size-5" />}
      tone="warning"
      title={t('statNoTasksToday', 'No tasks scheduled for today')}
      description={t(
        'ptNoExercisesBody',
        "Your schedule doesn't show exercises for today. If you expected some, message your care team."
      )}
      action={
        <LinkButton href="/dashboard/patient-messages" size="sm" variant="secondary">
          <MessageSquare aria-hidden="true" className="size-4" />
          {t('ptMsgTitle', 'Messages')}
        </LinkButton>
      }
    />
  ) : null;

  return (
    <div className="grid min-w-0 gap-section">
      {/* Standing notices, above the work they qualify. */}
      <ClinicalLanguageDisclosure outputLanguage={activeCarePlan?.output_language} />
      {carePlanFailed ? (
        <Alert role="status" size="large" status="error">
          {t(
            'ptSafetyLoadFailed',
            'Your approved plan could not be loaded, so this page may be incomplete. Reload, and contact your care team before exercising if your plan does not appear.'
          )}
        </Alert>
      ) : null}
      {data.safety_review_update?.disposition === 'continue_current_plan' ? (
        <Alert role="status" status="success">
          {t(
            'ptSafetyReviewContinued',
            'Your care team reviewed the safety flag and confirmed that your current approved plan can continue.'
          )}
        </Alert>
      ) : null}
      {rampNote ? (
        <Alert role="status" status="information">
          {rampNote}
        </Alert>
      ) : null}

      {/* The day in three figures. On a phone the session card's own header
          and bar carry them, so the day's work is the first thing on screen. */}
      <StatStrip aria-label={t('ptTodayTitle', 'Today at a glance')} className="hidden sm:grid sm:grid-cols-3">
        <StatCard label={copy.exercisesFigure} value={<span className="tabular-nums">{`${completed}/${total}`}</span>} />
        <StatCard label={copy.completionFigure} value={percentage === null ? null : <span className="tabular-nums">{`${percentage}%`}</span>} />
        <StatCard label={copy.streakFigure} value={typeof data.streak === 'number' ? <span className="tabular-nums">{data.streak}</span> : null} />
      </StatStrip>

      {/* THE WORK GRID. The DOM holds the phone's order (check in, the help
          card, the exercises, who to contact); from a 56rem container the
          grid places the exercises in the first column across all three
          rows and the other three down the second: check-in, contact, then
          the help card, which takes the rest of the height so its SOS foot
          and the exercises' foot are one line. It splits by its
          own width, not the viewport's: beside an open sidebar at 1024px the
          exercises would get 350px.

          A day without an exercise list (a rest day, nothing scheduled) puts
          its state first on a phone and in the first row beside the check-in;
          the medicines take the two rows under it, and the measurements run
          the full width below. */}
      <div className="@container min-w-0">
        <div className="grid min-w-0 gap-section @4xl:grid-cols-[minmax(0,1fr)_22.5rem] @4xl:grid-rows-[auto_auto_minmax(0,1fr)]">
          {sessionCard ? (
            <SessionStateCard className={cn('@4xl:col-start-1 @4xl:row-start-1', !showMedications && '@4xl:row-span-3')}>{sessionCard}</SessionStateCard>
          ) : null}
          <DailyCheckIn className="@4xl:col-start-2 @4xl:row-start-1" hasExercisesToday={total > 0} onPendingChange={setCheckinPending} />
          <HelpCard className="@4xl:col-start-2 @4xl:row-start-3" />

          {sessionCard ? (
            showMedications ? medicationCard('@4xl:col-start-1 @4xl:row-start-2 @4xl:row-span-2') : null
          ) : (
            <WbCard aria-labelledby="pt-exercises-title" className="@4xl:col-start-1 @4xl:row-start-1 @4xl:row-span-3">
              <WbHeader
                title={t('ptExToday', "Today's exercises")}
                titleId="pt-exercises-title"
                meta={fill(t('ptTasksDoneBadge', '{done} of {total} done'), { done: completed, total })}
                description={t('ptExTodayDesc', 'Stop and tell your care team if pain increases.')}
              />
              {percentage !== null ? (
                <div className="border-b border-line px-panel py-3">
                  <ProgressBar
                    value={percentage}
                    tone={percentage >= 100 ? 'success' : 'primary'}
                    label={fill(copy.progressLabel, { pct: percentage })}
                  />
                </div>
              ) : null}
              <WbBody flush>
                <WbList>
                  {tasks.map((task, index) => (
                    <ExerciseItem
                      index={index}
                      key={task.id}
                      lead={task.id === nextTaskId}
                      onSaved={retry}
                      primary={!checkinPending}
                      task={task}
                    />
                  ))}
                </WbList>
              </WbBody>
              <WbFooter className="justify-between">
                {typeof data.streak === 'number' ? (
                  <p className="text-paragraph-xs text-muted-foreground tabular-nums sm:hidden">
                    {copy.streakLine(data.streak)}
                  </p>
                ) : null}
                <LinkButton className="-ml-3 sm:ml-auto sm:-mr-3" href="/dashboard/patient-plan" size="sm" variant="ghost">
                  {copy.viewPlan}
                  <ChevronRight aria-hidden="true" className="size-4" />
                </LinkButton>
              </WbFooter>
            </WbCard>
          )}

          <ContactCard className="@4xl:col-start-2 @4xl:row-start-2" doctorName={data.doctor_name} />
        </div>
      </div>

      {sessionCard ? (
        <VitalsLog />
      ) : (
        <div className="@container min-w-0">
          <div className={cn('grid min-w-0 gap-section', showMedications && '@3xl:grid-cols-2')}>
            <VitalsLog />
            {medicationCard()}
          </div>
        </div>
      )}
    </div>
  );
}
