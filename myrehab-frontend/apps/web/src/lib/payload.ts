/**
 * Runtime narrowing at the network trust boundary.
 *
 * The gates parsed responses with `await response.json() as SomeType`. That is a
 * compile-time cast: it erases at runtime, so a payload whose shape differs from
 * the annotation flowed into component state unchecked and only exploded later,
 * while rendering — `journals.filter is not a function`,
 * `Cannot convert undefined or null to object`, `payload.patients.reduce`.
 *
 * The crash line was never the bug. A throw raised during render escapes the
 * loader's own try/catch, so React unmounts the route and Next paints
 * "This page couldn't load" over the whole page — destroying the honest
 * "we could not load this" state the gate already implements, along with the
 * navigation. A clinician lost the entire screen to a single unexpected field.
 *
 * These helpers move the shape check back to the parse step, inside the loader's
 * try block, where the existing catch turns it into the gate's error state. The
 * screen survives, the navigation survives, and the failure is reported rather
 * than concealed behind an empty state that would read as "no clinical items".
 */

/** Raised when a response body does not match the shape the caller requires. */
export class PayloadShapeError extends Error {
  constructor(what: string, expected: string, received: unknown) {
    super(`${what}: expected ${expected}, received ${describe(received)}`);
    this.name = "PayloadShapeError";
  }
}

function describe(value: unknown): string {
  if (value === null) return "null";
  if (Array.isArray(value)) return `array(${value.length})`;
  return typeof value;
}

/** A JSON body that must be a list. */
export function expectArray<T>(value: unknown, what: string): T[] {
  if (!Array.isArray(value)) throw new PayloadShapeError(what, "an array", value);
  return value as T[];
}

/** A JSON body that must be an object (never null, never an array). */
export function expectObject<T>(value: unknown, what: string): T {
  if (value === null || typeof value !== "object" || Array.isArray(value)) {
    throw new PayloadShapeError(what, "an object", value);
  }
  return value as T;
}

/**
 * A list that the caller reads off an object property. Some collections are
 * genuinely optional in the backend schema — `Optional[List[...]] = None` — so
 * an absent or null property means "none recorded", which is a real state and
 * not a contract break. A present-but-wrong-typed property still fails loudly.
 */
export function expectOptionalArray<T>(value: unknown, what: string): T[] {
  if (value === undefined || value === null) return [];
  return expectArray<T>(value, what);
}

/**
 * A `{ label: count }` map, such as an unread-by-severity breakdown. Absent means
 * no breakdown was reported; a non-numeric entry means the contract broke.
 */
export function expectCountMap(value: unknown, what: string): Record<string, number> {
  if (value === undefined || value === null) return {};
  const record = expectObject<Record<string, unknown>>(value, what);
  const counts: Record<string, number> = {};
  for (const [key, count] of Object.entries(record)) {
    if (typeof count !== "number") throw new PayloadShapeError(`${what}.${key}`, "a number", count);
    counts[key] = count;
  }
  return counts;
}

/**
 * Parse a fetch Response and narrow it in one step, so no call site can
 * reintroduce the cast. Never call `.json()` directly in a gate.
 */
export async function readArray<T>(response: Response, what: string): Promise<T[]> {
  return expectArray<T>(await response.json(), what);
}

export async function readObject<T>(response: Response, what: string): Promise<T> {
  return expectObject<T>(await response.json(), what);
}

/**
 * Some endpoints return a bare list while others wrap it as `{ items: [...] }`.
 * Accept either rather than forcing every caller to branch, but still reject a
 * body that carries neither.
 */
export function collectionFrom<T>(body: unknown, what: string, ...keys: string[]): T[] {
  if (Array.isArray(body)) return body as T[];
  const record = expectObject<Record<string, unknown>>(body, what);
  for (const key of keys) {
    if (Array.isArray(record[key])) return record[key] as T[];
  }
  throw new PayloadShapeError(what, `an array or an object carrying ${keys.map((k) => `"${k}"`).join(" / ")}`, body);
}

export async function readCollection<T>(response: Response, what: string, ...keys: string[]): Promise<T[]> {
  return collectionFrom<T>(await response.json(), what, ...keys);
}

/** Read a numeric field that the backend may omit, without inventing a value. */
export function countFrom(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? value : fallback;
}

/**
 * The same read, for a figure that will be PRINTED rather than counted.
 *
 * `countFrom` exists so arithmetic downstream never meets a non-number, and its
 * zero default is right for that job. It is wrong for a figure on screen:
 * measured in Chrome, a caregiver whose linked patient had no streak and no
 * points recorded was shown "Streak: 0 days | Points: 0" — two numbers the
 * server never sent, rendered in the same shape as two it did. That is the
 * absent-vs-zero falsehood PR #94 removed from the outcomes summary,
 * reintroduced one layer up by a default argument.
 *
 * `null` here means "the server did not say", and the screen is then obliged to
 * say so — the `Absent` primitive, never a bare dash and never a zero.
 */
export function optionalCount(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}
