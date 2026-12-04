/* What a failed patient-preview read means (Astra R10). The engine answers 409 PRESENTATION_NOT_READY when the
   plan's own language is not ready: the patient receives the plan only in that language, so there is no view yet,
   and a retry cannot make one. A held sentence instead requires doctor resolution. Other failures remain unexplained and may be retried. */
export type PatientPreviewFailure = 'not_ready' | 'held' | 'error';

export function patientPreviewFailure(status: number, body: unknown): PatientPreviewFailure {
  const code = body && typeof body === 'object' ? (body as { code?: unknown }).code : undefined;
  const reason = body && typeof body === 'object' ? (body as { reason?: unknown }).reason : undefined;
  if (status === 409 && (code === 'PRESENTATION_TEXT_HELD' || reason === 'PRESENTATION_TEXT_HELD')) return 'held';
  return status === 409 && code === 'PRESENTATION_NOT_READY' ? 'not_ready' : 'error';
}
