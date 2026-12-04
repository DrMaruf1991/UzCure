/**
 * Registry video content review: the reviewer's queue model.
 *
 * A registry video binds to a plan only when a verified Doctor has recorded
 * that THIS file (its sha256) at THIS address demonstrates THIS exercise text
 * (backend app/core/registry_media_authority.py). The backend serves the queue
 * and records the decision (GET/POST /api/registry/video-reviews); this module
 * is the screen's pure logic, so it runs under Node's type stripping in
 * scripts/test-video-review-model.mjs without a bundler or a browser.
 *
 * Nothing here decides anything clinical. It never sends a hash, an address or
 * a fingerprint: the server reads those itself. A decision carries only the
 * verdict, the reason for a rejection, and the revision the reviewer was shown,
 * so a decision about content that changed in the meantime is refused.
 */
import type { LanguageCode } from "@/lib/i18n";

export type ReviewState = "pending" | "stale" | "hash_missing" | "approved" | "rejected";
export type QueueFilter = "awaiting" | ReviewState | "all";
export const QUEUE_FILTERS: readonly QueueFilter[] = ["awaiting", "pending", "stale", "hash_missing", "approved", "rejected", "all"];

export type ReviewDecisionRecord = {
  status: "approved" | "rejected";
  reviewed_by: string | null;
  reviewed_at: string | null;
  reason: string | null;
  /** False when the decision names an earlier file, address or exercise text. */
  current: boolean;
};

export type ReviewItem = {
  exercise_id: string;
  canonical_name: string;
  display_name: Record<string, string>;
  instructions: Record<string, string>;
  specialty: string | null;
  body_region: string | null;
  category: string | null;
  applicable_conditions: string[];
  video_url: string;
  playback_url: string | null;
  video_status: string;
  content_sha256: string | null;
  exercise_fingerprint: string;
  review_state: ReviewState;
  reviewable: boolean;
  decision: ReviewDecisionRecord | null;
  revision: string;
};

export type ReviewSummary = {
  eligible: number;
  awaiting: number;
  pending: number;
  stale: number;
  hash_missing: number;
  approved: number;
  rejected: number;
};

export type ReviewFacets = { specialties: string[]; body_regions: string[]; conditions: string[] };

export type ReviewQueuePage = {
  items: ReviewItem[];
  total: number;
  limit: number;
  offset: number;
  summary: ReviewSummary;
  facets: ReviewFacets;
};

export type QueueQuery = {
  state: QueueFilter;
  specialty: string;
  bodyRegion: string;
  condition: string;
  q: string;
  offset: number;
  limit: number;
};

export const PAGE_SIZE = 20;
const BASE = "/registry/video-reviews";

export const initialQuery = (): QueueQuery => ({ state: "awaiting", specialty: "", bodyRegion: "", condition: "", q: "", offset: 0, limit: PAGE_SIZE });

/** The API path for one page of the queue (relative to the API base). */
export function queuePath(query: QueueQuery): string {
  const params = new URLSearchParams();
  params.set("state", query.state);
  if (query.specialty) params.set("specialty", query.specialty);
  if (query.bodyRegion) params.set("body_region", query.bodyRegion);
  if (query.condition) params.set("condition", query.condition);
  const q = query.q.trim();
  if (q) params.set("q", q);
  params.set("limit", String(query.limit));
  params.set("offset", String(Math.max(0, query.offset)));
  return `${BASE}?${params.toString()}`;
}

export const itemPath = (exerciseId: string) => `${BASE}/${encodeURIComponent(exerciseId)}`;
export const decisionPath = (exerciseId: string) => `${itemPath(exerciseId)}/decision`;

/** A new filter starts at the first page. */
export function withFilter(query: QueueQuery, change: Partial<Omit<QueueQuery, "offset" | "limit">>): QueueQuery {
  return { ...query, ...change, offset: 0 };
}

/* ------------------------------------------------------------ decisions -- */

export type DecisionKind = "approve" | "reject";
export type DecisionBody = { decision: DecisionKind; expected_revision: string; reason?: string };
export type DecisionRefusal = "not_reviewable" | "reason_required" | "not_played";

/**
 * The request body for one decision, or why it cannot be sent.
 *
 * An approval is a clinical attestation, so it requires that the reviewer has
 * started this video's playback on this screen. A rejection needs a reason and
 * is allowed without playback: a video that will not play is itself a reason.
 */
export function decisionBody(
  item: Pick<ReviewItem, "reviewable" | "revision">,
  decision: DecisionKind,
  options: { reason?: string; played: boolean },
): { ok: true; body: DecisionBody } | { ok: false; refusal: DecisionRefusal } {
  if (!item.reviewable) return { ok: false, refusal: "not_reviewable" };
  if (decision === "approve") {
    if (!options.played) return { ok: false, refusal: "not_played" };
    return { ok: true, body: { decision, expected_revision: item.revision } };
  }
  const reason = (options.reason ?? "").trim();
  if (!reason) return { ok: false, refusal: "reason_required" };
  return { ok: true, body: { decision, expected_revision: item.revision, reason } };
}

export type DecisionFailure = "changed" | "hash_missing" | "not_found" | "forbidden" | "signed_out" | "invalid" | "unavailable";

/** What a failed decision means, from the HTTP status and the envelope code. */
export function decisionFailure(status: number, code: string | null): DecisionFailure {
  if (status === 401) return "signed_out";
  if (status === 403) return "forbidden";
  if (status === 404) return "not_found";
  if (status === 409) return code === "VIDEO_REVIEW_HASH_MISSING" ? "hash_missing" : "changed";
  if (status === 422) return "invalid";
  return "unavailable";
}

/** The current item a 409 VIDEO_REVIEW_CHANGED carries, when it carries one. */
export function changedItem(payload: unknown): ReviewItem | null {
  const details = (payload as { error?: { details?: unknown } } | null)?.error?.details;
  const first = Array.isArray(details) ? details[0] : null;
  return first && typeof first === "object" && typeof (first as ReviewItem).exercise_id === "string" ? (first as ReviewItem) : null;
}

/* ------------------------------------------------------------ languages -- */

export const UI_LANGUAGES: readonly LanguageCode[] = ["en", "ru", "uz", "uz-Cyrl"];

/**
 * The registry key that holds each interface language's authored text.
 * Uzbek Latin is authored as `uz-Latn` (the legacy `uz` alias disagrees with it
 * on 32 rows, so it is read only when `uz-Latn` is absent).
 */
const REGISTRY_KEYS: Record<LanguageCode, readonly string[]> = {
  en: ["en"],
  ru: ["ru"],
  uz: ["uz-Latn", "uz"],
  "uz-Cyrl": ["uz-Cyrl"],
};

export function registryText(texts: Record<string, string> | null | undefined, lang: LanguageCode): string | null {
  for (const key of REGISTRY_KEYS[lang]) {
    const value = texts?.[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  return null;
}

/** The reviewer's language first, then the other three in a fixed order. */
export function languageOrder(lang: LanguageCode): LanguageCode[] {
  return [lang, ...UI_LANGUAGES.filter((code) => code !== lang)];
}

export type LanguageContent = { lang: LanguageCode; name: string | null; instructions: string | null };

export function contentByLanguage(item: Pick<ReviewItem, "display_name" | "instructions">, lang: LanguageCode): LanguageContent[] {
  return languageOrder(lang).map((code) => ({
    lang: code,
    name: registryText(item.display_name, code),
    instructions: registryText(item.instructions, code),
  }));
}

/** The exercise's name for a list row: the reviewer's language, else the canonical name. */
export function itemName(item: Pick<ReviewItem, "display_name" | "canonical_name" | "exercise_id">, lang: LanguageCode): string {
  return registryText(item.display_name, lang) ?? (item.canonical_name || item.exercise_id);
}

/* ----------------------------------------------------------- navigation -- */

export type Cursor = { offset: number; index: number; pageLength: number; total: number; pageSize: number };

export type Step = { kind: "same-page"; index: number } | { kind: "page"; offset: number; index: "first" | "last" } | { kind: "none" };

/** The next or previous video across page boundaries, or none at either end. */
export function step(cursor: Cursor, direction: 1 | -1): Step {
  if (direction === 1) {
    if (cursor.index + 1 < cursor.pageLength) return { kind: "same-page", index: cursor.index + 1 };
    if (cursor.offset + cursor.pageLength < cursor.total) return { kind: "page", offset: cursor.offset + cursor.pageSize, index: "first" };
    return { kind: "none" };
  }
  if (cursor.index > 0) return { kind: "same-page", index: cursor.index - 1 };
  if (cursor.offset > 0) return { kind: "page", offset: Math.max(0, cursor.offset - cursor.pageSize), index: "last" };
  return { kind: "none" };
}

/** 1-based position of the selected video in the whole filtered queue. */
export const position = (cursor: Pick<Cursor, "offset" | "index">) => cursor.offset + cursor.index + 1;

/**
 * Where the reviewer lands after a recorded decision, once the same page is
 * read again. In "awaiting" the decided video leaves the list and the next one
 * slides into its place, so the index stays; in a view that keeps it ("all"),
 * the reviewer moves on to the next video.
 */
export function indexAfterDecision(items: ReadonlyArray<Pick<ReviewItem, "exercise_id">>, decidedId: string, previousIndex: number): number | "next-page" | "previous-page" {
  const still = items.findIndex((item) => item.exercise_id === decidedId);
  if (still >= 0) return still + 1 < items.length ? still + 1 : "next-page";
  if (items.length === 0) return "previous-page";
  return Math.min(previousIndex, items.length - 1);
}

/* ------------------------------------------------------------- progress -- */

export function progress(summary: ReviewSummary): { decided: number; eligible: number; percent: number } {
  const decided = summary.approved + summary.rejected;
  // Floor, so 100% is shown only when every video is decided.
  const percent = summary.eligible > 0 ? Math.floor((decided * 100) / summary.eligible) : 0;
  return { decided, eligible: summary.eligible, percent };
}

/** The page range shown under the list: 1-based, inclusive. */
export function pageRange(page: Pick<ReviewQueuePage, "offset" | "total"> & { length: number }): { from: number; to: number; total: number } {
  if (page.length === 0) return { from: 0, to: 0, total: page.total };
  return { from: page.offset + 1, to: page.offset + page.length, total: page.total };
}

/* ------------------------------------------------------------- keyboard -- */

export type Shortcut = "next" | "previous" | "approve" | "reject";

/**
 * Single-key shortcuts, ignored while typing (a reason) or with a modifier
 * held, so they never fire inside a form field or steal a browser shortcut.
 */
export function shortcutFor(event: { key: string; altKey?: boolean; ctrlKey?: boolean; metaKey?: boolean; editable: boolean }): Shortcut | null {
  if (event.editable || event.altKey || event.ctrlKey || event.metaKey) return null;
  switch (event.key.toLowerCase()) {
    case "j":
      return "next";
    case "k":
      return "previous";
    case "a":
      return "approve";
    case "r":
      return "reject";
    default:
      return null;
  }
}

/** A short, monospace-friendly form of a 64-hex hash for display. */
export function shortHash(value: string | null | undefined): string {
  return value && value.length > 16 ? `${value.slice(0, 12)}…${value.slice(-4)}` : (value ?? "");
}
