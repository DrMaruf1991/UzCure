/** The phases a doctor may move a patient to from the current one: one forward, one back. Only an active plan moves (the server refuses any other). */
export function phaseActions(current: number | null | undefined, total: number | null | undefined, status: string | null | undefined): { advanceTo: number | null; regressTo: number | null } {
  if (status !== 'active' || current == null || total == null) return { advanceTo: null, regressTo: null };
  return { advanceTo: current < total ? current + 1 : null, regressTo: current > 1 ? current - 1 : null };
}
