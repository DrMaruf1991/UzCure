/** Rejecting a plan needs a clinical reason; approving does not. */
export function decisionRefusal(kind: 'approve' | 'reject', reason: string): 'reasonRequired' | null {
  return kind === 'reject' && reason.trim() === '' ? 'reasonRequired' : null;
}
