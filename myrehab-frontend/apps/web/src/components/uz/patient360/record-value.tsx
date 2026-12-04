'use client';
/**
 * How a recorded chart value is shown: structure, never meaning.
 *
 * The shapes are the ones the server sends: scalars, string lists, small records
 * (allergies, investigations, caregiver support) and the clinician's free text
 * (`{ text }`). A closed vocabulary is translated through `p360Value_*`; free
 * clinical text is left exactly as recorded.
 */
import type { ReactNode } from 'react';

type Translate = (key: string, fallback: string) => string;

function scalar(value: string, t: Translate): string {
  return t(`p360Value_${value.toLowerCase()}`, value);
}

export function renderRecordValue(value: unknown, t: Translate): ReactNode {
  if (value === null || value === undefined) return null;
  if (typeof value === 'boolean') return value ? t('p360Yes', 'Yes') : t('p360No', 'No');
  if (typeof value === 'number') return String(value);
  if (typeof value === 'string') return scalar(value, t);
  if (Array.isArray(value)) {
    if (!value.length) return null;
    return (
      <ul className="m-0 grid list-disc gap-0.5 ps-4">
        {value.map((item, index) => (
          <li key={index}>{renderRecordValue(item, t)}</li>
        ))}
      </ul>
    );
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>).filter(([, v]) => v !== null && v !== undefined && v !== '');
    if (!entries.length) return null;
    // The clinician's own text: shown as the paragraph they wrote.
    if (entries.length === 1 && entries[0][0] === 'text' && typeof entries[0][1] === 'string') {
      return <span className="whitespace-pre-line">{entries[0][1] as string}</span>;
    }
    return (
      <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5">
        {entries.map(([key, v]) => (
          <div className="contents" key={key}>
            <dt className="text-muted-foreground">{t(`p360Field_${key}`, '') || t('planFieldOther', 'Other detail')}</dt>
            <dd className="m-0 min-w-0 break-words">{renderRecordValue(v, t)}</dd>
          </div>
        ))}
      </dl>
    );
  }
  return String(value);
}

/** The editable text of a value: the clinician's own text, or the readable form of a structured record. */
export function valueAsText(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'string') return value;
  if (typeof value === 'number' || typeof value === 'boolean') return String(value);
  if (typeof value === 'object' && !Array.isArray(value)) {
    const row = value as Record<string, unknown>;
    if (typeof row.text === 'string' && Object.keys(row).length === 1) return row.text;
  }
  return JSON.stringify(value, null, 2);
}
