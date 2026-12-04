'use client';
/**
 * A doctor moves the patient to the next phase or back to the previous one (POST
 * /progression/plans/{id}/advance-phase and /regress-phase). Each move is confirmed; a return
 * also needs a reason. Nothing changes unless the server accepts it.
 */
import { useState } from 'react';

import { Button } from '@/components/uz/primitives';
import { useSession } from '@/components/uz/session';
import { Alert } from '@/components/uz/ui/alert';
import { Field, Textarea } from '@/components/uz/ui/field';
import { Modal } from '@/components/uz/ui/modal';
import { apiFetch } from '@/lib/api';
import { fill, useLanguage } from '@/lib/i18n';
import { phaseActions } from '@/lib/phase-actions';
import { workspaceForSessionRole } from '@/lib/role-route';

type Move = { kind: 'advance' | 'regress'; to: number };

export function PhaseControls({ planId, status, currentPhase, totalPhases, patientName, onChanged }: { planId: number; status: string | null | undefined; currentPhase: number | null | undefined; totalPhases: number | null | undefined; patientName: string; onChanged: () => void }) {
  const { t } = useLanguage();
  const session = useSession();
  const [move, setMove] = useState<Move | null>(null);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const [done, setDone] = useState(false);
  const { advanceTo, regressTo } = phaseActions(currentPhase, totalPhases, status);
  if (workspaceForSessionRole(session.role) !== 'doctor' || session.readOnly || (advanceTo === null && regressTo === null)) return null;

  const close = () => {
    setMove(null);
    setReason('');
    setFailed(false);
  };
  const confirm = async () => {
    if (!move || busy) return;
    setBusy(true);
    setFailed(false);
    try {
      const response = await apiFetch(
        `/progression/plans/${planId}/${move.kind === 'advance' ? 'advance-phase' : 'regress-phase'}`,
        // The reason is clinical text: it travels in the body, never in the URL (access logs).
        move.kind === 'advance' ? { method: 'POST' } : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ reason: reason.trim() }) }
      );
      if (!response.ok) throw new Error(`phase ${response.status}`);
      close();
      setDone(true);
      onChanged();
    } catch {
      setFailed(true);
    } finally {
      setBusy(false);
    }
  };
  const open = (next: Move) => {
    setDone(false);
    setMove(next);
  };
  const needsReason = move?.kind === 'regress';
  const label = move ? fill(move.kind === 'advance' ? t('p360PhaseAdvance', 'Move to phase {n}') : t('p360PhaseRegress', 'Return to phase {n}'), { n: move.to }) : '';

  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-center gap-3">
        {advanceTo !== null ? <Button onClick={() => open({ kind: 'advance', to: advanceTo })} size="sm" variant="secondary">{fill(t('p360PhaseAdvance', 'Move to phase {n}'), { n: advanceTo })}</Button> : null}
        {regressTo !== null ? <Button onClick={() => open({ kind: 'regress', to: regressTo })} size="sm" variant="secondary">{fill(t('p360PhaseRegress', 'Return to phase {n}'), { n: regressTo })}</Button> : null}
      </div>
      {done ? <Alert role="status" status="success">{t('p360PhaseChanged', 'Phase changed.')}</Alert> : null}
      <Modal
        dismissOnBackdrop={!busy}
        footer={
          <>
            <Button disabled={busy} onClick={close} variant="secondary">{t('p360Cancel', 'Cancel')}</Button>
            <Button disabled={busy || (needsReason && !reason.trim())} onClick={() => void confirm()} variant="primary">
              {label}
            </Button>
          </>
        }
        onClose={close}
        open={move !== null}
        size="md"
        title={label}
      >
        {move ? (
          <div className="grid gap-4">
            {failed ? <Alert role="alert" status="error">{t('p360PhaseFailed', 'The phase could not be changed. Nothing was changed.')}</Alert> : null}
            <p className="m-0 text-paragraph-sm text-foreground">
              {fill(move.kind === 'advance' ? t('p360PhaseConfirmAdvance', "Move {patient} to phase {n}? The patient's exercises change from today.") : t('p360PhaseConfirmRegress', "Return {patient} to phase {n}? The patient's exercises change from today."), { patient: patientName, n: move.to })}
            </p>
            {needsReason ? (
              <Field label={t('p360PhaseRegressReason', 'Reason for returning')} required>
                {(control) => <Textarea {...control} onChange={(event) => setReason(event.target.value)} rows={3} value={reason} />}
              </Field>
            ) : null}
          </div>
        ) : null}
      </Modal>
    </div>
  );
}
