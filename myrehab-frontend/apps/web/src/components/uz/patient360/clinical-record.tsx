'use client';
/**
 * The clinical record band of Patient 360.
 *
 * Every field code in the chart's vocabulary is shown, whether or not anything
 * was recorded against it, because the absence of a field is itself clinical
 * information and the old screen destroyed it twice over: the server dropped
 * unrecorded fields, and the client never read the two arrays that carried the
 * survivors. Thirty-seven clinical concepts — diagnosis, ICD-10, comorbidities,
 * absolute and relative contraindications, red flags, safety thresholds,
 * allergies, current investigations, Barthel index, Rankin, Ashworth, walking
 * distance and aid, transfer level, balance times, bladder status, caregiver
 * support — reached the browser and were never rendered at all.
 *
 * Each row states its own condition, from the closed vocabulary the server
 * sends. Nothing here infers one: a row with no value does not become "none",
 * and an unrecognised state does not become a fact.
 */

import { Absent, Badge, Panel, PanelHeader } from '@/components/uz/primitives';
import { codeText, useLanguage } from '@/lib/i18n';
import { formatDateTime } from '@/lib/i18n/datetime';
import {
  FIELD_KEY_PREFIX,
  STATE_KEY_PREFIX,
  type ContextEntry,
  type FieldState,
  statePresentsValue,
} from './field-state';

/**
 * How a value is worth reading depends on its shape, and the shapes here are
 * the ones the backend actually sends: scalars, string lists, and the small
 * records used for allergies, investigations and caregiver support.
 *
 * This renders structure, never meaning. It does not decide that an empty
 * object means "none" — a value only reaches here when the server has already
 * said it is present.
 */
/* A key no dictionary carries is named generically in the reader's language;
   a code is never turned into English words (translation root, 2026-10-11). */

/**
 * A closed vocabulary is translated; free clinical text is left exactly as
 * recorded.
 *
 * `t(key, fallback)` returns the fallback when no entry exists, so `DRUG`
 * becomes the reader's word for it while `Penicillin` -- an allergen a
 * clinician typed -- passes through unchanged. codeText() is deliberately NOT
 * used here: it answers a missing key with "Unrecognised value (X)", which is
 * right for a state or a field code and wrong for a drug name.
 */
function renderScalar(value: string, t: (key: string, fallback: string) => string): string {
  return t(`p360Value_${value.toLowerCase()}`, value);
}

function renderValue(
  value: unknown,
  lang: string,
  t: (key: string, fallback: string) => string
): React.ReactNode {
  if (value === null || value === undefined) return null;
  // These were printed as the literal words `true` and `false`, in every language.
  if (typeof value === 'boolean') return value ? t('p360Yes', 'Yes') : t('p360No', 'No');
  if (typeof value === 'number') return String(value);
  if (typeof value === 'string') return renderScalar(value, t);

  if (Array.isArray(value)) {
    return (
      <ul className="m-0 list-disc space-y-0.5 ps-4">
        {value.map((item, index) => (
          <li key={index}>{renderValue(item, lang, t)}</li>
        ))}
      </ul>
    );
  }

  if (typeof value === 'object') {
    const entries = Object.entries(value as Record<string, unknown>).filter(
      // A key the record simply does not carry is not a claim about the
      // patient, so it is not printed as one.
      ([, v]) => v !== null && v !== undefined && v !== ''
    );
    if (!entries.length) return null;
    return (
      <dl className="m-0 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-0.5">
        {entries.map(([key, v]) => (
          <div className="contents" key={key}>
            <dt className="text-muted-foreground">{t(`p360Field_${key}`, "") || t("planFieldOther", "Other detail")}</dt>
            <dd className="m-0 min-w-0 break-words">{renderValue(v, lang, t)}</dd>
          </div>
        ))}
      </dl>
    );
  }
  return String(value);
}

const STATE_TONE: Record<FieldState, 'neutral' | 'warning' | 'success'> = {
  present: 'success',
  stale: 'warning',
  withheld: 'warning',
  pending_verification: 'warning',
  unknown: 'neutral',
  not_recorded: 'neutral',
  not_assessed: 'neutral',
  not_applicable: 'neutral',
  unavailable: 'neutral',
};

export type ClinicalRecordProps = {
  /** Section heading, already localized by the caller. */
  title: string;
  /** One sentence of context under the heading. */
  description: string;
  /** DOM id, so the section nav and assistive technology reach the same place. */
  id: string;
  entries: ContextEntry[];
  /** Copy for a section whose whole vocabulary is absent from the payload. */
  emptyLabel: string;
};

export function ClinicalRecord({
  title,
  description,
  id,
  entries,
  emptyLabel,
}: ClinicalRecordProps) {
  const { lang, t } = useLanguage();
  const titleId = `${id}-title`;

  return (
    <Panel aria-labelledby={titleId} id={id}>
      <PanelHeader description={description} title={<span id={titleId}>{title}</span>} />
      <div className="overflow-x-auto">
        <table className="uz-table">
          <thead>
            <tr>
              <th scope="col">{t('p360FieldColumn', 'Clinical field')}</th>
              <th scope="col">{t('p360ValueColumn', 'Recorded')}</th>
              <th scope="col">{t('p360StateColumn', 'State')}</th>
              <th scope="col">{t('p360SourceColumn', 'Source')}</th>
              <th scope="col">{t('p360ObservedColumn', 'Observed')}</th>
            </tr>
          </thead>
          <tbody>
            {entries.length === 0 ? (
              <tr>
                <td className="text-muted-foreground" colSpan={5}>
                  {emptyLabel}
                </td>
              </tr>
            ) : (
              entries.map((entry, index) => {
                const shows = statePresentsValue(entry.field_state);
                const rendered = shows ? renderValue(entry.value, lang, t) : null;
                const stateLabel = codeText(t, STATE_KEY_PREFIX, entry.field_state);
                return (
                  <tr
                    data-uz-field={entry.field}
                    data-uz-state={entry.field_state}
                    key={`${entry.field}-${index}`}
                  >
                    <td data-lead="true">
                      <span className="font-medium">
                        {codeText(t, FIELD_KEY_PREFIX, entry.field)}
                      </span>
                    </td>
                    <td>
                      {/* `rendered` can be null even when the state presents a
                          value — an object whose every key was empty. The row
                          still says what condition the field is in; it just has
                          nothing to print, and Absent voices that for a screen
                          reader instead of leaving a blank cell. */}
                      {rendered ?? <Absent label={stateLabel} />}
                    </td>
                    <td>
                      <Badge tone={STATE_TONE[entry.field_state]}>{stateLabel}</Badge>
                    </td>
                    <td>
                      {entry.source ? (
                        codeText(t, 'p360Source_', entry.source)
                      ) : (
                        <Absent label={t('p360SourceNotRecorded', 'No source recorded')} />
                      )}
                    </td>
                    <td className="whitespace-nowrap">
                      {entry.observed_at ? (
                        formatDateTime(lang, entry.observed_at)
                      ) : (
                        <Absent label={t('p360ObservedNotRecorded', 'No observation date recorded')} />
                      )}
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
