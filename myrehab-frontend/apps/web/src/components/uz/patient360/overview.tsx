'use client';
/**
 * Level 1 of Patient 360 (directive 2026-10-18, addendum): who the patient is,
 * what is relevant, what needs attention, the rehabilitation status, essential
 * vitals and what changed — one calm band, each fact once.
 *
 * Before this the identity card showed name and ID only (the roster's sex and
 * language and the record's date of birth never reached it), the alert count
 * appeared three times (header badge, red tile, card), and the plans list sat
 * 2,000 px down (Astra P360-01/04/09). Each fact now has one place: identity in
 * the header, every attention item in the one bar, counts nowhere else.
 */
import { AlertTriangle, ChevronDown, FileSearch, MessageSquare, Sparkles } from 'lucide-react';
import { useState, type ReactNode } from 'react';

import { Avatar, LinkButton } from '@/components/uz/primitives';
import { codeText, fill, useLanguage } from '@/lib/i18n';
import { counted } from '@/lib/i18n/counted';
import { formatDateTime } from '@/lib/i18n/datetime';
import { roleLabel } from '@/lib/i18n/enum';
import { cn } from '@/lib/utils';
import type { ChartAlert, Identity, JobListItem, PatientPlanItem, Series, TaskExecution, TimelineEvent, VitalReading } from './data';
import { FIELD_KEY_PREFIX, type ContextEntry } from './field-state';
import { renderRecordValue } from './record-value';

const DIAGNOSIS_FIELDS = ['diagnosis', 'primary_diagnosis', 'diagnosis_stage', 'diagnosis_severity', 'diagnosis_laterality', 'secondary_diagnoses'];
const SAFETY_FIELDS = ['allergy', 'red_flags', 'absolute_contraindications', 'relative_contraindications', 'precautions', 'escalation_plan', 'safety_thresholds'];
const VITAL_ORDER = ['systolic_bp', 'heart_rate', 'spo2', 'respiratory_rate', 'temperature', 'blood_glucose', 'weight_kg'] as const;
/* Each reading is labelled by the corpus key that names it WITH its unit in the reader's language
   (the unit literals were English in every locale; Astra R12). */
export const VITAL_LABEL_KEY: Record<string, [string, string]> = {
  systolic_bp: ['vitalBPSystolic', 'Systolic blood pressure (upper number)'], diastolic_bp: ['vitalBPDiastolic', 'Diastolic blood pressure (lower number)'],
  heart_rate: ['vitalHR', 'Heart rate (bpm)'], spo2: ['vitalSpO2', 'SpO2 (%)'],
  respiratory_rate: ['vitalRespRate', 'Breathing rate (breaths/min)'], temperature: ['vitalTemp', 'Temperature (°C)'],
  blood_glucose: ['vitalGlucose', 'Blood glucose (mg/dL)'], weight_kg: ['planWeight', 'Weight (kg)'],
};

/** One timeline event as a line: a chart entry names its field and its state, not just "Chart entry". */
export function eventLine(event: TimelineEvent, t: (key: string, fallback: string) => string): string {
  if (event.kind === 'clinical_entry') {
    const ref = event.ref as { field?: string };
    const state = typeof event.state === 'string' ? event.state : '';
    if (ref.field) {
      const parts = [codeText(t, FIELD_KEY_PREFIX, ref.field), codeText(t, 'p360State_', state)];
      if (typeof event.version === 'number') parts.push(fill(t('p360Version', 'Version {n}'), { n: event.version }));
      if (event.source === 'patient_reported') parts.push(codeText(t, 'p360Source_', 'patient_reported'));
      return parts.join(' · ');
    }
  }
  return codeText(t, 'p360Event_', event.kind);
}

function Panel({ title, children, action, className }: { title: string; children: ReactNode; action?: ReactNode; className?: string }) {
  return (
    <section className={cn('grid content-start gap-3 rounded-2xl border border-line bg-surface-1 p-5', className)}>
      <div className="flex items-baseline justify-between gap-3">
        <h3 className="text-label-sm text-muted-foreground">{title}</h3>
        {action}
      </div>
      {children}
    </section>
  );
}

/* ------------------------------------------------------------------ header */

export function PatientHeader({
  identity,
  fallbackName,
  patientId,
  assignmentRole,
  record,
  hasPlan,
  latestPlanJob,
  phone,
}: {
  identity: Identity | null;
  fallbackName: string;
  patientId: number;
  assignmentRole?: string | null;
  record: ContextEntry[];
  hasPlan: boolean;
  latestPlanJob: JobListItem | undefined;
  /** The doctor's roster carries the phone; the chart (also read by the MDT record) does not. */
  phone?: string | null;
}) {
  const { t, lang } = useLanguage();
  const name = identity?.name || fallbackName;
  const facts: Array<{ key: string; label: string; value: ReactNode }> = [{ key: 'id', label: t('p360PatientId', 'ID'), value: <span className="tabular">{patientId}</span> }];
  if (identity?.age_years != null) facts.push({ key: 'age', label: t('p360Born', 'Born'), value: <span className="tabular">{counted(t, lang, 'p360AgeYears', identity.age_years)}{identity.date_of_birth ? ` · ${formatDateTime(lang, `${identity.date_of_birth}T00:00:00`, { dateStyle: 'medium' })}` : ''}</span> });
  if (identity?.gender_as_recorded) facts.push({ key: 'sex', label: t('p360Sex', 'Sex as recorded'), value: t(`p360Gender_${identity.gender_as_recorded.toLowerCase()}`, identity.gender_as_recorded) });
  if (identity?.primary_language) facts.push({ key: 'lang', label: t('p360Language', 'Language'), value: codeText(t, 'p360Lang_', identity.primary_language.toLowerCase()) });
  if (identity?.enrollment_status) facts.push({ key: 'enrolled', label: t('p360Enrolled', 'Enrolled'), value: <span>{codeText(t, 'p360Enrollment_', identity.enrollment_status)}{identity.enrolled_at ? ` · ${formatDateTime(lang, identity.enrolled_at, { dateStyle: 'medium' })}` : ''}</span> });
  if (phone) facts.push({ key: 'phone', label: t('p360Phone', 'Phone'), value: <span className="tabular whitespace-nowrap">{phone}</span> });

  const diagnoses = DIAGNOSIS_FIELDS.map((field) => record.find((entry) => entry.field === field && (entry.field_state === 'present' || entry.field_state === 'pending_verification'))).filter((entry): entry is ContextEntry => Boolean(entry));

  return (
    <header aria-labelledby="p360-patient-name" className="grid gap-5 rounded-2xl border border-line bg-surface-1 px-6 py-5">
      <div className="flex flex-wrap items-start gap-4">
        <Avatar className="size-12 text-base" name={name} />
        <div className="grid min-w-[min(100%,16rem)] flex-1 gap-1">
          <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1">
            <h2 className="p360-patient-name text-foreground" id="p360-patient-name" translate="no">
              {name}
            </h2>
            {assignmentRole ? <span className="text-paragraph-sm text-muted-foreground">{capitalise(roleLabel(assignmentRole, t), lang)}</span> : null}
          </div>
          <p className="m-0 text-paragraph-md text-foreground" data-p360-diagnoses="">
            {diagnoses.length ? (
              diagnoses.map((entry, index) => (
                <span key={entry.field}>
                  {index ? <span className="text-soft-foreground"> · </span> : null}
                  {entry.field === 'diagnosis' || entry.field === 'primary_diagnosis' ? null : <span className="text-muted-foreground">{codeText(t, FIELD_KEY_PREFIX, entry.field)}: </span>}
                  {renderRecordValue(entry.value, t)}
                </span>
              ))
            ) : (
              <span className="text-muted-foreground">{t('p360DiagnosesNone', 'No diagnosis recorded')}</span>
            )}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {latestPlanJob ? (
            <LinkButton href={`/dashboard/composer?job_id=${encodeURIComponent(latestPlanJob.job_id)}#evidence`} size="sm" variant="ghost">
              <FileSearch aria-hidden="true" className="size-4" />
              {t('epOpenBtn', 'Open evidence panel')}
            </LinkButton>
          ) : null}
          <LinkButton href={`/dashboard/inbox?patient_id=${patientId}`} size="sm" variant="secondary">
            <MessageSquare aria-hidden="true" className="size-4" />
            {t('convoMessagePatient', 'Message patient')}
          </LinkButton>
          <LinkButton href={`/dashboard/composer?patient_id=${patientId}`} size="sm" variant="primary">
            <Sparkles aria-hidden="true" className="size-4" />
            {hasPlan ? t('adaptPlan', 'Create revised plan') : t('p360CreatePlan', 'Create plan')}
          </LinkButton>
        </div>
      </div>
      {/* `main dt` "ID" followed by its `dd` is how e2e reads which patient the chart shows. */}
      <dl className="m-0 flex flex-wrap gap-x-10 gap-y-3 border-t border-line pt-4">
        {facts.map((fact) => (
          <div className="grid gap-0.5" key={fact.key}>
            <dt className="text-paragraph-xs text-muted-foreground">{fact.label}</dt>
            <dd className="m-0 text-paragraph-sm text-foreground">{fact.value}</dd>
          </div>
        ))}
      </dl>
    </header>
  );
}

/* ---------------------------------------------------------- attention bar */

export function AttentionBar({
  alerts,
  executions,
  record,
  onOpenSafety,
}: {
  alerts: ChartAlert[];
  executions: TaskExecution[];
  record: ContextEntry[];
  onOpenSafety: () => void;
}) {
  const { t, lang } = useLanguage();
  const [open, setOpen] = useState(false);
  const flagged = executions.filter((task) => task.red_flag_triggered && !task.clinician_reviewed_at);
  const pending = record.filter((entry) => entry.field_state === 'pending_verification');
  const safety = record.filter((entry) => SAFETY_FIELDS.includes(entry.field) && entry.field_state === 'present');
  const urgent = alerts.some((alert) => /critical|urgent|high/i.test(alert.priority));
  const parts: string[] = [];
  if (alerts.length) parts.push(counted(t, lang, 'p360AttentionAlerts', alerts.length));
  if (flagged.length) parts.push(counted(t, lang, 'p360AttentionFlags', flagged.length));
  if (pending.length) parts.push(counted(t, lang, 'p360AttentionPending', pending.length));
  if (safety.length) parts.push(counted(t, lang, 'p360AttentionSafety', safety.length));
  const actionable = alerts.length + flagged.length + pending.length;

  const foldable = flagged.length + pending.length + safety.length;
  if (!parts.length) {
    return (
      <div className="flex items-center gap-2 rounded-xl bg-weak/60 px-4 py-3 text-paragraph-sm text-muted-foreground" data-p360-attention="clear" id="p360-alerts">
        {t('p360AttentionNone', 'No open attention items')}
      </div>
    );
  }
  return (
    <section
      aria-label={t('p360Attention', 'Attention')}
      className={cn('rounded-xl border px-4', urgent ? 'border-danger/40 bg-danger-soft/40' : actionable ? 'border-warning/40 bg-warning-soft/40' : 'border-line bg-weak/60')}
      data-p360-attention={urgent ? 'urgent' : actionable ? 'open' : 'info'}
      id="p360-alerts"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 py-3">
        {actionable ? <AlertTriangle aria-hidden="true" className={cn('size-4 shrink-0', urgent ? 'text-danger' : 'text-warning')} /> : null}
        <span className="text-label-sm text-foreground">{t('p360Attention', 'Attention')}</span>
        <span className="min-w-0 flex-1 text-paragraph-sm text-foreground">{parts.join(' · ')}</span>
        {foldable ? (
          <button
            aria-controls="p360-attention-detail"
            aria-expanded={open}
            className="inline-flex items-center gap-1 rounded-md text-paragraph-sm text-primary outline-none hover:underline focus-visible:ring-2 focus-visible:ring-primary"
            onClick={() => setOpen((value) => !value)}
            type="button"
          >
            {open ? t('p360AttentionHide', 'Hide details') : t('p360AttentionShow', 'Show details')}
            <ChevronDown aria-hidden="true" className={cn('size-4 transition-transform', open && 'rotate-180')} />
          </button>
        ) : null}
      </div>
      {alerts.length ? (
        // Open alerts never fold: a credible concern stays visible and actionable (§7).
        <table className="mb-3 w-full border-collapse text-paragraph-sm" data-p360-alert-rows="">
          <caption className="sr-only">{t('p360AttentionAlertsTitle', 'Open alerts')}</caption>
          <tbody>
            {alerts.map((alert) => {
              const high = /critical|urgent|high/i.test(alert.priority);
              return (
                <tr className="border-t border-line/60 align-baseline" data-alert-id={alert.id} key={alert.id}>
                  <td className={cn('w-px py-2 pe-4 whitespace-nowrap font-medium', high ? 'text-danger' : 'text-foreground')}>{codeText(t, 'p360Priority_', String(alert.priority).toLowerCase())}</td>
                  <td className="py-2 pe-4">
                    <span className="text-foreground">{alert.title}</span>
                    {alert.body ? <span className="block text-paragraph-xs text-muted-foreground">{alert.body}</span> : null}
                  </td>
                  <td className="w-px py-2 pe-4 whitespace-nowrap text-paragraph-xs text-soft-foreground">{alert.created_at ? <time dateTime={alert.created_at}>{formatDateTime(lang, alert.created_at)}</time> : null}</td>
                  <td className="w-px py-2 text-end whitespace-nowrap">
                    <a className="text-paragraph-xs text-primary hover:underline" href={`/dashboard/inbox?severity=${encodeURIComponent(String(alert.priority || '').toLowerCase())}`}>{t('p360OpenInbox', 'Open in inbox')}</a>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : null}
      <div className="grid gap-5 border-t border-line/70 py-4" hidden={!open || !foldable} id="p360-attention-detail">
        {flagged.length ? (
          <AttentionGroup title={t('p360AttentionFlagsTitle', 'Flagged sessions')}>
            {flagged.map((task) => (
              <li className="flex flex-wrap items-baseline gap-x-3 text-paragraph-sm" key={task.task_id}>
                <span className="text-foreground">{task.exercise_name}</span>
                <time className="text-paragraph-xs text-soft-foreground" dateTime={task.completed_at || task.scheduled_date}>{formatDateTime(lang, task.completed_at || `${task.scheduled_date}T00:00:00`)}</time>
                <a className="text-paragraph-xs text-primary hover:underline" href="/dashboard/monitoring">{t('p360ReviewInMonitoring', 'Review')}</a>
              </li>
            ))}
          </AttentionGroup>
        ) : null}
        {pending.length ? (
          <AttentionGroup title={t('p360AttentionPendingTitle', 'Pending verification')}>
            {pending.map((entry) => (
              <li className="text-paragraph-sm text-foreground" key={entry.field}>
                {codeText(t, FIELD_KEY_PREFIX, entry.field)}
                {entry.reason ? <span className="text-muted-foreground"> · {entry.reason}</span> : null}
              </li>
            ))}
          </AttentionGroup>
        ) : null}
        {safety.length ? (
          <AttentionGroup title={t('p360Domain_safety', 'Safety and precautions')}>
            {safety.map((entry, index) => (
              <li className="grid grid-cols-[minmax(8rem,12rem)_minmax(0,1fr)] gap-x-4 text-paragraph-sm" key={`${entry.field}-${index}`}>
                <span className="text-muted-foreground">{codeText(t, FIELD_KEY_PREFIX, entry.field)}</span>
                <span className="min-w-0 text-foreground">{renderRecordValue(entry.value, t)}</span>
              </li>
            ))}
            <li>
              <button className="text-paragraph-sm text-primary hover:underline" onClick={onOpenSafety} type="button">
                {t('p360Edit', 'Edit')}
              </button>
            </li>
          </AttentionGroup>
        ) : null}
      </div>
    </section>
  );
}

function AttentionGroup({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="grid gap-2">
      <h4 className="text-label-xs uppercase tracking-wide text-muted-foreground">{title}</h4>
      <ul className="m-0 grid list-none gap-2.5 p-0">{children}</ul>
    </div>
  );
}

/* ---------------------------------------------------------- overview band */

export function OverviewBand({
  plans,
  series,
  vitals,
  timeline,
  onOpenTimeline,
}: {
  plans: PatientPlanItem[] | null;
  series: Series | null | 'failed';
  vitals: VitalReading[] | null;
  timeline: TimelineEvent[] | null | 'failed';
  onOpenTimeline: () => void;
}) {
  const { t, lang } = useLanguage();
  const activePlan = plans?.find((plan) => /active|approved|delivered/i.test(plan.status ?? ''));
  const week = series && series !== 'failed' ? series.adherence.slice(-7) : null;
  const planned = week ? week.reduce((sum, day) => sum + day.prescribed, 0) : 0;
  const done = week ? week.reduce((sum, day) => sum + day.completed, 0) : 0;
  const latest = vitals?.[0] ?? null;

  return (
    <div className="grid gap-4 @4xl:grid-cols-3">
      <Panel title={t('p360RehabStatus', 'Rehabilitation')}>
        {activePlan ? (
          <p className="m-0 text-paragraph-md text-foreground">
            {fill(t('p360PlanLine', 'Plan #{id} · version {version}'), { id: activePlan.plan_id, version: activePlan.version_number ?? 1 })}
            <span className="block text-paragraph-sm text-muted-foreground">{capitalise(codeText(t, 'gpPlanStatus_', activePlan.status ?? ''), lang)}</span>
          </p>
        ) : (
          <p className="m-0 text-paragraph-md text-muted-foreground">{t('p360NoActivePlan', 'No approved plan yet')}</p>
        )}
        <div className="grid gap-0.5 border-t border-line pt-3">
          <span className="text-paragraph-xs text-muted-foreground">{t('p360Sessions7d', 'Sessions in the last 7 days')}</span>
          <span className="text-paragraph-sm text-foreground">
            {series === 'failed' ? t('p360SeriesFailed', 'The measurements could not be loaded.') : planned ? fill(t('p360SessionsOf', '{done} of {planned} completed'), { done, planned }) : t('p360SessionsNone', 'No sessions scheduled')}
          </span>
        </div>
      </Panel>

      <Panel title={t('p360LatestVitals', 'Latest vital signs')}>
        {latest ? (
          <>
            <dl className="m-0 grid grid-cols-2 gap-x-6 gap-y-2">
              {VITAL_ORDER.filter((key) => (key === 'systolic_bp' ? latest.systolic_bp != null || latest.diastolic_bp != null : latest[key] != null)).slice(0, 6).map((key) => (
                <div className="grid gap-0.5" key={key}>
                  <dt className="text-paragraph-xs text-muted-foreground">
                    {key === 'systolic_bp' ? `${t('vitalBP', 'Blood pressure')} (${t('vitalBPUnit', 'mmHg')})` : t(VITAL_LABEL_KEY[key][0], VITAL_LABEL_KEY[key][1])}
                  </dt>
                  <dd className="tabular m-0 text-paragraph-md text-foreground">
                    {key === 'systolic_bp' ? `${latest.systolic_bp ?? '—'}/${latest.diastolic_bp ?? '—'}` : String(latest[key])}
                  </dd>
                </div>
              ))}
            </dl>
            {latest.recorded_at ? <time className="text-paragraph-xs text-soft-foreground" dateTime={latest.recorded_at}>{formatDateTime(lang, latest.recorded_at.replace(' ', 'T'))}</time> : null}
          </>
        ) : (
          <p className="m-0 text-paragraph-sm text-muted-foreground">{vitals === null ? t('p360VitalsUnavailable', 'The vital sign readings could not be loaded.') : t('p360NoVitals', 'No vital signs recorded')}</p>
        )}
      </Panel>

      <Panel
        action={
          <button className="text-paragraph-xs text-primary hover:underline" onClick={onOpenTimeline} type="button">
            {t('p360ViewTimeline', 'Open timeline')}
          </button>
        }
        title={t('p360RecentChanges', 'Recent changes')}
      >
        {timeline === 'failed' ? (
          <p className="m-0 text-paragraph-sm text-muted-foreground">{t('p360TimelineFailed', 'The timeline could not be loaded.')}</p>
        ) : timeline === null ? (
          <div aria-busy="true" className="uz-shimmer h-16 rounded-md bg-weak" />
        ) : timeline.length ? (
          <ul className="m-0 grid list-none gap-2 p-0">
            {timeline.slice(0, 5).map((event, index) => (
              /* The whole line is read, never cut: the panel is a third of the page and a field, its state,
                 version and source do not fit one line in every language (Astra N4-b: three cut lines read
                 identically in ru at 1280 px). The date sits under the line. */
              <li className="grid gap-0.5 text-paragraph-sm" data-recent-change="" key={`${event.kind}-${event.at}-${index}`}>
                <span className="min-w-0 break-words text-foreground" data-recent-change-text="">{eventLine(event, t)}</span>
                <time className="text-paragraph-xs text-soft-foreground" dateTime={event.at}>{formatDateTime(lang, event.at, { dateStyle: 'medium' })}</time>
              </li>
            ))}
          </ul>
        ) : (
          <p className="m-0 text-paragraph-sm text-muted-foreground">{t('p360NoChanges', 'Nothing recorded yet')}</p>
        )}
      </Panel>
    </div>
  );
}

function capitalise(text: string, lang: string): string {
  return text.charAt(0).toLocaleUpperCase(lang) + text.slice(1);
}
