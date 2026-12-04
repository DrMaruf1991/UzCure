/** One explicit Generate intent survives lost replies and same-tab refresh. */
import { GENERATION_INTENT_KEY } from '@/lib/clinical-drafts';

const LEGACY_STORAGE_KEY = GENERATION_INTENT_KEY;
const STORAGE_PREFIX = `${LEGACY_STORAGE_KEY}:`;
type Intent = { scope: string; fingerprint: string; key: string };
const memory = new Map<string, Intent>();

function matches(value: unknown, scope: string, fingerprint: string): value is Intent {
  if (!value || typeof value !== 'object') return false;
  const prior = value as Partial<Intent>;
  return prior.scope === scope && prior.fingerprint === fingerprint
    && typeof prior.key === 'string' && /^[a-zA-Z0-9-]{8,128}$/.test(prior.key);
}

export async function generationIntentKey(payload: Record<string, unknown>, scope: string): Promise<string> {
  const canonical = JSON.stringify(Object.fromEntries(Object.keys(payload).sort().map(key => [key, payload[key]])));
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(canonical));
  const fingerprint = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('');
  const storageKey = `${STORAGE_PREFIX}${encodeURIComponent(scope)}:${fingerprint}`;
  let prior: unknown = memory.get(storageKey);
  try {
    const raw = sessionStorage.getItem(storageKey);
    if (raw) prior = JSON.parse(raw);
    if (!matches(prior, scope, fingerprint)) {
      const legacy = sessionStorage.getItem(LEGACY_STORAGE_KEY);
      const old: unknown = legacy ? JSON.parse(legacy) : null;
      if (matches(old, scope, fingerprint)) prior = old;
    }
  } catch { /* Same-mount memory and server in-flight dedupe remain available. */ }
  const intent = matches(prior, scope, fingerprint) ? prior : { scope, fingerprint, key: crypto.randomUUID() };
  memory.set(storageKey, intent);
  // Pending intents for different patients must coexist. Completing B must
  // never discard the key needed to recover an uncertain response for A.
  try { sessionStorage.setItem(storageKey, JSON.stringify(intent)); } catch { /* Storage does not block clinical input. */ }
  return intent.key;
}

/** Only a valid received job receipt completes the intent, never a timeout. */
export function completeGenerationIntent(key: string): void {
  for (const [storageKey, intent] of memory) {
    if (intent.key !== key) continue;
    memory.delete(storageKey);
    try { sessionStorage.removeItem(storageKey); } catch { /* Receipt remains authoritative. */ }
  }
  try {
    const raw = sessionStorage.getItem(LEGACY_STORAGE_KEY);
    if (raw && (JSON.parse(raw) as Intent).key === key) sessionStorage.removeItem(LEGACY_STORAGE_KEY);
  } catch { /* No storage mutation is required to open the accepted job. */ }
}
