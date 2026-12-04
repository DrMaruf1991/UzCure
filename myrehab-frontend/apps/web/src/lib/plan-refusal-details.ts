import type { LanguageCode } from "@/lib/i18n";
import { localizedRefusalCopy, planRefusalReasonText, PRESENTATION_LANGUAGE_COPY, PRESENTATION_STATE_COPY, REFUSAL_DETAIL_COPY, REFUSAL_FIELD_COPY } from "@/lib/plan-refusal-copy";

/* PresentationDetails (rec-engine api/review_schemas.py): the only values a
   language/state detail may take. Anything else is dropped, never shown. */
export const PRESENTATION_LANGUAGES = ["en", "ru", "uz", "uz-cyrl"] as const;
export const PRESENTATION_STATES = ["MISSING", "UNVERIFIED", "BUDGET_EXHAUSTED", "STALE", "INVALID"] as const;
export type PresentationLanguage = (typeof PRESENTATION_LANGUAGES)[number];
export type PresentationState = (typeof PRESENTATION_STATES)[number];
const oneOf = <T extends string>(values: readonly T[], value: unknown): value is T => typeof value === "string" && (values as readonly string[]).includes(value);

/** Deliberately excludes server messages, submitted values, stack traces and context. */
export type RefusalDetails = {
  current_revision?: number; reviewed_revision?: number;
  status?: string; episode_status?: string | null; verdict?: string; type?: string; path?: string;
  paths?: string[]; finding_ids?: string[]; codes?: string[]; violations?: string[]; loc?: string[];
  /** Which language version blocks approval, and why (PRESENTATION_NOT_READY). */
  language?: PresentationLanguage; state?: PresentationState; scope?: 'doctor_review';
};
const machineValue = (value: unknown): value is string => typeof value === "string" && /^[A-Za-z0-9_][A-Za-z0-9_.:[\]#-]{0,511}$/.test(value);

export function readRefusalDetails(raw: unknown): RefusalDetails | undefined {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return undefined;
  const source = raw as Record<string, unknown>;
  const details: RefusalDetails = {};
  for (const key of ["current_revision", "reviewed_revision"] as const) {
    const value = source[key];
    if (typeof value === "number" && Number.isSafeInteger(value) && value >= 0) details[key] = value;
  }
  for (const key of ["status", "episode_status", "verdict", "type", "path"] as const) {
    if (machineValue(source[key])) details[key] = source[key];
  }
  if (source.episode_status === null) details.episode_status = null;
  if (oneOf(PRESENTATION_LANGUAGES, source.language)) details.language = source.language;
  if (oneOf(PRESENTATION_STATES, source.state)) details.state = source.state;
  if (source.scope === 'doctor_review') details.scope = source.scope;
  for (const key of ["paths", "finding_ids", "codes", "violations", "loc"] as const) {
    if (Array.isArray(source[key])) {
      const values = source[key].slice(0, 64).map(value => key === "loc" && typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? String(value) : value).filter(machineValue);
      if (values.length) details[key] = values;
    }
  }
  return Object.keys(details).length ? details : undefined;
}

/** A machine path identifies the affected field, never a clinical interpretation. */
export function fieldLabel(path: string, lang: LanguageCode): string {
  return path.replace(/\[(\d+)\]/g, ".$1").split(".")
    .filter(part => part && !["body", "edited_result"].includes(part))
    .map(part => {
      if (/^\d+$/.test(part) && Number.isSafeInteger(Number(part))) return new Intl.NumberFormat(lang).format(Number(part) + 1);
      const known = Object.hasOwn(REFUSAL_FIELD_COPY, part) ? REFUSAL_FIELD_COPY[part as keyof typeof REFUSAL_FIELD_COPY] : undefined;
      return localizedRefusalCopy(known ?? REFUSAL_DETAIL_COPY.unknownField, lang);
    }).join(" › ");
}

export function refusalDetailLines(details: RefusalDetails | undefined, lang: LanguageCode): string[] {
  if (!details) return [];
  const lines: string[] = [];
  if (details.current_revision !== undefined && details.reviewed_revision !== undefined) {
    const number = new Intl.NumberFormat(lang);
    lines.push(localizedRefusalCopy(REFUSAL_DETAIL_COPY.revisions, lang)
      .replace("{current}", number.format(details.current_revision)).replace("{reviewed}", number.format(details.reviewed_revision)));
  }
  const paths = [...(details.paths ?? []), ...(details.path ? [details.path] : []), ...(details.loc?.length ? [details.loc.join(".")] : [])];
  if (paths.length) lines.push(`${localizedRefusalCopy(REFUSAL_DETAIL_COPY.fields, lang)}: ${[...new Set(paths.map(path => fieldLabel(path, lang)))].join("; ")}.`);
  if (details.type) {
    const copy = details.type === "missing" ? REFUSAL_DETAIL_COPY.required
      : ["int_parsing", "int_type", "float_parsing", "float_type", "string_type", "list_type", "dict_type", "bool_parsing", "bool_type"].includes(details.type)
        ? REFUSAL_DETAIL_COPY.invalidType : REFUSAL_DETAIL_COPY.invalidValue;
    lines.push(localizedRefusalCopy(copy, lang));
  }
  return lines;
}

/** THE REFUSAL AS ONE STATEMENT: the reason in the reader's language, then
    what its safe details add. A presentation blocker with its language and
    state is stated as that language version and why (ASTRA-06): the generic
    "the requested translation is not ready" was wrong when the doctor reads a
    READY version and another language blocks approval. */
export function refusalStatement(reason: string, details: RefusalDetails | undefined, lang: LanguageCode, context?: "panel"): string {
  const lines = refusalDetailLines(details, lang);
  if (reason === "PRESENTATION_TEXT_HELD" && details?.language && Array.isArray(details.paths)) {
    const held = localizedRefusalCopy(REFUSAL_DETAIL_COPY.heldSentencesBlocked, lang)
      .replace("{language}", localizedRefusalCopy(PRESENTATION_LANGUAGE_COPY[details.language], lang))
      .replace("{count}", new Intl.NumberFormat(lang).format(details.paths.length));
    return [held, ...lines].join(" ");
  }
  if (reason === "EDIT_TEXT_WRONG_SCRIPT" && details?.language && Array.isArray(details.paths)) {
    const wrong = localizedRefusalCopy(context === "panel" ? REFUSAL_DETAIL_COPY.wrongScriptSentencesPanel : REFUSAL_DETAIL_COPY.wrongScriptSentences, lang)
      .replaceAll("{language}", localizedRefusalCopy(PRESENTATION_LANGUAGE_COPY[details.language], lang))
      .replace("{count}", new Intl.NumberFormat(lang).format(details.paths.length));
    return [wrong, ...lines].join(" ");
  }
  if (details?.language && details.state) {
    const presentation = localizedRefusalCopy(details.scope === 'doctor_review'
      ? REFUSAL_DETAIL_COPY.reviewPresentationBlocked : REFUSAL_DETAIL_COPY.presentationBlocked, lang)
      .replace("{language}", localizedRefusalCopy(PRESENTATION_LANGUAGE_COPY[details.language], lang))
      .replace("{state}", localizedRefusalCopy(PRESENTATION_STATE_COPY[details.state], lang));
    return [reason === "PRESENTATION_NOT_READY" ? presentation : `${planRefusalReasonText(reason, lang)} ${presentation}`, ...lines].join(" ");
  }
  return [planRefusalReasonText(reason, lang), ...lines].join(" ");
}
