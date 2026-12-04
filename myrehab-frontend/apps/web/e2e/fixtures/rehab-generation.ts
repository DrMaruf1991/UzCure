/* Real-shaped payloads for the three rehabilitation-generation screens.
 *
 * Every object here is the shape the API actually returns — GET
 * /doctor-patient/my, GET /doctor-patient/patient/{id}/chart, GET /plans/jobs,
 * GET /plans/jobs/{id} (api/schemas.py JobStatusResponse, entities.py
 * GeneratedPlan.to_api_dict) — with the fields the three-layer pipeline writes
 * (`phases`, `__meta.safety.media_bindings`, `escalation_reasons`). They drive
 * the visual-regression and accessibility run; nothing in them is invented UI
 * state, and the screens read them exactly as they read production.
 */
import type { Page } from '@playwright/test';

import { asServed } from '../support/server-phases';

export const API_GLOB = '**/api/**';
export const PATIENT_ID = 42;
export const PLAN_JOB = 'rgvisualplan0001';
export const RUN_JOB = 'rgvisualrun00001';

export function apiPath(url: string): string {
  return new URL(url).pathname.replace(/^\/api/, '');
}

export const SESSION = {
  role: 'doctor',
  user_id: 1,
  display_name: 'Dr Preview',
  current_clinic_slug: 'qa',
  workspace_read_only: false,
  /* REQUIRED by the backend (api/schemas/responses.py
     AuthSessionContextResponse.csrf_token: str), and read: session.tsx stores
     it for the tab, and apiFetch refreshes an expired access token only when a
     tab token exists (lib/api.ts refreshSession, since 73801347). Without it
     every session built on this fixture could never refresh, which is why
     poll-network "an expired access token is refreshed once" failed on
     95445d5d and on the merged tree with 2 reads and "Sign in to continue.". */
  csrf_token: 'fixture-session-csrf-token',
};

export const ROSTER = [
  { patient_id: PATIENT_ID, name: 'Dilshod Karimov', diagnosis: 'Post-stroke gait rehabilitation' },
  { patient_id: 43, name: 'Malika Saidova', diagnosis: 'Total knee replacement recovery' },
];

export const CHART = {
  patient_id: PATIENT_ID,
  medications: [
    { drug_name: 'Amlodipine', dose: '5 mg', frequency: 'once daily', indication: 'Hypertension', is_active: true },
    { drug_name: 'Aspirin', dose: '75 mg', frequency: 'once daily', indication: 'Secondary prevention', is_active: true },
    { drug_name: 'Atorvastatin', dose: '40 mg', frequency: 'at night', indication: 'Secondary prevention', is_active: true },
  ],
  recent_symptoms: [
    { log_date: '2026-09-03', pain_score: 3, pain_location: 'right shoulder', fatigue_level: 'moderate', has_swelling: false },
  ],
  alerts: [],
  executions: [],
};

export const LONG_CASE = [
  '64-year-old man, right middle cerebral artery ischaemic stroke 21 days ago, thrombolysed within the window.',
  'Left hemiparesis: shoulder abduction 2/5, elbow flexion 3/5, hip flexion 3/5, knee extension 4/5, ankle dorsiflexion 2/5.',
  'Walks 20 m with a frame and standby assistance; Berg Balance 31/56; one near-fall on the ward on day 12 without injury.',
  'Hypertension on amlodipine 5 mg, type 2 diabetes on metformin 1000 mg twice daily, HbA1c 7.9 %, no retinopathy documented.',
  'Left shoulder pain 3/10 at rest, 6/10 on passive abduction beyond 90 degrees; no subluxation on examination.',
  'Mild expressive dysphasia, comprehension intact, follows two-step commands; mood low, PHQ-9 11, no suicidal ideation.',
  'Lives with spouse in a second-floor flat, 14 steps, no lift; spouse retired and able to supervise exercises daily.',
  'Goals stated by the patient: walk to the local mosque (400 m) without a frame within three months and climb the home stairs.',
  'No contraindication to exercise from cardiology review on day 15; resting blood pressure 138/84, heart rate 72 regular.',
]
  .join(' ')
  .repeat(1);

export const PLAN_RESULT = {
  plan_metadata: {
    patient_name: 'Dilshod Karimov',
    patient_id: String(PATIENT_ID),
    diagnosis_short: 'Post-stroke left hemiparesis, subacute phase',
    start_date: '2026-09-08',
    total_duration_weeks: 8,
    total_duration_days: 56,
    post_discharge_note: 'Begin the home programme after the ward physiotherapist confirms safe transfers.',
    reward_day: 'Sunday: a lighter day with walking only',
  },
  verdict: 'proceed',
  decision: 'proceed',
  is_actionable: true,
  requires_doctor_review: true,
  abstention_reason: '',
  phases: [
    {
      phase_number: 1,
      phase_name: 'Standing balance and safe transfers',
      duration: 'Weeks 1-3',
      goal: 'Stand for two minutes unsupported and transfer bed to chair without help',
      entry_criteria: 'Sits unsupported for five minutes; blood pressure below 160/100 before exercise',
      progression_criteria: 'Berg Balance above 36 and no near-fall for one week',
      regression_criteria: 'A fall, or resting systolic blood pressure above 170 mmHg',
      exercises: [
        {
          name: 'Sit-to-stand from a raised chair',
          dose_applicability: {
            sets: { state: 'stated' }, reps: { state: 'stated' }, rest_seconds: { state: 'stated' }, days_per_week: { state: 'stated' },
            stop_if_pain_exceeds: { state: 'stated' }, intensity: { state: 'stated' }, progression: { state: 'stated' }, regression: { state: 'stated' },
            hold_seconds: { state: 'not_applicable', reason: 'repetition_based' }, duration_minutes: { state: 'not_applicable', reason: 'repetition_based' },
          },
          sets: 3,
          reps: 8,
          rest_seconds: 60,
          frequency: 'Twice daily',
          days_per_week: 6,
          intensity: 'Light to moderate effort',
          laterality: 'bilateral',
          weight_bearing: 'WBAT',
          instructions: 'Feet shoulder-width apart, lean the nose over the toes, push through both legs and stand tall; sit down slowly over three seconds.',
          stop_if_pain_exceeds: 4,
          monitoring: 'Dizziness on standing; rest and re-check blood pressure if it occurs',
          progression: 'Lower the chair by one cushion when eight repetitions are easy',
          regression: 'Use arm support if the knee gives way',
          precautions: 'Supervised until the first week is completed without a near-fall',
          contraindications: '',
          origin: 'registry',
          evidence_source: 'AHA/ASA stroke rehabilitation guideline 2016',
          evidence_level: 'A',
          has_video: true,
          video_url: 'https://media.example.invalid/sit-to-stand.mp4',
          media_state: 'available',
        },
        {
          name: 'Weight shift in standing at the kitchen counter',
          sets: 2,
          hold_seconds: 10,
          reps: 10,
          frequency: 'Daily',
          days_per_week: 7,
          intensity: 'Light',
          laterality: 'left',
          instructions: 'Hands resting on the counter, shift weight onto the left leg and hold; keep the hip over the foot.',
          stop_if_pain_exceeds: 3,
          monitoring: 'Left knee hyperextension',
          progression: 'Lift the fingertips off the counter for the hold',
          regression: 'Return to both hands on the counter',
          precautions: '',
          contraindications: '',
          origin: 'registry',
          evidence_source: 'Cochrane 2016 balance training after stroke',
          evidence_level: 'B',
          has_video: false,
          video_url: '',
          media_state: 'not_required',
        },
        {
          name: 'Seated ankle dorsiflexion with a resistance band',
          dose_applicability: {
            sets: { state: 'stated' }, reps: { state: 'stated' }, stop_if_pain_exceeds: { state: 'stated' }, intensity: { state: 'stated' },
            progression: { state: 'stated' }, regression: { state: 'stated' },
            rest_seconds: { state: 'missing' },
            days_per_week: { state: 'inherited', value: 7, source: 'frequency_label' },
            hold_seconds: { state: 'not_applicable', reason: 'repetition_based' }, duration_minutes: { state: 'not_applicable', reason: 'repetition_based' },
          },
          sets: 3,
          reps: 12,
          frequency: 'Daily',
          days_per_week: 7,
          intensity: 'Light band',
          laterality: 'left',
          instructions: 'Band around the forefoot anchored to the chair leg; pull the toes up towards the shin and lower slowly.',
          stop_if_pain_exceeds: 3,
          monitoring: 'Calf cramp',
          progression: 'Medium band when twelve repetitions are easy for two sessions',
          regression: 'Perform without the band',
          precautions: 'Loosen the band if the foot goes pale or numb',
          contraindications: '',
          origin: 'ai_suggested',
          evidence_source: '',
          evidence_level: '',
          has_video: false,
          video_url: '',
          media_state: 'unavailable',
        },
      ],
    },
    {
      phase_number: 2,
      phase_name: 'Gait re-education and stairs',
      duration: 'Weeks 4-6',
      goal: 'Walk 100 m indoors with a stick and climb six steps with the rail',
      entry_criteria: 'Two minutes standing unsupported; transfers independent',
      progression_criteria: 'Ten-metre walk under 20 s with a stick',
      regression_criteria: 'Knee buckling on the left more than once in a session',
      exercises: [
        {
          name: 'Step-ups onto a 10 cm block',
          sets: 3,
          reps: 8,
          frequency: 'Daily',
          days_per_week: 6,
          intensity: 'Moderate',
          laterality: 'left',
          instructions: 'Lead with the left leg, place the whole foot on the block, straighten the knee fully before stepping down.',
          stop_if_pain_exceeds: 4,
          monitoring: 'Heart rate above 120 or breathlessness that stops speech',
          progression: '15 cm block',
          regression: '5 cm block or hand support',
          precautions: 'Rail or spouse within reach',
          contraindications: 'Do not perform if resting blood pressure is above 160/100 or after a fall in the last 24 hours',
          origin: 'registry',
          evidence_source: 'AHA/ASA stroke rehabilitation guideline 2016',
          evidence_level: 'A',
          has_video: true,
          video_url: 'https://media.example.invalid/step-up.mp4',
          media_state: 'available',
        },
      ],
    },
    {
      phase_number: 3,
      phase_name: 'Community walking and endurance',
      duration: 'Weeks 7-8',
      goal: 'Walk 400 m outdoors with a stick and rest breaks',
      entry_criteria: '100 m indoors with a stick and no near-fall for two weeks',
      progression_criteria: 'Six-minute walk distance above 200 m',
      regression_criteria: 'Two rest breaks needed within 100 m',
      exercises: [
        {
          name: 'Outdoor interval walking',
          duration_minutes: 20,
          frequency: 'Every other day',
          days_per_week: 4,
          intensity: 'Talk-test: able to speak in full sentences',
          laterality: 'bilateral',
          instructions: 'Walk three minutes, rest one minute seated, repeat five times; spouse alongside for the first week.',
          stop_if_pain_exceeds: 4,
          monitoring: 'Chest pain, new weakness or speech change: stop and call the clinic',
          progression: 'Four-minute intervals',
          regression: 'Two-minute intervals',
          precautions: 'Flat route, daylight, mobile phone carried',
          contraindications: '',
          origin: 'registry',
          evidence_source: 'Cochrane 2020 fitness training after stroke',
          evidence_level: 'A',
          has_video: false,
          video_url: '',
          media_state: 'not_required',
        },
      ],
    },
  ],
  medication_schedule: [
    { medication: 'Amlodipine', dose: '5 mg', route: 'oral', time: '08:00', dose_times: ['08:00'], instructions: 'Take before the morning session; check blood pressure 30 minutes later on exercise days.' },
    { medication: 'Metformin', dose: '1000 mg', route: 'oral', dose_times: ['08:00', '20:00'], instructions: 'With meals; carry glucose tablets during outdoor walking.' },
  ],
  drug_interactions: [
    { title: 'Amlodipine + exertion', severity: 'Caution', description: 'Vasodilation with exercise can cause dizziness on standing; rise slowly after floor or seated exercises.', source: 'deterministic' },
  ],
  diet_plan: { additional_recommendations: ['Protein 1.2 g/kg/day to support muscle recovery', 'Salt below 5 g/day for blood-pressure control'] },
  safety_alerts: [
    { finding_id: 'a1b2c3d4e5f6', alert: 'Documented near-fall on day 12', detail: 'Standing exercises are supervised for the first week; no single-leg work until Berg above 36.' },
  ],
  __meta: {
    safety: {
      pipeline: 'three-layer',
      clamps: [{ exercise_id: 'OCC_DRESSING_008', changes: ['duration 10->15'] }],
      media_bindings: [
        { claim_path: 'phases.0.exercises.0', registry_id: 'STS-001', media_state: 'BOUND', reason: 'catalog demonstration' },
        { claim_path: 'phases.0.exercises.1', registry_id: 'WS-004', media_state: 'NOT_REQUIRED', reason: 'no movement to demonstrate beyond the instruction' },
        { claim_path: 'phases.0.exercises.2', registry_id: null, media_state: 'DOCTOR_MAY_ADD', reason: 'a demonstration would help and the catalog has none' },
        { claim_path: 'phases.1.exercises.0', registry_id: 'STEP-002', media_state: 'BOUND', reason: 'catalog demonstration' },
        { claim_path: 'phases.2.exercises.0', registry_id: 'WALK-010', media_state: 'NOT_REQUIRED', reason: 'walking needs no demonstration' },
      ],
    },
  },
};

export function planJob(overrides: Record<string, unknown> = {}) {
  return {
    job_id: PLAN_JOB,
    status: 'succeeded',
    progress_step: 'done',
    patient_id: PATIENT_ID,
    verdict: 'proceed',
    is_actionable: true,
    escalation_level: 'escalated',
    escalation_reasons: [{ code: 'invented_without_video', count: 1 }, { code: 'clinical_gaps_disclosed', count: 2 }],
    liveness: 'terminal',
    edit_count: 0,
    output_language: 'en',
    phases: [
      { id: 'assess_patient_context', index: 0, label_key: 'generation.phase.assess_patient_context', label_default: 'assess patient context', state: 'done', physical_calls: 1 },
      { id: 'author_grounded_rehabilitation_plan', index: 1, label_key: 'generation.phase.author_grounded_rehabilitation_plan', label_default: 'author grounded rehabilitation plan', state: 'done', physical_calls: 1 },
      { id: 'verify_complete_artifact', index: 2, label_key: 'generation.phase.verify_complete_artifact', label_default: 'verify complete artifact', state: 'done', physical_calls: 1 },
    ],
    result: structuredClone(PLAN_RESULT),
    created_at: '2026-09-05T09:00:00Z',
    started_at: '2026-09-05T09:00:01Z',
    completed_at: '2026-09-05T09:04:40Z',
    ...overrides,
  };
}

export function runningJob(step: string, overrides: Record<string, unknown> = {}) {
  return {
    job_id: RUN_JOB,
    status: 'running',
    progress_step: step,
    patient_id: PATIENT_ID,
    liveness: 'live',
    heartbeat_age_seconds: 2,
    attempt_count: 1,
    escalation_reasons: [],
    created_at: '2026-09-05T09:00:00Z',
    started_at: '2026-09-05T09:00:01Z',
    ...overrides,
  };
}

export function heldJob() {
  return {
    ...runningJob('verify_complete_artifact'),
    status: 'needs_clinician_input',
    liveness: 'terminal',
    verdict: 'insufficient_information',
    is_actionable: false,
    escalation_level: 'escalated',
    escalation_reasons: [{ code: 'acute_risk_unresolved' }],
    completed_at: '2026-09-05T09:00:39Z',
    result: {
      artifact_type: 'clinical_context_assessment',
      required_clinician_inputs: [
        'Acute signal reported: chest pain on exertion two days ago. Confirm it is assessed and managed before rehabilitation.',
        'Resolve the contradiction about the operated side and state the current value.',
      ],
      clinical_data_conflicts: ['Case text names the left knee; the referral names the right knee.'],
      uncertainty: [],
    },
  };
}

export function failedJob() {
  return {
    ...runningJob('author_grounded_rehabilitation_plan'),
    status: 'failed',
    liveness: 'terminal',
    error_code: 'CANDIDATE_HELD:llm_timeout',
    failure_class: null,
    error_message: null,
    completed_at: '2026-09-05T09:05:12Z',
  };
}

export async function mockRehabApi(
  page: Page,
  options: { job?: Record<string, unknown>; jobs?: Array<Record<string, unknown>>; onApprove?: (body: unknown) => void } = {},
) {
  const jobs = options.jobs ?? [
    { job_id: PLAN_JOB, patient_id: PATIENT_ID, status: 'succeeded', verdict: 'proceed', created_at: '2026-09-05T09:00:00Z' },
    { job_id: 'rgvisualheld0001', patient_id: PATIENT_ID, status: 'needs_clinician_input', created_at: '2026-09-04T14:10:00Z' },
    { job_id: 'rgvisualfail0001', patient_id: PATIENT_ID, status: 'failed', error_code: 'CANDIDATE_HELD:llm_timeout', created_at: '2026-09-03T08:30:00Z' },
  ];
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const method = route.request().method();
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context') return json(SESSION);
    if (path === '/doctor-patient/my') return json(ROSTER);
    if (path.startsWith(`/doctor-patient/patient/${PATIENT_ID}/chart`)) return json(CHART);
    if (path === '/plans/jobs' && method === 'GET') return json({ items: jobs });
    if (path === '/plans/jobs' && method === 'POST') return json({ job_id: RUN_JOB, status: 'queued' }, 202);
    if (path === `/plans/jobs/${PLAN_JOB}/approve-activate` && method === 'POST') {
      options.onApprove?.(route.request().postDataJSON());
      return json({ job_id: PLAN_JOB, plan_id: 91, patient_id: PATIENT_ID, status: 'delivered', version_number: 1, reviewed_edit_count: 0, activated_edit_count: 0, approved_at: '2026-09-05T10:00:00Z', delivered_at: '2026-09-05T10:00:01Z', visibility_max_phase: 1, output_language: 'en', replayed: false }, 201);
    }
    if (path === `/plans/jobs/${PLAN_JOB}/edit` && method === 'POST') return json({ job_id: PLAN_JOB, edit_count: 1, status: 'succeeded' });
    if (/^\/plans\/jobs\/[a-z0-9]+$/.test(path) && method === 'GET') {
      /* The server computes `phases` on every read (phases_for); a record
         without them is served with the ones it would carry. */
      if (options.job) return json(asServed(options.job));
      if (path.endsWith(PLAN_JOB)) return json(asServed(planJob()));
      return json(asServed(heldJob()));
    }
    return route.fulfill({ status: 404, body: '{}' });
  });
}
