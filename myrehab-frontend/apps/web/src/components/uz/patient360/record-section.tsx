'use client';
/**
 * One clinical domain of the record: what is recorded, shown first and plainly;
 * what is not, folded into one quiet line the doctor can open to add it.
 *
 * Every row says its own condition (the server states it for every field). A
 * recorded value carries no badge — the value is the statement; a doctor's
 * statement about an absent value (Not assessed, Not applicable, Unavailable,
 * Pending verification) is said in words with its reason. The edit action is
 * contextual: one quiet button per row, visible on hover and always reachable
 * by keyboard, never a row of buttons.
 */
import { ChevronDown, Pencil, Plus } from 'lucide-react';
import { useState } from 'react';

import { counted } from '@/lib/i18n/counted';
import { codeText, fill, useLanguage } from '@/lib/i18n';
import { formatDateTime } from '@/lib/i18n/datetime';
import { cn } from '@/lib/utils';
import { FIELD_KEY_PREFIX, STATE_KEY_PREFIX, isRecordedValue, statePresentsValue, type ContextEntry } from './field-state';
import { renderRecordValue } from './record-value';

type Props = {
  id: string;
  title: string;
  entries: ContextEntry[];
  readOnly: boolean;
  onEdit: (entry: ContextEntry) => void;
  /** Open the not-recorded group from the start (a domain with nothing recorded at all). */
  className?: string;
};

function Provenance({ entry }: { entry: ContextEntry }) {
  const { t, lang } = useLanguage();
  const parts: string[] = [];
  if (entry.source && entry.source !== 'none') parts.push(codeText(t, 'p360Source_', entry.source));
  if (entry.recorded_by_name) parts.push(fill(t('p360By', 'by {name}'), { name: entry.recorded_by_name }));
  if (entry.observed_at) parts.push(formatDateTime(lang, entry.observed_at));
  if (entry.version && entry.version > 1) parts.push(fill(t('p360Version', 'Version {n}'), { n: entry.version }));
  return parts.length ? <span className="text-paragraph-xs text-soft-foreground">{parts.join(' · ')}</span> : null;
}

function Row({ entry, readOnly, onEdit, editable = true }: { entry: ContextEntry; readOnly: boolean; onEdit: (entry: ContextEntry) => void; editable?: boolean }) {
  const { t } = useLanguage();
  const shows = statePresentsValue(entry.field_state);
  const value = shows ? renderRecordValue(entry.value, t) : null;
  const pending = entry.field_state === 'pending_verification';
  const empty = entry.field_state === 'not_recorded';
  const label = codeText(t, FIELD_KEY_PREFIX, entry.field);
  return (
    <div
      className="grid grid-cols-[minmax(9rem,14rem)_minmax(0,1fr)] items-start gap-x-6 gap-y-1 py-3.5 max-md:grid-cols-1"
      data-uz-field={entry.field}
      data-uz-state={entry.field_state}
    >
      <dt className="text-paragraph-sm text-muted-foreground">{label}</dt>
      <dd className="m-0 grid min-w-0 grid-cols-[minmax(0,1fr)_auto] items-start gap-x-4 gap-y-1 text-paragraph-sm text-foreground">
        <span className="grid min-w-0 gap-1">
        {value ? (
          <span className={cn('min-w-0 break-words', pending && 'text-muted-foreground')}>{value}</span>
        ) : (
          <span className="text-muted-foreground">{codeText(t, STATE_KEY_PREFIX, entry.field_state)}</span>
        )}
        {pending ? <span className="text-paragraph-xs font-medium text-warning-soft-foreground">{codeText(t, STATE_KEY_PREFIX, 'pending_verification')}</span> : null}
        {entry.reason ? <span className="text-paragraph-xs text-muted-foreground">{entry.reason}</span> : null}
        <Provenance entry={entry} />
        </span>
        {readOnly || !editable ? null : (
          <button
            aria-label={`${empty ? t('p360Add', 'Add') : t('p360Edit', 'Edit')}: ${label}`}
            className="inline-flex size-8 items-center justify-center rounded-md text-muted-foreground outline-none transition hover:bg-weak hover:text-foreground focus-visible:ring-2 focus-visible:ring-primary"
            onClick={() => onEdit(entry)}
            type="button"
          >
            {empty ? <Plus aria-hidden="true" className="size-4" /> : <Pencil aria-hidden="true" className="size-4" />}
          </button>
        )}
      </dd>
    </div>
  );
}

export function RecordSection({ id, title, entries, readOnly, onEdit, className }: Props) {
  const { t, lang } = useLanguage();
  const recorded = entries.filter((entry) => entry.field_state !== 'not_recorded');
  const missing = entries.filter((entry) => entry.field_state === 'not_recorded');
  const [open, setOpen] = useState(false);
  if (!entries.length) return null;
  return (
    <section aria-labelledby={`${id}-title`} className={cn('grid gap-1', className)} id={id}>
      <h3 className="text-label-md text-foreground" id={`${id}-title`}>
        {title}
      </h3>
      {recorded.length ? (
        <dl className="m-0 divide-y divide-line">
          {recorded.map((entry, index) => (
            <Row
              /* One edit action per field: when a clinician statement sits beside a recorded value, the
                 statement row carries it (two buttons with one name were ambiguous). */
              editable={!(isRecordedValue(entry) && recorded.some((row) => row.field === entry.field && row.version != null && !isRecordedValue(row)))}
              entry={entry}
              key={`${entry.field}-${index}`}
              onEdit={onEdit}
              readOnly={readOnly}
            />
          ))}
        </dl>
      ) : null}
      {missing.length ? (
        <div className={cn(recorded.length && 'border-t border-line')}>
          <button
            aria-controls={`${id}-missing`}
            aria-expanded={open}
            className="flex w-full items-center justify-between gap-3 py-3 text-start text-paragraph-sm text-muted-foreground outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-primary"
            onClick={() => setOpen((value) => !value)}
            type="button"
          >
            <span>{counted(t, lang, 'p360NotRecordedGroup', missing.length)}</span>
            <span className="inline-flex items-center gap-1 text-primary">
              {open ? t('p360HideFields', 'Hide') : t('p360ShowFields', 'Show')}
              <ChevronDown aria-hidden="true" className={cn('size-4 transition-transform', open && 'rotate-180')} />
            </span>
          </button>
          <dl className="m-0 divide-y divide-line" hidden={!open} id={`${id}-missing`}>
            {missing.map((entry, index) => (
              <Row entry={entry} key={`${entry.field}-${index}`} onEdit={onEdit} readOnly={readOnly} />
            ))}
          </dl>
        </div>
      ) : null}
    </section>
  );
}
