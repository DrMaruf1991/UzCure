"use client";

import { useCallback, useEffect, useRef, useState } from 'react';
import { apiFetch } from '@/lib/api';
import { useLanguage } from '@/lib/i18n';
import { readRefusal, RefusalText, type Refusal } from '@/lib/refusal';
import { Button } from '@/components/uz/primitives';
import type { PresentationRefreshOffer } from '@/lib/plan-presentation';
import { fieldLabel } from '@/lib/plan-refusal-details';

type Operation = { operation_id: string; job_id: string; master_revision: string;
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'stale' | 'expired';
  calls_recorded: number; max_calls: number; deadline_at: string; cost_usd: number | null; cost_is_partial: boolean;
  error_code?: string | null; retryable?: boolean; name_words?: string[]; unconfirmed_paths?: string[] };

export function readPresentationRefresh(value: unknown, jobId: string, revision: string): Operation | null {
  if (!value || typeof value !== 'object') return null;
  const row = value as Operation;
  if (row.job_id !== jobId || row.master_revision !== revision || typeof row.operation_id !== 'string'
    || !['queued', 'running', 'succeeded', 'failed', 'stale', 'expired'].includes(row.status)
    || !Number.isInteger(row.max_calls) || row.max_calls < 1
    || !Number.isInteger(row.calls_recorded) || row.calls_recorded < 0 || row.calls_recorded > row.max_calls
    || typeof row.cost_is_partial !== 'boolean' || typeof row.deadline_at !== 'string' || !Number.isFinite(Date.parse(row.deadline_at))
    || (row.cost_usd !== null && (typeof row.cost_usd !== 'number' || !Number.isFinite(row.cost_usd) || row.cost_usd < 0))) return null;
  return row;
}

/* 2026-10-29 (job 201fb3ab): the page read the plan one second before this refresh published it, so a STALE view
   sat beside a succeeded refresh of its own revision. Reload once per operation; no storage means no reload, never a loop. */
const RELOADED_KEY = 'myrehab_refresh_reloaded';
function firstReload(operationId: string) {
  try {
    if (sessionStorage.getItem(RELOADED_KEY) === operationId) return false;
    sessionStorage.setItem(RELOADED_KEY, operationId);
    return true;
  } catch { return false; }
}

/* `offer` is the server's admission rule read from the presentation contract
   (lib/plan-presentation.ts presentationRefreshOffer): the start control exists
   only when the engine would accept a refresh. */
export function PlanPresentationRefresh({ jobId, revision, enabled, offer, patientId = null, canAttest = false, readyView = false, staleView = false, rewrite = null, otherLanguage = null, onPanel }: {
  /* the doctor's own sentences saved in their language and still waiting for the English master: when the refresh stopped, they are named here to be rewritten or removed */
  rewrite?: { sentences: { path: string; text: string }[] } | null;
  /* the doctor reads ANOTHER language than the one their edit was saved in: nothing is edited here, the notice names the fields and switches the view */
  otherLanguage?: { languageName: string; viewName: string; paths: string[]; onSwitch: () => void; disabled?: boolean } | null;
  /* the rewrite panel is rendered by the page, outside this status row: this says when it is due and which paths the engine could not confirm */
  onPanel?: (panel: { unconfirmed: string[] } | null) => void;
  /* the doctor reads a ready language: that view stays approvable, so no stopped direction is given there */ readyView?: boolean;
  /* the page shows this revision's translations as STALE: a succeeded refresh means the page read is old */ staleView?: boolean;
  patientId?: number | null; /* held sentences the doctor can still confirm: a new plan is then not the only way on */ canAttest?: boolean; jobId: string; revision: string; enabled: boolean; offer: PresentationRefreshOffer;
}) {
  const needed = offer === 'offer';
  const { t, lang } = useLanguage();
  const [operation, setOperation] = useState<Operation | null>(null);
  const [checking, setChecking] = useState(true);
  const [unreadable, setUnreadable] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [refusal, setRefusal] = useState<Refusal | null>(null);
  const [readAttempt, setReadAttempt] = useState(0);
  const key = useRef<string | null>(null);
  const observedActive = useRef(false);
  const path = `/plans/jobs/${encodeURIComponent(jobId)}/presentations/refresh`;
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const controller = new AbortController();
    const read = async () => {
      try {
        const response = await apiFetch(`${path}?master_revision=${encodeURIComponent(revision)}`, { signal: controller.signal });
        if (stopped) return;
        if (!response.ok) throw new Error('refresh_read_failed');
        const body = await response.json();
        if (body === null) { setOperation(null); setUnreadable(false); return; }
        const record = readPresentationRefresh(body, jobId, revision);
        if (!record) throw new Error('refresh_identity_mismatch');
        setOperation(record); setUnreadable(false);
        if (record.status === 'queued' || record.status === 'running') {
          observedActive.current = true;
          timer = setTimeout(() => void read(), 2000);
        } else if (record.status === 'succeeded' && (observedActive.current || (staleView && firstReload(record.operation_id)))) {
          observedActive.current = false;
          window.location.reload(); // authoritative result/review; no optimistic translation
        }
      } catch {
        if (!stopped) setUnreadable(true);
      } finally { if (!stopped) setChecking(false); }
    };
    void read();
    return () => { stopped = true; controller.abort(); clearTimeout(timer); };
  }, [path, revision, jobId, readAttempt, staleView]);

  const start = useCallback(async () => {
    if (!enabled || !needed || operation || submitting || checking || unreadable) return;
    setSubmitting(true); setRefusal(null);
    key.current ??= crypto.randomUUID();
    try {
      const response = await apiFetch(path, { method: 'POST', headers: {
        'Content-Type': 'application/json', 'Idempotency-Key': key.current,
      }, body: JSON.stringify({ expected_master_revision: revision }) }, 30000);
      if (!response.ok) { setRefusal(await readRefusal(response)); return; }
      const record = readPresentationRefresh(await response.json(), jobId, revision);
      if (!record) throw new Error('refresh_identity_mismatch');
      setOperation(record); observedActive.current = true;
      setReadAttempt(value => value + 1);
    } catch { setUnreadable(true); } // unknown admission: read only, never repeat POST automatically
    finally { setSubmitting(false); }
  }, [enabled, needed, operation, submitting, checking, unreadable, path, revision, jobId]);

  /* Re-arm a failed operation the engine marks retryable: a NEW key, then the same polling as start(). Never automatic. */
  const retry = useCallback(async () => {
    if (!enabled || submitting || checking || unreadable || !operation?.retryable) return;
    setSubmitting(true); setRefusal(null);
    try {
      const response = await apiFetch(path, { method: 'POST', headers: {
        'Content-Type': 'application/json', 'Idempotency-Key': crypto.randomUUID(),
      }, body: JSON.stringify({ expected_master_revision: revision }) }, 30000);
      if (!response.ok) { setRefusal(await readRefusal(response)); return; }
      const record = readPresentationRefresh(await response.json(), jobId, revision);
      if (!record) throw new Error('refresh_identity_mismatch');
      setOperation(record); observedActive.current = true;
      setReadAttempt(value => value + 1);
    } catch { setUnreadable(true); }
    finally { setSubmitting(false); }
  }, [enabled, submitting, checking, unreadable, operation, path, revision, jobId]);

  const privacyRefused = operation?.status === 'failed' && operation.error_code === 'PRESENTATION_REFRESH_PRIVACY_REFUSED';
  const retryable = operation?.status === 'failed' && privacyRefused && operation.retryable === true;
  const stopped = !retryable && (operation?.status === 'failed' || operation?.status === 'expired');
  /* ONLY a refresh that stopped because it could not confirm the doctor's sentences: every other stop keeps its own text and links */
  const unverified = operation?.status === 'failed' && operation.error_code === 'PRESENTATION_REFRESH_NORMALIZATION_UNVERIFIED';
  const rewriting = unverified && !canAttest && Boolean(rewrite?.sentences.length);
  const switching = unverified && !canAttest && !rewriting && Boolean(otherLanguage?.paths.length);
  /* The steps name the buttons by their own labels, so they match the screen in every language. */
  const switchGuide = (text: string) => text.replaceAll('{language}', otherLanguage?.languageName ?? '').replaceAll('{view}', otherLanguage?.viewName ?? '')
    .replaceAll('{save}', t('planUnconfirmedRewrite', 'Save changes')).replaceAll('{remove}', t('planUnconfirmedRemove', 'Remove'))
    .replaceAll('{prepare}', t('planRefreshStart', 'Prepare plan translations'));
  const unconfirmed = Array.isArray(operation?.unconfirmed_paths) ? operation.unconfirmed_paths.filter(p => typeof p === 'string') : [];
  const nameWords = Array.isArray(operation?.name_words) ? operation.name_words.filter(w => typeof w === 'string' && w) : [];

  const unconfirmedKey = unconfirmed.join('|');
  useEffect(() => { onPanel?.(rewriting ? { unconfirmed: unconfirmedKey ? unconfirmedKey.split('|') : [] } : null); return () => onPanel?.(null); }, [rewriting, unconfirmedKey, onPanel]);

  return <>
  <div data-presentation-refresh="" aria-live="polite">
    {needed && !operation ? <>
      <Button disabled={!enabled || checking || submitting || unreadable} onClick={() => void start()}>{t('planRefreshStart', 'Prepare plan translations')}</Button>
    </> : null}
    {offer === 'held' && !operation ? <p data-presentation-refresh-held="">{t('planRefreshGeneratedHeld', 'Some languages of this plan are not ready. A generated plan gets its languages only from its own generation and is not translated again, so approval and delivery stay unavailable until every language is ready.')}</p> : null}
    {operation ? <>
      {privacyRefused ? <div data-presentation-refresh-privacy="">
        <p>{nameWords.length
          ? t('planRefreshPrivacyWords', "Translation stopped: the plan contains a word from the patient's name ({words}). Words from the name are never sent to the AI.").replace('{words}', nameWords.join(', '))
          : t('planRefreshPrivacyDetail', 'Translation stopped: the plan contains a personal detail (a name, e-mail or phone number). Personal details are never sent to the AI.')}</p>
      </div> : null}
      {stopped
        ? rewriting ? <p data-presentation-refresh-rewrite="">{t('planRefreshStoppedRewrite', 'Preparing translations stopped because some sentences you wrote could not be confirmed. Rewrite or remove them below, then prepare the translations again.')}</p>
          : switching && otherLanguage ? <div data-presentation-refresh-switch="">
            <p>{t('planUnconfirmedOtherLanguage', 'Some sentences of your {language} edit could not be confirmed ({count}). Fields: {fields}.').replace('{language}', otherLanguage.languageName).replace('{count}', new Intl.NumberFormat(lang).format(otherLanguage.paths.length)).replace('{fields}', [...new Set(otherLanguage.paths.map(path => fieldLabel(path, lang)))].join('; '))}</p>
            <p data-presentation-refresh-switch-why="">{switchGuide(t('planUnconfirmedOtherWhy', 'They were written while the plan was open in {language}, so they were saved as {language}, and they could not be translated and checked. Until they are fixed, no language version of this plan can be approved, including {view}.'))}</p>
            <ol className="m-0 grid list-decimal gap-1 pl-5" data-presentation-refresh-switch-steps="">
              <li data-presentation-refresh-switch-step="">{switchGuide(t('planUnconfirmedOtherStep1', 'Open the {language} view with the button below.'))}</li>
              <li data-presentation-refresh-switch-step="">{switchGuide(t('planUnconfirmedOtherStep2', 'In that view, choose the language you wrote each sentence in under “Written in”, or rewrite the sentences in {language}, or mark their row “{remove}”. Then press “{save}” and “{prepare}”.'))}</li>
            </ol>
            <Button disabled={otherLanguage.disabled} onClick={otherLanguage.onSwitch}>{t('planUnconfirmedSwitch', 'Open the {language} view to fix them').replace('{language}', otherLanguage.languageName)}</Button>
          </div> : readyView ? null : <p>{canAttest ? t('planRefreshStoppedAttest', 'Preparing translations stopped. Confirm the held sentences below to continue.') : t('planRefreshState_failed', 'Preparing translations stopped, and this version of the plan cannot be translated again. To get a plan you can approve, generate a new plan for this patient.')}</p>
        : retryable ? <p data-presentation-refresh-retry-hint="">{t('planRefreshRetryHint', "If the patient's name is wrong, correct it in the patient record first, then try again. Trying again with nothing changed stops the same way.")}</p>
        : <p>{t(`planRefreshState_${operation.status}`, t('planRefreshState_unknown', 'Translation operation status is unavailable.'))}</p>}
      {operation.status === 'failed' || stopped ? <p className="flex flex-wrap gap-2">
        {privacyRefused && typeof patientId === 'number' ? <a data-presentation-refresh-patient="" href={`/dashboard/patient-chart?patient_id=${patientId}`}>{t('planRefreshOpenPatient', 'Open patient record')}</a> : null}
        {retryable ? (!checking && !unreadable ? <Button disabled={!enabled || submitting} onClick={() => void retry()}>{t('planRefreshTryAgain', 'Try again')}</Button> : null)
          : stopped && !canAttest && !readyView && !rewriting && !switching && typeof patientId === 'number' ? <a data-presentation-refresh-generate="" href={`/dashboard/composer?patient_id=${patientId}`}>{t('planRefreshGenerateNew', 'Generate a new plan')}</a> : null}
      </p> : null}
    </> : null}
    {unreadable ? <p>{t('planRefreshReadFailed', 'The operation could not be read. Check its status before starting anything again.')} <Button onClick={() => { setChecking(true); setReadAttempt(value => value + 1); }}>{t('planRefreshCheck', 'Check translation status')}</Button></p> : null}
    {refusal ? <RefusalText refusal={refusal} showDiagnostics={false} /> : null}
  </div>
  </>;
}
