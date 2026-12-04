/**
 * Browser storage keys, and the one-way migration off the retired brand.
 *
 * The product is UzCure. Four keys still carried the previous name:
 *
 *   myrehab_lang                  the chosen language, written by every user
 *   myrehab.theme                 device theme (doctor-preview settings)
 *   myrehab.fontsize              device text size (doctor-preview settings)
 *   newmyrehab.currentClinicSlug  the active clinic scope
 *
 * A plain rename is not safe here. Storage keys are not source strings: the new
 * key reads EMPTY on the next visit of every existing user, so a rename silently
 * discards their saved language, theme and text size. A Russian-reading clinician
 * would open the app in English one morning with nothing to explain it.
 *
 * So each key is read through `readMigrated`, which:
 *
 *   1. returns the new key when it has a value;
 *   2. otherwise reads the legacy key, COPIES it to the new key, removes the
 *      legacy entry, and returns it;
 *   3. otherwise returns null.
 *
 * The copy happens on the first read after deploy, so the preference survives
 * without the user doing anything, and the legacy entry does not linger.
 *
 * Writes go to the new key only — `writeKey` never touches the legacy name, so
 * the old key cannot be resurrected once migrated.
 *
 * Reading legacy also keeps the browser suite working unchanged: specs that do
 * `localStorage.setItem("myrehab_lang", "uz")` are still honoured, because step
 * 2 picks that value up. That is a deliberate property, not an accident.
 *
 * Azure resource names, database roles, container names and environment
 * variables are NOT touched by any of this. They are infrastructure identity;
 * renaming them breaks the running system and they are explicitly exempt.
 */

/** Canonical keys. Everything reads and writes these. */
export const STORAGE_KEYS = {
  language: "uzcure.lang",
  theme: "uzcure.theme",
  fontSize: "uzcure.fontsize",
  clinicSlug: "uzcure.currentClinicSlug",
  /** "collapsed" | "expanded": the desktop sidebar width, stamped pre-paint (app/layout.tsx). */
  sidebar: "uzcure.sidebar",
} as const;

/**
 * The retired key each canonical key replaces.
 *
 * `uzcure.theme` maps to `myrehab.theme` even though the live theme toggle
 * already wrote `uzcure.theme` directly: components/doctor-settings.tsx was
 * still writing the legacy name, so a value can exist under either.
 */
export const LEGACY_STORAGE_KEYS: Readonly<Record<string, string>> = Object.freeze({
  [STORAGE_KEYS.language]: "myrehab_lang",
  [STORAGE_KEYS.theme]: "myrehab.theme",
  [STORAGE_KEYS.fontSize]: "myrehab.fontsize",
  [STORAGE_KEYS.clinicSlug]: "newmyrehab.currentClinicSlug",
});

/**
 * Read a preference, migrating it off the retired key on first read.
 *
 * Every storage call is guarded: Safari private mode and blocked third-party
 * storage both throw on access, and a thrown preference read must never take the
 * page down with it.
 */
export function readMigrated(key: string): string | null {
  if (typeof window === "undefined") return null;

  const legacy = LEGACY_STORAGE_KEYS[key];

  // The LEGACY key is checked FIRST, and this order is the whole correctness of
  // the migration.
  //
  // Migrating removes the legacy entry. So if it is present, it cannot be a
  // leftover -- something wrote it since the last read, and its value is the
  // most recent intent. Preferring the canonical key here would silently discard
  // that write.
  //
  // The first version had it the other way round and CI caught it:
  // myhub-specialty-contract.spec.ts:49 changes language with
  // `localStorage.setItem('myrehab_lang', value)` in a loop over locales. After
  // the first read migrated 'en' across, every later write to the legacy key was
  // ignored because the canonical value won, and the page stayed in English.
  //
  // That is not only a test concern. A browser tab still running the previous
  // build writes the legacy key, and a user switching language there would have
  // been ignored by any tab already on the new build.
  if (legacy) {
    try {
      const pending = window.localStorage.getItem(legacy);
      if (pending !== null) {
        // Adopt it, then retire the old entry so the next read is a plain hit.
        window.localStorage.setItem(key, pending);
        window.localStorage.removeItem(legacy);
        return pending;
      }
    } catch {
      return null;
    }
  }

  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

/** Write a preference to the canonical key. Never writes the legacy name. */
export function writeKey(key: string, value: string): boolean {
  if (typeof window === "undefined") return false;
  try {
    window.localStorage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

/** Remove a preference, clearing the legacy entry too so it cannot reappear. */
export function clearKey(key: string): void {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.removeItem(key);
    const legacy = LEGACY_STORAGE_KEYS[key];
    if (legacy) window.localStorage.removeItem(legacy);
  } catch {
    /* storage unavailable — nothing to clear */
  }
}

/**
 * True when a `storage` event concerns this preference, under either name.
 *
 * Cross-tab sync listens on the canonical key, but a tab still running the
 * previous build writes the legacy one. Both must be recognised or the two tabs
 * silently disagree about the reader's language.
 */
export function matchesKey(key: string, eventKey: string | null): boolean {
  if (!eventKey) return false;
  return eventKey === key || eventKey === LEGACY_STORAGE_KEYS[key];
}
