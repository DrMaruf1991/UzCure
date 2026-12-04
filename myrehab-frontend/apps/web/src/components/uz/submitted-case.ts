import { CASE_RECOVERY_BACKUP_KEY } from '@/lib/clinical-drafts';

export type SubmittedCase = {
  job_id: string;
  patient_id: number;
  case_history_text: string;
  patient_gender: 'male' | 'female' | null;
  output_language: 'en' | 'ru' | 'uz' | 'uz-cyrl';
  attachments_require_review: boolean;
};

export function readSubmittedCase(value: unknown, job: string, patient: number): SubmittedCase | null {
  if (!value || typeof value !== 'object') return null;
  const row = value as Record<string, unknown>;
  if (row.job_id !== job || row.patient_id !== patient || typeof row.case_history_text !== 'string' || !row.case_history_text.trim()) return null;
  if (row.patient_gender !== null && row.patient_gender !== 'male' && row.patient_gender !== 'female') return null;
  if (!['en', 'ru', 'uz', 'uz-cyrl'].includes(String(row.output_language)) || typeof row.attachments_require_review !== 'boolean') return null;
  return row as SubmittedCase;
}

export type RecoverySnapshot = { scope: string; patient: number | null; job: string; editVersion: number; occupied: boolean };
export function recoveryDisposition(start: RecoverySnapshot, current: RecoverySnapshot): 'stale' | 'offer' | 'restore' {
  if (start.scope !== current.scope || start.patient !== current.patient || start.job !== current.job) return 'stale';
  return current.occupied || start.editVersion !== current.editVersion ? 'offer' : 'restore';
}

type DraftBackup = { patientId: number; history: string; gender: string; language: string };
const BACKUP_KEY = CASE_RECOVERY_BACKUP_KEY;
export function saveRecoveryBackup(scope: string, job: string, draft: DraftBackup): boolean {
  try { window.sessionStorage.setItem(BACKUP_KEY, JSON.stringify({ scope, job, draft })); return true; }
  catch { return false; }
}
export function readRecoveryBackup(scope: string, job: string, patient: number): DraftBackup | null {
  try {
    const row = JSON.parse(window.sessionStorage.getItem(BACKUP_KEY) || 'null');
    const draft = row?.draft;
    return row?.scope === scope && row.job === job && draft?.patientId === patient &&
      ['history', 'gender', 'language'].every(key => typeof draft[key] === 'string') ? draft : null;
  } catch { return null; }
}
