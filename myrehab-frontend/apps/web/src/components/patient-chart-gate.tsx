'use client';
import { Avatar, Badge, LinkButton } from '@/components/uz/primitives';
import { ChevronRight, Users } from 'lucide-react';

import { useSearchParams } from 'next/navigation';
import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch } from '@/lib/api';
import { useLanguage } from '@/lib/i18n';
import { EmptyState, ErrorState, ForbiddenState, SignedOutState } from '@/components/uz/states';
import { readArray, readObject } from '@/lib/payload';
import { useSession } from '@/components/uz/session';
import { workspaceGateState } from '@/components/uz/workspace-gate';
import { roleLabel } from '@/lib/i18n/enum';
import { cn } from '@/lib/utils';
import { TabPanel, Tabs } from '@/components/uz/ui/tabs';
import { WbBody, WbCard, WbHeader, WbList, WbListRow } from '@/components/uz/workbench';
import { jobHasPlan } from '@/lib/job-outcome';
import { counter } from '@/lib/i18n/counted';
import { Absent } from '@/components/uz/primitives';
import {
  fetchPlanView,
  fetchSeries,
  fetchTimeline,
  readChart,
  type JobListItem,
  type PatientChart,
  type PatientPlanItem,
  type PlanView,
  type Series,
  type TimelineEvent,
  type VitalReading,
} from '@/components/uz/patient360/data';
import type { ContextEntry } from '@/components/uz/patient360/field-state';
import { AttentionBar, OverviewBand, PatientHeader } from '@/components/uz/patient360/overview';
import { RecordEditor } from '@/components/uz/patient360/record-editor';
import {
  CareTeamTab,
  HistoryTab,
  InvestigationsTab,
  MedicationsTab,
  MonitoringTab,
  OutcomesTab,
  RehabilitationTab,
  TimelineTab,
} from '@/components/uz/patient360/workspace-tabs';

/**
 * Doctor Patient 360 — one assigned patient's chart (directive 2026-10-18 + addendum).
 *
 *   Level 1   header (identity, diagnoses, actions) · one attention bar ·
 *             rehabilitation status, latest vitals, recent changes
 *   Level 2   History · Medications · Rehabilitation · Monitoring · Outcomes ·
 *             Investigations · Care team · Timeline — one on screen at a time;
 *             inactive panels stay in the document, so `#p360-<set>` reaches them
 *   Level 3   folded detail: not-recorded fields, full tables, history of an
 *             entry, the editor (View → Add → Edit → Save → History)
 *
 * Every fact has one place; nothing is counted twice. A list that did not load
 * says so; it is never shown as empty.
 */

type State = 'loading' | 'signed-out' | 'forbidden' | 'select' | 'ready' | 'empty' | 'error';

type PatientSummary = {
  patient_id: number;
  patient_user_id?: number | null;
  name?: string | null;
  phone?: string | null;
  diagnosis?: string | null;
  assignment_role?: string | null;
  assigned_at?: string | null;
};

const VITALS_LIMIT = 30;

/* Rehabilitation first: this is a rehabilitation workstation, and the approved plan, its sessions and
   its generations are what a doctor opens the chart for. Level 1 above already answers the rest. */
const TAB_VALUES = ['rehabilitation', 'history', 'medications', 'monitoring', 'outcomes', 'investigations', 'care_team', 'timeline'] as const;
type ChartTab = (typeof TAB_VALUES)[number];

/** The tab that holds a record set, for a `#p360-<set>` deep link (old and new section ids). */
function tabForHash(hash: string): ChartTab {
  const id = hash.replace(/^#/, '').replace(/^p360-/, '');
  if ((TAB_VALUES as readonly string[]).includes(id)) return id as ChartTab;
  if (['executions', 'plans', 'generations', 'education', 'rehab-record'].includes(id)) return 'rehabilitation';
  if (['vitals', 'symptoms', 'adherence'].includes(id)) return 'monitoring';
  if (['care-team'].includes(id)) return 'care_team';
  if (['outcomes', 'function'].includes(id)) return 'outcomes';
  if (['investigation-record'].includes(id)) return 'investigations';
  if (['medication-context'].includes(id)) return 'medications';
  if (['clinical-record', 'diagnoses', 'safety', 'safety-record', 'nutrition'].includes(id)) return 'history';
  return 'rehabilitation';
}

function parsePatientId(value: string | null): number | null {
  if (!value) return null;
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed > 0 ? parsed : null;
}

export function PatientChartGate() {
  const session = useSession();
  const searchParams = useSearchParams();
  const patientId = parsePatientId(searchParams.get('patient_id') ?? searchParams.get('id'));
  const { lang, t } = useLanguage();
  const selectCopy = {
    en: { eyebrow: 'Select a patient', title: 'Choose an assigned patient before opening the chart.', body: counter('en', { one: '{n} assigned patient record available. Only patients in this authorized roster can be opened.', other: '{n} assigned patient records available. Only patients in this authorized roster can be opened.' }), roster: 'Assigned patient choices', patient: 'Patient', diagnosis: 'Diagnosis', missing: 'Not recorded', open: 'Open protected chart' },
    uz: { eyebrow: 'Bemorni tanlang', title: 'Kartani ochish uchun tayinlangan bemorni tanlang.', body: counter('uz', { one: 'Sizga tayinlangan {n} nafar bemor mavjud. Faqat shu roʻyxatdagi bemor kartasini ochishingiz mumkin.', other: 'Sizga tayinlangan {n} nafar bemor mavjud. Faqat shu roʻyxatdagi bemor kartasini ochishingiz mumkin.' }), roster: 'Tayinlangan bemorlar', patient: 'Bemor', diagnosis: 'Tashxis', missing: 'Koʻrsatilmagan', open: 'Himoyalangan kartani ochish' },
    ru: { eyebrow: 'Выберите пациента', title: 'Выберите назначенного вам пациента, чтобы открыть карту.', body: counter('ru', { one: 'Доступно назначенных вам пациентов: {n}. Можно открыть только карту пациента из этого списка.', few: 'Доступно назначенных вам пациентов: {n}. Можно открыть только карту пациента из этого списка.', many: 'Доступно назначенных вам пациентов: {n}. Можно открыть только карту пациента из этого списка.', other: 'Доступно назначенных вам пациентов: {n}. Можно открыть только карту пациента из этого списка.' }), roster: 'Назначенные пациенты', patient: 'Пациент', diagnosis: 'Диагноз', missing: 'Не указано', open: 'Открыть защищённую карту' },
    'uz-Cyrl': { eyebrow: 'Беморни танланг', title: 'Картани очиш учун тайинланган беморни танланг.', body: counter('uz-Cyrl', { one: 'Сизга тайинланган {n} нафар бемор мавжуд. Фақат шу рўйхатдаги бемор картасини очишингиз мумкин.', other: 'Сизга тайинланган {n} нафар бемор мавжуд. Фақат шу рўйхатдаги бемор картасини очишингиз мумкин.' }), roster: 'Тайинланган беморлар', patient: 'Бемор', diagnosis: 'Ташхис', missing: 'Кўрсатилмаган', open: 'Ҳимояланган картани очиш' },
  }[lang];

  const [state, setState] = useState<State>('loading');
  const [patients, setPatients] = useState<PatientSummary[]>([]);
  const [selected, setSelected] = useState<PatientSummary | null>(null);
  const [chart, setChart] = useState<PatientChart | null>(null);
  const [plans, setPlans] = useState<PatientPlanItem[] | null>(null);
  const [jobs, setJobs] = useState<JobListItem[] | null>(null);
  /* null: the readings could not be read (said so, never shown as none). */
  const [vitals, setVitals] = useState<VitalReading[] | null>(null);
  const [series, setSeries] = useState<Series | null | 'failed'>(null);
  const [planView, setPlanView] = useState<PlanView | null | 'failed'>(null);
  const shownPatientId = useRef<number | null>(null);
  useEffect(() => {
    shownPatientId.current = selected?.patient_id ?? null;
  }, [selected]);
  const [timeline, setTimeline] = useState<TimelineEvent[] | null | 'failed'>(null);
  const [nextBefore, setNextBefore] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [readAt, setReadAt] = useState<string | null>(null);
  const [editing, setEditing] = useState<ContextEntry | null>(null);
  const [editNonce, setEditNonce] = useState(0);
  const [tab, setTab] = useState<ChartTab>(() => (typeof window === 'undefined' ? 'rehabilitation' : tabForHash(window.location.hash)));
  const [openEducation] = useState(() => typeof window !== 'undefined' && window.location.hash === '#p360-education');
  const [educationSignal, setEducationSignal] = useState(0);

  /* THE CHART WAS FETCHED TWICE ON EVERY OPEN (Astra P360-07, 2026-10-18): the
     effect depended on the whole `session` object, which the session provider
     rebuilds when `/auth/me` resolves, so the cleanup aborted the first batch
     and the effect issued it again. The effect now depends on the gate state the
     session resolves to (a string) — the only part of the session it reads. */
  const gate = workspaceGateState(session, 'doctor');

  /* fe:p360-stale-state-on-param-change: reset during render when the key changes,
     so the previous patient's chart never renders under the new URL. */
  const viewKey = `${patientId ?? ''}|${lang}|${gate}`;
  const [lastViewKey, setLastViewKey] = useState(viewKey);
  if (viewKey !== lastViewKey) {
    // A different patient, language or session: nothing of the previous view may render.
    // A save re-reads the record and the timeline only (refreshRecord); the chart stays on screen.
    setLastViewKey(viewKey);
    setState('loading');
    setSelected(null);
    setChart(null);
    setPlans(null);
    setVitals(null);
    setSeries(null);
    setTimeline(null);
    setPlanView(null);
  }

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    async function load() {
      try {
        if (gate === 'loading') return;
        if (gate !== 'ready') {
          if (active) setState(gate);
          return;
        }
        const rosterResponse = await apiFetch('/doctor-patient/my', { signal: controller.signal });
        if (rosterResponse.status === 401) return void (active && setState('signed-out'));
        if (rosterResponse.status === 403) return void (active && setState('forbidden'));
        if (!rosterResponse.ok) throw new Error('doctor-patient-my');
        const roster = await readArray<PatientSummary>(rosterResponse, 'assigned patient roster');
        if (!active) return;
        setPatients(roster);
        if (!roster.length) return void setState('empty');
        const match = patientId ? (roster.find((patient) => patient.patient_id === patientId) ?? null) : null;
        if (!match) return void setState('select');
        const id = match.patient_id;
        const path = encodeURIComponent(String(id));
        /* The Level-1 band shows recent changes and the sessions of the last week: their reads land WITH
           the chart, so the band is drawn once, complete (drawn first, it grew by 100-120 px when the
           timeline arrived and the tabs jumped; Astra N2-c). A failed read is stated, never blanks the chart. */
        const timelineRead = fetchTimeline(id, null, controller.signal).then((page) => page, () => 'failed' as const);
        const seriesRead = fetchSeries(id, controller.signal).then((value) => value, () => 'failed' as const);
        const [chartResponse, plansResponse, jobsResponse, vitalsResponse] = await Promise.all([
          apiFetch(`/doctor-patient/patient/${path}/chart?lang=${encodeURIComponent(lang)}`, { signal: controller.signal }),
          apiFetch(`/plans/patient/${path}`, { signal: controller.signal }),
          // Every generation this doctor started for the patient. A failed list must not blank the chart.
          apiFetch(`/plans/jobs?patient_id=${path}&limit=24`, { signal: controller.signal }).catch(() => null),
          apiFetch(`/patient-vitals/${path}?limit=${VITALS_LIMIT}`, { signal: controller.signal }).catch(() => null),
        ]);
        if (chartResponse.status === 401) return void (active && setState('signed-out'));
        if (chartResponse.status === 403 || chartResponse.status === 404) return void (active && setState('forbidden'));
        if (!chartResponse.ok) throw new Error('patient-chart');
        const chartPayload = readChart(await readObject<Record<string, unknown>>(chartResponse, 'doctor patient chart'), id);
        const planPayload = plansResponse.ok ? await readArray<PatientPlanItem>(plansResponse, 'patient plans') : null;
        const jobsPayload = jobsResponse?.ok ? (((await jobsResponse.json().catch(() => ({}))) as { items?: JobListItem[] }).items ?? []) : null;
        const vitalsBody = vitalsResponse?.ok ? ((await vitalsResponse.json().catch(() => null)) as { vitals?: unknown } | null) : null;
        const vitalsPayload = vitalsBody && Array.isArray(vitalsBody.vitals) ? (vitalsBody.vitals as unknown[]).filter((row): row is VitalReading => Boolean(row) && typeof row === 'object') : null;
        const [timelinePage, seriesValue] = await Promise.all([timelineRead, seriesRead]);
        if (!active) return;
        if (controller.signal.aborted) return;
        setTimeline(timelinePage === 'failed' ? 'failed' : timelinePage.events);
        setNextBefore(timelinePage === 'failed' ? null : timelinePage.next_before);
        setSeries(seriesValue);
        setSelected(match);
        setChart(chartPayload);
        setPlans(planPayload);
        setJobs(jobsPayload);
        setVitals(vitalsPayload);
        setReadAt(new Date().toISOString());
        setState('ready');
        // The approved plan sits in the Rehabilitation tab below the plans table: its own read, nothing above it moves.
        fetchPlanView(id, lang, controller.signal).then((value) => active && setPlanView(value)).catch(() => active && !controller.signal.aborted && setPlanView('failed'));
      } catch {
        if (!active || controller.signal.aborted) return;
        setState('error');
      }
    }
    void load();
    return () => {
      active = false;
      controller.abort();
    };
  }, [gate, lang, patientId]);

  /* A saved statement changes the chart record and the timeline, nothing else: those two are re-read
     (the whole chart load re-read nine endpoints, Astra R9). */
  const refreshRecord = useCallback(async () => {
    if (!selected) return;
    const path = encodeURIComponent(String(selected.patient_id));
    try {
      const response = await apiFetch(`/doctor-patient/patient/${path}/chart?lang=${encodeURIComponent(lang)}`);
      if (response.ok) setChart(readChart(await readObject<Record<string, unknown>>(response, 'doctor patient chart'), selected.patient_id));
    } catch {
      /* the chart on screen stays; the next open reads it again */
    }
    fetchTimeline(selected.patient_id, null)
      .then((page) => {
        setTimeline(page.events);
        setNextBefore(page.next_before);
      })
      .catch(() => undefined);
  }, [selected, lang]);

  /* Same-document `#p360-<set>` links switch the tab too (a cold deep link already did; Astra R7). */
  useEffect(() => {
    const onHash = () => {
      setTab(tabForHash(window.location.hash));
      if (window.location.hash === '#p360-education') {
        setEducationSignal((value) => value + 1);
        requestAnimationFrame(() => document.getElementById('p360-education')?.scrollIntoView({ block: 'start' }));
      }
    };
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);

  useEffect(() => {
    if (state === 'ready' && openEducation) {
      requestAnimationFrame(() => document.getElementById('p360-education')?.scrollIntoView({ block: 'start' }));
    }
  }, [state, openEducation]);

  const loadMore = useCallback(async () => {
    if (!selected || !nextBefore || loadingMore || !Array.isArray(timeline)) return;
    setLoadingMore(true);
    try {
      const page = await fetchTimeline(selected.patient_id, nextBefore);
      setTimeline([...timeline, ...page.events]);
      setNextBefore(page.next_before);
    } catch {
      /* the button stays; the earlier events stay on screen */
    } finally {
      setLoadingMore(false);
    }
  }, [selected, nextBefore, loadingMore, timeline]);

  if (state === 'loading') return <ChartSkeleton label={t('chartLoading', 'Loading the patient chart')} />;
  if (state === 'signed-out') return <SignedOutState description={t('chartSignedOut', 'Sign in before any chart or patient assignment data is requested.')} />;
  if (state === 'forbidden') return <ForbiddenState description={t('chartForbidden', 'The backend denied chart access, so no patient detail was displayed.')} />;
  if (state === 'error') return <ErrorState heading={t('chartErrorTitle', 'We could not load the patient chart.')} body={t('chartErrorBody', 'No cached, fake, or substitute chart data was shown. Try again once the service responds.')} onRetry={() => window.location.reload()} />;
  if (state === 'empty') return <EmptyState icon={<Users />} title={t('chartEmptyTitle', 'No assigned patients are available.')} description={t('chartEmptyBody', 'The roster is connected, but there is no patient chart to open yet.')} />;
  if (state === 'select')
    return (
      <WbCard aria-labelledby="p360-select-title">
        <WbHeader description={selectCopy.body(patients.length)} meta={selectCopy.eyebrow} title={selectCopy.title} titleId="p360-select-title" />
        <WbBody flush>
          <WbList aria-label={selectCopy.roster}>
            {patients.map((patient) => {
              const name = patient.name || `${selectCopy.patient} ${patient.patient_id}`;
              return (
                <WbListRow className="min-h-14 flex-wrap" key={patient.patient_id}>
                  <Avatar className="size-8" name={name} />
                  <span className="grid min-w-[min(100%,14rem)] flex-1 gap-0.5">
                    <span className="text-label-sm text-foreground">{name}</span>
                    <span className="text-paragraph-xs text-muted-foreground">
                      <span className="sr-only">{selectCopy.diagnosis}: </span>
                      {patient.diagnosis || <Absent label={selectCopy.missing} />}
                    </span>
                  </span>
                  {patient.assignment_role ? <Badge tone={patient.assignment_role === 'primary' ? 'brand' : 'neutral'}>{capitalise(roleLabel(patient.assignment_role, t), lang)}</Badge> : null}
                  <LinkButton className="-mr-3 text-primary hover:text-primary" href={`/dashboard/patient-chart?patient_id=${patient.patient_id}`} size="sm" variant="ghost">
                    {selectCopy.open}
                    <ChevronRight aria-hidden="true" className="size-4" />
                  </LinkButton>
                </WbListRow>
              );
            })}
          </WbList>
        </WbBody>
      </WbCard>
    );
  if (!chart || !selected) return <ChartSkeleton label={t('chartLoading', 'Loading the patient chart')} />;

  const readOnly = session.readOnly;
  // A phase move changes the approved plan: re-read it (the old view stays on screen meanwhile).
  const refreshPlanView = () => {
    const asked = selected.patient_id;
    const ifStillShown = (next: PlanView | 'failed') => shownPatientId.current === asked && setPlanView(next);
    fetchPlanView(asked, lang).then(ifStillShown).catch(() => ifStillShown('failed'));
  };
  const record = chart.record;
  const latestPlanJob = jobs?.find((item) => item.status !== 'rejected' && jobHasPlan(item));
  const hasPlan = Boolean(plans && plans.length);
  const tabItems = TAB_VALUES.map((value) => ({ value, label: t(`p360Tab_${value}`, value) }));
  const chooseTab = (next: ChartTab) => {
    setTab(next);
    const url = new URL(window.location.href);
    url.hash = next === 'rehabilitation' ? '' : `p360-${next}`;
    window.history.replaceState(window.history.state, '', url);
  };
  const onEdit = (entry: ContextEntry) => {
    setEditNonce((value) => value + 1);
    setEditing(entry);
  };
  const recordProps = { record, readOnly, onEdit };

  return (
    <div className="@container mx-auto grid w-full min-w-0 max-w-[96rem] gap-6">
      <PatientHeader
        assignmentRole={selected.assignment_role}
        fallbackName={selected.name || `${selectCopy.patient} ${selected.patient_id}`}
        hasPlan={hasPlan}
        identity={chart.identity}
        latestPlanJob={latestPlanJob}
        patientId={selected.patient_id}
        phone={selected.phone}
        record={record}
      />
      <AttentionBar
        alerts={chart.alerts}
        executions={chart.recent_task_executions}
        onOpenSafety={() => {
          chooseTab('history');
          requestAnimationFrame(() => document.getElementById('p360-safety')?.focus());
        }}
        record={record}
      />
      <OverviewBand onOpenTimeline={() => chooseTab('timeline')} plans={plans} series={series} timeline={timeline} vitals={vitals} />

      <Tabs items={tabItems} label={t('p360SectionsNav', 'Patient 360 sections')} onValueChange={chooseTab} value={tab} variant="underline">
        <TabPanel className="pt-6" keepMounted value="rehabilitation">
          <RehabilitationTab {...recordProps} executions={chart.recent_task_executions} jobs={jobs} educationSignal={educationSignal} openEducation={openEducation} patientId={selected.patient_id} onPlanChanged={refreshPlanView} patientName={chart.identity?.name || selected.name || `${selectCopy.patient} ${selected.patient_id}`} planView={planView} plans={plans} />
        </TabPanel>
        <TabPanel className="pt-6" keepMounted value="history"><HistoryTab {...recordProps} /></TabPanel>
        <TabPanel className="pt-6" keepMounted value="medications"><MedicationsTab {...recordProps} medications={chart.medications} /></TabPanel>
        <TabPanel className="pt-6" keepMounted value="monitoring"><MonitoringTab {...recordProps} onSaved={() => void refreshRecord()} patientId={selected.patient_id} patientUserId={selected.patient_user_id ?? null} readAt={readAt} series={series} symptoms={chart.recent_symptoms} vitals={vitals} /></TabPanel>
        <TabPanel className="pt-6" keepMounted value="outcomes"><OutcomesTab {...recordProps} readAt={readAt} series={series} /></TabPanel>
        <TabPanel className="pt-6" keepMounted value="investigations"><InvestigationsTab {...recordProps} /></TabPanel>
        <TabPanel className="pt-6" keepMounted value="care_team"><CareTeamTab team={chart.care_team} /></TabPanel>
        <TabPanel className="pt-6" keepMounted value="timeline">
          <TimelineTab events={timeline} loadingMore={loadingMore} nextBefore={nextBefore} onMore={() => void loadMore()} />
        </TabPanel>
      </Tabs>

      <RecordEditor
        entry={editing}
        onClose={() => setEditing(null)}
        onSaved={() => {
          setEditing(null);
          void refreshRecord();
        }}
        openNonce={editNonce}
        patientId={selected.patient_id}
        readOnly={readOnly}
        record={record}
      />
    </div>
  );
}

function capitalise(text: string, lang: string): string {
  return text.charAt(0).toLocaleUpperCase(lang) + text.slice(1);
}

/** Loading, in the geometry of the chart it waits for. */
function ChartSkeleton({ label }: { label: string }) {
  const bone = 'uz-shimmer rounded-sm bg-weak';
  return (
    <div aria-busy="true" aria-live="polite" className="mx-auto grid w-full min-w-0 max-w-[96rem] gap-6" role="status">
      <span className="sr-only">{label}</span>
      <div className="grid gap-5 rounded-2xl border border-line bg-surface-1 px-6 py-5">
        <div className="flex items-center gap-4">
          <span className={cn(bone, 'size-12 shrink-0 rounded-full')} />
          <span className="grid flex-1 gap-2">
            <span className={cn(bone, 'h-5 w-56 max-w-full')} />
            <span className={cn(bone, 'h-4 w-80 max-w-full')} />
          </span>
        </div>
        <span className={cn(bone, 'h-10 w-full')} />
      </div>
      <span className={cn(bone, 'h-12 w-full rounded-xl')} />
      <div className="grid gap-4 @4xl:grid-cols-3">
        {[0, 1, 2].map((cell) => (
          <span className={cn(bone, 'h-40 rounded-2xl')} key={cell} />
        ))}
      </div>
    </div>
  );
}
