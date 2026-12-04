/**
 * The registry video review screen's model, executed for real.
 *
 * Runs src/lib/video-review.ts under Node's native type stripping (no bundler,
 * no copy of the logic) and asserts what the reviewer's screen relies on: the
 * request never carries a hash, address or fingerprint; an approval needs a
 * started playback and a rejection needs a reason; navigation crosses pages
 * and stops at both ends; the reviewer's language comes first with the other
 * three behind it; and shortcuts never fire while a reason is being typed.
 *
 * Usage: node --experimental-strip-types scripts/test-video-review-model.mjs
 */
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  QUEUE_FILTERS,
  changedItem,
  contentByLanguage,
  decisionBody,
  decisionFailure,
  decisionPath,
  indexAfterDecision,
  initialQuery,
  itemName,
  languageOrder,
  pageRange,
  position,
  progress,
  queuePath,
  registryText,
  shortHash,
  shortcutFor,
  step,
  withFilter,
} from "../src/lib/video-review.ts";

const item = {
  exercise_id: "SCI_LOCOMOTOR_001",
  canonical_name: "Locomotor training",
  display_name: { en: "Locomotor training", ru: "Локомоторная тренировка", uz: "legacy alias", "uz-Latn": "Lokomotor mashgʻulot", "uz-Cyrl": "Локомотор машғулот" },
  instructions: { en: "Walk with support.", ru: "Ходьба с опорой.", "uz-Latn": "Tayanch bilan yuring.", "uz-Cyrl": "Таянч билан юринг." },
  reviewable: true,
  revision: "0123456789abcdef0123456789abcdef",
};

test("the queue request carries filters and paging, and a new filter starts at page one", () => {
  const query = { ...initialQuery(), offset: 40, specialty: "neuro", bodyRegion: "LL", condition: "sci_incomplete", q: "  locomotor " };
  const url = new URL(`https://api.example${queuePath(query)}`);
  assert.equal(url.pathname, "/registry/video-reviews");
  assert.deepEqual(Object.fromEntries(url.searchParams), {
    state: "awaiting", specialty: "neuro", body_region: "LL", condition: "sci_incomplete", q: "locomotor", limit: "20", offset: "40",
  });
  assert.equal(new URL(`https://api.example${queuePath(initialQuery())}`).searchParams.has("q"), false);
  assert.equal(withFilter(query, { state: "approved" }).offset, 0);
  assert.equal(decisionPath("A/B 1"), "/registry/video-reviews/A%2FB%201/decision");
  assert.deepEqual([...QUEUE_FILTERS], ["awaiting", "pending", "stale", "hash_missing", "approved", "rejected", "all"]);
});

test("a decision carries only the verdict, the reason and the revision the reviewer was shown", () => {
  const approve = decisionBody(item, "approve", { played: true });
  assert.deepEqual(approve, { ok: true, body: { decision: "approve", expected_revision: item.revision } });
  const reject = decisionBody(item, "reject", { reason: "  Shows a seated reach.  ", played: false });
  assert.deepEqual(reject, { ok: true, body: { decision: "reject", expected_revision: item.revision, reason: "Shows a seated reach." } });
  for (const result of [approve, reject]) {
    for (const forbidden of ["content_sha256", "exercise_fingerprint", "video_url", "reviewed_by", "status"]) {
      assert.equal(forbidden in result.body, false, forbidden);
    }
  }
});

test("an approval needs a started playback; a rejection needs a reason; an unmeasured file needs neither", () => {
  assert.deepEqual(decisionBody(item, "approve", { played: false }), { ok: false, refusal: "not_played" });
  assert.deepEqual(decisionBody(item, "reject", { reason: "   ", played: true }), { ok: false, refusal: "reason_required" });
  assert.deepEqual(decisionBody({ ...item, reviewable: false }, "approve", { played: true }), { ok: false, refusal: "not_reviewable" });
  assert.deepEqual(decisionBody({ ...item, reviewable: false }, "reject", { reason: "x", played: true }), { ok: false, refusal: "not_reviewable" });
});

test("a failed decision is named from its status and envelope code", () => {
  assert.equal(decisionFailure(409, "VIDEO_REVIEW_CHANGED"), "changed");
  assert.equal(decisionFailure(409, "VIDEO_REVIEW_HASH_MISSING"), "hash_missing");
  assert.equal(decisionFailure(409, null), "changed");
  assert.equal(decisionFailure(404, "VIDEO_REVIEW_NOT_FOUND"), "not_found");
  assert.equal(decisionFailure(403, null), "forbidden");
  assert.equal(decisionFailure(401, null), "signed_out");
  assert.equal(decisionFailure(422, null), "invalid");
  assert.equal(decisionFailure(500, null), "unavailable");
  const current = { ...item, revision: "f".repeat(32) };
  assert.deepEqual(changedItem({ success: false, error: { code: "VIDEO_REVIEW_CHANGED", details: [current] } }), current);
  assert.equal(changedItem({ error: { details: [] } }), null);
  assert.equal(changedItem(null), null);
});

test("the reviewer's language comes first and Uzbek Latin reads the authored uz-Latn text", () => {
  assert.deepEqual(languageOrder("ru"), ["ru", "en", "uz", "uz-Cyrl"]);
  assert.deepEqual(languageOrder("uz-Cyrl"), ["uz-Cyrl", "en", "ru", "uz"]);
  assert.equal(registryText(item.display_name, "uz"), "Lokomotor mashgʻulot");
  assert.equal(registryText({ uz: "alias only" }, "uz"), "alias only");
  assert.equal(registryText({ en: "  " }, "en"), null);
  const content = contentByLanguage(item, "uz-Cyrl");
  assert.deepEqual(content.map((c) => c.lang), ["uz-Cyrl", "en", "ru", "uz"]);
  assert.deepEqual(content[0], { lang: "uz-Cyrl", name: "Локомотор машғулот", instructions: "Таянч билан юринг." });
  assert.equal(itemName({ ...item, display_name: {} }, "ru"), "Locomotor training");
  assert.equal(itemName({ ...item, display_name: {}, canonical_name: "" }, "ru"), "SCI_LOCOMOTOR_001");
});

test("next and previous cross page boundaries and stop at both ends", () => {
  const cursor = { offset: 20, index: 19, pageLength: 20, total: 45, pageSize: 20 };
  assert.deepEqual(step(cursor, 1), { kind: "page", offset: 40, index: "first" });
  assert.deepEqual(step({ ...cursor, index: 3 }, 1), { kind: "same-page", index: 4 });
  assert.deepEqual(step({ ...cursor, index: 0 }, -1), { kind: "page", offset: 0, index: "last" });
  assert.deepEqual(step({ ...cursor, offset: 40, index: 4, pageLength: 5 }, 1), { kind: "none" });
  assert.deepEqual(step({ ...cursor, offset: 0, index: 0 }, -1), { kind: "none" });
  assert.equal(position({ offset: 40, index: 4 }), 45);
});

test("after a decision the next video takes the decided one's place, or the reviewer moves on", () => {
  const page = [{ exercise_id: "A" }, { exercise_id: "B" }, { exercise_id: "C" }];
  assert.equal(indexAfterDecision([{ exercise_id: "A" }, { exercise_id: "C" }], "B", 1), 1);
  assert.equal(indexAfterDecision([{ exercise_id: "A" }], "C", 2), 0);
  assert.equal(indexAfterDecision(page, "B", 1), 2);
  assert.equal(indexAfterDecision(page, "C", 2), "next-page");
  assert.equal(indexAfterDecision([], "A", 0), "previous-page");
});

test("progress reaches 100 only when every video is decided, and ranges are inclusive", () => {
  const summary = { eligible: 959, awaiting: 958, pending: 958, stale: 0, hash_missing: 0, approved: 958, rejected: 0 };
  assert.deepEqual(progress(summary), { decided: 958, eligible: 959, percent: 99 });
  assert.equal(progress({ ...summary, approved: 900, rejected: 59 }).percent, 100);
  assert.equal(progress({ ...summary, eligible: 0, approved: 0 }).percent, 0);
  assert.deepEqual(pageRange({ offset: 40, total: 45, length: 5 }), { from: 41, to: 45, total: 45 });
  assert.deepEqual(pageRange({ offset: 0, total: 0, length: 0 }), { from: 0, to: 0, total: 0 });
});

test("shortcuts never fire while typing or with a modifier held", () => {
  assert.equal(shortcutFor({ key: "j", editable: false }), "next");
  assert.equal(shortcutFor({ key: "K", editable: false }), "previous");
  assert.equal(shortcutFor({ key: "a", editable: false }), "approve");
  assert.equal(shortcutFor({ key: "r", editable: false }), "reject");
  assert.equal(shortcutFor({ key: "a", editable: true }), null);
  assert.equal(shortcutFor({ key: "a", editable: false, ctrlKey: true }), null);
  assert.equal(shortcutFor({ key: "r", editable: false, metaKey: true }), null);
  assert.equal(shortcutFor({ key: "x", editable: false }), null);
  assert.equal(shortHash("a".repeat(64)), `${"a".repeat(12)}…aaaa`);
  assert.equal(shortHash(null), "");
});
