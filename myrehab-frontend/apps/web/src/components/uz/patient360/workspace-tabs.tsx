'use client';
/**
 * Level 2 and 3 of Patient 360: History · Medications · Rehabilitation ·
 * Monitoring · Outcomes · Investigations · Care team · Timeline (addendum).
 *
 * One tab is on screen at a time; the others stay in the document as hidden
 * tab panels so deep links (`#p360-<set>`) and assistive technology reach them.
 * Each tab shows its records plainly and folds what is not recorded; charts
 * draw only what was measured, through the product's single chart layer.
 */
import { ChevronDown } from 'lucide-react';
import { useState, type ReactNode } from 'react';

import { PatientEducationReview } from '@/components/uz/patient-education-review';
import { Button, LinkButton } from '@/components/uz/primitives';
import { ObservationTrend, dayStart, type ParsedSeries } from '@/components/uz/charts';
import { Alert } from '@/components/uz/ui/alert';
import { Field, Input } from '@/components/uz/ui/field';
import { Table, Td, Th, Tr } from '@/components/uz/ui/table';
import { WB_TH } from '@/components/uz/doctor-wb';
import { codeText, fill, useLanguage } from '@/lib/i18n';
import { formatDateTime } from '@/lib/i18n/datetime';
import { roleLabel } from '@/lib/i18n/enum';
import { jobHasPlan, jobLifecycleKey } from '@/lib/job-outcome';
import { cn } from '@/lib/utils';
import type { CareMember, ChartMedication, ChartSymptom, JobListItem, PatientPlanItem, PlanView, Series, SeriesPoint, TaskExecution, TimelineEvent, VitalReading } from './data';
import { saveStatement } from './data';
import { VITAL_LABEL_KEY } from './overview';
import { RANGE_VITALS, findStatement, parseLimit, planSave, prefill, type RangeDraft } from './vital-ranges';
import { isRecordedValue, type ContextEntry } from './field-state';
import { ActivePlan } from './active-plan';
import { RecordSection } from './record-section';

/* ------------------------------------------------------------------ shared */

export function Surface({ id, title, description, children, className }: { id?: string; title?: string; description?: string; children: ReactNode; className?: string }) {
  return (
    <section aria-labelledby={id && title ? `${id}-title` : undefined} className={cn('grid gap-4 rounded-2xl border border-line bg-surface-1 p-6', className)} id={id} tabIndex={id ? -1 : undefined}>
      {title ? (
        <div className="grid gap-1">
          <h3 className="text-label-md text-foreground" id={id ? `${id}-title` : undefined}>
            {title}
          </h3>
          {description ? <p className="m-0 max-w-prose text-paragraph-sm text-muted-foreground">{description}</p> : null}
        </div>
      ) : null}
      {children}
    </section>
  );
}

function Quiet({ children }: { children: ReactNode }) {
  return <p className="m-0 text-paragraph-sm text-muted-foreground">{children}</p>;
}

function Disclosure({ id, title, children, defaultOpen = false, openSignal = 0 }: { id: string; title: string; children: ReactNode; defaultOpen?: boolean; openSignal?: number }) {
  const [open, setOpen] = useState(defaultOpen);
  // A link that targets this section opens it (Astra N5); the signal increments per request.
  const [seenSignal, setSeenSignal] = useState(openSignal);
  if (openSignal !== seenSignal) {
    setSeenSignal(openSignal);
    if (!open) setOpen(true);
  }
  return (
    <div className="border-t border-line pt-1">
      <button aria-controls={id} aria-expanded={open} className="flex w-full items-center justify-between gap-3 py-3 text-start text-label-sm text-foreground outline-none focus-visible:ring-2 focus-visible:ring-primary" onClick={() => setOpen((v) => !v)} type="button">
        {title}
        <ChevronDown aria-hidden="true" className={cn('size-4 text-muted-foreground transition-transform', open && 'rotate-180')} />
      </button>
      <div hidden={!open} id={id}>
        {children}
      </div>
    </div>
  );
}

function byDomain(record: ContextEntry[], domain: string): ContextEntry[] {
  return record.filter((entry) => entry.domain === domain);
}

/** Points with ISO timestamps → the chart layer's day series (each reading kept; nothing interpolated). */
function toParsed(points: SeriesPoint[], unit: string | null, max: number | null = null): ParsedSeries {
  const observations = points
    .filter((point): point is { at: string; value: number } => typeof point.value === 'number' && Number.isFinite(point.value) && typeof point.at === 'string')
    .map((point) => ({ date: point.at.slice(0, 10), time: dayStart(point.at.slice(0, 10)), value: point.value, max }))
    .filter((point) => !Number.isNaN(point.time))
    .sort((a, b) => a.time - b.time);
  return { metric: null, unit, observations, rejected: points.length - observations.length };
}

type RecordProps = { record: ContextEntry[]; readOnly: boolean; onEdit: (entry: ContextEntry) => void };

/* ----------------------------------------------------------------- history */

export function HistoryTab({ record, readOnly, onEdit }: RecordProps) {
  const { t } = useLanguage();
  return (
    <div className="grid gap-5">
      <Surface id="p360-clinical-record">
        <div className="grid gap-8">
          <RecordSection entries={byDomain(record, 'diagnosis')} id="p360-diagnoses" onEdit={onEdit} readOnly={readOnly} title={t('p360Domain_diagnosis', 'Diagnoses')} />
          <RecordSection entries={byDomain(record, 'history')} id="p360-history" onEdit={onEdit} readOnly={readOnly} title={t('p360Domain_history', 'Clinical history')} />
        </div>
      </Surface>
      <Surface id="p360-safety">
        <RecordSection entries={byDomain(record, 'safety')} id="p360-safety-record" onEdit={onEdit} readOnly={readOnly} title={t('p360Domain_safety', 'Safety and precautions')} />
      </Surface>
      <Surface>
        <RecordSection entries={byDomain(record, 'nutrition')} id="p360-nutrition" onEdit={onEdit} readOnly={readOnly} title={t('p360Domain_nutrition', 'Nutrition, hydration and swallowing')} />
      </Surface>
    </div>
  );
}

/* ------------------------------------------------------------- medications */

export function MedicationsTab({ medications, record, readOnly, onEdit }: RecordProps & { medications: ChartMedication[] }) {
  const { t } = useLanguage();
  const missing = t('p360NotRecorded', 'Not recorded');
  const cell = (value: string | null | undefined) => (value ? value : <span className="text-soft-foreground">—<span className="sr-only">{missing}</span></span>);
  return (
    <div className="grid gap-5">
      <Surface description={t('p360MedsDesc', 'Medication context relevant to rehabilitation safety.')} id="p360-medications" title={t('p360Medications', 'Medications')}>
        {medications.length ? (
          <Table aria-labelledby="p360-medications-title" stack>
            <thead>
              <tr>
                <Th className={WB_TH}>{t('p360Drug', 'Medicine')}</Th>
                <Th className={WB_TH}>{t('p360Dose', 'Dose')}</Th>
                <Th className={WB_TH}>{t('p360Frequency', 'Frequency')}</Th>
                <Th className={WB_TH}>{t('p360Indication', 'Indication')}</Th>
                <Th className={WB_TH}>{t('p360Status', 'Status')}</Th>
              </tr>
            </thead>
            <tbody>
              {medications.map((med, index) => (
                <Tr className={cn(med.is_active === false && 'text-muted-foreground')} key={`${med.drug_name ?? 'unnamed'}-${index}`}>
                  <Td data-lead="true">
                    {med.drug_name ? <span className="text-label-sm text-foreground">{med.drug_name}</span> : <span className="text-muted-foreground">{codeText(t, 'p360State_', med.drug_name_state ?? 'not_recorded')}</span>}
                    {med.drug_class ? <span className="block text-paragraph-xs text-muted-foreground">{med.drug_class}</span> : null}
                  </Td>
                  <Td className="tabular text-paragraph-sm" data-label={t('p360Dose', 'Dose')}><span>{cell(med.dose)}</span></Td>
                  <Td className="text-paragraph-sm" data-label={t('p360Frequency', 'Frequency')}><span>{cell(med.frequency)}</span></Td>
                  <Td className="text-paragraph-sm text-muted-foreground" data-label={t('p360Indication', 'Indication')}><span>{cell(med.indication)}</span></Td>
                  <Td className="text-paragraph-sm" data-label={t('p360Status', 'Status')}><span>{med.is_active === false ? t('p360Inactive', 'Stopped') : t('p360Active', 'Active')}</span></Td>
                </Tr>
              ))}
            </tbody>
          </Table>
        ) : (
          <Quiet>{t('p360MedsEmpty', 'No medications are on record.')}</Quiet>
        )}
      </Surface>
      <Surface>
        <RecordSection entries={byDomain(record, 'medications')} id="p360-medication-context" onEdit={onEdit} readOnly={readOnly} title={t('p360Domain_medications', 'Medications at baseline')} />
      </Surface>
    </div>
  );
}

/* ---------------------------------------------------------- rehabilitation */

export function RehabilitationTab({
  patientId,
  plans,
  jobs,
  executions,
  planView,
  patientName,
  onPlanChanged,
  openEducation = false,
  educationSignal = 0,
  record,
  readOnly,
  onEdit,
}: RecordProps & { patientId: number; plans: PatientPlanItem[] | null; jobs: JobListItem[] | null; executions: TaskExecution[]; planView: PlanView | null | 'failed'; patientName: string; onPlanChanged: () => void; openEducation?: boolean; educationSignal?: number }) {
  const { t, lang } = useLanguage();
  const planJob = (planId: number) => jobs?.find((job) => job.plan_id === planId);
  const orphanJobs = (jobs ?? []).filter((job) => !job.plan_id || !(plans ?? []).some((plan) => plan.plan_id === job.plan_id));
  const executionTitle = t('p360ExecTitle', 'Recent verified execution');
  const activeJob = planView && planView !== 'failed' && planView.plan ? planJob(planView.plan.plan_id) : undefined;
  return (
    <div className="grid gap-5">
      <Surface id="p360-plans" title={t('p360PlansTitle', 'Plans and generations')}>
        {plans === null && jobs === null ? (
          <Quiet>{t('p360PlansUnavailable', 'The plan list could not be loaded.')}</Quiet>
        ) : !(plans ?? []).length && !orphanJobs.length ? (
          <Quiet>{t('p360PlansEmpty', 'No rehabilitation plan has been created for this patient yet.')}</Quiet>
        ) : (
          // The list's scope stays with the list: GET /plans/jobs holds this doctor's runs only (M2).
          <div className="grid gap-3" id="p360-generations">
          <p className="m-0 max-w-prose text-paragraph-sm text-muted-foreground">{t('p360GenerationsDesc', 'Every plan generation you started for this patient, including runs still in progress or held. Runs another clinician started are not listed.')}</p>
          <Table aria-labelledby="p360-plans-title" stack>
            <thead>
              <tr>
                <Th className={WB_TH}>{t('p360PlanId', 'Plan')}</Th>
                <Th className={WB_TH}>{t('p360Status', 'Status')}</Th>
                <Th className={cn(WB_TH, 'min-w-[12rem]')}>{t('inboxColDiagnosis', 'Diagnosis')}</Th>
                <Th className={WB_TH}>{t('p360Created', 'Created')}</Th>
                <Th className={WB_TH}><span className="sr-only">{t('inboxColAction', 'Action')}</span></Th>
              </tr>
            </thead>
            <tbody>
              {(plans ?? []).map((plan) => {
                const job = planJob(plan.plan_id);
                return (
                  <Tr data-job-id={job?.job_id} data-plan-id={plan.plan_id} key={`plan-${plan.plan_id}`}>
                    <Td className="tabular" data-lead="true" data-version={plan.version_number ?? undefined}>
                      <span className="text-label-sm whitespace-nowrap text-foreground">{fill(t('p360PlanLine', 'Plan #{id} · version {version}'), { id: plan.plan_id, version: plan.version_number ?? 1 })}</span>
                    </Td>
                    <Td className="text-paragraph-sm" data-label={t('p360Status', 'Status')}>
                      <span data-testid={plan.status === 'delivered' ? 'patient360-delivered' : undefined}>{plan.status ? capitalise(codeText(t, 'gpPlanStatus_', plan.status), lang) : '—'}</span>
                    </Td>
                    <Td className="text-paragraph-sm text-muted-foreground" data-label={t('inboxColDiagnosis', 'Diagnosis')}><span>{plan.diagnosis || '—'}</span></Td>
                    <Td className="text-paragraph-sm text-muted-foreground" data-label={t('p360Created', 'Created')}><span className="tabular whitespace-nowrap">{plan.created_at ? formatDateTime(lang, plan.created_at) : '—'}</span></Td>
                    <Td align="end">
                      {job ? (
                        <LinkButton className="text-primary" data-job-id={job.job_id} data-plan-id={plan.plan_id} data-testid="patient360-plan-link" href={`/dashboard/composer?job_id=${encodeURIComponent(job.job_id)}`} size="sm" variant="ghost">
                          {t('p360DraftOpen', 'Open & review')}
                        </LinkButton>
                      ) : <span />}
                    </Td>
                  </Tr>
                );
              })}
              {orphanJobs.map((job) => (
                <Tr data-job-id={job.job_id} key={`job-${job.job_id}`}>
                  <Td data-lead="true"><span className="text-label-sm text-foreground">{t('p360Event_generation', 'Plan generation')}</span></Td>
                  <Td className="text-paragraph-sm" data-label={t('p360Status', 'Status')}><span>{t(jobLifecycleKey(job), codeText(t, 'planLifecycle_', job.status))}</span></Td>
                  <Td className="text-paragraph-sm text-muted-foreground" data-label={t('inboxColDiagnosis', 'Diagnosis')}><span>{jobHasPlan(job) ? '—' : t('p360GenerationNoPlan', 'No plan')}</span></Td>
                  <Td className="text-paragraph-sm text-muted-foreground" data-label={t('p360Created', 'Created')}><span className="tabular whitespace-nowrap">{job.created_at ? formatDateTime(lang, job.created_at) : '—'}</span></Td>
                  <Td align="end">
                    <LinkButton className="text-primary" href={`/dashboard/composer?job_id=${encodeURIComponent(job.job_id)}`} size="sm" variant="ghost">
                      {t('p360DraftOpen', 'Open & review')}
                    </LinkButton>
                  </Td>
                </Tr>
              ))}
            </tbody>
          </Table>
          </div>
        )}
      </Surface>

      {/* The approved plan appears once its read has landed, and below the plans table, so nothing above
          it moves (Astra N2); with no approved plan the Level-1 panel and the plans table already say so (R6). */}
      {planView === 'failed' || (planView && planView.plan) ? (
        <Surface id="p360-active-plan" title={t('p360ActivePlanTitle', 'Approved plan')}>
          <ActivePlan mediaHref={activeJob ? `/dashboard/composer?job_id=${encodeURIComponent(activeJob.job_id)}` : null} onPlanChanged={onPlanChanged} patientName={patientName} view={planView} />
        </Surface>
      ) : null}

      <Surface>
        <RecordSection entries={byDomain(record, 'rehabilitation')} id="p360-rehab-record" onEdit={onEdit} readOnly={readOnly} title={t('p360Domain_rehabilitation', 'Goals and expectations')} />
      </Surface>

      <Surface description={t('p360ExecDesc', 'What the patient actually did against what was prescribed, with who recorded it.')} id="p360-executions" title={executionTitle}>
        {executions.length ? <ExecutionTable executions={executions} /> : <Quiet>{t('p360ExecEmpty', 'No completed execution has been recorded.')}</Quiet>}
      </Surface>

      {/* The education review is its own card (and carries #p360-education itself; Astra R8, N1). */}
      <section aria-label={t('p360Education', 'Patient education')}>
        <Disclosure defaultOpen={openEducation} id="p360-education-body" openSignal={educationSignal} title={t('p360Education', 'Patient education')}>
          <PatientEducationReview key={patientId} patientId={patientId} plans={plans} readOnly={readOnly} />
        </Disclosure>
      </section>
    </div>
  );
}

function ExecutionTable({ executions }: { executions: TaskExecution[] }) {
  const { t, lang } = useLanguage();
  const dose = (task: TaskExecution, actual: boolean) => {
    const minutes = actual ? task.completed_duration_minutes : task.prescribed_duration_minutes;
    if (minutes != null) return fill(t('p360DoseMinutes', '{n} min'), { n: minutes });
    const sets = actual ? task.completed_sets : task.prescribed_sets;
    const reps = actual ? task.completed_reps : task.prescribed_reps;
    if (sets == null && reps == null) return '—';
    return fill(t('p360DoseSetsReps', '{sets} × {reps}'), { sets: sets ?? '—', reps: reps ?? '—' });
  };
  return (
    <Table aria-labelledby="p360-executions-title" stack>
      <thead>
        <tr>
          <Th className={cn(WB_TH, 'min-w-[12rem]')}>{t('p360Exercise', 'Exercise')}</Th>
          <Th className={WB_TH}>{t('p360Date', 'Date')}</Th>
          <Th className={WB_TH}>{t('p360Prescribed', 'Prescribed')}</Th>
          <Th className={WB_TH}>{t('p360Completed', 'Completed')}</Th>
          <Th className={WB_TH}>{t('p360RecordedBy', 'Recorded by')}</Th>
          <Th className={WB_TH}>{t('p360PainBeforeAfter', 'Pain before → after')}</Th>
          <Th align="end" className={WB_TH}>{t('p360Difficulty', 'Difficulty')}</Th>
          <Th className={WB_TH}>{t('p360Safety', 'Safety')}</Th>
        </tr>
      </thead>
      <tbody>
        {executions.map((task) => (
          <Tr key={task.task_id}>
            <Td data-lead="true">
              <span className="text-label-sm text-foreground">{task.exercise_name}</span>
              {task.patient_notes?.trim() ? (
                <span className="mt-1 block text-paragraph-sm break-words whitespace-pre-line text-muted-foreground">
                  <span className="font-medium">{t('p360PatientNote', "Patient's note")}: </span>
                  {task.patient_notes.trim()}
                </span>
              ) : null}
            </Td>
            <Td data-label={t('p360Date', 'Date')}><time className="tabular text-paragraph-sm whitespace-nowrap text-muted-foreground" dateTime={task.completed_at || task.scheduled_date}>{formatDateTime(lang, task.completed_at || `${task.scheduled_date}T00:00:00`)}</time></Td>
            <Td className="tabular text-paragraph-sm text-muted-foreground" data-label={t('p360Prescribed', 'Prescribed')}><span>{dose(task, false)}</span></Td>
            <Td className="tabular text-paragraph-sm" data-label={t('p360Completed', 'Completed')}><span>{dose(task, true)}</span></Td>
            <Td className="text-paragraph-sm" data-label={t('p360RecordedBy', 'Recorded by')}><span>{codeText(t, 'p360Recorder_', task.recording_source)}</span></Td>
            <Td className="tabular text-paragraph-sm" data-label={t('p360PainBeforeAfter', 'Pain before → after')}><span className="whitespace-nowrap">{task.pain_level_before ?? '—'} → {task.pain_level_after ?? '—'}</span></Td>
            <Td align="end" className="tabular text-paragraph-sm" data-label={t('p360Difficulty', 'Difficulty')}><span>{task.difficulty_rating ?? '—'}</span></Td>
            <Td className="text-paragraph-sm" data-label={t('p360Safety', 'Safety')}>
              <span>{task.red_flag_triggered ? (task.clinician_reviewed_at ? t('p360FlagReviewed', 'Flagged · reviewed') : <span className="text-danger">{t('p360FlagAwaiting', 'Flagged · awaiting review')}</span>) : '—'}</span>
            </Td>
          </Tr>
        ))}
      </tbody>
    </Table>
  );
}

/* -------------------------------------------------------------- monitoring */

export function MonitoringTab({ series, vitals, symptoms, readAt, patientUserId, patientId, record, readOnly, onSaved }: { series: Series | null | 'failed'; vitals: VitalReading[] | null; symptoms: ChartSymptom[]; readAt: string | null; patientUserId: number | null; patientId: number; record: ContextEntry[]; readOnly: boolean; onSaved: () => void }) {
  const { t, lang } = useLanguage();
  const failed = series === 'failed';
  const loading = series === null;
  const data = series && series !== 'failed' ? series : null;
  const vitalSeries = data?.vitals ?? [];
  return (
    <div className="grid gap-5">
      <Surface description={t('p360VitalsDesc', 'Readings recorded by the patient or the care team, newest first, shown as recorded. Readings outside the normal ranges you set alert the patient\'s doctors.')} id="p360-vitals" title={t('p360Vitals', 'Recorded vital signs')}>
        {vitals === null ? (
          <Quiet>{t('p360VitalsUnavailable', 'The vital sign readings could not be loaded.')}</Quiet>
        ) : vitals.length ? (
          <VitalsTable patientUserId={patientUserId} vitals={vitals} />
        ) : (
          <Quiet>{t('p360VitalsEmpty', 'No vital signs have been recorded.')}</Quiet>
        )}
      </Surface>

      <NormalRanges onSaved={onSaved} patientId={patientId} readOnly={readOnly} record={record} />

      {failed || loading || vitalSeries.length ? (
        <Surface id="p360-vital-trends" title={t('p360VitalsTrends', 'Vital sign trends')}>
          {failed ? (
            <Quiet>{t('p360SeriesFailed', 'The measurements could not be loaded.')}</Quiet>
          ) : (
            <div className="grid gap-6 @5xl:grid-cols-2">
              {vitalSeries.map((s) => (
                <ObservationTrend
                  chartId={`p360-vital-${s.parameter}`}
                  failed={false}
                  key={s.parameter}
                  loading={loading}
                  question={t('p360VitalQuestion', 'How has this reading changed, and when was it measured?')}
                  readAt={readAt}
                  series={toParsed(s.points, s.unit)}
                  source={t('p360VitalSource', 'Readings recorded by the patient or the care team')}
                  timeframe={t('p360Last90Days', 'Last 90 days')}
                  title={t(`p360Vital_${s.parameter}`, s.parameter)}
                />
              ))}
            </div>
          )}
        </Surface>
      ) : null}

      <Surface id="p360-adherence" title={t('p360AdherenceTitle', 'Prescribed and completed sessions')}>
        {failed ? (
          <Quiet>{t('p360SeriesFailed', 'The measurements could not be loaded.')}</Quiet>
        ) : data && data.adherence.length ? (
          <>
            <ObservationTrend
              chartId="p360-adherence-completed"
              failed={false}
              loading={false}
              question={t('p360AdherenceTitle', 'Prescribed and completed sessions')}
              readAt={readAt}
              series={{ metric: null, unit: null, rejected: 0, observations: data.adherence.map((d) => ({ date: d.day, time: dayStart(d.day), value: d.completed, max: d.prescribed })) }}
              source={t('p360ExecDesc', 'What the patient actually did against what was prescribed, with who recorded it.')}
              timeframe={t('p360Last90Days', 'Last 90 days')}
              title={t('p360Completed', 'Completed')}
            />
            <Disclosure id="p360-adherence-table" title={t('p360AdherenceDay', 'Day')}>
              <Table aria-label={t('p360AdherenceTitle', 'Prescribed and completed sessions')} stack>
                <thead><tr><Th className={WB_TH}>{t('p360AdherenceDay', 'Day')}</Th><Th align="end" className={WB_TH}>{t('p360Prescribed', 'Prescribed')}</Th><Th align="end" className={WB_TH}>{t('p360Completed', 'Completed')}</Th><Th align="end" className={WB_TH}>{t('p360FlaggedCol', 'Flagged')}</Th></tr></thead>
                <tbody>
                  {[...data.adherence].reverse().map((d) => (
                    <Tr key={d.day}>
                      <Td data-lead="true"><span className="tabular">{formatDateTime(lang, `${d.day}T00:00:00`)}</span></Td>
                      <Td align="end" className="tabular" data-label={t('p360Prescribed', 'Prescribed')}><span>{d.prescribed}</span></Td>
                      <Td align="end" className="tabular" data-label={t('p360Completed', 'Completed')}><span>{d.completed}</span></Td>
                      <Td align="end" className="tabular" data-label={t('p360FlaggedCol', 'Flagged')}><span className={cn(d.flagged && 'text-danger')}>{d.flagged}</span></Td>
                    </Tr>
                  ))}
                </tbody>
              </Table>
            </Disclosure>
          </>
        ) : (
          <Quiet>{loading ? null : t('p360AdherenceEmpty', 'No sessions were scheduled in this period.')}</Quiet>
        )}
      </Surface>

      <Surface id="p360-symptoms" title={t('p360Symptoms', 'Symptoms')}>
        <ObservationTrend
          chartId="p360-pain"
          emptyBody={t('p360SymptomsEmpty', 'No symptom entries have been recorded.')}
          failed={failed}
          loading={loading}
          question={t('p360PainQuestion', "How has the patient's reported pain changed, and on which days was it reported?")}
          readAt={readAt}
          series={toParsed(data?.pain.points ?? [], data?.pain.unit || null, 10)}
          source={t('p360PainSource', 'Daily entries by the patient')}
          timeframe={t('p360Last90Days', 'Last 90 days')}
          title={t('p360PainTitle', 'Patient-reported pain')}
        />
        {symptoms.length ? <SymptomTable symptoms={symptoms} /> : null}
      </Surface>
    </div>
  );
}

/** The doctor's normal ranges (D6): one low/high pair per vital, saved as the `vital_ranges` statement. */
function NormalRanges({ patientId, record, readOnly, onSaved }: { patientId: number; record: ContextEntry[]; readOnly: boolean; onSaved: () => void }) {
  const statement = findStatement(record, isRecordedValue);
  // Re-keyed by version so a refreshed record resets the inputs to what the server now holds.
  return <NormalRangesForm key={statement?.version ?? 'none'} onSaved={onSaved} patientId={patientId} readOnly={readOnly} statement={statement} />;
}

function NormalRangesForm({ patientId, statement, readOnly, onSaved }: { patientId: number; statement: ContextEntry | null; readOnly: boolean; onSaved: () => void }) {
  const { t } = useLanguage();
  const [draft, setDraft] = useState<RangeDraft>(() => prefill(statement));
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [showErrors, setShowErrors] = useState(false);
  const parse = parseLimit;
  const lowOf = (v: string) => parse(draft[v].low);
  const highOf = (v: string) => parse(draft[v].high);
  const bad = (v: string, side: 'low' | 'high') => (side === 'low' ? lowOf(v) : highOf(v)) === 'bad';
  const crossed = (v: string) => {
    const low = lowOf(v);
    const high = highOf(v);
    return typeof low === 'number' && typeof high === 'number' && low >= high;
  };
  const plan = planSave(draft, statement);
  const set = (v: string, side: 'low' | 'high', text: string) => setDraft((d) => ({ ...d, [v]: { ...d[v], [side]: text } }));
  const label = (v: string) => {
    const [key, fallback] = VITAL_LABEL_KEY[v];
    return v.endsWith('_bp') ? `${t(key, fallback)} (${t('vitalBPUnit', 'mmHg')})` : t(key, fallback);
  };
  const numberError = t('p360RangeNumber', 'Each limit must be a number of 0 or more.');

  async function save() {
    setShowErrors(true);
    if (readOnly || plan.kind !== 'save') return;
    setSaving(true);
    setProblem(null);
    const outcome = await saveStatement(patientId, 'vital_ranges', { ...plan.body, reason: null, source: 'clinician' });
    setSaving(false);
    if (outcome.ok) return onSaved();
    setProblem(
      outcome.reason === 'conflict'
        ? t('p360SaveConflict', 'This field was saved by someone else after you opened it. Close and reopen it to see the current version.')
        : outcome.reason === 'refused'
          ? numberError
          : t('p360SaveFailed', 'The entry was not saved. Nothing was changed.'),
    );
  }

  return (
    <Surface
      description={t('p360RangesDesc', "A reading outside a range you set alerts the patient's doctors once a day. Leave a field empty for no limit.")}
      id="p360-normal-ranges"
      title={t('p360Ranges', 'Normal ranges')}
    >
      {problem ? <Alert role="alert" status="error">{problem}</Alert> : null}
      <div className="grid gap-4 @3xl:grid-cols-2">
        {RANGE_VITALS.map((v) => (
          <fieldset className="m-0 grid gap-2 border-0 p-0" key={v}>
            <legend className="text-label-sm text-foreground">{label(v)}</legend>
            <div className="grid grid-cols-2 gap-3">
              <Field error={showErrors ? (bad(v, 'low') ? numberError : crossed(v) ? t('p360RangeCrossed', 'The low limit must be below the high limit.') : undefined) : undefined} label={t('p360RangeLow', 'Low limit')}>
                {(control) => <Input {...control} disabled={readOnly} inputMode="decimal" onChange={(e) => set(v, 'low', e.target.value)} type="text" value={draft[v].low} />}
              </Field>
              <Field error={showErrors && bad(v, 'high') ? numberError : undefined} label={t('p360RangeHigh', 'High limit')}>
                {(control) => <Input {...control} disabled={readOnly} inputMode="decimal" onChange={(e) => set(v, 'high', e.target.value)} type="text" value={draft[v].high} />}
              </Field>
            </div>
          </fieldset>
        ))}
      </div>
      <div>
        <Button disabled={saving || readOnly || plan.kind === 'noop'} onClick={() => void save()}>{t('p360Save', 'Save')}</Button>
      </div>
    </Surface>
  );
}

function VitalsTable({ vitals, patientUserId }: { vitals: VitalReading[]; patientUserId: number | null }) {
  const { t, lang } = useLanguage();
  const cell = (value: number | null | undefined) => (value == null ? '—' : String(value));
  return (
    <Table aria-label={t('p360VitalsTable', 'All readings')} data-vitals-history="" stack>
      <thead>
        <tr>
          <Th className={WB_TH}>{t('p360When', 'When')}</Th>
          <Th align="end" className={WB_TH}>{t('vitalBP', 'Blood pressure')}</Th>
          <Th align="end" className={WB_TH}>{t('vitalHR', 'Heart rate (bpm)')}</Th>
          <Th align="end" className={WB_TH}>{t('vitalSpO2', 'SpO2 (%)')}</Th>
          <Th align="end" className={WB_TH}>{t('vitalTemp', 'Temperature (°C)')}</Th>
          <Th align="end" className={WB_TH}>{t('vitalGlucose', 'Blood glucose (mg/dL)')}</Th>
          <Th align="end" className={WB_TH}>{t('planWeight', 'Weight (kg)')}</Th>
          <Th className={WB_TH}>{t('p360RecordedBy', 'Recorded by')}</Th>
          <Th className={cn(WB_TH, 'min-w-[10rem]')}>{t('p360Notes', 'Notes')}</Th>
        </tr>
      </thead>
      <tbody>
        {vitals.map((reading) => (
          <Tr data-vital-reading={reading.id} key={reading.id}>
            <Td data-lead="true"><span className="tabular text-paragraph-sm whitespace-nowrap">{reading.recorded_at ? formatDateTime(lang, reading.recorded_at.replace(' ', 'T')) : '—'}</span></Td>
            <Td align="end" className="tabular text-paragraph-sm" data-label={t('vitalBP', 'Blood pressure')}><span>{reading.systolic_bp != null || reading.diastolic_bp != null ? `${reading.systolic_bp ?? '—'}/${reading.diastolic_bp ?? '—'}` : '—'}</span></Td>
            <Td align="end" className="tabular text-paragraph-sm" data-label={t('vitalHR', 'Heart rate (bpm)')}><span>{cell(reading.heart_rate)}</span></Td>
            <Td align="end" className="tabular text-paragraph-sm" data-label={t('vitalSpO2', 'SpO2 (%)')}><span>{cell(reading.spo2)}</span></Td>
            <Td align="end" className="tabular text-paragraph-sm" data-label={t('vitalTemp', 'Temperature (°C)')}><span>{cell(reading.temperature)}</span></Td>
            <Td align="end" className="tabular text-paragraph-sm" data-label={t('vitalGlucose', 'Blood glucose (mg/dL)')}><span>{cell(reading.blood_glucose)}</span></Td>
            <Td align="end" className="tabular text-paragraph-sm" data-label={t('planWeight', 'Weight (kg)')}><span>{cell(reading.weight_kg)}</span></Td>
            <Td className="text-paragraph-sm" data-label={t('p360RecordedBy', 'Recorded by')}><span>{reading.recorded_by == null ? '—' : patientUserId != null && reading.recorded_by === patientUserId ? t('p360Recorder_patient', 'Patient') : t('p360Tab_care_team', 'Care team')}</span></Td>
            <Td className="text-paragraph-sm text-muted-foreground" data-label={t('p360Notes', 'Notes')}><span>{reading.notes || '—'}</span></Td>
          </Tr>
        ))}
      </tbody>
    </Table>
  );
}

function SymptomTable({ symptoms }: { symptoms: ChartSymptom[] }) {
  const { t, lang } = useLanguage();
  const yesNo = (value: boolean | null | undefined) => (value == null ? '—' : value ? t('p360Yes', 'Yes') : t('p360No', 'No'));
  return (
    <Table aria-label={t('p360Symptoms', 'Symptoms')} stack>
      <thead>
        <tr>
          <Th className={WB_TH}>{t('p360Date', 'Date')}</Th>
          <Th align="end" className={WB_TH}>{t('p360Pain', 'Pain /10')}</Th>
          <Th className={WB_TH}>{t('p360Location', 'Location')}</Th>
          <Th className={WB_TH}>{t('p360Fatigue', 'Fatigue')}</Th>
          <Th className={WB_TH}>{t('p360Swelling', 'Swelling')}</Th>
          <Th className={WB_TH}>{t('p360Flare', 'Flare')}</Th>
          <Th className={cn(WB_TH, 'min-w-[14rem]')}>{t('p360Notes', 'Notes')}</Th>
        </tr>
      </thead>
      <tbody>
        {symptoms.map((entry, index) => (
          <Tr key={`${String(entry.log_date)}-${index}`}>
            <Td data-lead="true"><span className="tabular text-paragraph-sm whitespace-nowrap">{entry.log_date ? formatDateTime(lang, String(entry.log_date)) : '—'}</span></Td>
            <Td align="end" className="tabular text-paragraph-sm" data-label={t('p360Pain', 'Pain /10')}><span>{entry.pain_score ?? '—'}</span></Td>
            <Td className="text-paragraph-sm" data-label={t('p360Location', 'Location')}><span>{entry.pain_location || '—'}</span></Td>
            <Td className="text-paragraph-sm" data-label={t('p360Fatigue', 'Fatigue')}><span>{entry.fatigue_level ? codeText(t, 'p360Fatigue_', String(entry.fatigue_level).toLowerCase()) : '—'}</span></Td>
            <Td className="text-paragraph-sm" data-label={t('p360Swelling', 'Swelling')}><span>{yesNo(entry.has_swelling)}</span></Td>
            <Td className="text-paragraph-sm" data-label={t('p360Flare', 'Flare')}><span>{entry.flare_type || '—'}</span></Td>
            <Td className="text-paragraph-sm text-muted-foreground" data-label={t('p360Notes', 'Notes')}><span>{entry.notes || '—'}</span></Td>
          </Tr>
        ))}
      </tbody>
    </Table>
  );
}

/* ---------------------------------------------------------------- outcomes */

export function OutcomesTab({ series, record, readOnly, onEdit, readAt }: RecordProps & { series: Series | null | 'failed'; readAt: string | null }) {
  const { t } = useLanguage();
  const data = series && series !== 'failed' ? series : null;
  return (
    <div className="grid gap-5">
      <Surface id="p360-outcomes" title={t('p360OutcomesTitle', 'Outcome measures')}>
        {series === 'failed' ? (
          <Quiet>{t('p360SeriesFailed', 'The measurements could not be loaded.')}</Quiet>
        ) : data && data.outcomes.length ? (
          <div className="grid gap-6 @5xl:grid-cols-2">
            {data.outcomes.map((outcome, index) => (
              <ObservationTrend
                chartId={`p360-outcome-${index}`}
                failed={false}
                key={`${outcome.tool}-${outcome.body_region ?? ''}-${outcome.side ?? ''}`}
                loading={false}
                question={t('p360OutcomeQuestion', 'How has this measure changed between assessments?')}
                readAt={readAt}
                series={toParsed(outcome.points, outcome.unit ?? null, outcome.max ?? null)}
                source={t('p360OutcomeSource', 'Assessments recorded by the care team')}
                timeframe={[outcome.body_region, outcome.side].filter(Boolean).join(' · ') || t('p360Last90Days', 'Last 90 days')}
                title={outcome.tool}
              />
            ))}
          </div>
        ) : (
          <Quiet>{series === null ? null : t('p360OutcomesEmpty', 'No outcome assessments have been recorded.')}</Quiet>
        )}
      </Surface>
      <Surface>
        <RecordSection entries={byDomain(record, 'function')} id="p360-function" onEdit={onEdit} readOnly={readOnly} title={t('p360Domain_function', 'Function and assessments')} />
      </Surface>
    </div>
  );
}

/* ---------------------------------------------------------- investigations */

export function InvestigationsTab({ record, readOnly, onEdit }: RecordProps) {
  const { t } = useLanguage();
  return (
    <Surface id="p360-investigations">
      <RecordSection entries={byDomain(record, 'investigations')} id="p360-investigation-record" onEdit={onEdit} readOnly={readOnly} title={t('p360Domain_investigations', 'Current results')} />
    </Surface>
  );
}

/* --------------------------------------------------------------- care team */

export function CareTeamTab({ team }: { team: CareMember[] }) {
  const { t, lang } = useLanguage();
  return (
    <Surface id="p360-care-team" title={t('p360Tab_care_team', 'Care team')}>
      {team.length ? (
        <ul className="m-0 grid list-none divide-y divide-line p-0">
          {team.map((member, index) => (
            <li className="grid grid-cols-[minmax(10rem,14rem)_minmax(0,1fr)_auto] items-baseline gap-x-6 gap-y-1 py-3.5 max-md:grid-cols-1" data-care-role={member.role} key={`${member.source}-${member.role}-${member.user_id ?? index}`}>
              <span className="text-paragraph-sm text-muted-foreground">{capitalise(roleLabel(member.role, t), lang)}</span>
              <span className="grid gap-0.5">
                <span className="text-label-sm text-foreground" translate="no">{member.name || t('p360NotRecorded', 'Not recorded')}</span>
                {member.detail ? <span className="text-paragraph-xs text-muted-foreground">{member.detail}</span> : null}
              </span>
              <span className="text-paragraph-xs text-soft-foreground">
                {member.since ? fill(t('p360Since', 'since {date}'), { date: formatDateTime(lang, member.since) }) : null}
              </span>
            </li>
          ))}
        </ul>
      ) : (
        <Quiet>{t('p360CareTeamNone', 'No care team is recorded for this patient.')}</Quiet>
      )}
    </Surface>
  );
}

/* ---------------------------------------------------------------- timeline */

export function TimelineTab({ events, nextBefore, onMore, loadingMore }: { events: TimelineEvent[] | null | 'failed'; nextBefore: string | null; onMore: () => void; loadingMore: boolean }) {
  const { t, lang } = useLanguage();
  return (
    <Surface id="p360-timeline" title={t('p360Tab_timeline', 'Timeline')}>
      {events === 'failed' ? (
        <Quiet>{t('p360TimelineFailed', 'The timeline could not be loaded.')}</Quiet>
      ) : events === null ? (
        <div aria-busy="true" className="uz-shimmer h-24 rounded-md bg-weak" />
      ) : events.length ? (
        <>
          <ol className="m-0 grid list-none gap-0 border-s border-line p-0 ps-6">
            {events.map((event, index) => (
              <li className="relative grid gap-0.5 py-3" data-timeline-kind={event.kind} key={`${event.kind}-${event.at}-${index}`}>
                <span aria-hidden="true" className={cn('absolute -start-[1.72rem] top-[1.15rem] size-2.5 rounded-full border-2 border-surface-1', /alert|flagged/.test(event.kind) ? 'bg-danger' : /plan/.test(event.kind) ? 'bg-primary' : 'bg-line-strong bg-soft-foreground')} />
                <span className="flex flex-wrap items-baseline gap-x-3">
                  <span className="text-label-sm text-foreground">{codeText(t, 'p360Event_', event.kind)}</span>
                  <time className="text-paragraph-xs text-soft-foreground" dateTime={event.at}>{formatDateTime(lang, event.at, { dateStyle: 'medium', timeStyle: 'short' })}</time>
                </span>
                <EventDetail event={event} />
              </li>
            ))}
          </ol>
          {nextBefore ? (
            <div>
              <button className="text-paragraph-sm text-primary hover:underline disabled:opacity-50" disabled={loadingMore} onClick={onMore} type="button">
                {t('p360LoadMore', 'Show earlier')}
              </button>
            </div>
          ) : null}
        </>
      ) : (
        <Quiet>{t('p360TimelineEmpty', 'Nothing has been recorded for this patient yet.')}</Quiet>
      )}
    </Surface>
  );
}

function EventDetail({ event }: { event: TimelineEvent }) {
  const { t } = useLanguage();
  const parts: string[] = [];
  const text = (value: unknown) => (typeof value === 'string' && value ? value : null);
  if (event.kind === 'vital_signs' && event.values && typeof event.values === 'object') {
    for (const [key, value] of Object.entries(event.values as Record<string, unknown>)) parts.push(`${t(`p360Vital_${key}`, key)} ${value}`);
  }
  if (event.kind === 'laboratory_result') parts.push([text(event.test), text(event.value), text(event.unit)].filter(Boolean).join(' '));
  if (event.kind.startsWith('medication')) parts.push([text(event.drug), text(event.dose), text(event.frequency)].filter(Boolean).join(' · '));
  if (event.kind === 'session_flagged' && text(event.exercise)) parts.push(text(event.exercise) as string);
  if (event.kind === 'symptom_entry' && typeof event.pain === 'number') parts.push(`${t('p360Pain', 'Pain /10')}: ${event.pain}`);
  if (event.kind === 'clinical_entry') {
    const ref = event.ref as { field?: string };
    if (ref.field) {
      parts.push(`${codeText(t, 'p360Field_', ref.field)} · ${codeText(t, 'p360State_', event.state)}`);
      if (typeof event.version === 'number') parts.push(fill(t('p360Version', 'Version {n}'), { n: event.version }));
      if (event.source === 'patient_reported') parts.push(codeText(t, 'p360Source_', 'patient_reported'));
    }
  }
  if (event.kind === 'outcome_assessment' && typeof event.score === 'number') parts.push(`${text(event.tool) ?? ''} ${event.score}${typeof event.max === 'number' ? `/${event.max}` : ''} ${text(event.unit) ?? ''}`.trim());
  if ((event.kind === 'generation' || event.kind.startsWith('plan')) && text(event.status)) parts.push(codeText(t, 'planLifecycle_', event.status));
  const line = parts.filter(Boolean).join(' · ');
  return line ? <span className="text-paragraph-sm text-muted-foreground">{line}</span> : null;
}

function capitalise(text: string, lang: string): string {
  return text.charAt(0).toLocaleUpperCase(lang) + text.slice(1);
}
