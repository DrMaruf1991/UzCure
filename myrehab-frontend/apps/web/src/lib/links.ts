/**
 * Internal workspace links, defined once.
 *
 * The patient chart URL was being written by hand in more than one component,
 * and had already diverged: the doctor queue linked `?patient=` while the rest
 * of the codebase (and the route-semantics gate) expects `?patient_id=`. A chart
 * opened from the queue would therefore arrive without the id the page reads.
 * One helper removes the whole class of that mistake.
 */
export function patientChartHref(patientId: number | string): string {
  return `/dashboard/patient-chart?patient_id=${encodeURIComponent(String(patientId))}`;
}
