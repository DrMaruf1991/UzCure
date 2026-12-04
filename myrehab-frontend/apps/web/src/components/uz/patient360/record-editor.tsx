'use client';
/**
 * View → Add → Edit → Save → History for one chart field (directive 2026-10-18 §4).
 *
 * Each save is a new attributed version on the server (PUT …/record/{field});
 * the editor sends the version it opened (`expected_version`), so a statement
 * saved by someone else in the meantime is refused, never overwritten. The
 * states stay distinct: a value state carries the value; "Not applicable" says
 * why; patient-reported content stays marked as such.
 */
import { useEffect, useId, useState } from 'react';

import { Button } from '@/components/uz/primitives';
import { Alert } from '@/components/uz/ui/alert';
import { Radio, RadioGroup } from '@/components/uz/ui/choice';
import { Field, Textarea } from '@/components/uz/ui/field';
import { Modal } from '@/components/uz/ui/modal';
import { codeText, fill, useLanguage } from '@/lib/i18n';
import { formatDateTime } from '@/lib/i18n/datetime';
import { fetchHistory, saveStatement, type RecordVersion } from './data';
import {
  DOCTOR_STATED_STATES,
  FIELD_KEY_PREFIX,
  REASON_REQUIRED_STATES,
  STATE_KEY_PREFIX,
  VALUE_STATES,
  isRecordedValue,
  type ContextEntry,
  type DoctorStatedState,
} from './field-state';
import { renderRecordValue, valueAsText } from './record-value';

type Props = {
  patientId: number;
  /** The row opened for editing; null closes the dialog (it stays mounted so focus returns, Astra R2). */
  entry: ContextEntry | null;
  /** Increments on every open, so a reopened field starts from the server's state (Astra R1). */
  openNonce: number;
  /** The whole record, to find the field's current clinician statement and its version. */
  record: ContextEntry[];
  readOnly: boolean;
  onClose: () => void;
  onSaved: () => void;
};

function initialState(entry: ContextEntry): DoctorStatedState {
  const state = entry.field_state as string;
  if ((DOCTOR_STATED_STATES as readonly string[]).includes(state) && state !== 'not_recorded') return state as DoctorStatedState;
  return 'present';
}

export function RecordEditor({ patientId, entry: opened, openNonce, record, readOnly, onClose, onSaved }: Props) {
  /* The last opened row stays rendered while the dialog closes, so the native dialog closes itself
     and returns focus to the button that opened it (unmounting it dropped focus to the page top). */
  const [lastEntry, setLastEntry] = useState<ContextEntry | null>(opened);
  if (opened && opened !== lastEntry) setLastEntry(opened);
  const entry = opened ?? lastEntry;
  const { t, lang } = useLanguage();
  const formId = useId();
  const [state, setState] = useState<DoctorStatedState>('present');
  const [text, setText] = useState('');
  const [reason, setReason] = useState('');
  const [source, setSource] = useState<'clinician' | 'patient_reported'>('clinician');
  const [saving, setSaving] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [showErrors, setShowErrors] = useState(false);
  const [history, setHistory] = useState<RecordVersion[] | null | 'failed'>(null);

  /* The editor's fields follow the entry it opened on: reset during render when the
     entry changes (React's documented pattern for state derived from a prop). */
  const [openedNonce, setOpenedNonce] = useState(-1);
  if (opened && openNonce !== openedNonce) {
    setOpenedNonce(openNonce);
    setState(initialState(opened));
    setText(VALUE_STATES.has(opened.field_state) && !isRecordedValue(opened) ? valueAsText(opened.value) : '');
    setReason(opened.reason ?? '');
    setSource(opened.source === 'patient_reported' ? 'patient_reported' : 'clinician');
    setProblem(null);
    setShowErrors(false);
    setHistory(null);
  }

  /* The field's current clinician statement: the row itself, or the statement shown beside a recorded
     value (a save must name its version, or the server refuses it as stale). */
  const statement = entry
    ? (entry.version != null && !isRecordedValue(entry)
        ? entry
        : record.find((row) => row.field === entry.field && row.version != null && !isRecordedValue(row)) ?? null)
    : null;
  const statementVersion = statement?.version ?? null;

  useEffect(() => {
    if (!opened || statementVersion == null) return;
    let live = true;
    fetchHistory(patientId, opened.field)
      .then((rows) => live && setHistory(rows))
      .catch(() => live && setHistory('failed'));
    return () => {
      live = false;
    };
  }, [patientId, opened, statementVersion]);

  if (!entry) return null;
  const fieldName = codeText(t, FIELD_KEY_PREFIX, entry.field);
  // The FIELD holds a recorded value (its own row, or a row beside the statement being edited):
  // a statement can add to it, never declare it absent (the server refuses: recorded_value_exists).
  const recorded = isRecordedValue(entry) || record.some((row) => row.field === entry.field && isRecordedValue(row));
  // A statement can add to a recorded value, never declare it absent (the server refuses: recorded_value_exists).
  const offered = recorded ? DOCTOR_STATED_STATES.filter((option) => VALUE_STATES.has(option)) : DOCTOR_STATED_STATES;
  const needsValue = VALUE_STATES.has(state);
  const needsReason = REASON_REQUIRED_STATES.has(state);
  const valueError = needsValue && !text.trim() ? t('p360ValueRequired', 'Enter the recorded value.') : null;
  const reasonError = needsReason && !reason.trim() ? t('p360ReasonRequired', 'Say why this does not apply.') : null;

  async function save() {
    if (!entry) return;
    setShowErrors(true);
    if (valueError || reasonError || readOnly) return;
    setSaving(true);
    setProblem(null);
    const outcome = await saveStatement(patientId, entry.field, {
      state,
      value: needsValue ? { text: text.trim() } : null,
      reason: reason.trim() || null,
      source,
      expected_version: statementVersion,
    });
    setSaving(false);
    if (outcome.ok) {
      onSaved();
      return;
    }
    setProblem(
      outcome.reason === 'conflict'
        ? t('p360SaveConflict', 'This field was saved by someone else after you opened it. Close and reopen it to see the current version.')
        : outcome.code === 'recorded_value_exists'
          ? t('p360RecordedExists', 'This field holds a recorded value. A statement can add to it, not declare it absent.')
          : t('p360SaveFailed', 'The entry was not saved. Nothing was changed.'),
    );
  }

  return (
    <Modal
      dismissOnBackdrop={!saving}
      description={t('p360EditDesc', 'Each save is a new version, attributed to you. Earlier versions stay in the history.')}
      footer={
        <>
          <Button disabled={saving} onClick={onClose} variant="secondary">
            {t('p360Cancel', 'Cancel')}
          </Button>
          <Button disabled={saving || readOnly} form={formId} type="submit" variant="primary">
            {saving ? t('p360Saving', 'Saving…') : t('p360Save', 'Save')}
          </Button>
        </>
      }
      onClose={onClose}
      open={Boolean(opened)}
      size="lg"
      title={fieldName}
    >
      <form
        className="grid gap-5"
        id={formId}
        noValidate
        onSubmit={(event) => {
          event.preventDefault();
          void save();
        }}
      >
        {readOnly ? <Alert role="status" status="information">{t('p360ReadOnly', 'Read-only session: changes are disabled.')}</Alert> : null}
        {problem ? <Alert role="alert" status="error">{problem}</Alert> : null}

        <RadioGroup legend={t('p360StateLabel', 'Condition')} orientation="horizontal">
          {offered.map((option) => (
            <Radio
              checked={state === option}
              disabled={readOnly}
              key={option}
              label={codeText(t, STATE_KEY_PREFIX, option)}
              name={`${formId}-state`}
              onChange={() => setState(option)}
              value={option}
            />
          ))}
        </RadioGroup>

        {needsValue ? (
          <Field error={showErrors ? valueError : null} label={t('p360ValueLabel', 'Recorded value')} required>
            {(control) => (
              <Textarea {...control} disabled={readOnly} onChange={(event) => setText(event.target.value)} rows={5} value={text} />
            )}
          </Field>
        ) : null}

        <Field error={showErrors ? reasonError : null} label={t('p360ReasonLabel', 'Reason')} required={needsReason}>
          {(control) => <Textarea {...control} disabled={readOnly} onChange={(event) => setReason(event.target.value)} rows={2} value={reason} />}
        </Field>

        {needsValue ? (
          <RadioGroup legend={t('p360SourceLabel', 'Source')} orientation="horizontal">
            {(['clinician', 'patient_reported'] as const).map((option) => (
              <Radio
                checked={source === option}
                disabled={readOnly}
                key={option}
                label={codeText(t, 'p360Source_', option)}
                name={`${formId}-source`}
                onChange={() => setSource(option)}
                value={option}
              />
            ))}
          </RadioGroup>
        ) : null}

        <section aria-labelledby={`${formId}-history`} className="grid gap-2 border-t border-line pt-4">
          <h3 className="text-label-sm text-foreground" id={`${formId}-history`}>
            {t('p360History', 'History')}
          </h3>
          {statementVersion == null || (Array.isArray(history) && !history.length) ? (
            <p className="text-paragraph-sm text-muted-foreground">{t('p360HistoryEmpty', 'No versions recorded yet.')}</p>
          ) : history === 'failed' ? (
            <p className="text-paragraph-sm text-muted-foreground">{t('p360HistoryFailed', 'The history could not be loaded.')}</p>
          ) : history === null ? (
            <div aria-busy="true" className="uz-shimmer h-10 rounded-md bg-weak" />
          ) : (
            <ol className="m-0 grid list-none gap-3 p-0">
              {history.map((version) => (
                <li className="grid gap-1 rounded-lg bg-weak/60 px-3 py-2" key={version.entry_id}>
                  <span className="flex flex-wrap items-baseline gap-x-2 text-paragraph-xs text-muted-foreground">
                    <span className="font-medium text-foreground">{fill(t('p360Version', 'Version {n}'), { n: version.version })}</span>
                    {version.is_current ? <span>· {t('p360Current', 'Current')}</span> : null}
                    <span>· {codeText(t, STATE_KEY_PREFIX, version.state)}</span>
                    {version.recorded_at ? <time dateTime={version.recorded_at}>· {formatDateTime(lang, version.recorded_at)}</time> : null}
                    {version.recorded_by_name ? <span>· {fill(t('p360By', 'by {name}'), { name: version.recorded_by_name })}</span> : null}
                    {version.source === 'patient_reported' ? <span>· {codeText(t, 'p360Source_', 'patient_reported')}</span> : null}
                  </span>
                  {version.value != null ? <span className="text-paragraph-sm text-foreground">{renderRecordValue(version.value, t)}</span> : null}
                  {version.reason ? <span className="text-paragraph-xs text-muted-foreground">{version.reason}</span> : null}
                </li>
              ))}
            </ol>
          )}
        </section>
      </form>
    </Modal>
  );
}
