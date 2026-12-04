'use client';

import { useEffect, useId, useState } from 'react';
import { apiFetch } from '@/lib/api';
import { fill, useLanguage } from '@/lib/i18n';
import { formatDateTime } from '@/lib/i18n/datetime';
import { Button } from '@/components/uz/primitives';
import { educationReviewRequest, educationSourceLink, readEducationCards, readEducationContext, type EducationCard, type EducationContext } from '@/lib/education-review';

type PlanChoice = { plan_id: number; version_number?: number | null };
const words = (value: unknown) => typeof value === 'string' ? value : '';
const ERROR_KEYS: Record<string, string> = {
  current_approved_plan_required: 'educationReviewApprovedPlanRequired',
  retrieved_plan_evidence_required: 'educationReviewEvidenceRequired',
  plan_evidence_lineage_invalid: 'educationReviewEvidenceRequired',
  education_review_revision_changed: 'educationReviewChanged',
  future_review_expiry_required: 'educationReviewFutureExpiry',
  active_treating_assignment_required: 'educationReviewAssignment',
};
async function refusalKey(response: Response): Promise<string> {
  const value = await response.json().catch(() => null);
  const candidates = [value?.detail, value?.code, value?.message, value?.error?.code, value?.error?.message];
  for (const code of candidates) if (typeof code === 'string' && ERROR_KEYS[code]) return ERROR_KEYS[code];
  return response.status === 403 || response.status === 404 ? 'educationReviewAssignment' : 'educationReviewFailed';
}

function EducationCardReview({ card, patientId, plans, refresh, readOnly }: {
  card: EducationCard; patientId: number; plans: PlanChoice[] | null; refresh: () => void; readOnly: boolean;
}) {
  const { t, lang } = useLanguage();
  const id = useId();
  const [planId, setPlanId] = useState('');
  const [context, setContext] = useState<EducationContext | null>(null);
  const [selected, setSelected] = useState<string[]>([]);
  const [acknowledged, setAcknowledged] = useState(false);
  const [expires, setExpires] = useState('');
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState('');
  const [uncertain, setUncertain] = useState(false);
  const path = `/doctor/education/patients/${patientId}/cards/${card.id}`;
  const request = context ? educationReviewRequest(context, selected, acknowledged, expires) : null;
  const resetReview = () => { setContext(null); setSelected([]); setAcknowledged(false); setExpires(''); setFailure(''); };
  const loadContext = async () => {
    if (busy || !planId || uncertain) return;
    setBusy(true); resetReview();
    try {
      const response = await apiFetch(`${path}/review-context?plan_id=${encodeURIComponent(planId)}`);
      if (!response.ok) { setFailure(await refusalKey(response)); return; }
      const parsed = readEducationContext(await response.json(), card, Number(planId));
      if (!parsed) { setFailure('educationReviewChanged'); return; }
      setContext(parsed);
    } catch { setFailure('educationReviewReadFailed'); }
    finally { setBusy(false); }
  };
  const save = async () => {
    const current = context ? educationReviewRequest(context, selected, acknowledged, expires) : null;
    if (!current || busy || uncertain || readOnly) return;
    setBusy(true); setFailure('');
    try {
      const response = await apiFetch(`${path}/reviews`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(current) });
      if (!response.ok) {
        if (response.status >= 500) { setUncertain(true); setFailure('educationReviewUnknownOutcome'); }
        else { const key = await refusalKey(response); setFailure(key); if (key === 'educationReviewChanged') setContext(null); }
        return;
      }
      const receipt = await response.json();
      if (!Number.isInteger(receipt.review_id) || receipt.review_id <= 0 || receipt.content_hash !== current.expected_content_hash || receipt.plan_revision !== current.expected_plan_revision) throw new Error('unreadable_receipt');
      refresh(); // reread server authority; never optimistically authorize delivery
    } catch { setUncertain(true); setFailure('educationReviewUnknownOutcome'); }
    finally { setBusy(false); }
  };
  const revoke = async () => {
    if (!card.latest_review || busy || uncertain || readOnly) return;
    setBusy(true); setFailure('');
    try {
      const response = await apiFetch(`${path}/reviews/${card.latest_review.review_id}/revoke`, { method: 'POST' });
      if (!response.ok) {
        if (response.status >= 500) { setUncertain(true); setFailure('educationReviewUnknownOutcome'); }
        else { const key = await refusalKey(response); setFailure(key); if (key === 'educationReviewChanged') setContext(null); }
        return;
      }
      const receipt = await response.json();
      if (receipt.review_id !== card.latest_review.review_id || receipt.revoked !== true) throw new Error('unreadable_receipt');
      refresh();
    } catch { setUncertain(true); setFailure('educationReviewUnknownOutcome'); }
    finally { setBusy(false); }
  };
  const variants = [
    { language: 'en', key: 'educationReviewEnglish', title: card.content.title_en, body: card.content.content_en, action: card.content.action_item },
    { language: 'ru', key: 'educationReviewRussian', title: card.content.title_ru, body: card.content.content_ru, action: card.content.action_item_ru },
    { language: 'uz', key: 'educationReviewUzbekLatin', title: card.content.title_uz, body: card.content.content_uz, action: card.content.action_item_uz },
  ];
  const metadata = [
    ['applicable_condition', 'educationReviewCondition'], ['applicable_medication', 'educationReviewMedication'],
    ['theme_type', 'educationReviewTheme'], ['evidence_source', 'educationReviewStoredSource'],
    ['source_url', 'educationReviewSourceUrl'], ['original_language', 'educationReviewOriginalLanguage'],
    ['slot_label', 'educationReviewTimeSlot'], ['burden_level', 'educationReviewBurden'],
  ];
  return <details className="rounded-lg border border-line bg-surface-1" data-education-card={card.id}>
    <summary className="cursor-pointer px-4 py-3 text-label-sm">
      {fill(t('educationReviewCard', 'Card {id}'), { id: card.id })} · <span data-education-authorized={card.delivery_authorized}>{t(card.delivery_authorized ? 'educationReviewAuthorized' : 'educationReviewWithheld')}</span>
    </summary>
    <div className="grid min-w-0 gap-4 border-t border-line p-4">
      <p className="m-0 text-paragraph-sm text-muted-foreground">{t('educationReviewAllVersions')}</p>
      {variants.map(variant => <section key={variant.language} className="grid gap-2 rounded-md border border-line p-3" data-education-language={variant.language}>
        <h3 className="m-0 text-label-sm">{t(variant.key)}</h3>
        {[variant.title, variant.body, variant.action].map((value, index) => words(value) ? <p key={index} className="m-0 whitespace-pre-wrap break-words text-paragraph-sm" lang={variant.language}>{words(value)}</p> : <p key={index} className="m-0 text-paragraph-xs text-muted-foreground">{t('educationReviewNotRecorded')}</p>)}
      </section>)}
      <dl className="grid gap-2 text-paragraph-sm">{metadata.filter(([field]) => words(card.content[field])).map(([field, key]) => <div key={field} className="grid gap-1"><dt className="text-muted-foreground">{t(key)}</dt><dd className="m-0 whitespace-pre-wrap break-words" lang="">{words(card.content[field])}</dd></div>)}
        {typeof card.content.was_translated === 'boolean' ? <div><dt>{t('educationReviewTranslationFlag')}</dt><dd className="m-0">{t(card.content.was_translated ? 'commonYes' : 'commonNo')}</dd></div> : null}
      </dl>
      {card.latest_review ? <div className="grid gap-2 text-paragraph-sm">
        <p className="m-0">{t('educationReviewValidUntil')}: {formatDateTime(lang, card.latest_review.valid_until)}</p>
        {card.latest_review.revoked_at ? <p className="m-0">{t('educationReviewRevoked')}</p> : <Button type="button" disabled={busy || uncertain || readOnly} onClick={() => void revoke()}>{t('educationReviewRevoke')}</Button>}
      </div> : null}
      <div className="grid gap-3 border-t border-line pt-4">
        <label htmlFor={`${id}-plan`} className="grid gap-1 text-label-sm">{t('educationReviewChoosePlan')}
          <select id={`${id}-plan`} disabled={busy || uncertain || !plans?.length} value={planId} onChange={event => { setPlanId(event.target.value); resetReview(); }}>
            <option value="">{t('educationReviewChoosePlan')}</option>
            {(plans ?? []).map(plan => <option key={plan.plan_id} value={plan.plan_id}>#{plan.plan_id}{plan.version_number != null ? ` · ${t('educationReviewVersion')} ${plan.version_number}` : ''}</option>)}
          </select>
        </label>
        {!plans?.length ? <p className="m-0 text-paragraph-sm">{t(plans === null ? 'educationReviewPlansUnavailable' : 'educationReviewNoPlans')}</p> : null}
        <Button type="button" disabled={!planId || busy || uncertain} onClick={() => void loadContext()}>{t('educationReviewLoadEvidence')}</Button>
        {context ? <div className="grid gap-3" data-education-review-context="">
          <p className="m-0 text-paragraph-sm text-muted-foreground">{t('educationReviewSelectEvidence')}</p>
          {context.evidence.map((item, index) => <section key={item.evidence_id} className="grid min-w-0 gap-2 rounded-md border border-line p-3">
            <label className="flex items-start gap-2 text-label-sm" htmlFor={`${id}-evidence-${index}`}>
              <input id={`${id}-evidence-${index}`} type="checkbox" disabled={busy || uncertain} checked={selected.includes(item.evidence_id)} onChange={event => { const checked = event.target.checked; setSelected(current => checked ? [...current, item.evidence_id] : current.filter(value => value !== item.evidence_id)); }} />
              <span lang="">{item.title}</span>
            </label>
            <blockquote className="m-0 whitespace-pre-wrap break-words text-paragraph-sm" lang="">{item.passage}</blockquote>
            <p className="m-0 break-words text-paragraph-xs text-muted-foreground" lang="">{[item.source, item.journal, item.year, ...(item.publication_types ?? []), item.retraction_status].filter(value => value != null && value !== '').join(' · ')}</p>
            <p className="m-0 break-all text-paragraph-xs"><span>{t('educationReviewEvidenceId')}: </span><code>{item.evidence_id}</code></p>
            {educationSourceLink(item.url) ? <a className="text-label-sm text-primary underline" href={educationSourceLink(item.url)!} target="_blank" rel="noreferrer noopener">{t('educationReviewOpenSource')}</a> : null}
          </section>)}
          <label className="grid gap-1 text-label-sm" htmlFor={`${id}-expiry`}>{t('educationReviewValidUntil')}
            <input id={`${id}-expiry`} type="datetime-local" disabled={busy || uncertain} value={expires} onChange={event => setExpires(event.target.value)} />
            <span className="text-paragraph-xs text-muted-foreground">{t('educationReviewLocalTime')}</span>
          </label>
          <label className="flex items-start gap-2 text-paragraph-sm"><input type="checkbox" disabled={busy || uncertain} checked={acknowledged} onChange={event => setAcknowledged(event.target.checked)} />{t('educationReviewAcknowledge')}</label>
          <Button type="button" disabled={!request || busy || uncertain || readOnly} onClick={() => void save()} data-education-record-review="">{t('educationReviewSave')}</Button>
        </div> : null}
        {failure ? <p role="alert" className="m-0 text-paragraph-sm text-danger">{t(failure)}</p> : null}
        {uncertain || failure ? <Button type="button" disabled={busy} onClick={refresh}>{t('educationReviewReload')}</Button> : null}
      </div>
    </div>
  </details>;
}

export function PatientEducationReview({ patientId, plans, readOnly }: { patientId: number; plans: PlanChoice[] | null; readOnly: boolean }) {
  const { t } = useLanguage();
  const [offset, setOffset] = useState(0);
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{ kind: 'loading' | 'error' | 'ready'; cards: EducationCard[] }>({ kind: 'loading', cards: [] });
  useEffect(() => {
    const controller = new AbortController();
    let stopped = false;
    void (async () => {
      setState({ kind: 'loading', cards: [] });
      try {
        const response = await apiFetch(`/doctor/education/patients/${patientId}/cards?offset=${offset}&limit=20`, { signal: controller.signal });
        if (!response.ok) throw new Error('unavailable');
        const parsed = readEducationCards(await response.json(), patientId);
        if (!parsed || parsed.offset !== offset || parsed.limit !== 20) throw new Error('invalid_card_scope');
        if (!stopped) setState({ kind: 'ready', cards: parsed.cards });
      } catch { if (!stopped) setState({ kind: 'error', cards: [] }); }
    })();
    return () => { stopped = true; controller.abort(); };
  }, [patientId, offset, attempt]);
  const refresh = () => setAttempt(value => value + 1);
  return <section id="p360-education" className="grid min-w-0 gap-4 rounded-lg border border-line bg-surface-1 p-4" data-patient-education-review="">
    <h2 className="m-0 text-label-md">{t('educationReviewTitle')}</h2>
    <p className="m-0 text-paragraph-sm text-muted-foreground">{t('educationReviewPurpose')}</p>
    {readOnly ? <p role="status">{t('workspaceReadOnlyNotice')}</p> : null}
    {state.kind === 'loading' ? <p role="status">{t('educationReviewLoading')}</p> : state.kind === 'error' ? <div role="alert"><p>{t('educationReviewReadFailed')}</p><Button type="button" onClick={refresh}>{t('educationReviewReload')}</Button></div> : <>
      {!state.cards.length ? <p>{t('educationReviewEmpty')}</p> : state.cards.map(card => <EducationCardReview key={`${patientId}:${card.id}:${card.content_hash}:${attempt}`} card={card} patientId={patientId} plans={plans} refresh={refresh} readOnly={readOnly} />)}
      <div className="flex flex-wrap gap-2"><Button type="button" disabled={offset === 0} onClick={() => setOffset(value => Math.max(0, value - 20))}>{t('educationReviewPrevious')}</Button><Button type="button" disabled={state.cards.length < 20} onClick={() => setOffset(value => value + 20)}>{t('educationReviewNext')}</Button></div>
    </>}
  </section>;
}
