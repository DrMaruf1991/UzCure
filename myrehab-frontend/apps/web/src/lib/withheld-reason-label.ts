type Translate = (key: string, fallback?: string) => string;

const SECTIONS: Record<string, [string, string]> = {
  medication_schedule: ['planMedSchedule', 'Medication schedule'],
  safety_alerts: ['planTileAlerts', 'Safety alerts'],
  drug_interactions: ['planEyebrowInteractions', 'Interactions'],
  diet_plan: ['planEyebrowDiet', 'Nutrition'],
  reassessment: ['planOvReassess', 'Reassessment'],
  uncertainty: ['planUncertaintyTitle', 'Stated uncertainty'],
  omitted_sections: ['planOmittedTitle', 'Not covered by this plan'],
};

const PHASE_FIELDS: Record<string, [string, string]> = {
  entry_criteria: ['planPhaseEntry', 'Entry criteria'],
  progression_criteria: ['planPhaseProgress', 'Progression criteria'],
  regression_criteria: ['planPhaseRegress', 'Step back or hold if'],
  goal: ['planPhaseGoal', 'Goal'],
  phase_name: ['planFindingAtName', 'Phase name'],
  duration: ['planFindingAtDuration', 'Duration'],
  duration_days: ['planFindingAtDuration', 'Duration'],
};

const FIELDS: Record<string, [string, string]> = {
  ...SECTIONS, ...PHASE_FIELDS,
  plan_metadata: ['planEyebrowOverview', 'Overview'], phases: ['planTilePhases', 'Phases'],
  exercises: ['planTileExercises', 'Exercises'], name: ['adminColName', 'Name'],
  patient_name: ['planPatient', 'Patient name or ID'], patient_id: ['planPatient', 'Patient name or ID'],
  diagnosis_short: ['planDiagnosis', 'Diagnosis'], start_date: ['planStartDate', 'Start date'],
  total_duration_days: ['planHistoricalTotalDuration', 'Total plan duration'], total_duration_weeks: ['planHistoricalTotalDuration', 'Total plan duration'],
  post_discharge_note: ['planPostDischarge', 'Starting after discharge'],
  medication: ['planMedName', 'Medication'], dose: ['planMedDose', 'Dose'], dose_times: ['planMedTimes', 'Dose times'],
  instructions: ['planMedInstructions', 'Instructions'], notes: ['planExNotes', 'Notes'], frequency: ['planColFrequency', 'Frequency'],
  time: ['planMedWhen', 'Time of day'], evidence_pmids: ['planExEvidence', 'Evidence'],
  reason: ['reason', 'Reason'], detail: ['planAddAlertDetail', 'Detail'], alert: ['planAddAlertTitle', 'Alert title'],
  title: ['reqColTitle', 'Title'], description: ['planExDetails', 'Details'], source: ['planInteractionSource', 'Source'],
  tailored_for: ['planEvidenceTailoredFor', 'Individualized for'], recommended_foods: ['planFoodsRec', 'Recommended foods'],
  foods_to_avoid: ['planFoodsAvoid', 'Foods to avoid'], supplements: ['planDietSupplements', 'Supplements'],
  additional_recommendations: ['planDietMore', 'Additional recommendations'], section: ['planEvidenceFieldSection', 'Section'],
  sets: ['planDoseSetsLabel', 'Sets'], reps: ['planDoseRepsLabel', 'Reps'], duration_minutes: ['planDoseMinutesLabel', 'Minutes'],
  hold_seconds: ['planDoseHoldLabel', 'Hold (s)'], rest_seconds: ['planDoseRestLabel', 'Rest (s)'], days_per_week: ['planDoseDaysLabel', 'Days a week'],
  stop_if_pain_exceeds: ['planDosePainLabel', 'Stop if pain exceeds (0-10)'], intensity: ['planChipIntensity', 'Intensity'],
  laterality: ['planExLaterality', 'Side'], assistance_level: ['planExAssistance', 'Assistance'], weight_bearing: ['planExWeightBear', 'Weight bearing'],
  monitoring: ['planChipMonitor', 'Monitor'], progression: ['planChipProgression', 'Progress when'], regression: ['planChipRegression', 'Ease off when'],
  unit: ['chartUnit', 'Unit'],
  claim_provenance: ['planSecClaims', 'Evidence behind each clinical statement'], findings: ['planVerificationFindings', 'Verification findings on this plan'],
  untranslated_terms: ['planOriginalTermsLabel', 'Terms kept in their original form'],
  contraindications: ['planContra', 'Contraindications'], precautions: ['planChipPrecaution', 'Precautions'],
  severity: ['planColSeverity', 'Severity'], output_language: ['langLabel', 'Language'],
  decision: ['mdtDecisionSummaryLabel', 'Decision'], actions: ['umColActions', 'Actions'], state: ['planFittState', 'State'],
  video_url: ['planAddExVideo', 'Video link'], has_video: ['planColVideo', 'Video'],
};

const WITHHELD = /^Withheld after verification: ([a-z_][a-z_0-9]*(?:(?:\.[a-z_0-9]+)|(?:\[\d+\]))*)$/;

/** Only recognized complete server templates are projected. Indices belong to
 * the authored draft: never resolve a removed item against the delivered plan. */
export function withheldReasonLabel(reason: string, t: Translate): string | null {
  const match = WITHHELD.exec(reason);
  if (!match) return null;
  return t('planWithheldOriginalDraft', '{item} was withheld after verification (original draft).').replace('{item}', planPathLabel(match[1], t));
}

/** A withholding recorded against one of `fields` (the fields the plan no
 * longer has, lib/retired-plan-fields): the record stays in the job, and the
 * plan screen names no place that does not exist. The list is passed in, so
 * this module stays free of imports (node scripts load it directly). */
export function withheldFromField(reason: string, fields: readonly string[]): boolean {
  const match = WITHHELD.exec(reason);
  return Boolean(match && fields.includes(match[1].split(/[.[]/, 1)[0]));
}

/** Readable technical locations, preserving unknown extensions without clinical inference. */
export function planPathLabel(path: string, t: Translate): string {
  const parts = path.replace(/\[(\d+)\]/g, '.$1').split('.');
  const labels: string[] = [];
  for (let index = 0; index < parts.length; index++) {
    const field = parts[index];
    const next = parts[index + 1];
    if ((field === 'phases' || field === 'exercises') && /^\d+$/.test(next ?? '')) {
      const label = field === 'phases' ? t('planPhaseN', 'Phase {n}') : t('planFindingAtExercise', 'Exercise {n}');
      labels.push(label.replace('{n}', String(Number(next) + 1))); index++;
    } else if (/^\d+$/.test(field)) labels.push(String(Number(field) + 1));
    else {
      const pair = Object.hasOwn(FIELDS, field) ? FIELDS[field] : null;
      // A field added later is still a place, named generically in the reader's
      // language: its code is never turned into English words.
      labels.push(pair ? t(pair[0], pair[1]) : t('planFieldOther', 'Other detail'));
    }
  }
  return labels.join(' · ');
}
