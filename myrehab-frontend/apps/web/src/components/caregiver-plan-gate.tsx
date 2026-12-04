'use client';

/**
 * Patient plan, for the person helping at home: today's exercises
 * (GET /caregivers/tasks/today) as a list, beside the one being helped with —
 * what it is, its dose, its safety limits, and the log of what was done
 * (POST /caregivers/patient/{id}/task/{id}/log).
 *
 * ONE EXERCISE AT A TIME. The old screen printed every task with its own
 * open form, 6,900px tall on a phone. Now the list says what is done, what
 * is left and what the care team has put on hold; the detail shows one
 * exercise, opened on the first one still to do. Logging it moves on to the
 * next one left, so a relative can work down the day without scrolling back.
 *
 * Layout: the figures, then the work grid split by its own width — the list
 * as a 22.5rem navigator on the left (the plan review's outline pattern), the
 * exercise on the right; stacked (list, then exercise) below that width.
 */
import { FormEvent, useCallback, useRef, useState, type Ref } from 'react';
import { Ban, ChevronRight, Lock, OctagonX, TriangleAlert } from 'lucide-react';

import { apiFetch } from '@/lib/api';
import { fill, useLanguage, type LanguageCode } from '@/lib/i18n';
import { formatDateTime } from '@/lib/i18n/datetime';
import { readCollection } from '@/lib/payload';
import { cn } from '@/lib/utils';
import { communityCareCopy } from '@/lib/community-care-copy';
import { caregiverUiCopy } from '@/lib/caregiver-ui-copy';
import { CaregiverSkeleton, useCaregiverLoad, type CaregiverOutcome } from '@/components/caregiver-today-gate';
import { Badge, Button, LinkButton } from '@/components/uz/primitives';
import { EmptyState, ErrorState, ForbiddenState, StateCard } from '@/components/uz/states';
import { StatCard, StatStrip } from '@/components/uz/ui/layout';
import { Alert } from '@/components/uz/ui/alert';
import { Field, Input, Select, Textarea } from '@/components/uz/ui/field';
import { notify } from '@/components/uz/ui/toast';
import { WbBody, WbCard, WbFacts, WbFooter, WbHeader, WbStepMark } from '@/components/uz/workbench';
import { counted } from "@/lib/i18n/counted";

type Task = {
  id: number;
  patient_id: number;
  exercise_name: string;
  exercise_description?: string | null;
  prescribed_sets?: number | null;
  prescribed_reps?: number | null;
  prescribed_duration_minutes?: number | null;
  prescribed_hold_seconds?: number | null;
  stop_if_pain_exceeds?: number | null;
  precautions?: string | null;
  contraindications?: string | null;
  status: string;
  is_completed: boolean;
  scheduled_date: string;
};

type Translate = (key: string, fallback: string) => string;

/* A task the care team holds is "flagged"; it cannot be logged until cleared. */
const isHeld = (task: Task) => task.status === 'flagged';
const isOpen = (task: Task) => !task.is_completed && !isHeld(task);

/** The prescription in one line ("3 × 10 · 3 s hold"); empty when none was set. */
function doseOf(task: Task, t: Translate, lang: LanguageCode): string {
  return [
    task.prescribed_sets != null && task.prescribed_reps != null ? `${task.prescribed_sets} × ${task.prescribed_reps}` : null,
    task.prescribed_sets != null && task.prescribed_reps == null ? counted(t, lang, 'ptDoseSetsCount', task.prescribed_sets) : null,
    task.prescribed_sets == null && task.prescribed_reps != null ? counted(t, lang, 'ptDoseRepsCount', task.prescribed_reps) : null,
    task.prescribed_duration_minutes != null ? `${task.prescribed_duration_minutes} ${t('ptDoseMinutesShort', 'min')}` : null,
    task.prescribed_hold_seconds != null ? fill(t('planDoseHold', '{n} s hold'), { n: task.prescribed_hold_seconds }) : null,
  ]
    .filter(Boolean)
    .join(' · ');
}

/** ?patient=<id> from the overview or Today's care opens that patient's tasks. */
function patientParam(): number | null {
  if (typeof window === 'undefined') return null;
  const n = Number(new URLSearchParams(window.location.search).get('patient'));
  return Number.isInteger(n) && n > 0 ? n : null;
}

async function loadTasks(signal: AbortSignal): Promise<CaregiverOutcome<Task[]>> {
  const response = await apiFetch('/caregivers/tasks/today', { signal });
  if (response.status === 401) return { state: 'signed-out' };
  if (response.status === 403) return { state: 'forbidden' };
  if (!response.ok) throw new Error('caregiver-tasks');
  return { state: 'ready', value: await readCollection<Task>(response, 'caregiver tasks', 'tasks', 'items') };
}

export function CaregiverPlanGate() {
  const { t, lang } = useLanguage();
  const copy = communityCareCopy[lang];
  const { state, value: tasks, retry, refresh } = useCaregiverLoad('caregivers/tasks/today', loadTasks);
  /* Read once on the client; the server render is the loading state, so the
     first paint never depends on it. */
  const [patientFilter, setPatientFilter] = useState<number | null>(patientParam);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const listRef = useRef<HTMLElement>(null);
  const detailRef = useRef<HTMLElement>(null);

  const select = useCallback((id: number) => {
    setSelectedId(id);
    /* Stacked (a phone, a narrow window): the exercise sits under the list,
       so bring it into view; side by side it already is. */
    requestAnimationFrame(() => {
      const list = listRef.current;
      const detail = detailRef.current;
      if (!list || !detail || detail.getBoundingClientRect().top < list.getBoundingClientRect().bottom - 1) return;
      const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      detail.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    });
  }, []);

  /* The four non-ready states are the shared ones, each keeping this page's
     own title. The signed-out card is composed from StateCard because
     SignedOutState takes no title of its own. */
  if (state === 'loading') return <CaregiverSkeleton label={t('cgLoading', 'Loading…')} figures={4} rows={5} />;
  if (state === 'signed-out')
    return (
      <StateCard
        icon={<Lock className="size-5" />}
        tone="info"
        title={t('cgSignInTitle', 'Care coordination stays protected.')}
        description={t('cgSignInEyebrow', 'Sign-in required')}
        action={
          <LinkButton variant="primary" href="/login">
            {t('backToLogin', 'Sign in securely')}
          </LinkButton>
        }
      />
    );
  if (state === 'forbidden')
    return (
      <ForbiddenState
        heading={t('cgForbiddenTitle', 'This workspace is for assigned caregivers.')}
        description={t('cgForbiddenBody', 'Your account does not have caregiver access. No patient data was displayed.')}
      />
    );
  if (state === 'error' || !tasks)
    return <ErrorState heading={t('cgLoadError', 'Could not load. Please retry.')} body={t('cgUnavailableEyebrow', 'Workspace unavailable')} onRetry={retry} />;

  const completed = tasks.filter((task) => task.is_completed).length;
  const held = tasks.filter(isHeld).length;
  const open = tasks.filter(isOpen).length;
  const visible = tasks.filter((task) => patientFilter === null || task.patient_id === patientFilter);
  const patients = [...new Set(tasks.map((task) => task.patient_id))];
  const groups = [...new Set(visible.map((task) => task.patient_id))].map((id) => ({ id, rows: visible.filter((task) => task.patient_id === id) }));
  /* The exercise shown: the one chosen, else the first still to do, else the
     first on hold, else the first of the day. */
  const selected =
    visible.find((task) => task.id === selectedId) ?? visible.find(isOpen) ?? visible.find(isHeld) ?? visible[0] ?? null;
  const patientLabel = (id: number) => fill(copy.patientNumber, { id });

  /* After a log: the next exercise still to do after this one (then any
     before it), else the next one on hold, so the day reads top to bottom. */
  async function logged(task: Task) {
    const index = visible.findIndex((row) => row.id === task.id);
    const order = [...visible.slice(index + 1), ...visible.slice(0, Math.max(index, 0))];
    const next = order.find(isOpen) ?? order.find(isHeld) ?? null;
    setSelectedId(next ? next.id : task.id);
    notify({ title: t('cgTaskLogged', 'Task logged.') });
    await refresh();
  }

  const filter =
    patients.length > 1 || patientFilter !== null ? (
      <Select
        aria-label={t('cgSelectPatient', 'Patient')}
        size="sm"
        value={patientFilter === null ? 'all' : String(patientFilter)}
        onValueChange={(next) => {
          setPatientFilter(next === 'all' ? null : Number(next));
          setSelectedId(null);
        }}
        options={[
          { value: 'all', label: t('filterAll', 'All patients') },
          ...[...new Set([...patients, ...(patientFilter === null ? [] : [patientFilter])])].map((id) => ({ value: String(id), label: patientLabel(id) })),
        ]}
      />
    ) : null;

  const doneVisible = visible.filter((task) => task.is_completed).length;

  return (
    <div className="grid min-w-0 gap-section">
      {/* Every figure counts the rows GET /caregivers/tasks/today returned, and
          each says so. A figure that names no response field is a figure a
          reader cannot check, and this screen is where a relative decides what
          to help someone do today. */}
      <StatStrip className="grid-cols-2 xl:grid-cols-4" aria-label={t('cgTodayTasks', "Today's tasks")}>
        <StatCard label={t('cgStatTasks', "Today's tasks")} value={tasks.length} source="caregivers/tasks/today.tasks.length" />
        <StatCard label={t('cgStatDone', 'Completed')} value={completed} source="caregivers/tasks/today.tasks[].is_completed" />
        <StatCard label={t('cgStatRemaining', 'Remaining')} value={open} source="caregivers/tasks/today.tasks[].is_completed" />
        <StatCard label={copy.onHold} value={held} source="caregivers/tasks/today.tasks[].status" />
      </StatStrip>

      <div className="@container min-w-0">
        <div className={cn('grid min-w-0 gap-section', selected && '@4xl:grid-cols-[22.5rem_minmax(0,1fr)]')}>
          <WbCard aria-labelledby="caregiver-plan-title" ref={listRef}>
            <WbHeader
              titleId="caregiver-plan-title"
              title={t('cgTodayTasks', "Today's tasks")}
              meta={visible.length ? fill(copy.doneOfTotal, { done: doneVisible, total: visible.length }) : null}
            />
            {filter ? <div className="border-b border-line px-panel py-3">{filter}</div> : null}
            <WbBody flush>
              {!tasks.length ? (
                <EmptyState
                  size="inline"
                  title={t('cgNoTasksTitle', 'No tasks scheduled today')}
                  description={t('cgNoTasksBody', "Your patient's exercises for today will appear here when scheduled.")}
                />
              ) : !visible.length ? (
                <EmptyState size="inline" variant="no-results" onClearFilters={() => setPatientFilter(null)} />
              ) : (
                groups.map((group) => (
                  <section aria-labelledby={`caregiver-plan-group-${group.id}`} key={group.id}>
                    <div className="flex min-h-10 items-center justify-between gap-3 border-b border-line bg-surface-2 px-panel py-2">
                      <h3 className="text-foreground" id={`caregiver-plan-group-${group.id}`}>
                        {patientLabel(group.id)}
                      </h3>
                      <span className="text-paragraph-xs text-muted-foreground tabular-nums">
                        {fill(copy.doneOfTotal, { done: group.rows.filter((task) => task.is_completed).length, total: group.rows.length })}
                      </span>
                    </div>
                    <ul className="m-0 grid list-none divide-y divide-line border-b border-line p-0">
                      {group.rows.map((task) => (
                        <TaskRow current={task.id === selected?.id} key={task.id} onSelect={select} task={task} />
                      ))}
                    </ul>
                  </section>
                ))
              )}
            </WbBody>
          </WbCard>

          {selected ? <TaskDetail key={selected.id} onLogged={logged} patientLabel={patientLabel(selected.patient_id)} ref={detailRef} task={selected} /> : null}
        </div>
      </div>
    </div>
  );
}

function TaskRow({ task, current, onSelect }: { task: Task; current: boolean; onSelect: (id: number) => void }) {
  const { t, lang } = useLanguage();
  const copy = communityCareCopy[lang];
  const dose = doseOf(task, t, lang);
  const held = isHeld(task);
  const status = task.is_completed ? t('cgDone', 'Done') : held ? copy.onHold : t('cgPending', 'Pending');
  return (
    <li className="min-w-0">
      <button
        aria-current={current ? 'true' : undefined}
        className="group/row relative flex min-h-14 w-full min-w-0 items-center gap-3 px-panel py-3 text-left transition-colors duration-200 hover:bg-surface-2 aria-[current=true]:bg-weak"
        onClick={() => onSelect(task.id)}
        type="button"
      >
        {/* The row being helped with carries the brand edge. */}
        <span aria-hidden="true" className="absolute inset-y-0 left-0 hidden w-0.5 bg-primary group-aria-[current=true]/row:block" />
        <WbStepMark state={task.is_completed ? 'done' : held ? 'blocked' : current ? 'current' : 'todo'} />
        <span className="grid min-w-0 flex-1 gap-0.5">
          <span className="text-label-sm text-foreground">{task.exercise_name}</span>
          <span className="text-paragraph-xs text-muted-foreground">
            {dose ? <span className="tabular-nums">{dose} · </span> : null}
            <span className={task.is_completed ? 'text-success' : held ? 'text-warning' : undefined}>{status}</span>
          </span>
        </span>
        <ChevronRight aria-hidden="true" className="size-4 shrink-0 text-soft-foreground" />
      </button>
    </li>
  );
}

function TaskDetail({ task, patientLabel, onLogged, ref }: { task: Task; patientLabel: string; onLogged: (task: Task) => Promise<void>; ref: Ref<HTMLElement> }) {
  const { t, lang } = useLanguage();
  const copy = communityCareCopy[lang];
  const ui = caregiverUiCopy[lang];
  const [assistance, setAssistance] = useState('');
  const [sets, setSets] = useState('');
  const [reps, setReps] = useState('');
  const [minutes, setMinutes] = useState('');
  const [painBefore, setPainBefore] = useState('');
  const [painAfter, setPainAfter] = useState('');
  const [notes, setNotes] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const held = isHeld(task);
  const loggable = isOpen(task);
  const dose = doseOf(task, t, lang);
  const titleId = `caregiver-task-${task.id}`;

  async function submit(event: FormEvent<HTMLElement>) {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const response = await apiFetch(`/caregivers/patient/${task.patient_id}/task/${task.id}/log`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          assistance_level: assistance,
          completed_sets: task.prescribed_sets == null ? null : Number(sets),
          completed_reps: task.prescribed_reps == null ? null : Number(reps),
          completed_duration_minutes: task.prescribed_duration_minutes == null ? null : Number(minutes),
          pain_level_before: painBefore === '' ? null : Number(painBefore),
          pain_level_after: painAfter === '' ? null : Number(painAfter),
          assistance_notes: notes.trim() || null,
        }),
      });
      if (!response.ok) {
        setError(response.status === 409 ? t('cgTaskBlocked', 'This task cannot be logged until the care team clears it.') : t('cgTaskLogError', 'Could not log task.'));
        return;
      }
      await onLogged(task);
    } catch {
      setError(t('cgTaskLogError', 'Could not log task.'));
    } finally {
      setSaving(false);
    }
  }

  /* THE SAFETY PRESCRIPTION, before anything is assisted or logged: the pain
     ceiling, what not to do and the precautions the scheduler stored on the
     task. Neutral rows; the mark carries the weight. */
  const safety = [
    task.stop_if_pain_exceeds != null
      ? { key: 'stop', icon: <OctagonX className="size-4 text-danger" />, term: t('planExStopPain', 'Stop if pain exceeds'), value: <span className="text-label-sm text-danger tabular-nums">{task.stop_if_pain_exceeds}/10</span> }
      : null,
    task.contraindications ? { key: 'contra', icon: <Ban className="size-4 text-danger" />, term: t('planChipContra', 'Do not do if'), text: task.contraindications } : null,
    task.precautions ? { key: 'caution', icon: <TriangleAlert className="size-4 text-warning" />, term: t('planChipPrecaution', 'Precautions'), text: task.precautions } : null,
  ].filter((row) => row !== null);

  /* Numbers sit on one baseline even when a label wraps to two lines. */
  const number = (key: string, label: string, value: string, set: (next: string) => void, max: number, required: boolean) => (
    <Field className="content-end" key={key} label={label} required={required}>
      {(field) => <Input inputMode="numeric" max={String(max)} min="0" onChange={(event) => set(event.target.value)} type="number" value={value} {...field} />}
    </Field>
  );
  const doseFields = [
    task.prescribed_sets != null ? number('sets', t('ptExerciseActualSets', 'Sets completed'), sets, setSets, 50, true) : null,
    task.prescribed_reps != null ? number('reps', t('ptExerciseActualReps', 'Repetitions completed'), reps, setReps, 200, true) : null,
    task.prescribed_duration_minutes != null ? number('minutes', t('ptExerciseActualMinutes', 'Minutes completed'), minutes, setMinutes, 240, true) : null,
  ].filter(Boolean);

  return (
    <WbCard
      aria-labelledby={titleId}
      as={loggable ? 'form' : 'section'}
      className="@container/task scroll-mt-24"
      data-caregiver-task={task.id}
      onSubmit={loggable ? submit : undefined}
      ref={ref}
    >
      <WbHeader
        actions={
          <Badge dot tone={task.is_completed ? 'success' : held ? 'warning' : 'neutral'}>
            {task.is_completed ? t('cgDone', 'Done') : held ? copy.onHold : t('cgPending', 'Pending')}
          </Badge>
        }
        meta={patientLabel}
        title={task.exercise_name}
        titleId={titleId}
      />
      <WbBody className={cn('grid content-start gap-6', loggable && '@4xl/task:grid-cols-2 @4xl/task:gap-x-8')}>
        <section aria-labelledby={`${titleId}-how`} className="grid content-start gap-4">
          <h3 className="text-foreground" id={`${titleId}-how`}>
            {ui.howToHelp}
          </h3>
          {task.exercise_description ? <p className="m-0 max-w-3xl text-paragraph-md text-foreground">{task.exercise_description}</p> : null}
          <WbFacts
            columns={2}
            items={[
              dose ? { key: 'dose', label: ui.dose, value: <span className="break-normal tabular-nums">{dose}</span> } : null,
              { key: 'date', label: ui.scheduledFor, value: <span className="break-normal tabular-nums">{formatDateTime(lang, task.scheduled_date)}</span> },
            ]}
          />
          <div className="grid gap-2">
            <p className="m-0 text-label-sm text-foreground">{t('cgSafetyTitle', 'Safety instructions')}</p>
            {safety.length ? (
              <ul aria-label={t('cgSafetyTitle', 'Safety instructions')} className="m-0 grid list-none divide-y divide-line overflow-hidden rounded-lg border border-line p-0">
                {safety.map((row) => (
                  <li className="flex min-h-12 items-start gap-3 px-4 py-3" key={row.key}>
                    <span aria-hidden="true" className="mt-0.5 shrink-0">
                      {row.icon}
                    </span>
                    {'value' in row ? (
                      <span className="flex min-w-0 flex-1 flex-wrap items-baseline justify-between gap-x-3 gap-y-1">
                        <span className="text-label-sm text-foreground">{row.term}</span>
                        {row.value}
                      </span>
                    ) : (
                      <span className="grid min-w-0 flex-1 gap-0.5">
                        <span className="text-label-sm text-foreground">{row.term}</span>
                        <span className="text-paragraph-sm text-foreground">{row.text}</span>
                      </span>
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="m-0 text-paragraph-sm text-muted-foreground">{ui.noSafety}</p>
            )}
          </div>
          {held ? (
            <Alert role="status" status="warning">
              {t('cgTaskBlocked', 'This task cannot be logged until the care team clears it.')}
            </Alert>
          ) : task.is_completed ? (
            <Alert role="status" status="success">
              {ui.markedDone}
            </Alert>
          ) : null}
        </section>

        {loggable ? (
          <section aria-labelledby={`${titleId}-log`} className="grid content-start gap-4">
            <div className="grid gap-1">
              <h3 className="text-foreground" id={`${titleId}-log`}>
                {copy.logTitle}
              </h3>
              <p className="m-0 text-paragraph-xs text-muted-foreground">
                {t('cgPlanBody', 'Record only the assistance and activity you directly observed. Safety holds remain controlled by the care team.')}
              </p>
            </div>
            <Field label={t('cgAssistanceLevel', 'Assistance level')} required>
              {(field) => (
                <Select
                  onValueChange={setAssistance}
                  options={[
                    { value: '', label: t('cgChooseAssistance', 'Choose assistance') },
                    { value: 'independent', label: t('cgAssistIndependent', 'Independent'), description: ui.assist.independent },
                    { value: 'minimal', label: t('cgAssistMinimal', 'Minimal assistance'), description: ui.assist.minimal },
                    { value: 'moderate', label: t('cgAssistModerate', 'Moderate assistance'), description: ui.assist.moderate },
                    { value: 'maximal', label: t('cgAssistMaximal', 'Maximal assistance'), description: ui.assist.maximal },
                    { value: 'dependent', label: t('cgAssistDependent', 'Fully dependent'), description: ui.assist.dependent },
                  ]}
                  value={assistance}
                  {...field}
                />
              )}
            </Field>
            {doseFields.length ? <div className="grid gap-4 @md/task:grid-cols-2">{doseFields}</div> : null}
            <div className="grid gap-4 @md/task:grid-cols-2">
              {number('before', t('cgPainBefore', 'Pain before (0–10)'), painBefore, setPainBefore, 10, false)}
              {number('after', t('ptExercisePainAfter', 'Pain after (0–10)'), painAfter, setPainAfter, 10, false)}
            </div>
            <Field label={t('cgAssistNotes', 'Assistance notes (optional)')}>
              {(field) => <Textarea maxLength={500} onChange={(event) => setNotes(event.target.value)} rows={3} value={notes} {...field} />}
            </Field>
            {error ? (
              <Alert role="alert" status="error">
                {error}
              </Alert>
            ) : null}
          </section>
        ) : null}
      </WbBody>
      {loggable ? (
        <WbFooter className="justify-end">
          <Button className="w-full @md/task:w-auto" disabled={saving} size="md" type="submit" variant="primary">
            {saving ? t('shared.saving', 'Saving…') : t('cgLogTask', 'Log completion')}
          </Button>
        </WbFooter>
      ) : null}
    </WbCard>
  );
}
