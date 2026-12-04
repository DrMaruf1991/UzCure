'use client';

/**
 * Population MONITORING (DD section 10), over the existing endpoints:
 *   GET /doctor-workload/                     the assigned-patient roster and
 *                                              its per-patient descriptive
 *                                              signals (alerts, task safety
 *                                              flags, 7-day pain/adherence,
 *                                              abnormal labs, active plan).
 *   GET /alerts/, GET /alerts/resolved         itemised clinical alerts
 *                                              (open and resolved).
 *   GET /triage/today                          the doctor's daily adherence
 *                                              concerns and alert queue.
 *   POST /doctor-workload/task-safety-flags/{id}/review
 *                                              the one write: continue the
 *                                              approved plan after a flag.
 *
 * No new backend endpoint, threshold, or clinical judgment is introduced here
 * (SR-CASE-READINESS, SR-NO-DATA-STABLE): every value, state and trend below
 * is a direct read of a field one of those endpoints already computes, or an
 * honest "not reported / not available" when none of them supply it.
 *
 * Layout (from zero, 2026-09-28): a lead line with refresh; a band of three
 * peer cards (population by monitoring state, 7-day reporting coverage, open
 * signals — each line filters the list); the monitoring list (six views as
 * tabs, search / filter / sort, one DD-10 row per patient/parameter); and a
 * patient panel (Drawer) opened from any row.
 *
 * Views: All active monitoring is the landing view -- the one place every
 * assigned patient appears regardless of alert state. Needs attention,
 * Review today, Trends, Missing important data and Recently resolved are
 * filtered or differently-sourced lenses over the same endpoints, fetched
 * lazily on first selection so a doctor who never opens them never pays for
 * the request.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { RefreshCw } from 'lucide-react';

import { apiFetch } from '@/lib/api';
import { ConfirmDialog } from '@/components/uz/confirm-dialog';
import { Button } from '@/components/uz/primitives';
import { EmptyState, ErrorState, ForbiddenState, LoadedAt, LoadingState, SignedOutState } from '@/components/uz/states';
import { useSession } from '@/components/uz/session';
import type { SelectOption } from '@/components/uz/ui/select';
import { PatientMonitoringDrawer } from '@/components/uz/monitoring/detail';
import { MonitoringList } from '@/components/uz/monitoring/list';
import {
  concernText,
  matchesFilter,
  patientObserved,
  severityTone,
  sortRows,
  STATE_ORDER,
  STATE_TONE,
  stateKeyOf,
  stateLabel,
  type AlertItem,
  type AlertListResponse,
  type FetchState,
  type Filter,
  type PatientRiskScore,
  type Row,
  type Sort,
  type TriageToday,
  type View,
  type WorkloadSummary,
} from '@/components/uz/monitoring/model';
import { PopulationBand, Readings } from '@/components/uz/monitoring/overview';
import { fill, type LanguageCode, type Translate, useLanguage } from '@/lib/i18n';
import { formatDateTime, formatNumber } from '@/lib/i18n/datetime';
import { severityLabel } from '@/lib/i18n/enum';
import { monitoringCopy, type MonitoringCopy } from '@/lib/monitoring-copy';
import { countFrom, expectOptionalArray, readObject } from '@/lib/payload';

const DAY = 86_400_000;

function activityLabel(patient: PatientRiskScore, copy: MonitoringCopy): string {
  const days = patient.days_since_activity;
  if (days === null || days === undefined) return copy.noActivity;
  if (days === 0) return copy.today;
  return copy.daysAgo(days);
}

function activityAt(patient: PatientRiskScore, now: number): number | null {
  const days = patient.days_since_activity;
  return days === null || days === undefined ? null : now - days * DAY;
}

function timeOf(value: string | null | undefined): number | null {
  if (!value) return null;
  const at = Date.parse(value);
  return Number.isNaN(at) ? null : at;
}

/** Rows for one patient: flagged events if any (a flag is always the more
 *  specific, actionable event), otherwise the one overview row -- the
 *  on-screen duplicate suppression DD-10 requires: a patient with an itemised
 *  event never also gets a second, generic summary row beside it. */
function patientRows(patient: PatientRiskScore, copy: MonitoringCopy, lang: LanguageCode, t: Translate, now: number): Row[] {
  const concern = concernText(patient, copy);
  const base = {
    patientId: patient.patient_id,
    patientName: patient.patient_name,
    patient,
    trend: <Readings copy={copy} lang={lang} patient={patient} />,
  };
  const flags = patient.task_safety_flags ?? [];
  if (flags.length) {
    /* One row per flagged task -- the explicit clinical event the exercise's
       patient-specific stop threshold already raised; reviewing it is the one
       write action this screen performs. */
    return flags.map((flag) => {
      const ack = flag.patient_acknowledged ? copy.concern.patientAcknowledged : copy.concern.patientNotAcknowledged;
      return {
        ...base,
        key: `flag-${flag.task_id}`,
        parameter: concern,
        state: { label: copy.awaitingReview, tone: 'danger' as const },
        context: (
          <>
            <span className="text-foreground">{flag.reason || ack}</span>
            <span className="text-paragraph-xs text-muted-foreground">
              {flag.exercise_name} · {ack}
            </span>
          </>
        ),
        contextText: flag.reason || ack,
        updated: formatDateTime(lang, flag.scheduled_date),
        updatedAt: timeOf(flag.scheduled_date),
        reviewFlag: { taskId: flag.task_id, exercise: flag.exercise_name },
      };
    });
  }
  const key = stateKeyOf(patient);
  const parameter =
    patient.top_concern_code === 'missing_plan'
      ? copy.parameterPlan
      : patient.top_concern_code === 'unresolved_alerts'
        ? copy.parameterAlerts
        : copy.parameterOverall;
  return [
    {
      ...base,
      key: `overview-${patient.patient_id}`,
      parameter,
      state: { label: stateLabel(key, copy, t), tone: STATE_TONE[key] },
      context: concern,
      contextText: concern,
      updated: activityLabel(patient, copy),
      updatedAt: activityAt(patient, now),
    },
  ];
}

const IDLE = <T,>(): FetchState<T> => ({ status: 'idle', data: null });

export function DoctorMonitoringGate() {
  const session = useSession();
  const { lang, t } = useLanguage();
  const copy = monitoringCopy[lang];

  const [state, setState] = useState<'loading' | 'signed-out' | 'forbidden' | 'ready' | 'error'>('loading');
  const [workload, setWorkload] = useState<WorkloadSummary | null>(null);
  const [loadedAt, setLoadedAt] = useState<number | null>(null);
  const [revision, setRevision] = useState(0);
  const [refreshing, setRefreshing] = useState(false);
  const [activeView, setActiveView] = useState<View>('all');

  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<Filter>('all');
  const [sort, setSort] = useState<Sort>('priority');
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const listRef = useRef<HTMLElement>(null);

  const [reviewingTask, setReviewingTask] = useState<number | null>(null);
  const [confirmFlag, setConfirmFlag] = useState<{ taskId: number; patient: string; exercise: string } | null>(null);

  const [today, setToday] = useState<FetchState<TriageToday>>(IDLE);
  const [openAlerts, setOpenAlerts] = useState<FetchState<AlertItem[]>>(IDLE);
  const [resolvedAlerts, setResolvedAlerts] = useState<FetchState<AlertItem[]>>(IDLE);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        if (session.role !== 'doctor') return active && setState('forbidden');
        const response = await apiFetch('/doctor-workload/');
        if (response.status === 401) return active && setState('signed-out');
        if (response.status === 403) return active && setState('forbidden');
        if (!response.ok) throw new Error('workload');
        const body = await readObject<Record<string, unknown>>(response, 'doctor workload');
        const next: WorkloadSummary = {
          total_patients: countFrom(body.total_patients),
          critical_count: countFrom(body.critical_count),
          high_count: countFrom(body.high_count),
          moderate_count: countFrom(body.moderate_count),
          low_count: countFrom(body.low_count),
          patients: expectOptionalArray<PatientRiskScore>(body.patients, 'doctor workload patients'),
        };
        if (active) {
          setWorkload(next);
          setLoadedAt(Date.now());
          setState('ready');
        }
      } catch {
        if (active) setState('error');
      } finally {
        if (active) setRefreshing(false);
      }
    }
    void load();
    return () => {
      active = false;
    };
  }, [session.role, revision]);

  const loadToday = useCallback(async () => {
    setToday({ status: 'loading', data: null });
    try {
      const response = await apiFetch('/triage/today');
      if (!response.ok) throw new Error('triage');
      const data = await readObject<TriageToday>(response, 'triage today');
      setToday({ status: 'ready', data });
    } catch {
      setToday({ status: 'error', data: null });
    }
  }, []);

  const loadOpenAlerts = useCallback(async () => {
    setOpenAlerts({ status: 'loading', data: null });
    try {
      const response = await apiFetch('/alerts/?limit=200');
      if (!response.ok) throw new Error('alerts');
      const body = await readObject<AlertListResponse>(response, 'open alerts');
      setOpenAlerts({ status: 'ready', data: expectOptionalArray<AlertItem>(body.items, 'open alerts items') });
    } catch {
      setOpenAlerts({ status: 'error', data: null });
    }
  }, []);

  const loadResolvedAlerts = useCallback(async () => {
    setResolvedAlerts({ status: 'loading', data: null });
    try {
      const response = await apiFetch('/alerts/resolved?limit=200');
      if (!response.ok) throw new Error('resolved');
      const body = await readObject<AlertListResponse>(response, 'resolved alerts');
      setResolvedAlerts({ status: 'ready', data: expectOptionalArray<AlertItem>(body.items, 'resolved alerts items') });
    } catch {
      setResolvedAlerts({ status: 'error', data: null });
    }
  }, []);

  /* Lazy data is fetched from the tab click itself, not a `useEffect` keyed on
     `activeView` — this is a response to a user interaction, not a
     synchronization with an external system (react-hooks/set-state-in-effect).
     A doctor who never opens a view never pays for its request. */
  const selectView = useCallback(
    (view: View) => {
      setActiveView(view);
      if ((view === 'today' || view === 'trends') && today.status === 'idle') void loadToday();
      if (view === 'attention' && openAlerts.status === 'idle') void loadOpenAlerts();
      if (view === 'resolved' && resolvedAlerts.status === 'idle') void loadResolvedAlerts();
    },
    [today.status, openAlerts.status, resolvedAlerts.status, loadToday, loadOpenAlerts, loadResolvedAlerts],
  );

  /** The patient panel reads this patient's open alerts; opening it is the
   *  interaction that pays for that one read. */
  const openPatient = useCallback(
    (patientId: number) => {
      setSelectedId(patientId);
      if (openAlerts.status === 'idle') void loadOpenAlerts();
    },
    [openAlerts.status, loadOpenAlerts],
  );

  /** Refresh re-reads the roster and every view already opened. */
  function refresh() {
    setRefreshing(true);
    setRevision((value) => value + 1);
    if (today.status !== 'idle') void loadToday();
    if (openAlerts.status !== 'idle') void loadOpenAlerts();
    if (resolvedAlerts.status !== 'idle') void loadResolvedAlerts();
  }

  /** A filter chosen from the population band shows its patients in the
   *  landing view and brings the list into sight. */
  function applyFilter(next: Filter) {
    setFilter(next);
    if (activeView !== 'all') selectView('all');
    const reduce = typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    listRef.current?.scrollIntoView({ block: 'start', behavior: reduce ? 'auto' : 'smooth' });
  }

  function showView(view: View) {
    selectView(view);
    const reduce = typeof window !== 'undefined' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    listRef.current?.scrollIntoView({ block: 'start', behavior: reduce ? 'auto' : 'smooth' });
  }

  async function reviewTaskSafetyFlag(taskId: number) {
    setReviewingTask(taskId);
    try {
      const response = await apiFetch(`/doctor-workload/task-safety-flags/${taskId}/review`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ disposition: 'continue_current_plan' }),
      });
      if (!response.ok) throw new Error('review');
      setRevision((value) => value + 1);
    } catch {
      setState('error');
    } finally {
      setReviewingTask(null);
    }
  }

  const patientById = useMemo(() => {
    const map = new Map<number, PatientRiskScore>();
    for (const patient of workload?.patients ?? []) map.set(patient.patient_id, patient);
    return map;
  }, [workload]);

  const nameOf = useCallback(
    (patientId: number) => patientById.get(patientId)?.patient_name ?? copy.fallbackPatient(patientId),
    [patientById, copy],
  );

  // The roster's own read time anchors "N days ago" as a sortable instant.
  const now = loadedAt ?? 0;

  const rowsFor = useCallback(
    (predicate: (p: PatientRiskScore) => boolean): Row[] => {
      if (!workload) return [];
      return workload.patients.filter(predicate).flatMap((patient) => patientRows(patient, copy, lang, t, now));
    },
    [workload, copy, lang, t, now],
  );

  const allRows = useMemo(() => rowsFor(() => true), [rowsFor]);
  const attentionRows = useMemo(() => rowsFor((p) => p.risk_level !== 'low'), [rowsFor]);

  const missingRows = useMemo((): Row[] => {
    if (!workload) return [];
    const rows: Row[] = [];
    for (const patient of workload.patients) {
      const common = {
        patientId: patient.patient_id,
        patientName: patient.patient_name,
        patient,
        updated: activityLabel(patient, copy),
        updatedAt: activityAt(patient, now),
      };
      if (!patientObserved(patient)) {
        rows.push({
          ...common,
          key: `missing-data-${patient.patient_id}`,
          parameter: copy.parameterMissingData,
          state: { label: copy.noDataLogged, tone: 'neutral' },
          trend: copy.notAvailable,
          context: copy.missingDataContext,
          contextText: copy.missingDataContext,
        });
      }
      if (!patient.active_plan) {
        rows.push({
          ...common,
          key: `missing-plan-${patient.patient_id}`,
          parameter: copy.parameterPlan,
          state: { label: copy.noActivePlan, tone: 'neutral' },
          trend: '—',
          context: copy.missingPlanContext,
          contextText: copy.missingPlanContext,
        });
      }
    }
    return rows;
  }, [workload, copy, now]);

  /* Trends: the triage service gives ONE 14-day completion rate per patient —
     a snapshot, not a slope. The row says so, states the rate in the reader's
     language, and never shows the backend's English concern sentence or an
     invented direction. */
  const trendRows = useMemo((): Row[] => {
    const concerns = today.data?.adherence_concerns ?? [];
    const dayAt = timeOf(today.data?.date ?? null);
    return concerns.map((item) => {
      const pct = item.adherence_percent;
      const known = pct !== null && pct !== undefined;
      const context = known ? copy.completionContext(formatNumber(lang, Math.round(pct))) : copy.noCompletionContext;
      return {
        key: `trend-${item.patient_id}`,
        patientId: item.patient_id,
        patientName: item.patient_name,
        patient: patientById.get(item.patient_id) ?? null,
        parameter: copy.parameterAdherenceTrend,
        state: known
          ? { label: `${formatNumber(lang, Math.round(pct))}%`, tone: severityTone(item.severity) }
          : { label: copy.notAvailable, tone: 'neutral' as const },
        trend: copy.noTrendSnapshot,
        context,
        contextText: context,
        updated: today.data?.date ? formatDateTime(lang, today.data.date) : copy.today,
        updatedAt: dayAt,
      };
    });
  }, [today.data, copy, lang, patientById]);

  const todayRows = useMemo((): Row[] => {
    const concerns: Row[] = trendRows.map((row) => ({ ...row, key: `today-concern-${row.key}` }));
    const alertRows: Row[] = (today.data?.alerts_to_review ?? []).map((alert) => ({
      key: `today-alert-${alert.alert_id}`,
      patientId: alert.patient_id,
      patientName: alert.patient_name,
      patient: patientById.get(alert.patient_id) ?? null,
      parameter: copy.parameterClinicalAlert,
      state: { label: severityLabel(alert.severity, t), tone: severityTone(alert.severity) },
      trend: '—',
      context: alert.message ?? '',
      contextText: alert.message ?? '',
      updated: alert.created_at ? formatDateTime(lang, alert.created_at) : copy.today,
      updatedAt: timeOf(alert.created_at),
    }));
    // The same event could in principle be listed by both source arrays --
    // collapse by patient+parameter+context so a doctor never sees an
    // identical row twice.
    const seen = new Set<string>();
    const merged: Row[] = [];
    for (const row of [...concerns, ...alertRows]) {
      const dedupeKey = `${row.patientId}|${row.parameter}|${row.contextText}`;
      if (seen.has(dedupeKey)) continue;
      seen.add(dedupeKey);
      merged.push(row);
    }
    return merged;
  }, [trendRows, today.data, copy, lang, t, patientById]);

  const resolvedRows = useMemo((): Row[] => {
    return (resolvedAlerts.data ?? []).map((alert) => {
      const patientId = alert.patient_id ?? 0;
      return {
        key: `resolved-${alert.id}`,
        patientId,
        patientName: nameOf(patientId),
        patient: patientById.get(patientId) ?? null,
        parameter: copy.parameterClinicalAlert,
        state: { label: copy.resolvedState, tone: 'success' as const },
        trend: '—',
        context: alert.message || '',
        contextText: alert.message || '',
        updated: alert.resolved_at ? formatDateTime(lang, alert.resolved_at) : '',
        updatedAt: timeOf(alert.resolved_at),
      };
    });
  }, [resolvedAlerts.data, nameOf, patientById, copy, lang]);

  /* Needs attention: the per-patient workload overview, plus itemised open
     alerts (GET /alerts/) for patients the workload pass did not already
     cover -- never a second row for a patient already shown. */
  const combinedAttentionRows = useMemo(() => {
    const seenPatients = new Set(attentionRows.map((r) => r.patientId));
    const extra: Row[] = (openAlerts.data ?? [])
      .filter((alert) => alert.patient_id !== null && alert.patient_id !== undefined && !seenPatients.has(alert.patient_id))
      .map((alert) => {
        const patientId = alert.patient_id as number;
        return {
          key: `attention-alert-${alert.id}`,
          patientId,
          patientName: nameOf(patientId),
          patient: patientById.get(patientId) ?? null,
          parameter: copy.parameterClinicalAlert,
          state: { label: severityLabel(alert.severity, t), tone: severityTone(alert.severity) },
          trend: '—',
          context: alert.message || '',
          contextText: alert.message || '',
          updated: alert.created_at ? formatDateTime(lang, alert.created_at) : '',
          updatedAt: timeOf(alert.created_at),
        };
      });
    return [...attentionRows, ...extra];
  }, [attentionRows, openAlerts.data, nameOf, patientById, copy, lang, t]);

  if (state === 'loading') return <LoadingState label={t('ldMonitoring', 'Loading clinical monitoring…')} rows={3} />;
  if (state === 'signed-out') return <SignedOutState />;
  if (state === 'forbidden') return <ForbiddenState />;
  if (state === 'error' || !workload) return <ErrorState onRetry={() => setRevision((v) => v + 1)} />;

  if (workload.total_patients === 0) {
    return <EmptyState title={copy.emptyAll.title} description={copy.emptyAll.body} />;
  }

  const rowsByView: Record<View, Row[]> = {
    attention: combinedAttentionRows,
    today: todayRows,
    trends: trendRows,
    missing: missingRows,
    resolved: resolvedRows,
    all: allRows,
  };
  const emptyByView: Record<View, { title: string; body: string }> = {
    attention: copy.emptyAttention,
    today: copy.emptyToday,
    trends: copy.emptyTrends,
    missing: copy.emptyMissing,
    resolved: copy.emptyResolved,
    all: copy.emptyAll,
  };
  const lazyStatusByView: Partial<Record<View, FetchState<unknown>['status']>> = {
    today: today.status,
    trends: today.status,
    attention: openAlerts.status,
    resolved: resolvedAlerts.status,
  };
  const retryByView: Partial<Record<View, () => void>> = {
    today: loadToday,
    trends: loadToday,
    attention: loadOpenAlerts,
    resolved: loadResolvedAlerts,
  };
  const counts: Partial<Record<View, number>> = {
    all: allRows.length,
    missing: missingRows.length,
    attention: openAlerts.status === 'ready' ? combinedAttentionRows.length : undefined,
    today: today.status === 'ready' ? todayRows.length : undefined,
    trends: today.status === 'ready' ? trendRows.length : undefined,
    resolved: resolvedAlerts.status === 'ready' ? resolvedRows.length : undefined,
  };

  const viewRows = rowsByView[activeView];
  const needle = query.trim().toLowerCase();
  const shownRows = sortRows(
    viewRows.filter(
      (row) =>
        matchesFilter(row.patient, filter) &&
        (!needle || row.patientName.toLowerCase().includes(needle) || String(row.patientId).includes(needle)),
    ),
    sort,
    activeView === 'all' || activeView === 'attention' || activeView === 'missing',
    lang,
  );

  const filterOptions: SelectOption[] = [
    { value: 'all', label: copy.filters.all },
    { value: 'urgent', label: copy.filters.urgent },
    ...STATE_ORDER.map((key) => ({ value: key, label: stateLabel(key, copy, t) })),
    { value: 'flagged', label: copy.filters.flagged },
    { value: 'alerts', label: copy.filters.alerts },
    { value: 'labs', label: copy.filters.labs },
    { value: 'noPlan', label: copy.filters.noPlan },
  ];

  const selected = selectedId === null ? null : (patientById.get(selectedId) ?? null);

  const requestReview = (patientName: string, flag: { taskId: number; exercise: string }) =>
    setConfirmFlag({ taskId: flag.taskId, patient: patientName, exercise: flag.exercise });

  return (
    <div className="grid min-w-0 gap-section" data-screen="monitoring">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
        <p className="m-0 max-w-3xl min-w-0 flex-1 text-paragraph-sm text-muted-foreground">{copy.lead}</p>
        <div className="flex shrink-0 flex-wrap items-center gap-3">
          {loadedAt ? <LoadedAt at={loadedAt} /> : null}
          <Button disabled={refreshing} onClick={refresh} size="sm" variant="secondary">
            <RefreshCw aria-hidden="true" className={refreshing ? 'size-4 animate-spin motion-reduce:animate-none' : 'size-4'} />
            {refreshing ? copy.refreshing : copy.refresh}
          </Button>
        </div>
      </div>

      <PopulationBand
        copy={copy}
        filter={filter}
        lang={lang}
        onFilter={applyFilter}
        onView={showView}
        patients={workload.patients}
        t={t}
        total={workload.total_patients}
      />

      <MonitoringList
        copy={copy}
        counts={counts}
        empty={emptyByView[activeView]}
        filter={filter}
        filterOptions={filterOptions}
        lang={lang}
        lazyStatus={lazyStatusByView[activeView]}
        listRef={listRef}
        loadingLabel={t('ldMonitoring', 'Loading clinical monitoring…')}
        onFilter={setFilter}
        onOpen={openPatient}
        onQuery={setQuery}
        onRetry={retryByView[activeView]}
        onReview={(row) => row.reviewFlag && requestReview(row.patientName, row.reviewFlag)}
        onSort={setSort}
        onView={selectView}
        openable={(patientId) => patientById.has(patientId)}
        query={query}
        reviewingTask={reviewingTask}
        rows={shownRows}
        selectedId={selected ? selected.patient_id : null}
        sort={sort}
        totalRows={viewRows.length}
        view={activeView}
      />

      <PatientMonitoringDrawer
        alerts={openAlerts}
        copy={copy}
        lang={lang}
        lastActivity={(patient) => activityLabel(patient, copy)}
        onClose={() => setSelectedId(null)}
        onRetryAlerts={loadOpenAlerts}
        onReview={(patient, flag) => requestReview(patient.patient_name, flag)}
        patient={selected}
        reviewingTask={reviewingTask}
        t={t}
      />

      <ConfirmDialog
        body={
          confirmFlag
            ? fill(
                t(
                  'monConfirmContinueBody',
                  'Continue the current approved plan for {patient} after the safety flag on "{exercise}"? The flag is marked reviewed and the patient is told to carry on.',
                ),
                { patient: confirmFlag.patient, exercise: confirmFlag.exercise },
              )
            : ''
        }
        busy={confirmFlag ? reviewingTask === confirmFlag.taskId : false}
        confirmLabel={t('monConfirmContinueYes', 'Continue the plan')}
        onCancel={() => setConfirmFlag(null)}
        onConfirm={() => {
          if (!confirmFlag) return;
          const id = confirmFlag.taskId;
          setConfirmFlag(null);
          void reviewTaskSafetyFlag(id);
        }}
        open={confirmFlag !== null}
        title={t('monConfirmContinueTitle', 'Continue after a safety flag?')}
        tone="danger"
      />
    </div>
  );
}
