import { useLanguage } from '@/lib/i18n';
import type { RegistrySafetyRecording } from '@/lib/registry-safety-recording';

/** Registry coverage is separate from the doctor's clinical prescription.
 *  `compact`: one line under a list that already carries the title. */
export function RegistrySafetyRecord({ recording, compact = false }: { recording?: RegistrySafetyRecording; compact?: boolean }) {
  const { t } = useLanguage();
  if (!recording?.fields.length) return null;
  const label = (field: string) => t(field === 'contraindications' ? 'planContra' : 'planChipPrecaution');
  if (compact) {
    return <span className="text-paragraph-sm text-warning-soft-foreground" data-registry-safety-record="">
      {recording.fields.map((field, index) => <span data-recording-state="not_recorded" data-registry-safety-field={field} key={field}>{index ? ', ' : ''}{label(field)}</span>)}
      {': '}{t('planRegistryNotRecorded')}
    </span>;
  }
  return <div className="grid gap-1 rounded-[10px] border border-line bg-surface-1 px-3 py-2" data-registry-safety-record="">
    <p className="m-0 text-label-xs text-muted-foreground">{t('planRegistryRecordingTitle')}</p>
    <dl className="m-0 grid gap-1 text-paragraph-sm">
      {recording.fields.map(field => <div className="flex flex-wrap gap-x-1.5" data-registry-safety-field={field} data-recording-state="not_recorded" key={field}>
        <dt className="text-muted-foreground">{label(field)}:</dt>
        <dd className="m-0 text-foreground">{t('planRegistryNotRecorded')}</dd>
      </div>)}
    </dl>
  </div>;
}
