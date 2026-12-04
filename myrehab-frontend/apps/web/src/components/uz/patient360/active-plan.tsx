'use client';
/**
 * The approved plan as the patient performs it (directive 2026-10-18 §6): goals → phases →
 * exercises with dose, frequency, limits, the registry's reviewed instruction in the reader's
 * language and each exercise's video. Read from GET /plans/patient360/{id}/plan, which serves
 * only the approved, current, executable plan — a draft never appears here.
 *
 * A video opens in a large dialog without leaving the chart. An exercise with no video says so
 * and links to the plan's own media workflow, where the doctor adds a permitted source.
 */
import { ChevronDown, PlayCircle } from 'lucide-react';
import { useState } from 'react';

import { ProtectedVideo } from '@/components/uz/protected-video';
import { Button, LinkButton } from '@/components/uz/primitives';
import { Modal } from '@/components/uz/ui/modal';
import { codeText, fill, useLanguage, type LanguageCode } from '@/lib/i18n';
import { managedMediaPath } from '@/lib/media-playback';
import { isPlayableVideoSource } from '@/lib/video-source';
import { cn } from '@/lib/utils';
import { counted } from '@/lib/i18n/counted';
import { PhaseControls } from './phase-controls';
import type { PlanView, PlanViewExercise, PlanViewPhase } from './data';

function dose(exercise: PlanViewExercise, t: (key: string, fallback: string) => string, lang: LanguageCode): string {
  const parts: string[] = [];
  if (exercise.sets != null || exercise.reps != null) parts.push(fill(t('p360DoseSetsReps', '{sets} × {reps}'), { sets: exercise.sets ?? '—', reps: exercise.reps ?? '—' }));
  if (exercise.hold_seconds != null) parts.push(fill(t('p360DoseHold', 'hold {n} s'), { n: exercise.hold_seconds }));
  if (exercise.duration_minutes != null) parts.push(fill(t('p360DoseMinutes', '{n} min'), { n: exercise.duration_minutes }));
  if (exercise.frequency) parts.push(exercise.frequency);
  if (exercise.days_per_week != null) parts.push(counted(t, lang, 'p360DaysPerWeek', exercise.days_per_week));
  return parts.join(' · ');
}

function VideoDialog({ exercise, onClose }: { exercise: PlanViewExercise | null; onClose: () => void }) {
  const { t } = useLanguage();
  if (!exercise || !exercise.video_url) return null;
  const url = exercise.video_url;
  const managed = managedMediaPath(url);
  return (
    <Modal bodyClassName="p-0" className="w-[min(96vw,80rem)]" onClose={onClose} open size="xl" title={exercise.name}>
      <div className="bg-black">
        {managed ? (
          <ProtectedVideo action={t('watchVideo', 'Watch demonstration')} className="aspect-video max-h-[80vh] w-full object-contain" contentPath={managed} name={exercise.name} />
        ) : isPlayableVideoSource(url) ? (
          <video aria-label={`${t('watchVideo', 'Watch demonstration')}: ${exercise.name}`} autoPlay className="aspect-video max-h-[80vh] w-full object-contain" controls playsInline preload="metadata" src={url} />
        ) : (
          <div className="grid place-items-center gap-3 p-10 text-center text-white">
            <p className="m-0 max-w-prose text-paragraph-sm">{t('p360VideoExternal', 'This demonstration is hosted elsewhere and opens in a new tab.')}</p>
            <LinkButton href={url} rel="noreferrer" size="sm" target="_blank" variant="secondary">
              {t('watchVideo', 'Watch demonstration')}
            </LinkButton>
          </div>
        )}
      </div>
    </Modal>
  );
}

function ExerciseRow({ exercise, onWatch, mediaHref }: { exercise: PlanViewExercise; onWatch: (exercise: PlanViewExercise) => void; mediaHref: string | null }) {
  const { t, lang } = useLanguage();
  const [open, setOpen] = useState(false);
  const line = dose(exercise, t, lang);
  return (
    <li className="grid gap-2 py-4" data-plan-exercise={exercise.plan_exercise_id}>
      <div className="flex flex-wrap items-start gap-x-6 gap-y-2">
        <div className="grid min-w-[min(100%,16rem)] flex-1 gap-0.5">
          <span className="text-label-sm text-foreground">{exercise.name}</span>
          {line ? <span className="tabular text-paragraph-sm text-muted-foreground">{line}</span> : null}
        </div>
        {exercise.stop_if_pain_exceeds != null ? (
          <span className="text-paragraph-xs text-muted-foreground">{fill(t('p360StopAbove', 'Stop if pain is above {n}/10'), { n: exercise.stop_if_pain_exceeds })}</span>
        ) : null}
        {exercise.video_url ? (
          <Button onClick={() => onWatch(exercise)} size="sm" variant="secondary">
            <PlayCircle aria-hidden="true" className="size-4" />
            {t('watchVideo', 'Watch demonstration')}
          </Button>
        ) : (
          <span className="flex items-center gap-2 text-paragraph-xs text-muted-foreground" data-media-state={exercise.media_state}>
            {codeText(t, 'p360Media_', exercise.media_state)}
            {mediaHref ? <a className="text-primary hover:underline" href={mediaHref}>{t('p360AddVideo', 'Add a video')}</a> : null}
          </span>
        )}
      </div>
      {exercise.instruction || exercise.precautions || exercise.contraindications ? (
        <div className="grid gap-1">
          <button aria-expanded={open} className="inline-flex w-fit items-center gap-1 text-paragraph-xs text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-primary" onClick={() => setOpen((v) => !v)} type="button">
            {open ? t('p360HideInstructions', 'Hide instructions') : t('p360ShowInstructions', 'Instructions and limits')}
            <ChevronDown aria-hidden="true" className={cn('size-3.5 transition-transform', open && 'rotate-180')} />
          </button>
          <div className="grid max-w-prose gap-2 text-paragraph-sm text-foreground" hidden={!open}>
            {exercise.instruction ? (
              <p className="m-0 whitespace-pre-line">
                {exercise.instruction}
                {exercise.instruction_source === 'registry' ? <span className="ms-2 text-paragraph-xs text-soft-foreground">· {t('p360RegistryText', 'Reviewed library text')}</span> : null}
              </p>
            ) : null}
            {exercise.precautions ? <p className="m-0"><span className="text-muted-foreground">{t('p360Field_precautions', 'Precautions')}: </span>{exercise.precautions}</p> : null}
            {exercise.contraindications ? <p className="m-0"><span className="text-muted-foreground">{t('p360Contraindications', 'Contraindications')}: </span>{exercise.contraindications}</p> : null}
          </div>
        </div>
      ) : null}
    </li>
  );
}

export function ActivePlan({ view, mediaHref, patientName, onPlanChanged }: { view: PlanView | null | 'failed'; mediaHref: string | null; patientName: string; onPlanChanged: () => void }) {
  const { t } = useLanguage();
  const [watching, setWatching] = useState<PlanViewExercise | null>(null);
  if (view === null) return <div aria-busy="true" className="uz-shimmer h-24 rounded-md bg-weak" />;
  if (view === 'failed') return <p className="m-0 text-paragraph-sm text-muted-foreground">{t('p360PlanFailed', 'The approved plan could not be loaded.')}</p>;
  if (!view.plan) return <p className="m-0 text-paragraph-sm text-muted-foreground">{t('p360NoActivePlan', 'No approved plan yet')}</p>;
  const plan = view.plan;
  return (
    <div className="grid gap-5">
      {plan.short_term_goals || plan.long_term_goals ? (
        <dl className="m-0 grid gap-4 @3xl:grid-cols-2">
          {plan.short_term_goals ? (
            <div className="grid gap-1">
              <dt className="text-paragraph-xs text-muted-foreground">{t('p360ShortGoals', 'Short-term goals')}</dt>
              <dd className="m-0 whitespace-pre-line text-paragraph-sm text-foreground">{plan.short_term_goals}</dd>
            </div>
          ) : null}
          {plan.long_term_goals ? (
            <div className="grid gap-1">
              <dt className="text-paragraph-xs text-muted-foreground">{t('p360LongGoals', 'Long-term goals')}</dt>
              <dd className="m-0 whitespace-pre-line text-paragraph-sm text-foreground">{plan.long_term_goals}</dd>
            </div>
          ) : null}
        </dl>
      ) : null}
      <PhaseControls currentPhase={plan.current_phase_number} onChanged={onPlanChanged} patientName={patientName} planId={plan.plan_id} status={plan.status} totalPhases={plan.total_phases} />
      <ol className="m-0 grid list-none gap-3 p-0">
        {plan.phases.map((phase) => (
          <PhaseBlock key={phase.phase_number} mediaHref={mediaHref} onWatch={setWatching} phase={phase} />
        ))}
      </ol>
      <VideoDialog exercise={watching} onClose={() => setWatching(null)} />
    </div>
  );
}

function PhaseBlock({ phase, onWatch, mediaHref }: { phase: PlanViewPhase; onWatch: (e: PlanViewExercise) => void; mediaHref: string | null }) {
  const { t, lang } = useLanguage();
  const [open, setOpen] = useState(Boolean(phase.is_current));
  const id = `p360-phase-${phase.phase_number}`;
  return (
    <li className={cn('rounded-xl border px-5', phase.is_current ? 'border-primary/30 bg-primary-soft/30' : 'border-line')} data-phase={phase.phase_number}>
      <button aria-controls={id} aria-expanded={open} className="flex w-full flex-wrap items-baseline gap-x-4 gap-y-1 py-4 text-start outline-none focus-visible:ring-2 focus-visible:ring-primary" onClick={() => setOpen((v) => !v)} type="button">
        <span className="text-label-sm text-foreground">{fill(t('p360PhaseN', 'Phase {n}'), { n: phase.phase_number })}{phase.name ? ` · ${phase.name}` : ''}</span>
        {phase.is_current ? <span className="text-paragraph-xs font-medium text-primary">{t('p360CurrentPhase', 'Current phase')}</span> : null}
        <span className="ms-auto inline-flex items-center gap-1 text-paragraph-xs text-muted-foreground">
          {counted(t, lang, 'p360ExerciseCount', phase.exercises.length)}
          <ChevronDown aria-hidden="true" className={cn('size-4 transition-transform', open && 'rotate-180')} />
        </span>
      </button>
      <div hidden={!open} id={id}>
        {phase.clinical_goals ? <p className="m-0 max-w-prose pb-2 text-paragraph-sm text-muted-foreground">{phase.clinical_goals}</p> : null}
        <ul className="m-0 grid list-none divide-y divide-line border-t border-line p-0">
          {phase.exercises.map((exercise) => (
            <ExerciseRow exercise={exercise} key={exercise.plan_exercise_id} mediaHref={mediaHref} onWatch={onWatch} />
          ))}
        </ul>
      </div>
    </li>
  );
}
