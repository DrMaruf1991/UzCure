/* Recorded job records, versioned. v1 is contracts C3/C4 of the
 * rehabilitation-generation program. Every record is parsed at import by the
 * same reader the app uses, so a record that stops parsing fails every spec
 * that imports this file. */
import type { Page, Route } from '@playwright/test';

import { readJobRecord, type JobRecord } from '../../../src/lib/job-contract';
import { CHART, ROSTER, SESSION } from '../rehab-generation';
import { API_GLOB, apiPath } from '../../support/local-api';
import approved from './v1/approved.json';
import assessRunning from './v1/assess-running.json';
import authorRunning from './v1/author-running.json';
import awaitingRestart from './v1/awaiting-restart.json';
import cancelled from './v1/cancelled.json';
import failedDataConsentMissing from './v1/failed-data-consent-missing.json';
import failedDataPolicyBlock from './v1/failed-data-policy-block.json';
import failedContractChanged from './v1/failed-technical-contract-changed.json';
import failedRetryable from './v1/failed-technical-retryable.json';
import needsClinicianInput from './v1/needs-clinician-input.json';
import queued from './v1/queued.json';
import repairRunning from './v1/repair-running.json';
import resumingAfterRestart from './v1/resuming-after-restart.json';
import retrieveEvidenceRunning from './v1/retrieve-evidence-running.json';
import succeeded from './v1/succeeded.json';
import verifyRunning from './v1/verify-running.json';
import waitingForCapacity from './v1/waiting-for-capacity.json';

export const PATIENT_ID = 42;

const RAW = {
  queued,
  'waiting-for-capacity': waitingForCapacity,
  'assess-running': assessRunning,
  'retrieve-evidence-running': retrieveEvidenceRunning,
  'author-running': authorRunning,
  'verify-running': verifyRunning,
  'repair-running': repairRunning,
  'awaiting-restart': awaitingRestart,
  'resuming-after-restart': resumingAfterRestart,
  succeeded,
  approved,
  'needs-clinician-input': needsClinicianInput,
  'failed-technical-retryable': failedRetryable,
  'failed-technical-contract-changed': failedContractChanged,
  // A `data`-class stop: outcome_kind "technical", retryable false (C3
  // generation_episode.public_failure), and still read as the block it is.
  'failed-data-policy-block': failedDataPolicyBlock,
  'failed-data-consent-missing': failedDataConsentMissing,
  cancelled,
} as const;

export type JobRecordName = keyof typeof RAW;

function parse(name: string, body: { job_id: string }): JobRecord {
  const job = readJobRecord(body, body.job_id);
  if (!job) throw new Error(`job-records/v1/${name}.json does not parse as a JobRecord`);
  return job;
}

export const JOB_RECORDS_V1 = Object.fromEntries(
  Object.entries(RAW).map(([name, body]) => [name, parse(name, body)]),
) as Record<JobRecordName, JobRecord>;

/** A deep copy the test may mutate between polls. */
export function jobRecord(name: JobRecordName, overrides: Partial<JobRecord> = {}): JobRecord {
  return { ...structuredClone(JOB_RECORDS_V1[name]), ...overrides };
}

/** Answers one request first; return true when it did. */
export type ExtraRoute = (route: Route, path: string, method: string) => Promise<boolean>;

/**
 * Serve one job record by path, with the session, roster and chart the three
 * screens read, and a stored clinic slug so every GET carries X-Clinic-Slug as
 * it does in production. The record is serialised at every request, so a test
 * mutates it between polls. Anything unanswered is a 404, never the network.
 */
export async function serveJobRecord(page: Page, job: JobRecord, extra?: ExtraRoute, lang = 'en'): Promise<void> {
  await page.addInitScript((value) => {
    try {
      localStorage.setItem('myrehab_lang', value);
      localStorage.setItem('uzcure.currentClinicSlug', 'qa');
    } catch {
      /* storage unavailable; the defaults apply */
    }
  }, lang);
  await page.route(API_GLOB, async (route) => {
    const path = apiPath(route.request().url());
    const method = route.request().method();
    if (extra && (await extra(route, path, method))) return;
    const json = (body: unknown, status = 200) =>
      route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
    if (path === '/auth/session-context') return json(SESSION);
    if (path === '/doctor-patient/my') return json(ROSTER);
    if (path.startsWith(`/doctor-patient/patient/${PATIENT_ID}/chart`)) return json(CHART);
    if (path === '/plans/jobs' && method === 'GET') return json({ items: [], total: 0, limit: 24, has_next: false, next_cursor: null });
    if (path === `/plans/jobs/${job.job_id}` && method === 'GET') return json(job);
    return json({}, 404);
  });
}
