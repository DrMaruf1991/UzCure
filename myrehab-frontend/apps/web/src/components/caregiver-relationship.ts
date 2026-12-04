/**
 * One presentation of a caregiver link's `relationship` for every caregiver surface.
 *
 * The value is `CaregiverLink.relation_type` (be/app/models/caregiver.py:31), a
 * free-text String(50) — the patient types it (patient_family.py `relation`) or the
 * seed writes it ("family"). There is no server enum, so nothing here classifies
 * a person. What this does:
 *
 *   - the common English words the model itself documents ("spouse, child, parent,
 *     friend, etc.") plus "family"/"sibling"/"other" are shown in the reader's
 *     language, because a stored lowercase `family` is a recorded word, not an
 *     internal code, and an unlocalised English word in a Russian page is not four-
 *     language support;
 *   - anything else is shown exactly as recorded, first letter upper-cased, so a
 *     relationship typed in Uzbek or Russian is never replaced or guessed at;
 *   - absent/blank is `null`, so each caller states "not recorded" in its own layout
 *     instead of printing a column heading as if it were the value.
 *
 * Before this module, Overview printed the raw `family`, Progress printed it through
 * an uppercase eyebrow, and Today's care title-cased it — three renderings of one
 * field.
 */
type Translate = (key: string, fallback: string) => string;

const KNOWN: Readonly<Record<string, readonly [string, string]>> = Object.freeze({
  family: ["cgRelationFamily", "Family"],
  spouse: ["cgRelationSpouse", "Spouse"],
  child: ["cgRelationChild", "Child"],
  parent: ["cgRelationParent", "Parent"],
  friend: ["cgRelationFriend", "Friend"],
  sibling: ["cgRelationSibling", "Sibling"],
  other: ["cgRelationOther", "Other"],
});

export function caregiverRelationshipLabel(value: string | null | undefined, t: Translate): string | null {
  const recorded = typeof value === "string" ? value.trim() : "";
  if (!recorded) return null;
  const known = KNOWN[recorded.toLowerCase()];
  if (known) return t(known[0], known[1]);
  return recorded.charAt(0).toLocaleUpperCase() + recorded.slice(1);
}
