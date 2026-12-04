#!/usr/bin/env python3
"""Build V2-DEFECT-INHERITANCE-LEDGER.md and .json from the rows below and this repository's git history.

Every OPEN/NOT-APPLICABLE row that names old-code lines is checked mechanically: the lines are looked up in
`git diff -U0 BASE <ref>` (BASE = 44d9f78, the byte copy of myrehab-backend 6a240767). "unchanged" means no v2
hunk touches the cited old lines, i.e. the defective code is inherited byte-for-byte. candidate_pipeline.py is
checked against PRESPLIT (36642c7), the last commit before cc06a76 moved its code into application/pipeline/*
without behaviour change; any other file against HEAD.

Every ELIMINATED row names regression tests whose results (v2 HEAD and pre-fix 5d6c0b6 = baseline + test
harness, with the tests copied in) come from scripts/defect_ledger_testruns.json. A row is only allowed to stay
ELIMINATED when its tests pass on HEAD and at least one of them fails (or cannot be collected) on the pre-fix
engine; otherwise the generator downgrades it to OPEN-NEEDS-TEST and says why.

Run from anywhere: python scripts/build_defect_inheritance_ledger.py
"""
from __future__ import annotations

import collections
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BASE = "44d9f78"
PRESPLIT = "36642c7"
SPLIT_FILE = "app/features/plan_generation/application/candidate_pipeline.py"
RUNS = json.loads((ROOT / "scripts" / "defect_ledger_testruns.json").read_text(encoding="utf-8"))

E, NA, T, F, O = "ELIMINATED", "NOT APPLICABLE", "OPEN-NEEDS-TEST", "OPEN-NEEDS-FIX", "OWNER-DECISION"
CLASSES = {
    "GF": "generation failures", "SV": "schema-validation crashes", "SP": "sparse complex plans",
    "LF": "lost fields", "RM": "registry mismatch", "TR": "missing translations", "VM": "video-media gaps",
    "ER": "unnecessary evidence retrieval", "EL": "evidence checker loops",
    "TK": "excessive authoring-verifier tokens", "HC": "hidden LLM calls", "DP": "duplicate provider requests",
    "RF": "retries-fallbacks", "RP": "completed-response repurchase during recovery", "QR": "queue redelivery",
    "CK": "checkpoint failures", "DG": "duplicate generation", "SJ": "stale jobs",
    "MO": "malformed provider output", "PF": "persistence failures", "PG": "PostgreSQL issues",
    "WR": "worker-recovery defects", "LT": "latency", "AC": "incorrect acute terminology handling",
    "FM": "frontend-engine state mismatch", "PT": "Progression Tool inconsistency",
    "GO": "Generated Plan omissions",
}
EXTRA = {"XP": "privacy (no owner class)", "XC": "configuration/policy (no owner class)",
         "XO": "observability (no owner class)", "XL": "platform/ops (no owner class)"}


def git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace").stdout


def exists(rev: str, path: str) -> bool:
    return subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", f"{rev}:{path}"],
                          capture_output=True).returncode == 0


HEAD_SHA = git("rev-parse", "--short", "HEAD").strip()
if not HEAD_SHA:
    # git() returns "" when git cannot read this tree's history (a `git archive` export, or no .git): every
    # diff, grep and log below would then read as empty and the ledger would be built from nothing.
    raise SystemExit("build_defect_inheritance_ledger.py needs this repository's git history; run it in the engine checkout")
_HUNKS: dict[tuple[str, str], list[tuple[int, int]]] = {}


def hunks(path: str, ref: str) -> list[tuple[int, int]]:
    if (path, ref) not in _HUNKS:
        out = git("diff", "-U0", BASE, ref, "--", path)
        found = []
        for m in re.finditer(r"^@@ -(\d+)(?:,(\d+))? \+", out, re.M):
            a, b = int(m.group(1)), int(m.group(2) if m.group(2) is not None else 1)
            found.append((a, a + b - 1) if b > 0 else (a, a + 1))
        _HUNKS[(path, ref)] = found
    return _HUNKS[(path, ref)]


_BLOBS: dict[str, list[str]] = {}


def where_now(path: str, rng: str) -> str:
    """Current HEAD location of an unchanged old range: grep its longest line (the split moved candidate_pipeline code)."""
    if path not in _BLOBS:
        _BLOBS[path] = git("show", f"{BASE}:{path}").splitlines()
    a, _, b = rng.partition("-")
    lines = _BLOBS[path][int(a) - 1:int(b or a)]
    probe = max((ln.strip() for ln in lines), key=len, default="")
    if len(probe) < 16:
        return ""
    scope = "app/features/plan_generation/application" if path == SPLIT_FILE else path
    out = git("grep", "-n", "-F", "-e", probe, "HEAD", "--", scope)
    hits = out.splitlines()
    if len(hits) != 1:
        return ""
    _, p, num, _rest = hits[0].split(":", 3)
    return f"{p.replace('app/features/plan_generation/', 'PG/')}:{num}"


def expand(path: str) -> str:
    path = path.strip()
    if path.startswith("PG/"):
        return "app/features/plan_generation/" + path[3:]
    return path


def check_locs(locs: str) -> tuple[str, str]:
    """Return (verdict, text). verdict: unchanged | changed | absent | mixed | none."""
    if not locs:
        return "none", ""
    parts, kinds = [], set()
    for item in locs.split(";"):
        item = item.strip()
        if not item:
            continue
        path, _, rng = item.partition(":")
        path = expand(path)
        ref = PRESPLIT if path == SPLIT_FILE else "HEAD"
        if not exists(BASE, path):
            parts.append(f"`{path}` not in the 6a240767 copy")
            kinds.add("absent")
            continue
        if not exists(ref, path):
            parts.append(f"`{path}` deleted in v2")
            kinds.add("absent")
            continue
        hs = hunks(path, ref)
        if not rng:
            if hs:
                parts.append(f"`{path}` changed by v2 ({len(hs)} hunks)")
                kinds.add("changed")
            else:
                parts.append(f"`{path}` byte-identical to 6a240767")
                kinds.add("unchanged")
            continue
        hit, miss = [], []
        for r in rng.split(","):
            r = r.strip()
            if not r:
                continue
            a, _, b = r.partition("-")
            lo, hi = int(a), int(b or a)
            (hit if any(h0 <= hi and h1 >= lo for h0, h1 in hs) else miss).append(r)
        short = path.rsplit("/", 1)[-1]
        if miss:
            now = sorted({w for w in (where_now(path, r) for r in miss) if w})
            parts.append(f"{short}:{','.join(miss)} unchanged" + (f" (at {HEAD_SHA}: {', '.join(now)})" if now else ""))
            kinds.add("unchanged")
        if hit:
            parts.append(f"{short}:{','.join(hit)} CHANGED by v2")
            kinds.add("changed")
        if ref == PRESPLIT:
            parts[-1] += " (vs 36642c7; cc06a76 moved it to application/pipeline/* unchanged)"
    verdict = kinds.pop() if len(kinds) == 1 else "mixed"
    return verdict, "; ".join(parts)


def find(regex: str) -> str:
    out = git("grep", "-n", "-E", regex, "HEAD", "--", "app", "alembic", "policy_bundles", "tests", "scripts")
    line = out.splitlines()[0] if out else ""
    if not line:
        return f"(pattern `{regex}` not found at {HEAD_SHA})"
    _, path, num, _rest = line.split(":", 3)
    return f"{path}:{num}"


_PARENT: dict[str, str | None] = {}


def parent_of(sha: str) -> str | None:
    if sha not in _PARENT:
        out = git("rev-parse", "--short", sha + "^").strip()
        _PARENT[sha] = out or None
    return _PARENT[sha]


def run_text(test: str, pre_commit: str | None = None, predates_v2: bool = False) -> tuple[str, bool, bool]:
    """Text, passes-on-HEAD, fails-before.

    `pre_commit` is the parent of THIS row's first fix commit: the result measured there is this row's proof.
    Another row's pre-fix result for the same file is never used (2026-10-05: one "pre" per file let SPEC-X4's
    run on 01be063 replace the historical proof of HX E-F2 and HX F-4.2)."""
    path = test.split("::", 1)[0]
    r = RUNS.get(test) or RUNS.get(path)
    if r is None:
        return f"`{test}` (not run in this session)", False, False
    head = r.get("head") or r.get("main")
    by_commit = r.get("pre_by_commit") or {}
    if pre_commit and pre_commit in by_commit:
        pre = by_commit[pre_commit]
    elif not pre_commit and (r.get("pre") == "historical" or predates_v2):
        pre = "historical"
    elif "pre_base" in r and not pre_commit:
        pre = r["pre_base"]  # a fix that predates v2: the same file measured on the pre-v2 base
    elif "pre" in r and not by_commit:
        pre = r["pre"]  # a runs file written before per-commit results
    else:
        ok = head is not None and head[2] == 0 and head[0] > 0
        return (f"`{test}` HEAD {head[0]}p/{head[1]}s/{head[2]}f; pre-fix not measured for this row's fix"
                if head else f"`{test}` (not run in this session)"), ok, False
    ok_head = head is not None and head[2] == 0 and head[0] > 0
    if head is None:
        # Named by a resolution but absent from this HEAD (deleted or renamed since): not proof.
        return f"`{test}` absent at HEAD (not run)", False, False
    if pre == "historical":
        # The fix predates 6a240767, so the pre-fix engine is not in this repository (shallow history);
        # the failing reproduction is the job/probe recorded in the source ledger (reproduction column).
        return (f"`{test}` HEAD {head[0]}p/{head[1]}s/{head[2]}f; pre-fix: fix predates 6a240767, "
                "fail-before = the recorded reproduction", ok_head, True)
    fails_pre = pre is None or pre[2] > 0
    pre_t = "collection error (module absent)" if pre is None else f"{pre[0]}p/{pre[1]}s/{pre[2]}f"
    return (f"`{test}` HEAD {head[0]}p/{head[1]}s/{head[2]}f; pre-fix {pre_t}", ok_head, fails_pre)


ROWS: list[dict] = []


def R(ids, cls, scope, issue, repro, root, oldfix, status, area, prev="", test="", appl="", locs="",
      sig="", note=""):
    ROWS.append(dict(ids=ids, cls=cls, scope=scope, issue=issue, repro=repro, root=root, oldfix=oldfix,
                     status=status, area=area, prev=prev, test=test, appl=appl, locs=locs, sig=sig,
                     note=note))


# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# A. Evidence retrieval and gating (register §A; workstream W2/W3)
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
R("EV-1, C5-9, OM-48, OM-49", "ER GO", "ENGINE",
  "Retraction check does nothing: local retraction log empty, every article stamped `not_listed_locally`; retraction disclosure key removed from bundles 10-02/10-03",
  "evidence_retraction_log 0 rows; 258/258 articles not_listed_locally; warning fired 0/21 (D2 S1)",
  "PG/infrastructure/evidence_retriever.py retraction block; PubMedService built without DB session (pubmed_service.py:660-690); policy `retraction_freshness_requirements: {}`",
  "none", F, "evidence",
  appl="YES: disclosure still gated on `unknown_status == 'disclose'` and all three v2 bundles carry `{}`",
  sig=r"retraction_freshness_requirements.get\(\"unknown_status\"\)",
  locs="app/services/rehab/pubmed_service.py:660-690;policy_bundles/uzcure-rehab-policy-2026-10-03.staging.json",
  note="Codex: publication-type exclusion is active (P1 not P0). Fix must not add a hardcoded list; needs a real retraction source or a truthful disclosure under every policy.")
R("EV-2, C5 long-form screen", "ER GO", "ENGINE",
  "Literal-word relevance screen discards on-topic PubMed evidence",
  "df81cf0a: 0/10 cached abstracts kept; successful runs trimmed 10→5/7",
  "PG/infrastructure/evidence_retriever.py:272-277, 729-769, 1530-1543 (word-overlap screen, `_RELEVANCE_NOISE`)",
  "rehab-engine 2c9253c (W3)", E, "evidence",
  prev="194b4a3 (W3 port) + fa035f3 deleted the screen and its word lists", test="tests/unit/test_retrieval_roots_w3.py; tests/unit/test_question_reaches_pubmed_unscreened.py",
  locs="PG/infrastructure/evidence_retriever.py:272-277,729-769")
R("EV-3", "ER GF", "ENGINE", "Drug ANDed into exercise questions with no relaxed form",
  "aa715cc2: `(stretching) AND ((baclofen))` 0 hits; without drug 6", "evidence_retriever.py:627-646, 784-794",
  "2c9253c (W3)", E, "evidence", prev="194b4a3: drug-free form after drug forms find nothing (`+drug_qualifier_dropped`)",
  test="tests/unit/test_retrieval_roots_w3.py")
R("EV-4, C1-1, D-4, OM-55, OM-56, F1, F2, E-01", "GF", "ENGINE",
  "One unresolved REQUIRED evidence question (or a cap-dropped one) stops the whole job after paid Call 1",
  "aa715cc2, df81cf0a failed after Call 1 although other questions had 13/8 articles",
  "PG/application/candidate_pipeline.py:3451-3490 `coverage_stops`; PG/policy/execution_contract.py:38-47",
  "rehab-engine 4d7e4a1 (W2)", E, "pipeline",
  prev="8f0cbf3: missing source → `required_evidence_coverage_gap` / `required_evidence_not_searched` DOCTOR_ATTENTION; no policy can stop on it",
  test="tests/unit/test_per_question_evidence_coverage.py; tests/unit/test_candidate_evidence_failure_kind.py",
  sig=r"required_evidence_coverage_gap",
  note="The dedicated staging replay tests/bench/test_staging_failed_job_replay.py (3 recorded failed jobs) is tracked as row V2-T1.")
R("EV-5, TD1, OM-51, F3", "GF RP", "ENGINE",
  "Post-verify coverage stop discards fully paid verified plans (withheld rows counted)",
  "a0ec0a4d ($0.47, 3 calls); 92948104, 82494bd6 (16% of a day's spend)",
  "PG/application/recommendation_coverage.py:258-270; candidate_pipeline.py:5161-5188",
  "4d7e4a1 (W2)", E, "pipeline",
  prev="8f0cbf3: withheld rows never decide a need; uncovered need → `unresolved_intake_coverage` DOCTOR_ATTENTION (contract recommendation-coverage/2)",
  test="tests/unit/test_recommendation_coverage.py; tests/replay/test_staging_replay.py",
  note="Replay of a0ec0a4d produces a plan on HEAD (COMPARISON-OLD-vs-NEW.md).")
R("OM-52", "GO", "ENGINE",
  "Coverage gate fails open: 98889e1b delivered an exercise in CLINICAL_EVIDENCE_GAP with no linked need",
  "deep-1 measured on 98889e1b", "PG/application/recommendation_coverage.py:197-270", "none", T, "verifier",
  appl="region changed by W2 (8f0cbf3); fail-open for unlinked delivered items not re-proven on HEAD",
  locs="PG/application/recommendation_coverage.py:197-270")
R("EV-6, C4-6, C4-7, DPB-6, C6-3, OM-17, OM-19", "RF RP", "ENGINE",
  "Failure classes/messages false: 16/24 kinds transient-retryable (paid Retry re-buys), typed timeout reported transient, deadline unclassified, 404 model → account retry, Retry replays to same stop",
  "a0ec0a4d classed transient with no search; C4/C6 replays",
  "app/services/generation_episode.py:327, 504-505; technical_failure.py:16-58, 82-85, 147-158; llm_error_classifier.py:272-277; candidate_checkpoint.py:108-119",
  "rehab-engine b5f57d0 (W2)", E, "jobs",
  prev="8f0cbf3: CANDIDATE_TECHNICAL_KINDS (every kind classed, unlisted → not retryable); typed codes win; GENERATION_DEADLINE_REACHED resets nothing; 404 → PROVIDER_REQUEST_INVALID",
  test="tests/unit/test_failure_codes_tell_the_truth.py")
R("EV-7, W3-EV7", "ER TK", "ENGINE",
  "Over-retrieval: 50 articles retrieved, 4 cited; 82-92% of evidence bytes sent to Call 2 never cited; cap chose by publication type then year",
  "R5 (live audit A); W3: author+verifier each received 12 PMIDs, cited 1",
  "candidate_pipeline.py evidence cap (rerank_evidence_by_strength)", "none", T, "evidence",
  prev="e9dbf85: select_by_relevance_rank (PubMed rank per question, cap 12); 41f64e6 deleted the reranker",
  test="tests/unit/test_author_request_carries_what_the_author_needs.py",
  note="Selection fixed and tested offline; the cited/sent ratio is not re-measured live (milestone cases were 43-47 words). Needs a live measurement row, not more code.")
R("EV-8", "ER XO", "ENGINE", "Evidence dropped silently along the funnel (296→289→258→153→23)",
  "D2 S3", "evidence_retriever.py (no per-question counts)", "rehab-engine be92479 (W3)", E, "evidence",
  prev="de7da9e: per-question retrieval_summary (retrieved/kept/dropped, dropped_by_reason, empty_reason)",
  test="tests/unit/test_retrieval_roots_w3.py")
R("EV-9", "ER", "ENGINE", "Population and phase never sent to search nor screened", "32/32 searches (D2 S20)",
  "query builder", "none", O, "evidence",
  appl="YES by design: W3 (194b4a3) keeps population/phase out of the PubMed query; Codex: applicability is screened by the verifier",
  note="Decision: keep (precision via verifier) or add them as optional query forms.")
R("EV-10, OM-58, OM-61(pre-ingest list)", "ER LT", "HOST",
  "Weekly pre-ingest cache never used; pre-ingest driven by a hardcoded ~40-condition list; no negative cache, new TLS client per search",
  "30 rows written, used by 0/36 retrievals", "app/services/background_scheduler.py:485-497 (host); exact_pubmed_cache.py:103",
  "none", NA, "host (outside v2)",
  appl="pre-ingest job and its condition list live in the host scheduler; `background_scheduler.py` absent from v2 (grep 0 hits for pre_ingest in app/). Negative-cache half: see OM-58N",
  locs="app/services/background_scheduler.py")
R("OM-58N", "ER LT", "ENGINE", "No negative cache: an empty question re-queries NCBI on every job; sequential efetch",
  "A3 D7/D8 code reading", "app/services/exact_pubmed_cache.py:103; app/services/rehab/pubmed_service.py:863-864",
  "none", F, "evidence", locs="app/services/exact_pubmed_cache.py:103;app/services/rehab/pubmed_service.py:863-864")
R("C-5", "TK HC", "ENGINE", "The verify prompt promises a provenance-completion repair for every author statement; the server buys it only for some, so the model is told about work that does not happen",
  "omission report v4 §E (C-5)", "verify prompt PROVENANCE COMPLETION section", "none", F, "prompts")
R("audit-3 D2-2", "TK", "ENGINE", "Call 1's routing key hashes the wire schema whose source-id enums differ per patient, fragmenting the prompt cache",
  "audit-3 D2-2; omission report v4 §E", "candidate_pipeline._assess routing key", "none", F, "budget")
R("audit-2 C.6-1, AUDIT-MAIN Q20", "TK EL", "ENGINE", "Date and number arithmetic (calendar fields) is sent to the verifier, refused, and then bought again as a paid repair",
  "audit-2 C.6-1 (= AUDIT-MAIN Q20); omission report v4 §E", "verification of scheduling metadata", "none", F, "verifier")
R("audit-2 C.6-2", "TK TR", "ENGINE", "Wrong-script leaves are turned into a synthetic repairable verdict that buys a repair and a recheck",
  "audit-2 C.6-2; omission report v4 §E", "language/script repair path", "none", F, "verifier")
R("audit-7 §35, audit-7 F6", "RF LT", "ENGINE", "NCBI retries (3 × 15 s × 3 requests) can use up the 60 s evidence window; the window's expiry stops the job and discards questions already answered",
  "audit-7 §35 (POSSIBLE, source label); omission report v4 §D", "app/services/rehab/pubmed_service.py:94, 863",
  "none", F, "evidence", locs="app/services/rehab/pubmed_service.py:94;app/services/rehab/pubmed_service.py:863")
R("EV-11, DPB-4, C5-5, DPB-7, DPB-8", "XO ER", "ENGINE",
  "Retrieval audit incomplete: widening_applied always True, NCBI translations unrecorded, Source-0 key token-sorted (left/right collide) and blind to terms, MAX_AGE=0 disables caches, abstract truncation unmarked",
  "69/69 widening_applied; C5 replay of key collision", "evidence_retriever.py:1505-1512; pubmed_service.py:874-877, 571; cached_evidence_store.py:70-74; config.py:785-794",
  "2c9253c (W3)", E, "evidence", prev="194b4a3", test="tests/unit/test_retrieval_roots_w3.py")
R("EV-12", "ER", "ENGINE", "Exact-cache key includes current year", "exact_pubmed_cache.py:47", "—", "none", NA,
  "evidence", appl="NO: disproved (register v3/DB, Codex): the year is part of the query date range, so it must be in the key")
R("C5-1", "GF ER", "ENGINE", "Diacritic in condition (Guillain-Barré, Ménière) empties retrieval → EV-4 stop",
  "C5 replay; `has_searchable_terms` False for any non-ASCII letter", "evidence_retriever.py:239-240, 1103-1112",
  "2c9253c (W3)", E, "evidence", prev="194b4a3: script test by Unicode name, NFKD fold", test="tests/unit/test_retrieval_roots_w3.py")
R("C5-2, OM-60", "GF MO", "ENGINE", "Diacritic/empty intervention raises untyped ValueError cancelling sibling searches (Call 1 schema has no minLength)",
  "C5 replay", "evidence_retriever.py:677-679, 999, 1114-1119; llm_functions.py:526-528", "2c9253c (W3)", E, "evidence",
  prev="194b4a3: unreadable forms skipped, empty intervention searches condition, `query_unsearchable` audit", test="tests/unit/test_retrieval_roots_w3.py")
R("C5-3", "GF", "ENGINE", "Slow/failed evidence-cache read fails the job after paid Call 1; L1 TTL race; stale row TypeError",
  "code + C5 probe", "evidence_retriever.py:844-847, 1161-1182, 1393-1421; cached_evidence_store.py:97-99",
  "2c9253c (W3)", E, "evidence", prev="194b4a3: read timeout = recorded miss + live search; L1 lock", test="tests/unit/test_retrieval_roots_w3.py")
R("E1-1, OM-57", "LT RF", "ENGINE", "One NCBI 429 with long Retry-After stalls every evidence search (probe 600 s)",
  "E1 probe", "ncbi_rate_limiter.py:65-71, 146-169; pubmed_service.py:136-151", "2c9253c (W3)", E, "evidence",
  prev="194b4a3: shared cooldown capped at the 12 s budget; `NcbiPacingWaitExceeded`", test="tests/unit/test_retrieval_roots_w3.py")
R("E1-2", "GF", "ENGINE", "Redis outage makes every PubMed search fail before HTTP", "E1 test",
  "ncbi_rate_limiter.py:99-106, 202-220", "2c9253c (W3)", E, "evidence",
  prev="194b4a3: local pacing fallback; 'reported as missing evidence' half NOT REPRODUCED (surfaces as EVIDENCE_SOURCE_UNREACHABLE)",
  test="tests/unit/test_retrieval_roots_w3.py")
R("N7, OM-59", "ER", "ENGINE", "In-memory (L1) evidence-cache hit bypasses the max-age gate", "X-codex code reading",
  "app/services/cached_evidence_store.py:108-115", "none", E, "evidence", prev="686b05b",
  test="tests/unit/test_in_memory_evidence_cache_honours_max_age.py")
R("W3-1", "ER GF", "ENGINE", "A query form returning only unusable articles ended the search before a later usable form",
  "found during W3/v2 review", "evidence_retriever._search_pubmed loop break on raw articles", "none", E, "evidence",
  prev="40fff85", test="tests/unit/test_unusable_first_form_does_not_end_the_search.py")
R("L4 (W5 finding)", "GF RF", "ENGINE", "Spent generation budget reported as EVIDENCE_SOURCE_UNREACHABLE (0-s timer, no source contacted)",
  "W5 release gate: resumed job with 13 s left", "candidate_pipeline.py retrieval step", "none", E, "pipeline",
  prev="de8c66f: GenerationDeadlineReached before retrieval", test="tests/unit/test_a_spent_generation_budget_is_not_an_evidence_outage.py")
R("L1 (W3 finding 3), OM-62, W4-g", "RM XC", "ENGINE",
  "Clinical vocabulary in code: `_NARRATIVE_STOPWORDS`, `_RELEVANCE_NOISE`, `_CONDITION_STOPWORDS` (initials gave empty targets pfl/sgs/fdp)",
  "live targets; code", "evidence_retriever.py:272-329; exercise_repo.py:578-709", "none", E, "registry",
  prev="fa035f3 (retriever lists deleted), 921286f (condition stopwords deleted)",
  test="tests/unit/test_question_reaches_pubmed_unscreened.py; tests/independence/test_no_hardcoded_clinical_data.py")
R("L2, W7-1 examples", "XC AC", "ENGINE",
  "Clinical examples in model-facing prompts/schemas (knee arthroplasty, stroke, COPD, bleeding, 'pain <3/10', acute-condition examples)",
  "guard over every stage's prompts/schemas", "llm_functions.py:553, 563, 1452; entities.py:435, 618, 910; api/schemas.py:25",
  "none", E, "prompts", prev="22b6fb2 (W7 stage-1 lists), 42eb7a7 (sweep + guard)",
  test="tests/independence/test_model_facing_text_carries_no_clinical_vocabulary.py")
R("C1-3", "GF MO", "ENGINE", "Duplicate `query_id` or whitespace-only reason stops the job", "C1 test",
  "PG/application/evidence_need_routing.py:19-24", "none", F, "evidence", sig=r"Evidence needs require unique identities",
  appl="YES: v2 only narrowed the accepted states (C1-2); a duplicate query_id still raises ValueError")
R("C1-4, OM-53", "ER GO", "ENGINE", "SUPPLEMENTARY gaps / SUPPORTED needs neither searched nor disclosed (140ceb02 0-article pack)",
  "C1 code; deep-6 S4b live", "PG/application/evidence_need_routing.py:25-33", "none", F, "evidence",
  locs="PG/application/evidence_need_routing.py:25-33")
R("OM-50", "GF ER", "ENGINE", "Splice wording makes every Call 1 question REQUIRED (39/39), driving retrieval volume",
  "cov-C3 live 21 jobs", "candidate_pipeline.py:5283-5285, 5303-5304", "none", T, "prompts",
  appl="the stop it caused is ELIMINATED (EV-4); the all-REQUIRED share is not re-measured on HEAD (W7 changed the splice)",
  locs="PG/application/candidate_pipeline.py:5283-5285,5303-5304")
R("OM-54", "GF", "ENGINE", "Author abstention over a non-empty pack stops the job after 2 paid calls", "A3 D1 path",
  "candidate_pipeline.py:3532-3555", "none", T, "pipeline",
  appl="W2 changed this region; abstention over a non-empty pack is not covered by a named test",
  locs="PG/application/candidate_pipeline.py:3532-3555")
R("UA-5", "DP ER", "ENGINE", "No cross-job single-flight on evidence-cache fill: concurrent misses refetch PubMed",
  "uzcure requirement-review (code)", "app/services/cached_evidence_store.py; app/services/exact_pubmed_cache.py", "none", F, "evidence",
  appl="YES: v2 (W3) changed only unreadable-row handling in exact_pubmed_cache.py; no single-flight exists")
R("A06-4", "ER", "ENGINE", "Legacy cache reader ignores `suppressed`", "astra paired test",
  "evidence_retriever.py:1583-1586, 1666-1702", "none", T, "evidence",
  appl="the legacy domain-only path was deleted in fa035f3/41f64e6; whether this reader went with it needs the paired test re-run",
  locs="PG/infrastructure/evidence_retriever.py:1583-1586,1666-1702")
R("C5-4", "ER", "ENGINE", "Prompt states the search order backwards; the full-question form ran 0/36 times", "LIVE (C5)",
  "llm_functions.py search-order sentence", "none", T, "prompts", appl="W3 changed query forms; prompt sentence not re-checked")
R("E2-3", "ER", "ENGINE", "MeSH PubMed path unreachable for the engine (dead code)", "E2 code", "app/services/rehab/pubmed_service.py",
  "none", F, "evidence", appl="file present (changed by W3 only in pacing/audit)")
R("UA-12, E1-3", "XL", "PLAT", "Redis allkeys-lru can evict NCBI limiter keys; staging/prod separate NCBI pacing", "config read",
  "host Redis config", "none", NA, "platform", appl="host Redis/NCBI configuration, not engine code")

# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# B. Registry, exercises, media (register §B; W4)
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
R("RG-1, OM-63", "RM SP", "ENGINE", "Call 1 targets exercises from bare names, no condition/specialty (off-specialty picks)",
  "cb795dc4 TKA gait row for stroke; ru 7/14 off-specialty", "PG/infrastructure/exercise_repo.py:504; candidate_pipeline.py:5366-5370",
  "rehab-engine 5e18116 (W4)", E, "registry", prev="921286f: task phrases resolved against registry, restricted to case conditions/specialties",
  test="tests/unit/test_registry_roots_w4.py", note="Recall under the new Call 1 phrase output not verified live.")
R("RG-2, W4-c", "RM SP", "ENGINE", "Pool fill orders by exercise ID under 40-row cap (quality_score=100, difficulty_rank NULL on all rows)",
  "NEURO_OVERGROUND_GAIT_001 cut at 185/327; 10/10 pools replayed", "exercise_repo.py:51-73, 163-169, 360-378, 430",
  "5e18116 (W4)", E, "registry", prev="921286f: relevance ranking; region spread only within equal-rank tiers",
  test="tests/unit/test_registry_roots_w4.py", note="Replay effect mixed; NEURO_OVERGROUND_GAIT_001 still not offered on recorded cb targeting.")
R("RG-3, C-7, W4-d", "RM GO", "ENGINE", "Call 2 invents exercises without a gap reason; nothing compares them with the pool; bind_media relabels out-of-pool ids",
  "ru plan 0 registry/5 AI; 26/64 AI-written", "llm_functions.py:1195-1199; entities.py:491; candidate_pipeline.py:777-779, 3753-3759",
  "5e18116 (W4)", E, "registry", prev="921286f: `registry_gap_reason` + AI_EXERCISE_REGISTRY_REVIEW finding; unoffered id → REGISTRY_BINDING_MISSING",
  test="tests/unit/test_registry_roots_w4.py", sig=r"AI_EXERCISE_REGISTRY_REVIEW",
  note="W4 added a new whole-job stop (REGISTRY_BINDING_MISSING) for an unoffered id: tracked as row V2-N1.")
R("RG-4, TD21(part)", "TK", "ENGINE", "Full exercise catalogue (2,424 names, ~20k tokens) sent to Call 1", "L1 §6",
  "candidate_pipeline.py:5317, 5366", "5e18116 (W4)", E, "registry",
  prev="921286f + 182002a; live milestone assess input 31,448 → ~11,180 tokens",
  test="tests/unit/test_registry_roots_w4.py; tests/unit/test_registry_names_are_cacheable.py")
R("RG-5, OM-72, F18", "VM", "DATA", "No internal video can reach a plan: 0/959 verified videos have a content review; approval waits on 76/76 media questions",
  "0/20 bound live; milestone 2026-10-04: 0/396 offered rows content-reviewed", "registry data; media_binding.py:94-122",
  "none", O, "media", appl="YES (data): engine reports `unavailable` truthfully and never blocks generation (live milestone 14/14 exercises bound)",
  note="Owner: content-review the registry videos; D-3 (video before Call 2 vs after verify).")
R("RG-6, OM-73", "VM", "ENGINE", "Media state vocabulary differs from mandate; `unavailable` conflates awaiting-review and no-video; doctors see 'placeholder'",
  "L1 §9; fin-E5", "PG/application/media_binding.py; candidate_pipeline.py:786, 798", "none", F, "media",
  locs="PG/application/media_binding.py;PG/application/candidate_pipeline.py:786,798")
R("RG-7", "TK", "ENGINE", "With 0 registry rows used, the whole 40-row pool goes to Call 3 (+11.3k tokens)", "84b2265e",
  "candidate_pipeline.py:5576-5577", "5e18116 (W4)", E, "registry", prev="921286f", test="tests/unit/test_registry_roots_w4.py")
R("RG-8, OM-64", "RM TR", "DATA", "21 canonical names drift from the source CSV ('→' artefacts); seeder insert-only so drift never heals",
  "DB vs CSV diff", "data/registry-import/exercise_registry_v5_2461.csv", "none", F, "data",
  locs="data/registry-import/exercise_registry_v5_2461.csv")
R("RG-9", "RM", "HOST", "Registry deploy check compares IDs/locales only", "code", "check_canonical_registry_integrity.py (host scripts)",
  "none", NA, "host (outside v2)", appl="script not in the v2 tree (git ls-files)")
R("RG-10", "RM", "DATA", "44 duplicate-name groups take pool slots", "L1 §7", "registry data", "none", F, "data")
R("RG-11, OM-66", "TR", "DATA", "Latin acronyms/script in uz-Cyrl and ru instructions and display names", "L1 §8; fin-E3",
  "registry content", "none", F, "data")
R("RG-12", "TK", "ENGINE", "Stored instructions sent to Call 2 then re-inserted by the server", "11.9-24.5 KB/job",
  "entities.py:336-347", "none", O, "registry",
  appl="YES, kept on evidence (e9dbf85): for 125/840 offered rows the instruction is the only description of the movement")
R("DB-6", "LT PG", "ENGINE", "Active catalogue read 2-3 times per job, uncached", "E", "exercise_repo.py:197-209, 263-270",
  "5e18116 (W4)", E, "registry", prev="921286f: one per-job index snapshot", test="tests/unit/test_registry_roots_w4.py")
R("DD-3, OM-65", "RM SP", "DATA", "Registry clinical metadata only in the DB; pinned CSV has none (986 rows no conditions), a rebuilt DB loses it",
  "dep-DD + fin-E3", "start.sh:72; registry CSV", "none", F, "data")
R("DD-8", "RM PG", "ENGINE", "A registry row used by a plan can be deactivated (trigger checks unused table)", "dep-DD",
  "migration trigger", "none", F, "migrations")
R("UA-7, OM-67", "RM", "ENGINE", "Pool filters `is_active` only, not `approval_status`; v832 defaults let unreviewed inserts reach the pool",
  "code; live defaults", "PG/infrastructure/exercise_repo.py:84, 206, 490", "none", T, "registry",
  appl="exercise_repo.py rewritten by W4; approval_status filter not verified",
  locs="PG/infrastructure/exercise_repo.py:84,206,490")
R("UA-8", "XC", "ENGINE", "Pool default 50 in repository vs 40 in pipeline", "code", "exercise_repo.py vs candidate_pipeline", "none", T, "registry")
R("OM-69", "RM", "ENGINE", "No NFC normalisation in registry name matching (U+02BB in 1,321 uz names)", "deep-4",
  "PG/application/registry_targeting.py:13", "none", T, "registry", locs="PG/application/registry_targeting.py:13",
  appl="registry_targeting.py changed by W4")
R("OM-71", "RM GO", "ENGINE", "Comment claims contraindications are server-filled from the registry; no such function", "121cdb3c",
  "PG/application/patient_projection.py:108-113", "none", F, "registry", locs="PG/application/patient_projection.py:108-113")
R("OM-68", "VM XO", "HOST", "/health `videos_verified` from an unused in-process cache", "fin-E1", "app/main.py:269; db_exercise_registry.py",
  "none", NA, "host (outside v2)", locs="app/main.py")
R("E3-1, E3-2, E3-3, E3-4, E3-5, E3-6, E3-7, E3-8", "VM RM", "HOST",
  "Hardcoded registries outside the engine path: placeholder video entries, 404 links/`has_video` wrong, seed route overwrites 233 rows, post-sternotomy rule route",
  "E3 replay", "video_registry.py; db_seeder.py; /api/exercises/registry/*", "none", NA, "host (outside v2)",
  appl="routes and seeder not in v2 (db_seeder.py absent); video_registry.py is present but not on the generation path (E3: outside engine path)",
  locs="app/services/db_seeder.py")
R("C5-10, C5-11, UA-9, UA-10", "VM PF", "ENGINE",
  "Media: video importer dials IPv6 first; doctor videos stored base64 in Postgres; full decrypt per byte range; no clip start/end contract",
  "code", "media import/content routes", "none", F, "media")

# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# C. Model calls, verifier, prompts, cost (register §C; W1, L11, L12, e9dbf85)
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
R("LM-1, D-2, OM-36", "HC RF TK", "ENGINE",
  "Up to five physical calls: the policy requires a recheck after any repair; '3 calls' check compares a constant; date arithmetic / wrong-script leaves become paid repairs",
  "4/19 jobs 5 calls; 2ef18d9e repair+recheck fixed nothing ($0.082)", "PG/policy/execution_contract.py:25-33; candidate_pipeline.py:6017-6025",
  "none", O, "verifier",
  appl="YES: execution_contract.py still raises 'A repair requires exactly one independent recheck'; logical calls ≤3 hold (replay 24/24, live 4/4 = 3 physical)",
  sig=r"A repair requires exactly one independent recheck",
  note="D-2: repair + mandatory recheck vs at most one bounded repair with no second verifier.")
R("LM-16", "MO", "ENGINE", "Repair prompt says no second verification is promised while the code always rechecks", "4/4 repair jobs rechecked",
  "llm_functions.py:1742; candidate_pipeline.py:4304", "none", F, "prompts",
  sig=r"no second model verification is promised", locs="PG/application/llm_functions.py:1742")
R("LM-2, C1-9, OM-82, C8-11", "LF FM", "ENGINE",
  "Call 1's structured reading is stripped (facts become quote-only `source_excerpt`); structured-record channel unwired; IPS code survives only in unverified annotations",
  "161/161 facts quote-only; 508/508 source_excerpt", "PG/application/fact_authority.py:29-36, 52-62; worker.py:1836-1860",
  "none", F, "pipeline", prev="e9dbf85 removed the duplicated `value` copy only",
  appl="YES: v2 fact_authority still emits `authority: source_quote_only` and demotes category to source_excerpt",
  sig=r"\"authority\": \"source_quote_only\"", locs="PG/jobs/worker.py:1836-1860",
  note="Fix: wire accepted structured records (IPS codes) or delete the rules that read them; frontend fact-categories depends on it.")
R("LM-3, C3-6, OM-89(count)", "SP AC", "ENGINE", "Complexity class counts negated/duplicate facts; acute count ignores currency",
  "p141 6 negated alerts → contraindications driver; 140ceb02 no acute driver", "PG/application/candidate_budget.py:151-167, 211-216",
  "rehab-engine c6ed3cd (W7)", E, "budget", prev="22b6fb2: negated excluded, duplicates collapsed, `is_active_acute_finding`",
  test="tests/unit/test_complexity_counts_what_the_case_contains.py")
R("OM-89H", "AC GF", "ENGINE", "The acute count triggers a hardcoded HOLD (ACUTE_RISK_UNRESOLVED)", "cov-C3 TESTED",
  "candidate_budget.py:199-200, 227-233; candidate_pipeline.py:3112-3151", "none", T, "budget",
  appl="W7 fixed the count (c6ed3cd) but the HOLD rule itself is not stated fixed; needs a test that an UNCERTAIN acute finding still produces a plan with Doctor Attention",
  locs="PG/application/candidate_budget.py:199-200,227-233;PG/application/candidate_pipeline.py:3112-3151")
R("LM-4, L11", "LT TK", "ENGINE", "Effort inversion: complex case authored at medium while moderate got high (pinned author model)",
  "moderate 62.8 s vs complex 44.4 s", "candidate_budget.py:506-521; openai_provider.py:399-400", "none", E, "budget",
  prev="537e322", test="tests/unit/test_complex_authoring_never_gets_less_effort.py")
R("LM-5, C3-3", "LT TK", "ENGINE", "Stale tier timing constants buy Fast on almost every verify; tier always reserves 56.8 s for repair+recheck",
  "14/16 verifies Fast; 6/18 would fit Standard", "PG/application/service_tier_policy.py:29-50", "none", F, "budget",
  locs="PG/application/service_tier_policy.py:29-50", note="Deferred in FIX-LEDGER (needs Standard-tier timing data).")
R("LM-6, LM-22, OM-43", "TK", "ENGINE", "Author Fast switch has no effect; Fast premium 47% of spend", "16/16 author calls Fast; $5.594 of $11.796",
  "openai_provider.py:514-520, 1222-1234", "none", O, "provider",
  appl="YES, decided on evidence (2b65484): keep author on Fast while the global switch is on (Standard endangers 180 s)")
R("LM-7, C4-1, L12, TD21, OM-38", "TK", "ENGINE",
  "Verify never reads the prompt cache (per-job schema enums, per-request routing key); cache-write premium paid on all input",
  "0 cached in 23 verify/recheck calls; $0.553 wasted", "verifier_source_contract.py:103-136; openai_provider.py:412-414; assessment_source_contract.py:26-39",
  "none", O, "verifier", prev="c855065: one routing key, one localization branch pair, verify request -25%",
  test="tests/unit/test_verify_request_carries_nothing_twice.py",
  appl="YES (partially fixed): live milestone 2026-10-04 verify read 0 cached tokens on 4/4 jobs (COMPARISON-OLD-vs-NEW.md)",
  note="Remaining per-request claim-path/source enums kept by forensic ledger L-12; removing them is the owner's decision.")
R("LM-8, W1-f, PL-7", "GO", "ENGINE", "Verifier cannot report omissions in domains Call 1 never declared (e.g. diet for diabetic case 121cdb3c)",
  "R11; L1 §21", "verifier_source_contract.py:111; llm_functions.py:1674-1700", "none", O, "verifier",
  prev="declared-need omission derived server-side", test="tests/unit/test_an_omitted_declared_need_is_detected_without_a_verifier_channel.py",
  appl="YES for undeclared domains (product decision); declared-need omissions detected (test passes; pre-fix 1p/3f)")
R("LM-9, A01-2, F6", "GO", "ENGINE", "A verifier-refused item inside a dict section is delivered unmarked", "f03ecbe8 diet recommendation",
  "candidate_pipeline.py:1712-1717, 3944-3961", "rehab-engine f6225e3 (W1)", E, "verifier", prev="fe062fc: `_section_leaves` per field",
  test="tests/unit/test_a_refused_item_inside_a_section_is_never_delivered_unmarked.py")
R("LM-10, A01-3, F7", "GO", "ENGINE", "A recheck's dissent on unchanged paths is discarded silently", "9165eaad",
  "candidate_pipeline.py:4355-4381", "f6225e3 (W1)", E, "verifier", prev="fe062fc: `verification_dissent` finding (4 languages)",
  test="tests/unit/test_a_recheck_dissent_reaches_the_doctor.py")
R("LM-11", "MO", "ENGINE", "Verifier verdicts differ run to run (exercise rejection 0/4 vs 4/4; duration rejected 12/18)",
  "R20; Codex: 21/21 verifier inputs distinct (retitled P2)", "Call 3 + author prompt tells it to mark the timeline unsupported",
  "none", F, "verifier", note="Root partly upstream (LM-12). No determinism test exists.")
R("LM-12", "MO", "ENGINE", "Run-to-run variance starts in Call 1 sampling (no seed; LLM_TEMPERATURE never read)",
  "facts Jaccard 0.19-0.53; 2/12 identical runs failed", "PG/infrastructure/openai_provider.py:490-507", "none", F, "provider",
  locs="PG/infrastructure/openai_provider.py:490-507")
R("LM-13, OM-83", "GO", "ENGINE", "Call 3 coverage gaps: progression/monitoring not named, no dose check, empty reason_codes allowed",
  "A §4; cov-C3", "PG/application/llm_functions.py:1539-1556, 1687", "none", F, "prompts",
  locs="PG/application/llm_functions.py:1539-1556,1687")
R("LM-14, E-02", "GO", "ENGINE", "Call 1 never plans medicine/diet evidence needs (0 drug-interaction questions despite baclofen + gabapentin)",
  "R4; cb795dc4", "Call 1 assessment prompt", "none", F, "prompts",
  note="Fix must be a prompt contract (no hardcoded drug lists).")
R("LM-15, W7-5", "GO", "ENGINE", "Hardcoded provenance states shown as 'needs review' on verified claims", "381/381 rows uncertain",
  "claim_provenance_projection.py:174-176", "rehab-engine de6e83a (W7)", E, "verifier",
  prev="22b6fb2: applicability/conflict derived from SUPPORTED; freshness stays 'unknown' (decided, true)",
  test="tests/unit/test_provenance_states_follow_the_verdict.py")
R("LM-17", "LT", "ENGINE", "Nothing reserves verify time before author (author gets all remaining time)", "TD13 code",
  "PG/application/candidate_budget.py:551-553", "none", F, "budget", locs="PG/application/candidate_budget.py:551-553")
R("LM-18, OM-22", "RF DP", "ENGINE", "429 retries synchronised when Retry-After is stated (jitter only on default backoff); admission counts jobs not provider rate; stage retry backoff fixed 1 s",
  "forensic: 18×429 → 7 failed jobs", "PG/infrastructure/rate_limit_retry_provider.py:54, 283-288; candidate_recovery.py:379", "none", F, "provider",
  locs="PG/infrastructure/rate_limit_retry_provider.py:54,283-288;PG/application/candidate_recovery.py:379")
R("LM-19, OM-28, TD17", "XC", "ENGINE", "Six config sources choose the model; preflight probes gpt-5.4; ledger names one model for three; `ai_provider='claude_v2'`",
  "worker logs running=gpt-5.4 on 23/23 jobs", "openai_provider.py:144-148, 256, 339; ledger_writer.py:191; plan_writer.py:452",
  "none", F, "provider", locs="PG/infrastructure/openai_provider.py:144-148,256,339;PG/infrastructure/ledger_writer.py:191")
R("LM-20, OM-37, OM-39", "TK", "ENGINE", "Duplicated prompt content: quote=value, 20-30 KB re-sent to verify, disclosure text twice, full plan_schema in every repair, vocabulary after the case (never cached)",
  "A §13-14", "Call 2/3 builders; candidate_pipeline.py:6107, 5333-5340", "none", E, "prompts",
  prev="e9dbf85 (facts/registry once), c855065 (verify nothing twice)",
  test="tests/unit/test_author_request_carries_what_the_author_needs.py; tests/unit/test_verify_request_carries_nothing_twice.py",
  note="Residuals not covered: full plan_schema in repair (OM-37), vocabulary order (OM-39) → row V2-R1.")
R("V2-R1 (OM-37 residual)", "TK", "ENGINE", "Repair message carries the full plan_schema (~4k tokens)",
  "A2 H3", "candidate_pipeline.py:6107", "none", F, "prompts", locs="PG/application/candidate_pipeline.py:6107")
R("OM-39", "TK", "ENGINE", "Call 1 registry vocabulary placed after the case (sort_keys), so it is never cached", "live-A A6 measured",
  "candidate_pipeline.py:5333-5340, 5374", "none", E, "prompts", prev="921286f (no names in Call 1) + 182002a (static prefix holds no patient text)",
  test="tests/unit/test_registry_names_are_cacheable.py")
R("LM-21, OM-44, OM-46", "XO PF", "ENGINE", "Call ledger lacks result-consumed and fallback-reason; tier decision only in encrypted JSON; no explicit logical-call id",
  "R16; 32/32 generation_failed rows lack model/tokens", "PG/infrastructure/call_recorder.py:433; models/plan_generation_call.py",
  "none", F, "persistence", appl="call_recorder changed for RC-2 only (stream-open request id)")
R("LM-23, A04-2, A05-1, A07-1, A07-2, OM-47, F30", "RF MO", "ENGINE",
  "Dead provider adapters (Anthropic, Gemini, fallback, ~1.2k lines) with their own defects (breaker-open dispatch, usage loss, anyOf erased) and bypass of reserve_wire_budget; ANTHROPIC_API_KEY read at boot",
  "code + astra tests", "PG/infrastructure/llm_factory.py:90, 452-455; fallback_provider.py; anthropic_provider.py; gemini_provider.py",
  "none", F, "provider", locs="PG/infrastructure/fallback_provider.py;PG/infrastructure/llm_factory.py:90,452-455",
  note="Deleting the adapters eliminates A04-2/A05-1/A07-1/A07-2 with them.")
R("C3-1", "LF AC", "ENGINE", "Quote aligner restores a quote that lost its negation as 'verbatim' ('Current seizure.' in 'No current seizure.')",
  "REPLAYED by lead", "PG/application/llm_functions.py:697-728; callers candidate_pipeline.py:1566, 2808-2815", "none", F, "pipeline",
  locs="PG/application/llm_functions.py:697-728", note="P1. Negation loss is a clinical-meaning inversion.")
R("A07-3", "SV", "ENGINE", "Zero-width-space quote raises IndexError after paid Call 1", "astra direct + pipeline test",
  "PG/application/llm_functions.py:653, 668-670, 769-773", "none", F, "pipeline", locs="PG/application/llm_functions.py:653,668-670,769-773")
R("C3-2, PL-1, OM-76", "GO LF", "ENGINE", "Exercise-safety evidence question spliced out under staging policy → pain stop never set (0/76); schema description contradicts sourcing rule; null limit hidden",
  "64/64 null; 2/20 Call 1 outputs asked", "candidate_pipeline.py:5270-5305; llm_functions.py:431-443; entities.py:412-418",
  "rehab-engine 9fdf59b (W7)", E, "prompts", prev="22b6fb2", test="tests/unit/test_safety_evidence_reaches_the_live_policy.py",
  note="Codex: P0→P1. Live pain-limit fill rate not re-measured; the projection hiding null limits is row OM-75.")
R("C3-4, C3-5", "TK LT", "ENGINE", "Documented 24,576 output cap does not exist; verify/repair/recheck used a retired 65% reasoning reserve",
  "C3", "context_estimator.py:93-107, 168-170; candidate_budget.py:326-332, 544-550", "rehab-engine d97928c (W7)", E, "budget",
  prev="22b6fb2", test="tests/unit/test_the_live_verifier_gets_its_measured_reasoning_reserve.py")
R("C3-7, OM-85", "MO", "ENGINE", "Dead complexity drivers and contradicting comments ('Ask every question' vs 'minimum')", "C3",
  "candidate_budget.py:201-206; llm_functions.py:485-505", "none", F, "budget", note="FIX-LEDGER: dead reasoning table labelled only.")
R("C1-2, W1-e", "GF", "ENGINE", "Call 1 (and the verifier) may choose need_state TECHNICAL_FAILURE, ending the job", "C1 test; 0/46 live",
  "assessment_source_contract.py:20-25; recommendation_coverage.py:12-50", "b5f57d0 (W2), bdef0cf (W1)", E, "pipeline",
  prev="8f0cbf3 ASSESSABLE_NEED_STATES; fe062fc VERIFIER_NEED_STATES",
  test="tests/unit/test_failure_codes_tell_the_truth.py::test_call_one_cannot_declare_a_technical_failure")
R("C2-1, A02-F3", "HC XO", "ENGINE", "Self-check reports paid discarded and 5-call jobs as clean; counts from usage logs so unlogged calls are invisible",
  "23/23 clean incl. failures; astra 7 calls → 0", "generation_condition.py:223-237, 346-362; worker.py:2242", "146ac56 (W1)", E, "jobs",
  prev="fe062fc: `waste` (discarded paid calls, physical beyond three)", test="tests/unit/test_generation_condition_counts_paid_waste.py",
  note="A02-F3 (usage-log source) not separately tested → row V2-A1.")
R("V2-A1 (A02-F3)", "HC", "ENGINE", "generation_condition counts calls from usage logs: a call without a usage row is invisible",
  "astra SQLite test", "PG/application/generation_condition.py:223-237", "none", T, "jobs",
  locs="PG/application/generation_condition.py:223-237")
R("C6-1, A02-F2", "GO FM", "ENGINE", "Failed self-check escalation written only to `__meta`; API shows routine; approval not blocked", "C6 test",
  "worker.py:2659-2670; routes.py:1195-1196", "146ac56 (W1)", E, "approval-api",
  prev="fe062fc: top-level escalation + `self_check_awaiting_doctor` gate", test="tests/unit/test_a_failed_self_check_reaches_the_doctor_and_gates_approval.py",
  note="Frontend sender of `plan_metadata.self_check_reviewed` not built (row FE-W1d).")
R("A01-1, OM-84", "RF GO", "ENGINE", "POLICY_VIOLATION + PROVENANCE_INCOMPLETE becomes repairable UNSUPPORTED (repair bought, item kept as draft); prompt promises a repair never bought",
  "astra fixture under 561aa188 policy; f03ecbe8", "candidate_pipeline.py:6005-6013; llm_functions.py:1624-1629", "none", T, "verifier",
  appl="W1 changed citation-scope handling (not promoted); A01-1 not re-run on HEAD",
  locs="PG/application/candidate_pipeline.py:6005-6013;PG/application/llm_functions.py:1624-1629",
  note="Owner decision recorded in FIX-LEDGER: citation-only refusals not repaired.")
R("OM-41, OM-42", "TK", "ENGINE", "Medicine field-claims are 47% of verify claims; `policy_rule_ids` requested but never read (3/1,104 filled)",
  "live-A §5; deep-3", "llm_functions.py:1563, 1654-1663", "none", F, "prompts", locs="PG/application/llm_functions.py:1563,1654-1663")
R("N6", "TK", "ENGINE", "Prompt says the verifier sees only cited evidence; code also sends safety-question rows", "X-codex code",
  "llm_functions.py:1256; candidate_pipeline.py:5487-5512", "none", F, "prompts",
  locs="PG/application/llm_functions.py:1256;PG/application/candidate_pipeline.py:5487-5512")
R("A02-R1", "SV", "ENGINE", "5 source-id enums; 200 sources give 1,063 values over the provider enum limit", "schema measurement (max seen 936)",
  "PG/application/assessment_source_contract.py:27-40", "none", F, "pipeline", locs="PG/application/assessment_source_contract.py:27-40")
R("A03-O2", "MO", "ENGINE", "schema_synthesis emits 1 item for maxItems:0 (relevant after c855065's maxItems:0 branch)", "astra probe",
  "PG/application/schema_synthesis.py", "none", F, "provider", locs="PG/application/schema_synthesis.py")
R("A-doc", "MO", "ENGINE", "Domain README says extra='forbid'; entities use 'ignore'", "code", "PG/domain/README.md; entities.py",
  "none", F, "pipeline", locs="PG/domain/README.md")
R("A08-1", "RP DP", "ENGINE", "Stream close inside `wait_for` times out after response.completed: the answer is lost and a second dispatch follows",
  "astra 2 tests", "PG/infrastructure/openai_provider.py:565-578, 596, 790-813, 955-965", "none", F, "provider",
  locs="PG/infrastructure/openai_provider.py:565-578,596,790-813,955-965", note="Directly violates 'no completed response bought twice'.")
R("A08-3", "HC", "ENGINE", "app replay_provider reuses the last record forever and merges failure classes, so offline call-count proof is invalid",
  "astra tests", "PG/infrastructure/replay_provider.py:48-83", "none", F, "provider", locs="PG/infrastructure/replay_provider.py:48-83",
  note="v2's own tests/replay harness raises RecordExhausted instead; the app module is still present.")
R("A04-3", "XC", "ENGINE", "Recorded fixture returns $0.50 historical cost with replayed=False; counted in spend", "astra test",
  "PG/infrastructure/fixture_provider.py:565-604", "none", T, "provider", locs="PG/infrastructure/fixture_provider.py:565-604",
  appl="fixture_provider.py changed (7 lines) by v2; not re-run")
R("C4-8", "MO", "ENGINE", "Fixture provider has no recheck answer", "C4", "PG/infrastructure/fixture_provider.py", "none", T, "provider",
  appl="fixture_provider changed in v2; recheck answer presence not verified")
R("A06-2", "XC", "ENGINE", "Empty provider table lets bootstrap skip tier admission", "astra stub test",
  "PG/infrastructure/llm_factory.py:437-439, 548-572", "none", F, "provider", locs="PG/infrastructure/llm_factory.py:437-439,548-572")
R("UA-3, OM-45", "LT", "ENGINE", "Sync DB calls in async preflight; client chain rebuilt every 60 s without closing the old httpx pool",
  "code", "PG/infrastructure/llm_factory.py:62, 145-158, 294-322", "none", F, "provider",
  locs="PG/infrastructure/llm_factory.py:62,145-158,294-322")
R("A02-F4", "XP", "ENGINE", "Raw provider exception text passes the PHI masking filter", "astra sentinel test",
  "PG/infrastructure/rate_limit_retry_provider.py:266-306", "none", F, "privacy",
  locs="PG/infrastructure/rate_limit_retry_provider.py:266-306")
R("DPB-5, OM-18", "DP RF", "ENGINE", "classify_error matches HTTP codes as substrings; `_recoverable` uses it on local exceptions so a paid retry depends on digits in a message",
  "DB_classify: 4/6 local errors recoverable", "app/services/llm_error_classifier.py:388-396; candidate_recovery.py:125-143", "none", F, "provider",
  locs="app/services/llm_error_classifier.py:388-396;PG/application/candidate_recovery.py:125-143")
R("DPB-10", "RF", "ENGINE", "Circuit breaker half-open admits every caller, non-atomic (not on staging path)", "code", "app/services/circuit_breaker.py",
  "none", F, "provider", locs="app/services/circuit_breaker.py")
R("B08-2", "RF", "ENGINE", "tests/unit/llm_error_classifier.py (24 cases) is never collected (name lacks test_ prefix)", "collection diff",
  "tests/unit/llm_error_classifier.py; pytest.ini python_files", "none", F, "tests", locs="tests/unit/llm_error_classifier.py")

# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# D. Plan completeness and shape
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
R("PL-2", "SP", "ENGINE", "Every plan has one phase (18/18)", "R14", "llm_functions.py:1249-1251", "none", O, "prompts",
  appl="YES: staging policy asks no phase-structure question (FIX-LEDGER owner decisions)")
R("PL-3, PL-4, C-2, C-3, F11, OM-74", "GO LF", "ENGINE", "days_per_week forced integer; dose check could never fire (AI exercises delivered with no sets/reps/duration, empty instructions marked SUPPORTED)",
  "64/64 filled; 16/76 undosed", "entities.py:295, 308-320; candidate_pipeline.py:2145-2156, 2256", "rehab-engine 8a142e8 (W7)", E, "pipeline",
  prev="22b6fb2: nullable days_per_week; `exercise_dose_awaiting_doctor` finding; W4 DOSE_MISSING", test="tests/unit/test_an_unstated_dose_is_representable_and_named.py")
R("PL-5, OM-77", "GO", "ENGINE", "Medicines named in the case missing from the schedule (paracetamol ru/uz); no gate requires schedule-or-declared-omission",
  "84b2265e, 121cdb3c (Codex: disclosed, P3)", "Call 2 output; no completeness gate", "none", F, "verifier",
  note="Live test of record checks only the 'no medications' line.")
R("PL-6", "GO FM", "FE", "'This plan lists no drug interactions.' reads as a checked negative", "4/4 plans", "plan screen copy",
  "none", F, "frontend (outside v2)")
R("PL-8", "GO", "ENGINE", "start_date null on 20/20 plans; every plan needs a start-date edit before approval", "R22",
  "PG/infrastructure/plan_writer.py:1103, 1294, 1540", "none", F, "persistence",
  locs="PG/infrastructure/plan_writer.py:1103,1294,1540")
R("PL-9, A03-2b, A03-2, OM-79", "LF", "ENGINE", "Doctor projection caps facts at 80 and clips quotes at 1,000 chars with no marker",
  "astra synthetic test", "PG/application/fact_authority.py:56, 63", "none", F, "pipeline",
  sig=r"return result\[:80\]")
R("OM-78", "LF", "ENGINE", "Server overwrites a single phase's duration_days with weeks×7", "deep-3", "candidate_pipeline.py:1077-1084",
  "none", F, "pipeline", locs="PG/application/candidate_pipeline.py:1077-1084")
R("OM-80", "SP", "ENGINE", "Assess schema has no stage, symptom or rehab-needs field; goals 0/0/0/1", "live-A §4",
  "llm_functions.py:160, 834-1051", "none", F, "prompts", locs="PG/application/llm_functions.py:160")
R("OM-81, C5-6", "SV TK", "ENGINE", "Patient360 snapshot unbounded (`history_limit=None`) appended to Call 1/2; can overflow the 150-fact cap",
  "code (0 sources on staging)", "patient_context_snapshot.py:513, 646-657; patient_repo.py:204-275; worker.py:483-498", "none", F, "pipeline",
  locs="PG/infrastructure/patient_context_snapshot.py:513,646-657,695-707")
R("OM-86, E5-6, E5-13", "LF", "ENGINE", "Patient360 vitals drop 4 fields; engine-written plan_visibility_rules leave 6 columns NULL (rest days hidden)",
  "fin-E5", "patient_repo.py:443-457; plan_writer.py:602-609", "none", F, "persistence",
  locs="PG/infrastructure/plan_writer.py:602-609")
R("OM-87", "GO", "ENGINE", "Comments claim known_medications feeds safety; 0 readers", "grep", "plan_writer.py:594, 1382", "none", F, "persistence",
  locs="PG/infrastructure/plan_writer.py:594,1382")
R("C1-5, C1-6, C1-7, C1-8", "GO MO", "ENGINE",
  "Pipeline P3 set: 'could not be confirmed' disclosure overwritten twice; registry support row always SUPPORTED text; range-string default removes a refused in-range registry exercise; unmapped local exceptions recorded INVALID_JSON",
  "C1 (C1-5 LIVE)", "candidate_pipeline.py:2940, 3172, 3236; 1421-1443, 1891; 1174-1202; 2401-2417", "none", F, "pipeline",
  locs="PG/application/candidate_pipeline.py:2940,3172,3236,1421-1443,1891,1174-1202,2401-2417")
R("C1-10", "XP", "ENGINE", "'PHI-free' safety meta contains clinical text (encrypted only)", "C1", "PG/application/candidate_runner.py:821-826, 901-903",
  "none", F, "privacy", locs="PG/application/candidate_runner.py:821-826,901-903")
R("C2-2, C2-4, C2-5", "GO MO", "ENGINE", "Empty-safety-section guard never fires at delivery; wrong evidence domain label in prompts; comment overstates prune_plan",
  "C2", "candidate_delivery.py:172-190; candidate_pipeline.py:6556-6614, 4192-4198", "none", F, "pipeline",
  locs="PG/application/candidate_delivery.py:172-190;PG/application/candidate_pipeline.py:6556-6614,4192-4198")
R("C2-3", "TR", "ENGINE", "'No matching exercise' message in Uzbek Latin for uz-Cyrl users", "C2", "candidate_pipeline.py:6836",
  "none", T, "translations", locs="PG/application/candidate_pipeline.py:6836")
R("C8-4", "GO", "ENGINE", "Engine citation and registry checks receive empty lists", "C8", "candidate_pipeline.py:6261", "none", F, "pipeline",
  locs="PG/application/candidate_pipeline.py:6261")
R("C8-7", "XP", "ENGINE", "PMIDs and interaction sources served although comments say stripped (LIVE)", "C8", "projection", "none", F, "pipeline")
R("C8-8", "GO", "ENGINE", "Two identical safety alerts share one finding_id; per-row decision refused", "C8", "findings", "none", F, "approval-api")
R("C8-10", "GO", "ENGINE", "Verdict 'caution' on 20/20 plans; no rule for 'proceed'", "LIVE", "safety verdict", "none", F, "verifier")
R("A06-3", "GO", "ENGINE", "media not_required turns blank dose fields into 'not applicable', hiding them from the missing-dose count",
  "astra test", "PG/domain/dose_applicability.py:114, 180-186; FE plan-review/model.ts:592-614", "none", F, "pipeline",
  locs="PG/domain/dose_applicability.py:114,180-186")
R("OM-75", "LF GO", "ENGINE", "A null pain limit is omitted from the projection, so the screen shows no gap", "cov-C8 LIVE 0/76",
  "PG/domain/dose_applicability.py:176-178", "none", F, "pipeline", locs="PG/domain/dose_applicability.py:176-178")

# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# E. Recovery, idempotency, queue, jobs (W5, L8)
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
R("RC-1, TD4, OM-7(drain)", "RP WR", "ENGINE", "A deploy/crash/cancel mid-call makes the next Generate re-buy every completed call; shutdown cancels in-flight work",
  "stop budgets 30/30/40 s vs calls 17-80 s; tests asserted it", "app/main.py:514-522; candidate_recovery.py:247-252; candidate_checkpoint.py:398-404; openai_provider.py:504 (store=False)",
  "rehab-engine 6da722e (W5)", E, "recovery",
  prev="ce7054d: `drain_inflight_jobs` + `adopt_completed_calls` (new job adopts the dead job's paid answers); host half in host-integration/rc1-shutdown-drain.patch",
  test="tests/features/plan_generation/jobs/test_shutdown_drains_running_generations.py; tests/features/plan_generation/jobs/test_a_new_job_adopts_the_dead_jobs_paid_answers.py",
  note="SIGTERM half depends on the host patch being applied at deploy (host-integration/README.md).")
R("RC-2, W5-g", "PF CK", "ENGINE", "Provider request id saved only at call end, lost on hard kill", "code",
  "call_recorder.py:433; openai_provider.py:761", "rehab-engine 1852b4c (W5)", E, "persistence", prev="a0b12b0: id merged at stream open",
  test="tests/features/plan_generation/jobs/test_the_provider_request_id_is_kept_from_stream_open.py; tests/features/plan_generation/infrastructure/test_provider_observation.py")
R("UA-11", "PF", "ENGINE", "Request id overwritten with None in 2 edge cases", "9 synthetic tests (uzcure review)",
  "provider_observation.py:153-218; openai_provider.py:760-827", "none", T, "persistence",
  appl="provider_observation.py changed by RC-2 (a0b12b0); the two edge cases are not named in its tests")
R("RC-3, TD11, OM-8", "SJ WR LT", "ENGINE", "Recovered job keeps its 180 s clock from first claim; orphans hold admission ~7 min",
  "W5 gate: resumed with 13 s left", "PG/jobs/recovery_budget.py; identity.py:22", "rehab-engine 6da722e (W5)", E, "recovery",
  prev="ce7054d: budget = sum of claim intervals", test="tests/features/plan_generation/jobs/test_the_generation_clock_starts_at_first_dispatch.py",
  note="Adoption latency/slot holding (OM-8) not separately re-measured.")
R("C6-2, L8, W5-h, OM-20, C8-5", "SJ", "ENGINE", "Job watchdog (721-1020 s profiles) vs 180 s deadline: an override below deadline+tail killed finished work; gpt-6-sol falls to the Opus 1020/660 s profile",
  "C6 0 events; C8 LIVE+TESTED", "settings.py:82-98, 185-235, 286-314; worker.py resolve_timeout_budget", "none", E, "jobs",
  prev="f488f80: watchdog ≥ deadline + 20 s tail enforced at load", test="tests/features/plan_generation/test_job_watchdog_outlasts_the_generation_deadline.py",
  note="The 1020 s profile for gpt-6-sol (C8-5) still applies: row V2-C85.")
R("V2-C85 (C8-5, OM-20)", "SJ", "ENGINE", "gpt-6-sol resolves to the Opus timeout profile (1020/660 s); abandonment window 1080 s",
  "cov-C8 LIVE", "PG/settings.py:82-98", "none", F, "jobs", locs="PG/settings.py:82-98")
R("RC-4, C8-6, OM-21", "RF", "ENGINE", "Retry cooldown guard described but absent; LLM_MAX_RETRIES unread; retry/spend settings read via os.getenv (typos silent)",
  "code", "rate_limit.py:222 (missing); worker.py:663; rate_limit_retry_provider.py:54, 56; wire_spend_budget.py:50-52", "none", F, "jobs",
  locs="PG/infrastructure/rate_limit_retry_provider.py:54,56;PG/infrastructure/wire_spend_budget.py:50-52")
R("RC-5", "RF XC", "ENGINE", "No per-doctor/clinic daily generation or spend cap (DAILY_COST_BUDGET_USD only logs)", "TD15",
  "PG/api/routes.py:518", "none", F, "approval-api", locs="PG/api/routes.py:518")
R("RC-6, D-5, TD14", "DG", "ENGINE", "Another doctor gets 409 instead of joining the running generation (C6)", "pinned by tests",
  "PG/infrastructure/request_receipts.py:288-295", "none", O, "jobs", locs="PG/infrastructure/request_receipts.py:288-295",
  note="Binding requirement C6 says 'a second Generate for the same patient joins'; mandate postponed multi-user. Owner D-5.")
R("RC-7", "LT", "ENGINE", "Joining Generate assembles a full Patient360 snapshot then discards it (Codex: identical receipt replay returns first)",
  "code", "PG/infrastructure/request_receipts.py:241", "none", T, "jobs", locs="PG/infrastructure/request_receipts.py:241")
R("RC-8", "LT QR", "ENGINE", "Cross-process jobs wait for the 5 s poll (no wake)", "replays waited 0.6-3.8 s",
  "PG/jobs/worker.py:276-280, 303-308", "none", F, "jobs", locs="PG/jobs/worker.py:276-280,303-308")
R("RC-9", "QR", "HOST", "Scheduler leader lock held in a transaction open 13 h", "D5", "app/services/background_scheduler.py:753-771",
  "none", NA, "host (outside v2)", locs="app/services/background_scheduler.py")
R("OM-1, OM-2", "SJ WR", "ENGINE", "After deploy/interrupt/cancel, Retry/new Generate answers 409 (not_retryable / CANDIDATE_DISPATCH_UNRESOLVED) until start+deadline+60 s",
  "gate test_uncertain_process_recovery; code", "PG/infrastructure/job_repo.py:1583-1591; unresolved_dispatch.py:138-147, 192-194; worker.py:1036-1092",
  "none", T, "recovery",
  appl="W5 adoption lets a new job adopt completed answers but the 409 window in unresolved_dispatch.py (unchanged) remains; needs a test of the patient-blocked window",
  locs="PG/infrastructure/unresolved_dispatch.py:138-147,192-194;PG/infrastructure/job_repo.py:1583-1591")
R("OM-3", "RP", "ENGINE", "A provider timeout after the vendor finished is re-sent automatically and on Retry (store=False, no idempotency key); NULL tokens under-count spend",
  "TESTED gates dur_1", "PG/application/candidate_recovery.py:130, 164, 342-379", "none", F, "recovery",
  locs="PG/application/candidate_recovery.py:130,164,342-379")
R("OM-4", "RF DP", "ENGINE", "LLM_TRUNCATED recovery retry re-buys the whole stage", "deep-3 code", "candidate_recovery.py:349-381",
  "none", F, "recovery", locs="PG/application/candidate_recovery.py:349-381")
R("OM-5", "RP", "ENGINE", "CONTRACT_CHANGED retry after any prompt/schema deploy discards the whole checkpoint (every call re-bought)",
  "A1 D6 code", "job_repo.py:1682-1685; candidate_checkpoint.py:59-96", "none", O, "recovery",
  appl="YES by design: FIX-LEDGER notes the v2 deploy itself changes candidate_contract_hash (in-flight jobs end CONTRACT_CHANGED)",
  locs="PG/infrastructure/candidate_checkpoint.py:59-96")
R("OM-6", "CK RM", "ENGINE", "Retry replays the registry snapshot; contract hash excludes registry code/data version so a registry fix is bypassed",
  "A1 F10 confirmed", "candidate_checkpoint.py:59-96, 218, 727-738", "none", F, "recovery",
  locs="PG/infrastructure/candidate_checkpoint.py:59-96,218,727-738")
R("OM-9, C6-9", "QR DG", "ENGINE", "Heartbeat stops before final bookkeeping; bookkeeping >150 s lets the sweep re-queue a finished job and re-run it",
  "C6 code; live gap 0.05-0.84 s", "worker.py:1864-1878, 1936-1941; job_repo.py:929-945", "none", F, "jobs",
  locs="PG/jobs/worker.py:1864-1878,1936-1941;PG/infrastructure/job_repo.py:929-945")
R("OM-10, C6-8", "PF", "ENGINE", "mark_failed has no 'landed' re-read: false 'fenced out', no audit row; none for BUDGET_EXHAUSTED/PROCESS_RESTART",
  "C6 code", "job_repo.py:1078-1144; recovery.py:328-370, 440-468", "none", F, "jobs",
  locs="PG/infrastructure/job_repo.py:1078-1144;PG/jobs/recovery.py:328-370",
  appl="YES: mark_failed (job_repo.py) unchanged; recovery.py changed only to record the dead claim's heartbeat (W5 RC-3)")
R("OM-11, C6-4", "WR", "ENGINE", "One undecryptable `approving` row raises on every sweep and blocks completion-notice reconcile; stuck-approval recovery decrypts whole rows",
  "C6 code", "recovery.py:547-552, 601; worker.py:729-732", "none", F, "recovery", locs="PG/jobs/recovery.py:547-552,601")
R("OM-12, A05-2", "PF WR", "ENGINE", "`_force_fail` updates by id only (no status guard) and can overwrite a concurrent success/terminal state",
  "astra SQLite interleave", "PG/jobs/recovery.py:420-468", "none", F, "recovery", locs="PG/jobs/recovery.py:420-468")
R("OM-13", "WR", "ENGINE", "Old worker given a new payload reports UNEXPECTED_ERROR; Retry burns a claim", "audit-7 F5",
  "worker.py:2095-2101; entities.py:119", "none", F, "jobs", locs="PG/jobs/worker.py:2095-2101")
R("OM-14", "PF", "ENGINE", "DB outage >65 s loses usage rows on the terminal path", "audit-7", "worker.py:2271-2276", "none", F, "jobs",
  locs="PG/jobs/worker.py:2271-2276")
R("OM-15, DA-7", "PF RP", "ENGINE", "Pool checkout timeout not counted as outage; after a paid call it is classed transient and a paid Retry is offered",
  "DA probe", "app/core/db_retry.py:116-141; technical_failure.py:88; worker.py:323-330", "none", F, "persistence",
  locs="app/core/db_retry.py:116-141")
R("OM-16, C4-2", "PG", "ENGINE", "Failure between pending row and wire reservation → false GENERATION_SPEND_CAP_REACHED; reserve_wire_budget has no outage retry",
  "C4 probe", "wire_spend_budget.py:79-85, 98; call_recorder.py:211-223", "none", F, "persistence",
  locs="PG/infrastructure/wire_spend_budget.py:79-85,98")
R("C4-3, C4-4, C4-5", "PF XO", "ENGINE", "Refused never-sent row consumes a call slot; abandonment prices rows null/Standard; every ToolCallMissingError recorded 'truncated'",
  "C4", "call_recorder.py:299-312; unresolved_dispatch.py:430-472; call_ledger.py:210-211", "none", F, "persistence",
  locs="PG/infrastructure/unresolved_dispatch.py:430-472;PG/infrastructure/call_recorder.py:299-312;PG/application/call_ledger.py:210-211")
R("C6-6, C6-7", "XO", "ENGINE", "Docstrings describe a removed startup orphan sweep; every cancel logged as shutdown", "C6", "jobs/", "none", F, "jobs")
R("C7-6", "RP", "ENGINE", "Rejecting a running job does not stop its paid call", "C7", "approval/reject path", "none", F, "approval-api")
R("UA-2, UA-4", "PG WR", "ENGINE", "`wait_for(15)` leaves the DB thread/connection held; sync Session.close blocks the loop", "code",
  "PG/jobs/worker.py `_dispatcher_loop`", "none", F, "jobs")
R("ER-T1", "WR", "ENGINE", "Completed-run self-cancel test is xfail (stale), so that path is unasserted", "postgres-audit.xml",
  "tests/features/plan_generation/jobs/test_displaced_worker_abandons_run.py", "none", T, "tests",
  locs="tests/features/plan_generation/jobs/test_displaced_worker_abandons_run.py")
R("OM-32", "PG LT", "ENGINE", "PG 'Generation admission scope mismatch' errors; replay queue time rose 0.08→3.6 s (root NOT VERIFIED)",
  "live-E measured", "app/db/generation_admission.py", "none", T, "persistence", locs="app/db/generation_admission.py")

# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# F. Data lifecycle and database (W6, L9)
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
R("DB-1, E4-3, E2-2, W6-a, F8, B01-03", "PF XP PG", "ENGINE",
  "Generation records (full prompts/responses) outlive the patient; erasure reports 'completed' while sign-off, ledger, job, call, event rows remain; deletes ran under request RLS",
  "859 orphan usage rows; E4 real-schema test", "plan_job_retention.py:154-159; gdpr.py:293-313, 379, 415; v943 SET NULL",
  "rehab-engine c3b529c (W6)", E, "privacy",
  prev="7b44c3c: v1150 CASCADE FKs, ledger pseudonymised in place, ordered erasure steps with `incomplete_steps`",
  test="tests/unit/test_gdpr_erasure_reports_every_failed_step.py; tests/migrations/test_erasure_real_schema.py",
  note="Real-schema half (test_erasure_real_schema.py) is PostgreSQL-only: skipped here; commit 7b44c3c records 5 FAIL on 9540bd6 / 5 PASS.")
R("DB-2, W6-f, OM-23, OM-24", "PG LT CK", "ENGINE", "Checkpoint is one encrypted document rewritten per stage and kept after success; every poll decrypts it; enqueue decrypts all failed checkpoints twice",
  "74% of WAL; 361 KB/write", "candidate_checkpoint.py:376-477, 648-692; job_repo.py:550-574; request_receipts.py:283-287", "none", O, "persistence",
  appl="YES, kept on evidence (2b65484): finished checkpoints are the record of uncertain paid dispatches; poll/enqueue decrypt cost not addressed")
R("DB-3", "PF GO", "ENGINE", "Audit trail says withheld while content was delivered", "26765d4e, 8920ff70, 2104499e, a884ecb1",
  "admission withholding bookkeeping", "none", T, "verifier",
  appl="W1 changed withheld bookkeeping (`unverified_claims_withheld`); the 4 jobs are in the replay corpus but no test compares audit vs delivered")
R("DB-4, DB-5, DD-5, DD-12, E4-4, E4-5", "PG", "ENGINE", "Schema hygiene: no CHECK on job status (5 writers), redundant indexes/zombie table, FKs missing from models (doctor delete fails), drift, runtime roles write alembic_version, orphan enum",
  "dep-DD; E4 real schema", "models + migrations", "none", F, "migrations")
R("DD-1, W5-a", "PF PG", "ENGINE", "Medication course bounds DATE live vs DateTime(tz) model: reconcile/schedule 500; UTC write shifts course a day",
  "E4 HTTP on real schema", "app/models/patient_medication.py:60-61; medication_schedule.py:236-241", "rehab-engine 973d7ae (W5)", E, "persistence",
  prev="ce7054d: model Date, clinic-calendar dates", test="tests/services/test_medication_course_dates_match_the_live_schema.py; tests/services/test_reanchor_course_window.py")
R("E4-2, OM-106(PG skip)", "PG", "ENGINE", "73 engine tests pass on the ORM schema and fail on the real migrated schema; the gate is blind to FKs/triggers",
  "E4 real-schema run", "tests/conftest.py:256-258, 331", "none", T, "tests",
  prev="ce7054d: TEST_SCHEMA_SOURCE=migrated harness", appl="harness exists; PROOFS.md: PostgreSQL migrated-schema suite on the final commit is OPEN")
R("E4-1", "PG", "ENGINE", "alembic upgrade head from empty fails at v1146 as the migration role; non-atomic", "E4 test",
  "app/db/generation_admission.py:99-103", "none", F, "migrations", locs="app/db/generation_admission.py:99-103",
  note="v2 c5fb737 built the schema to v1151 as a superuser-equivalent role; the role-split failure is not re-tested.")
R("DD-7, OM-31", "PG", "ENGINE", "evidence_ledger.clinic_id NULL in engine rows (by design `_BACKFILL_BLOCKED`)", "dep-DD; fin-E5",
  "app/models/evidence_ledger.py; v946:48", "none", T, "persistence", appl="evidence_ledger.py changed (+3 lines, W6 pseudonymisation); clinic_id not addressed")
R("DD-9, E5-3, E5-4, E5-5, E5-8, E5-9, E5-14, DB02-01, DB02-02, OM-30", "PG PF", "ENGINE",
  "Migration chain hazards: migrations import live app code, destructive/no-op downgrades, v979-982 alert resolution, v1086 drops recoverable ciphertext, v1100 DROP INDEX CONCURRENTLY inside DO",
  "dep-DD, fin-E5, Codex PG16 probes", "alembic/versions/*", "none", F, "migrations",
  appl="YES: v2 carries all 324 migrations byte-for-byte (58fabb0)")
R("DD-6, OM-29", "PG", "ENGINE", "NULL clinic_id plans bypass the one-current-plan index; clinic_id defaults to 1", "DD_q1.out",
  "v1100:53-57; plan_writer.py:436-475", "none", T, "persistence",
  appl="index half disproved (E4: held over two deliveries); NULL-clinic bypass not tested", locs="PG/infrastructure/plan_writer.py:436-475")
R("OM-25", "PF", "ENGINE", "original_result_json deleted at 90 days with no decision; needs_clinician_input never purged", "code",
  "app/services/plan_job_retention.py:43, 151-160", "none", T, "persistence", appl="plan_job_retention.py changed by W6")
R("OM-26", "PG", "HOST", "Registry scan runs as myrehabadmin (bypasses RLS); duplicate-plan cleanup on every boot", "start.sh:28",
  "start.sh", "none", NA, "host (outside v2)", appl="start.sh not in v2 (host)")
R("OM-27, C7-4", "PF", "ENGINE", "Delivery sign-off attaches the patient's newest evidence-ledger row (no job column), wrong in 16/20; plan_hash_at_signoff can never match",
  "REPLAYED 16/20", "plan_writer.py:1673-1695; doctor_signoff_service.py:58-77", "none", F, "persistence",
  locs="PG/infrastructure/plan_writer.py:1673-1695")
R("E5-1 (diagnosis), W6-e", "XP PF", "ENGINE", "Plaintext diagnosis copy in rehab_plans.ai_raw_response and plan_text", "code",
  "plan_writer.py:388-393, 471, 1843-1848", "none", O, "privacy",
  appl="YES: FIX-LEDGER W6-e deferred (column encryption needs host raw SELECT/UPDATE changes)")
R("E5-1 (name), L9", "XP", "ENGINE", "Approved plan row copied the patient's full name in plaintext into ai_raw_response", "code",
  "plan_writer._without_artifact", "none", E, "privacy", prev="fbba898 + migration v1152",
  test="tests/unit/test_plan_row_stores_no_patient_name.py; tests/migrations/test_v1152_plan_rows_without_patient_name.py")
R("DC-2, W6-b", "XP", "ENGINE", "Patient full name in plaintext in notification title/body/coalesce queue", "21/27 notifications",
  "generation_notifications.py:43-46", "rehab-engine d05dbf1 (W6)", E, "notifications", prev="7b44c3c + v1151",
  test="tests/features/security/test_notification_delivery_rls.py; tests/migrations/test_v1151_generation_notices_without_patient_name.py")
R("DA-1, DA-2, DA-3, DA-4, OM-103(labelled)", "XP LF", "ENGINE",
  "De-identifier: ru/uz name labels and unlabelled patient lines reach Call 1; 7+ digit runs erase doses/labs; `<word> name:` wipes medicine lines",
  "TESTED by lead", "app/core/phi_deid.py:38-45, 208-223, 254", "rehab-engine 9540bd6 (fix 1)", E, "privacy",
  prev="4178edb: multilingual labels, known-identity redaction from the record, unit-aware digit rule",
  test="tests/unit/test_phi_deid_roots.py; tests/unit/test_known_identity_never_dispatched.py")
R("OM-103", "XP", "ENGINE", "Unlabelled narrative names of people other than the patient pass deidentify; the promised NER pass does not exist",
  "dep-DA TESTED", "app/core/phi_deid.py:15-18", "none", T, "privacy",
  appl="4178edb redacts the patient's own record name in every script; third-party names not covered by a test")
R("DA-6", "XP PF", "ENGINE", "Key-rotation script re-encrypts 2 tables then declares V1 removable", "code", "scripts/rotate_phi_encryption.py",
  "rehab-engine 456e1f7 (W6)", E, "privacy", prev="7b44c3c", test="tests/unit/test_phi_rotation_covers_every_encrypted_column.py")
R("DA-8, E5-2", "XP PF", "ENGINE", "Random PHI key under ENVIRONMENT=development; migrations could encrypt PHI with it", "code",
  "app/core/encryption.py:66-99", "rehab-engine d50146d (W6)", E, "privacy", prev="7b44c3c", test="tests/unit/test_phi_key_absence_is_fatal.py")
R("DA-5, E2-1, OM-33", "PG QR", "ENGINE", "RLS: no-clinic fail-closed marker lost; strict-RLS DB flag never effective; env-strict with non-strict runtime hides jobs from dispatcher",
  "DA container test; E2 code", "database.py:519-521; rls_session.py; feature_flags.py", "none", F, "persistence",
  locs="app/db/database.py:519-521;app/db/rls_session.py:152-170,194-205;app/services/feature_flags.py:17,67-74")
R("DA-9", "XP", "ENGINE", "Withdrawn AI consent never stops the case going to the provider", "code", "myrehab-backend 6a240767:app/core/consent_check.py:62 (no longer carried by v2, 019161b)",
  "none", O, "privacy", locs="myrehab-backend 6a240767:app/core/consent_check.py:62")
R("DA-10", "PG", "HOST", "Shutdown never closes app-role and scheduler pools", "code", "app/main.py:533-540", "none", NA, "host (outside v2)",
  locs="app/main.py")
R("W6-3", "XP", "HOST", "Non-engine notification templates store {patient_name}", "code reading", "notification templates (non-engine)",
  "none", O, "host (outside v2)")

# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# G. Policy, configuration
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
R("CF-1, C8-1, F9, F14, OM-102, TD6", "XC GF", "ENGINE", "Staging works only as `development`: an unsigned DRAFT policy loads; under staging/production nothing generates; 10-01→10-02 reverted owner choices without a record",
  "loader re-run raised PolicyBundleError", "PG/infrastructure/configured_policy.py:30-52; policy_bundles/*", "none", O, "policy-config",
  locs="PG/infrastructure/configured_policy.py:30-52", note="Owner: approve/sign a bundle (hash) and set the environment truthfully.")
R("CF-2, OM-34", "HC XC", "ENGINE", "Boot preflight skipped in development and probes gpt-5.4; paid ping outside the ledger; preflights dead rows",
  "boot log 2026-10-03T15:33:14", "app/main.py:368; openai_provider.py:256, 338-339; llm_factory.py:323-330", "none", F, "provider",
  locs="PG/infrastructure/openai_provider.py:256,338-339;PG/infrastructure/llm_factory.py:323-330")
R("CF-3", "XC", "PLAT", "Host rebuilt from templates answers 503; timeout and fixture-mode template drift", "TD6",
  "deploy/hetzner/bootstrap/staging-env.sh", "none", NA, "platform", appl="deploy templates not in v2")
R("CF-4", "XC", "PLAT", "DB_EXPECTED_INSTANCES=2 sizes pools for 4 processes", "—", "env", "none", NA, "platform",
  appl="NO: closed by Codex (budgets API + mobile, staging-env.sh:62-65)")
R("CF-5", "XC", "HOST", "11 feature-flag rows never read; stale .env.example", "—", ".env.example", "none", NA, "host (outside v2)",
  appl=".env.example not in v2")
R("CF-6, A08-2", "TR", "ENGINE", "Language checker flags server-added codes on re-run; treats ru and uz-Cyrl as interchangeable", "D4; astra test",
  "PG/infrastructure/language_check.py:136-176, 339-377", "none", F, "translations",
  locs="PG/infrastructure/language_check.py:136-176,339-377")
R("C8-2, C8-12, A03-O1, OM-90", "XC AC", "ENGINE", "Most policy dispositions have no effect; bundle loader drops unknown keys (outside the hash); dicts mutable after hash; acute taxonomy requires_facts never validated",
  "C8 TESTED", "PG/policy/bundle.py:309-367", "none", F, "policy-config", locs="PG/policy/bundle.py:309-367")
R("C8-13", "XC", "ENGINE", "Policy history cannot be reconstructed (grafted root; 09-23 draft absent)", "C8", "policy_bundles", "none", O, "policy-config")
R("C8-9", "LF", "ENGINE", "Doctor-edit dose_times accepts '8am'/'25:99'; resolve all-or-nothing", "C8", "edit validation", "none", F, "approval-api")
R("FE-7", "TR", "ENGINE", "API Field(min_length=20) gives a character message for text under 20 characters", "L1 §3", "PG/api/schemas.py:45",
  "none", F, "approval-api", locs="PG/api/schemas.py:45")
R("N5", "XC", "ENGINE", "`document_ids` unbounded", "X-codex", "PG/api/schemas.py:69", "none", F, "approval-api", locs="PG/api/schemas.py:69")
R("OM-99", "TR", "ENGINE", "Unknown primary_language falls back to uz-Latn and is labelled as the patient's choice", "audit-7 (source: LIKELY)",
  "PG/api/routes.py:280", "none", T, "approval-api", locs="PG/api/routes.py:280")
R("A02-F1", "LF", "ENGINE", "Submitted is_pregnant / patient_gender never reach Calls 1-3", "astra test; 23/23 captured null",
  "PG/api/schemas.py:36-41; routes.py:614-640; worker.py:483-562, 1836-1861", "none", F, "pipeline",
  locs="PG/api/routes.py:614-640;PG/jobs/worker.py:483-562,1836-1861",
  appl="YES: v2 routes put both into the payload; no read in worker/pipeline (git grep is_pregnant app/ → routes, schemas, entities only)",
  note="P1 lost fields.")
R("N3", "XO", "ENGINE", "32-hex job ids fail valid_request_id, so generation logs carry an empty job id", "X-codex",
  "app/core/request_context.py:11-23; job_repo.py:404", "none", F, "jobs", locs="app/core/request_context.py:11-23")
R("E2-8, E2-9", "LF XO", "ENGINE", "Patient age to Call 1 uses the UTC date; engine_version '6.1.0' hardcoded on audit rows", "E2", "patient context / audit",
  "none", F, "pipeline")
R("D-1", "LT", "ENGINE", "Target ≤240 s vs ≤180 s", "succeeded runs max 131.5 s; milestone ≤101 s", "mandate text", "none", O, "policy-config",
  appl="CLAUDE.md binds ≤180 s; register asks the owner to reconcile the mandate text")
R("D-3", "VM", "ENGINE", "Video lookup before Call 2 vs binding after verify", "—", "media_binding order", "none", O, "media")
R("D-6", "XC", "ENGINE", "Final adversarial reviewer choice; corpus file missing", "—", "—", "none", O, "tests")
R("P.3 dose-data", "XC", "DATA", "Default doses/dosage_ranges and 347 contraindication/precaution strings with numeric thresholds came from hardcoded registries: allowed registry data or hardcoded thresholds?",
  "E3", "registry data", "none", O, "data")
R("E5-10", "XC", "ENGINE", "107 rows of dormant hardcoded clinical rule data; 13 rule tables keep ORM models", "fin-E5", "models/migrations",
  "none", F, "migrations", note="Invariant: no hardcoded clinical rules beyond registry/instructions/videos.")
R("E5-7", "GO", "ENGINE", "Live DB defaults still invent sets/reps/'approved'", "fin-E5", "DB defaults", "none", NA, "persistence",
  appl="NO for the engine: fin-E5 proved the engine writes explicit values (unaffected); defaults remain for legacy writers")

# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# H/I. Frontend, progression, observability
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
for _ids, _cls, _issue, _loc in [
    ("FE-1, R15, S19", "FM GO", "Medication-gap detector handles only an empty schedule and filters 'absent', which the backend never emits", "plan-review/model.ts:186-192"),
    ("FE-2, OM-94", "LF", "Attached document sent twice; only last document_id; removing an attachment leaves its text (counts toward 900 words)", "doctor-plans-gate.tsx:1527-1533"),
    ("FE-3", "FM", "False 'No plans yet' from a latest-100 client filter; history refetched per patient switch", "doctor-plans-gate.tsx:490, 1281"),
    ("FE-4, N9", "LT", "Plan self-check recomputed per mutation/frame; row props defeat memo", "plan-workspace.tsx:223-254, 1936-1956"),
    ("FE-6, OM-91", "AC", "Stale composer acute copy says generation 'holds'; prog.held.acuteRiskUnresolved still reachable", "doctor-plans-gate.tsx:1139"),
    ("FE-8, OM-96, OM-97", "TR PT", "One-click cancel; copy tables inside components (45 accepted literals); legacy progress_step phase path; dead code", "clinical-progress-stages.ts:28-41; progression-phases.ts:404-490"),
    ("N1", "FM PT", "Failure copy says 'no evidence matched … revise' for every EVIDENCE_NOT_FOUND, dropping partial coverage", "progression-outcome.ts:316-319"),
    ("N4, EX-1", "XP", "Unsent draft survives sign-out into another account", "lib/intake-draft.ts:28-95"),
    ("N8, UA-6, OM-98", "PT FM", "Network-error retry keeps polling after navigation; approval poll every 2 s; uncapped polling, 429 shown final", "doctor-plan-review-gate.tsx:328-336, 390-445; use-job-poll.ts"),
    ("UA-1", "FM", "Browser gives up at 12 s while admission commits later: UI shows failure for a job that exists", "lib/api.ts"),
    ("FE-W1d (W1-d gap)", "FM GO", "Edit screen does not send `plan_metadata.self_check_reviewed` (C6-1 approval gate needs it)", "plan edit screen"),
    ("FE-HDR (FIX-LEDGER follow-up)", "TR FM", "No headline keys for REQUIRED_EVIDENCE_COVERAGE_GAP, REQUIRED_EVIDENCE_NOT_SEARCHED, UNRESOLVED_INTAKE_COVERAGE, EXERCISE_DOSE_AWAITING_DOCTOR, AI_EXERCISE_REGISTRY_REVIEW, VERIFICATION_DISSENT", "locale files"),
]:
    R(_ids, _cls, "FE", _issue, "code (frontend audits)", "myrehab-frontend " + _loc, "none", F, "frontend (outside v2)",
      appl="YES for the product; the frontend is not in v2 and is unchanged")
R("FE-5, OM-95, OM-100, OM-106(e2e)", "FM", "FE", "Live test of record covers only the success path with 45-55-word cases; no spec clicks Cancel; second doctor/two tabs untested",
  "e2e/live-staging-generation.spec.ts:28-45, 128", "frontend e2e", "none", T, "frontend (outside v2)")
R("OB-1, F16", "XO XL", "PLAT", "No alerting/telemetry on Hetzner", "TD5", "deploy/hetzner", "none", NA, "platform", appl="platform configuration, not in v2")
R("OB-2", "PT", "ENGINE", "Two of the 10 progression substates have no backend stage (Resolving Instructions, Preparing Monitoring/Safety)",
  "L1 §20", "10-stage contract", "none", F, "jobs")
R("OB-3, ER-M2, OM-104, OM-105", "XO", "ENGINE", "Instruction/video lookup have no timer; no registry hit/miss, translation-reuse, video-hit metrics; run metrics only in purgeable rows",
  "E §22; checklist L138", "exercise_repo.py:872-892", "none", F, "registry")
R("OB-4", "XO", "HOST", "Log redaction hides the selected provider (`name=***`)", "S-small", "host logging", "none", NA, "host (outside v2)",
  appl="request/secure logging modules outside v2")
R("A05-3", "PT", "ENGINE", "Stage timeline terminal set lacks 'approved' (orphan call shows running)", "astra test",
  "PG/infrastructure/stage_timeline.py:61-63, 254", "none", F, "jobs", locs="PG/infrastructure/stage_timeline.py:61-63,254")
R("OM-92", "PT", "ENGINE", "Coverage stop stored with progress_step `bind_demonstrations`", "a0ec0a4d", "candidate_pipeline.py:4990",
  "none", T, "jobs", appl="the stop itself is ELIMINATED (EV-5); progress-step labelling of remaining stops not tested",
  locs="PG/application/candidate_pipeline.py:4990")
R("OM-93", "FM", "ENGINE", "/jobs/{id}/approve duplicates /approve-activate with different gates; approval gates only for three-layer results (OP-4)",
  "A1 F14; TD9", "PG/api/routes.py:1572-1709; approval_use_case.py:538", "none", F, "approval-api",
  locs="PG/api/routes.py:1572-1709;PG/application/approval_use_case.py:538")
R("C7-1, W5-d", "DG FM", "ENGINE", "Any new submission makes earlier good plans unapprovable even when it fails (force_fresh per idempotency key)",
  "patient 142/139 LIVE", "approval_use_case.py:485-490; generation_episode.py:180-224; request_receipts.py:313", "rehab-engine 8d928d7 (W5)", E, "approval-api",
  prev="a0b12b0: supersession binds only once a later episode holds work", test="tests/api/test_generation_episode.py; tests/features/plan_generation/api/test_a_failed_newer_job_never_strands_the_last_good_plan.py",
  note="HTTP half is PostgreSQL-only (skipped here); commit records 5 FAIL on 9540bd6.")
R("E4-6, W5-e", "PF", "ENGINE", "A superseded job still accepts edits", "E4", "EditPlanUseCase / job_repo.update_result", "8d928d7 (W5)", E, "approval-api",
  prev="a0b12b0", test="tests/features/plan_generation/api/test_a_failed_newer_job_never_strands_the_last_good_plan.py")
R("C7-5, W5-f", "DG", "ENGINE", "After two deliveries every new Generate gets 409 PLAN_LIMIT_EXCEEDED", "E4 real schema",
  "plan_limit_service.py:34-55", "6f7ddb7 (W5)", E, "approval-api", prev="a0b12b0",
  test="tests/features/plan_generation/api/test_plan_limit_counts_only_plans_in_use.py")
R("C7-2, W7-4", "LF PF", "ENGINE", "A doctor edit silently deletes server verification findings", "561aa188 replay",
  "approval_use_case.py:819-836", "1f67b09 (W7)", E, "approval-api", prev="22b6fb2", test="tests/unit/test_an_edit_never_deletes_server_findings.py")
R("C7-3, N2, E2-10, W7-3, OM-88(part)", "AC GO", "ENGINE", "DOCTOR_ATTENTION plans approve with no decision on findings; UNCERTAIN acute + UNCLEAR → no activation gate; no critical push",
  "561aa188; X-codex gate probe", "findings.py:111; safety_review.py:125-140, 229-232, 306-315", "cf619ae (W7)", E, "approval-api",
  prev="22b6fb2: DECISION_REQUIRED_CODES need a disposition under every policy", test="tests/unit/test_a_doctor_attention_plan_needs_a_decision.py")
R("OM-88", "AC", "ENGINE", "Verifier's acute verdict never read back into the safety state; recall of the sole acute gate never measured",
  "audit-7 F3 code", "PG/application/safety_review.py:107-142", "none", T, "verifier", locs="PG/application/safety_review.py:107-142")
R("C7-7, C7-8, ER-M1", "TR", "ENGINE", "English fallback disclosure template in every language; plan_text English template; no missing-locale generate→validate→persist path",
  "C7; checklist L161-162", "plan_writer / disclosure templates", "none", F, "translations")
R("DPB-1, DPB-2, DPB-3, DPB-9", "TR", "ENGINE", "Uzbek transliteration: Latin/English safety text turned into Cyrillic nonsense; 18/51 rehab words wrong; strict reader misreads; apostrophe normaliser gaps",
  "TESTED by lead", "safety_review.py:254-290; uzbek_translit.py:145-280", "none", F, "translations",
  locs="PG/application/safety_review.py:254-290;app/core/uzbek_translit.py:145-280")
R("C7-9, C7-12", "VM FM", "ENGINE", "Dead 'not_required' media branch; repeated /deliver returns 409 once active", "C7", "plan_writer.py:148",
  "none", F, "persistence", locs="PG/infrastructure/plan_writer.py:148")
R("DC-1", "AC TR", "ENGINE", "Escalation codes acute_activation_review / safety_section_awaiting_doctor have no label ('1 acute activation review')",
  "live notification 759", "candidate_runner.py:427-435; notification_templates.py:1444-1545", "none", T, "notifications",
  appl="W7-3 changed escalation; notification_templates changed for DC-2; labels not tested")
R("DC-3", "TR", "ENGINE", "Medication cadence parsing English-only (0/30 ru/uz)", "48 live medicines", "app/services/prescription_time.py:74-204",
  "none", F, "translations", locs="app/services/prescription_time.py:74-139,152-166,179-204")
R("DC-4", "TR LF", "ENGINE", "days-per-week fallback misreads uz-Cyrl/ru labels (bites when days_per_week is null, which PL-3 now allows)", "76 live labels",
  "app/domain/exercise_frequency.py:50-65, 93-100", "none", F, "translations", locs="app/domain/exercise_frequency.py:50-65,93-100")
R("DC-5, OM-101", "FM", "ENGINE", "Completion notices link to the patient record, not the plan job (engine passes no reference_id)",
  "fin-E1", "generation_notifications.py:55, 74", "none", T, "notifications",
  appl="W6 (7b44c3c) rewrote notices to carry job_id; whether reference_id now links the job is not asserted")
R("DC-6, DC-7, E1-7, E2-5, E2-6, E2-7", "XO", "ENGINE", "Notifications: failed generation notifies nobody; tier-2 rows stay queued; review notice pages admin after doctor handled it; language disagreement",
  "LIVE (DC-6 3/3, E1-7 notice 767)", "notification_router.py; escalation_policy.py", "none", F, "notifications",
  locs="app/services/notification_router.py;app/services/escalation_policy.py")
R("DC-8, DC-9", "LF", "ENGINE", "One malformed dose time empties every dose time; dead clock helpers", "DC", "app/services/medication_schedule.py:27-35, 51-160, 386-387",
  "none", T, "persistence", locs="app/services/medication_schedule.py:150-160,386-387",
  appl="medication_schedule.py changed by DD-1; malformed-time behaviour not tested")
R("DPB-11", "GO", "ENGINE", "Teach-back medication checks never fire for engine plans", "DB", "app/services/teach_back.py", "none", F, "persistence",
  locs="app/services/teach_back.py")
R("C5-7, C5-8, C8-6(dead), E2-4, DD-10, OM-12(dead), OP-12, C2-5(dead)", "XC", "ENGINE",
  "Dead code claiming behaviour: patient data read twice (decrypted fields unused), log_ai_suggested/has_ai_consent/looks_compliant, unraised error classes, writers without callers, ~20 legacy modules",
  "C5/C8/E2/DD", "various", "none", F, "pipeline", prev="41f64e6 deleted the strength reranker and guideline-vector tier")
R("OP-11", "XC", "ENGINE", "candidate_pipeline._run is a 2,653-line function; 7 files exceed 1,500 lines", "TD18", "candidate_pipeline.py",
  "none", F, "pipeline", prev="cc06a76 split candidate_pipeline.py 7,396 → 3,714 lines (behaviour byte-identical per its message); `_run` not decomposed")
R("OP-4", "GO", "ENGINE", "Approval gates run only for results marked three-layer", "TD9", "approval_use_case.py:538; candidate_delivery.py:257-264",
  "none", F, "approval-api", locs="PG/application/approval_use_case.py:538;PG/application/candidate_delivery.py:257-264")
R("OP-8", "XP", "ENGINE", "Pipeline-health routes accept any logged-in role", "O", "plan-generation routes", "none", T, "approval-api")
R("OP-10", "XL", "ENGINE", "Stale requirements.lock; unused deps; pytest in image", "TD22", "requirements.lock", "none", F, "tests",
  locs="requirements.lock")
for _ids, _issue in [
    ("OP-1, F02, F03", "Production restore test never worked; no off-site backup"),
    ("OP-2, F37", "Staging mobile knows migrations to v1144 while DB at v1149; rollback cannot undo schema"),
    ("OP-3, EX-3, F36", "Legacy POST /api/plans/save and legacy approve bypass the pipeline"),
    ("OP-5, F17", "Prod and staging share one host, no container limits, stale deploy script"),
    ("OP-6", "Edge limit 5 req/s per IP blocks clinics behind NAT"),
    ("OP-7", "Staging /docs and /openapi.json public"),
    ("OP-9", "Exception text bypasses the PHI mask; name mask Latin-only (request_logging)"),
    ("EX-2, N10, B04-04b, B04-16", "Patient endpoints mix plan versions, substitute `or 10` minutes, ignore days_per_week/phase; duration-only engine exercise fails the Today schema"),
    ("B01-05", "Valid ru/uz-Cyrl text uploads rejected by the signature check"),
    ("B08-1", "Admin AI-suggestion routes return ciphertext for condition (RG-3 review blind)"),
    ("E1-4, E1-5, E1-6, E2-7(push)", "Assignment guard dormant; no push provider; SQL observer cost misstated"),
    ("E4-7", "Release gate dur_10 flaky (root not traced)"),
    ("OM-35", "patient_education_slot_job calls llm_router 3×/day outside the engine ledger"),
    ("OM-70", "Missing registry id makes today_tasks entry_type default to 'exercise'"),
]:
    R(_ids, "XL GO" if "EX-2" in _ids or "OM-70" in _ids else ("HC" if "OM-35" in _ids else "XL"), "HOST", _issue,
      "audits (host)", "host backend / platform", "none", NA, "host (outside v2)",
      appl="code not in the v2 engine closure (EXCLUDED_TESTS.md / git ls-files); remains open in the host")

# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# V2-introduced or v2-test defects found while building this ledger
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
R("V2-T1", "GF CK", "ENGINE", "The EV-4/EV-5 staging replay regression (tests/bench/test_staging_failed_job_replay.py) is RED on HEAD with its recordings",
  "this session: passes 3/3 at 74ac844, fails 3/3 at 921286f and HEAD with `registry_source_unreachable` (the bench snapshot double serves no W4 registry snapshot, so the run asks a live source)",
  "tests/bench/staging_job_replay.py `_Snapshots`/`_NoLiveSource` predate W4's per-job registry index snapshot (921286f)", "none", F, "tests",
  appl="YES (test harness): the engine behaviour is still covered by unit tests and tests/replay (a0ec0a4d → plan), but the named regression is broken",
  test="tests/bench/test_staging_failed_job_replay.py")
R("V2-N1 (W4-d)", "GF", "ENGINE", "W4 introduced a whole-job stop REGISTRY_BINDING_MISSING for an exercise id that was never offered",
  "W4 ledger (behaviour change)", "registry binding (921286f)", "none", O, "registry",
  appl="YES (new in v2): conflicts with 'generate broadly, warn precisely' unless an unoffered id can only come from malformed output; owner/engineering decision whether to drop the item with a finding instead",
  sig=r"REGISTRY_BINDING_MISSING")


# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# Test-suite failures on v2 HEAD (full serial suite on cc06a76: 6,710 passed, 6 failed, lead run; all 6 also
# fail in the old backend) and test defects found here
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
R("V2-T2, V2-T3 (test_health_only_worker_boot ×2)", "WR", "ENGINE", "Two worker-boot tests fail on Windows: `fcntl` absent",
  "lead full-suite run on cc06a76; also fail in the old backend on Windows", "test needs a POSIX process model (gunicorn worker boot)",
  "none", T, "tests", appl="YES (environment): needs a Linux run; root reported by the lead run, not re-traced in this session")
R("V2-T4 (test_no_async_blocking_db::test_a_new_scheduled_job_with_session_work_on_the_loop_is_caught)", "LT", "ENGINE",
  "Async-blocking scanner test fails on Windows (path separators in the scan comparison)", "lead full-suite run; also fails in the old backend",
  "test portability", "none", F, "tests", appl="YES (test): root reported by the lead run, not re-traced in this session")
R("V2-T5, V2-T6 (test_rejected_citation_keeps_review_requirements::test_captured_nonacute_uz_medication_and_safety_constraints_survive[0,1])",
  "TR", "ENGINE", "Captured uz-fixture test fails on Windows with UnicodeDecodeError (cp1251)",
  "this session: 2 fail by default; with PYTHONUTF8=1 the file passes 5/5 on cc06a76 (both directions run)",
  "tests/unit/test_rejected_citation_keeps_review_requirements.py:47 `read_text()` without `encoding='utf-8'` (locale codec reads the UTF-8 fixture)",
  "none", F, "tests", appl="YES (test portability, not engine): one-line fix `read_text(encoding='utf-8')`")
R("V2-T7 (test_the_approved_stop_rule_reaches_the_patient::test_the_reader_and_the_writer_agree_on_every_clinical_field)", "PF", "ENGINE",
  "Order-dependent SQLite setup: 'no such table: clinics'", "lead full-suite run; also fails in the old backend",
  "test isolation (schema created by another module)", "none", F, "tests", appl="YES (test isolation): root reported by the lead run")
R("V2-T8 (test_agentD_recovery_invariants::test_a2)", "WR", "ENGINE",
  "test_a2 (fence identity) fails when its file runs alone: 'no such table: notifications'", "this session: 16 pass / 1 fail running the file alone on cc06a76; ce7054d records it failing on 9540bd6 too",
  "test isolation (notifications table created by another module)", "none", F, "tests",
  test="tests/unit/test_agentD_recovery_invariants.py::test_a2_the_fence_is_a_process_id_so_a_same_process_reclaim_passes_it")
R("X-§M", "HC", "ENGINE", "'Exactly one physical call per logical stage' is not a code property: verify may split into 2 batches and the job cap is 6 physical calls",
  "X-codex code reading", "PG/application/generation_condition.py:67 MAX_VERIFICATION_BATCHES=2; dispatch_budget.py:20", "none", O, "verifier",
  appl="YES by design: overflow batching counts as one logical call; replay 24/24 and live 4/4 show 3 logical calls",
  test="tests/unit/test_verification_is_one_call_until_it_overflows.py")
R("OM-40", "TK", "ENGINE", "uz-cyrl author call read 0 cached tokens; the only difference was effort=high (INFERRED, n=1)", "live-A A3b",
  "PG/application/candidate_budget.py:506-508", "none", T, "provider",
  appl="milestone 2026-10-04: uz author (effort high) read 0 cached, en/uz-cyrl (medium) 7,623 — consistent, not proven")

# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# Historical defects (before register v4): docs/RECOVERY-LEDGER-2026-09-30.md, docs/audits/2026-10-01-llm-forensic-ledger.md
# (L-ids), docs/audits/forensic-2026-10-01/*, docs/audits/2026-09-0{3,4,5}/*. Fix SHAs are not in the local
# shallow myrehab-backend clone (16 commits), so ancestry is NOT VERIFIED; presence of the fix is by content.
# "arch" = the root file does not exist in the 6a240767 copy (mechanical check below).
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
def H(ids, cls, issue, repro, root, oldfix, status, area, test="", locs="", appl="", sig="", note="", scope="ENGINE", prev=""):
    R("HX " + ids, cls, scope, issue, repro, root, oldfix, status, area, prev=prev, test=test, appl=appl, locs=locs, sig=sig, note=note)


ARCH = "PG/application/use_case.py;PG/application/clinical_safety_interpreter.py"
H("L-06, B-16, E-03, E-11, CB§12", "GF RP", "Verify/repair empties a phase's only exercise (repair drops exercise_id; REGISTRY_MISMATCH not draftable) → job fails after every paid call",
  "af3a16cb ($0.589), 7ae85628; 16/222 jobs, $9.85", "PG/domain/entities.py:598-606 min_length=1; candidate_pipeline.py:1144, 2180-2251, 4120-4170", "none (OPEN in forensic ledger)", F, "pipeline",
  locs="PG/domain/entities.py:598-606;PG/application/candidate_pipeline.py:1144,2180-2251,4120-4170")
H("RL-2026-09-30 layer-1 gate", "GF AC", "Layer-1 gate HOLD/BLOCK ended runs with no plan", "4 staging cases", "layer-1 gate", "PR#122 9f1854fb", T, "verifier",
  appl="fix present by content (safety_review state); no named regression test")
H("RL-2026-10-01 3-call set (f19a9db0)", "GF LT", "0/6 jobs at 3 calls; PROVIDER_TIMEOUT 225 s; clock not started at first dispatch; unfundable repair failed the job; repair could unbind a registry exercise",
  "pre-3408e583 staging runs", "budget/recovery", "f19a9db0 (PR #123/#124)", E, "budget",
  test="tests/features/plan_generation/jobs/test_the_generation_clock_starts_at_first_dispatch.py; tests/unit/test_a_repair_cannot_unbind_a_registry_exercise.py")
H("L-07, D-01, A16", "GF RF", "3 NCBI 429s raise EvidenceUnavailable, cancel siblings, fail the job after paid Call 1", "b480a3b7",
  "pubmed_service.py:85-87, 150-188", "3a6c9f26", E, "evidence",
  test="tests/services/test_ncbi_throttle_is_waited_out_not_fatal.py; tests/unit/test_captured_ncbi_failure_audit.py")
H("R5-04, L-33", "GF RP", "Interrupted optional repair ends DISPATCH_UNRESOLVED; the verified plan is forfeited", "code-proven (forensic R5)",
  "candidate_pipeline.py:2329-2340, 4010-4020", "none", F, "recovery", locs="PG/application/candidate_pipeline.py:2329-2340,4010-4020")
H("E-F2, B-04 G15, D-25c", "GF TR", "Server enum media_state treated as prose → LANGUAGE_MISMATCH after $2.78", "881063ca",
  "entities.py:379; language_check.py:173-189", "499c74a, 8221bd2", E, "translations",
  test="tests/unit/test_script_check_controlled_vocabulary.py")
H("E-F3/F4", "GF TR", "Aggregate script gate kills the plan on a non-Latin patient name after every paid stage", "probe 'Қодиров Ғани'",
  "language_check.py:450-504", "made log-only later", T, "translations", appl="`looks_compliant` still in language_check.py (unchanged in v2); log-only status not tested",
  locs="PG/infrastructure/language_check.py:450-504")
H("E-F5", "TR", "Abbreviation-only values (SpO2, BP, RPE) flagged in Cyrillic plans; monitoring unit withheld", "probe", "language_check.py:325-367",
  "none", T, "translations", locs="PG/infrastructure/language_check.py:325-367")
H("F§4.2 (3181580b)", "GF", "One flagged prose field discarded the plan after 25 calls ($1.87)", "3181580b", "use_case.py:1481-1577 (legacy)",
  "language_repair stage, later removed", E, "translations", test="tests/unit/test_g2e_language_repair.py")
H("F§4.2 (23ce50a7), B-05, B-03, B-02.x, A F3, CAP, H1-G1-c, F4e, AB B-1, AB B-2, H3 F9, F§2.4, E-F9, B-04 G9/G11, A B-3, F§2.4(uz-Cyrl names), E-F12, F7#11-12, A#7, F8a, C§2, H1-N14, F1b, F2, F7#4, F7#9, F§1.1",
  "GF SV MO EL AC", "Legacy-architecture defects (use_case / clinical_safety_interpreter / claim_provenance / language_repair / segments / complexity_router / evidence_search_condition): correction schemas with no exit, fatal unretrieved PMIDs, unbounded interpretation lists, missing verdict defaults, truncation-killed targeting, monolithic re-authoring, tautological gates, hold before evidence, lexical overrides, 10-year currency window",
  "jobs 23ce50a7, a49524d4, 4677ad7f, 87c35faf, 95e7da7d, adb4b3b2, c57bf1ee, 0a231629 …", "legacy modules", "engine replaced (three-stage candidate pipeline)", NA, "pipeline",
  locs=ARCH + ";PG/application/claim_provenance.py;PG/application/language_repair.py",
  appl="NO: the root modules do not exist in the 6a240767 copy nor in v2")
H("B-04 G10, A§4.1, CV§9A", "GF", "Post-assembly provenance gate used the pre-grounding list and destroyed the plan", "e0f779f7 ($3.18)", "use_case.py:914/954 (legacy); later root: passage-less guideline rows",
  "later fix", E, "evidence", test="tests/unit/test_presented_evidence_is_citable_evidence.py")
H("B-04 G13, B-04 G12", "GF LF", "Targeted PMIDs never trusted (forced live NCBI check) / stripped as 'fabricated'", "code", "use_case.py:1114-1118 (legacy)",
  "none", T, "evidence", appl="historical audit marks it present at 6a240767 but cites a legacy file; current equivalent not identified")
H("FA F1, H3 F6, A F7", "GF MO", "Verify batch sized to the output window → LLM_TRUNCATED; 8,192 reasoning floor exhausted targeting",
  "137d55c0, d80a9ca7, adb4b3b2", "openai_provider.py:62", "G1 (1658dd2/5204171)", E, "budget", test="tests/unit/test_g1_routing_budgets_dead_mechanics.py")
H("F§3 M2/M7, E-F1, H1-N3, F§3 M1/M8", "GF TK", "Language clamps erased the language term (LLM_TRUNCATED ru/uz-Cyrl); multipliers on stages nobody reads",
  "ledger: 4 ru / 2 uz-Cyrl truncations", "openai_provider.py:145; candidate_budget.py", "limits_for(model); ratio corrected", E, "budget",
  test="tests/unit/test_agentF_language_multiplier_is_the_measured_ratio.py")
H("FA F5", "GF", "12/12 corpus runs held (corpus lacked current facts)", "2eae600e…", "test corpus", "corpus_reconcile.json", NA, "tests",
  appl="NO: test-data defect, corpus reconciled; not engine behaviour")
H("CG C-11", "SV", "No per-model context-limit table", "code", "context estimation", "table + ContextOverflowError", T, "budget",
  appl="fix present by content; no named regression")
H("CB§16, L-37, F-11", "LT FM", "App rate limiter 100/min vs ~108/min polling → 429 on POST /plans/jobs; shared per-user bucket stalls progress",
  "API log", "rate_middleware.py (host)", "3a742f7d", NA, "host (outside v2)", scope="HOST", appl="middleware not in v2 (test_client_ip_resolution absent)")
H("RL-2026-10-03 (82494bd6)", "RM GF", "ru: assessed gait intervention missing from the SQL lookup; coverage overrode the duration doctor-confirmation",
  "82494bd6", "exercise matcher; recommendation_coverage", "38cb8c60, da8477e6, 96fea0a6 (PR #140)", E, "registry",
  test="tests/unit/test_internal_intervention_routing.py")
H("RL 40d92e74", "GF ER", "uz EVIDENCE_NOT_FOUND with root unresolved", "40d92e74", "not verified", "none", T, "evidence",
  appl="the whole-job stop is ELIMINATED (EV-4); the retrieval cause is not traced")
H("CB§13 (monitoring 500)", "SV", "Doctor-added monitoring → 500 at approve (`evidence_pmids: []`)", "CB§13", "plan_writer.py:747", "root-contracts (e) → 422", T, "approval-api",
  appl="fix present per source; not tested here")
H("RL acute matrix (f02805cf)", "MO DP", "Author strict json_schema output looped on whitespace (36,590 tokens)", "f02805cf, 8dbd8029, da99191c",
  "unstreamed Responses call", "PR#126 83203b8c", E, "provider", test="tests/features/plan_generation/infrastructure/test_stream_degeneration_watchdog.py")
H("B-02 (degenerate usage)", "MO XO", "Degenerate-stream aborts record no usage or cost; summary undercounts calls", "complex-uz-1790837860",
  "openai_provider.py:797-841", "none", T, "provider", locs="PG/infrastructure/openai_provider.py:797-841")
H("R1-03, R2-01, B§1/C3, C-C7(c)", "MO RP", "Truncated/malformed answers billed, refused and re-bought (14 truncations, $2.88); 16-41k ceilings exhausted",
  "DB (forensic)", "candidate_recovery.py:125-143; openai_provider.py:402", "none (by design)", F, "recovery",
  locs="PG/application/candidate_recovery.py:125-143;PG/infrastructure/openai_provider.py:402")
H("CC (repair schema)", "MO RM", "Repair patches not validated against a schema envelope", "static", "candidate_pipeline.py:1752-1769", "schema bound", E, "verifier",
  test="tests/unit/test_codex_candidate_findings_wave2_2026_09_05.py")
H("CAP (44d1764f)", "MO", "LANGUAGE_MISMATCH with an empty list (fixture provider)", "44d1764f", "fixture provider", "fixed", T, "provider", appl="no named regression")
H("A F5, H3§5, FA H2 (force_tool)", "DP", "force_tool never read → byte-identical cutover re-send; complexity_profile twice (legacy). Residual: force_tool=True still passed and never read",
  "881063ca, bb1eb6d6, 99b9d36f", "openai_provider.py:355-386; candidate_pipeline.py:5377, 5439, 5829, 6115", "G1 (re-send paths removed with use_case.py)", F, "provider",
  locs="PG/application/candidate_pipeline.py:5377,5439,5829,6115", note="Duplicate sends lived in the deleted use_case; the dead parameter remains.")
H("R1-08", "DP PF", "Lost reservation commit-ack wrote a second reservation", "PG test", "call_recorder.py:226", "v1148 reservation_token", E, "persistence",
  test="tests/features/plan_generation/infrastructure/test_paid_reservation_durability.py")
H("A§4.2, CV§9A (memo key)", "DP ER", "Evidence memo key read `medications`, not `drugs`: 3 drug terms → 1 fetch", "probe", "evidence_retriever.py:686-692",
  "key fixed", T, "evidence", appl="fix present by content; no named regression")
H("C-C2 Gap1", "DP RP", "report() and heartbeat swallow DB errors: a displaced run keeps paying", "test_a4/test_a5 (characterisation tests PASS on HEAD = defect pinned)",
  "worker.py:541, 816 (now ~1579)", "none", F, "jobs",
  test="tests/unit/test_agentD_recovery_invariants.py::test_a4_a_db_error_in_the_progress_report_lets_the_displaced_run_keep_paying",
  appl="YES: the characterisation test asserting the defect passes on cc06a76")
H("L-08, F-01, R1-06", "RP", "After a 429 the next Generate opens a new episode with an empty checkpoint and re-buys every stage", "job 9ae55e ($0.377)",
  "rate_limit_retry_provider.py:54; generation_episode.py:176-209; FE doctor-plans-gate.tsx:790-825", "none", T, "recovery",
  prev="ce7054d adoption (`adopt_completed_calls`) adopts a failed/cancelled donor's completed answers for the same request_hash",
  test="tests/features/plan_generation/jobs/test_a_new_job_adopts_the_dead_jobs_paid_answers.py",
  appl="adoption covers the failed-donor case; the 429-then-new-Generate path itself is not a named test")
H("L-09, R1-01", "RP", "Retry re-buys every verify batch", "probe C5", "candidate_checkpoint.py:118-122", "none", T, "recovery",
  locs="PG/infrastructure/candidate_checkpoint.py:118-122", appl="W2 (C6-3) rewrote the retry reset table here; verify-batch re-purchase on Retry is not tested")
H("R1-07", "RP DP", "Resume re-dispatched an uncertain pending call", "probe C2", "candidate_recovery.py", "9c37b854", E, "recovery",
  test="tests/features/plan_generation/jobs/test_an_interrupted_call_never_blocks_the_patient.py")
H("R5-02", "CK", "`pending` written before the reservation, so a never-sent call reads as uncertain", "forensic R5", "call_recorder", "46c7eb29", E, "persistence",
  test="tests/unit/test_agentD_recovery_invariants.py::test_e1_the_pending_row_is_committed_before_the_provider_is_ever_called")
H("D§6 (attempt_no)", "CK DG", "attempt_no always 1, so attempts collide on the ledger key", "agentD", "worker.py", "fixed (claim counter)", E, "jobs",
  test="tests/unit/test_agentD_recovery_invariants.py::test_x1_the_attempt_number_now_comes_from_the_job_rows_own_claim_counter")
H("L-28, R5-01", "WR SJ", "An interrupted call blocked the patient permanently", "dac284a4, 21ce2c78", "unresolved dispatch", "46c7eb29/17bb56ec, 8f04e408",
  E, "recovery", test="tests/features/plan_generation/jobs/test_an_interrupted_call_never_blocks_the_patient.py",
  note="The bounded 409 window (deadline + 60 s) is row OM-1.")
H("R6-02", "WR RP", "Lease loss cancels the heartbeat's own in-flight call", "forensic R6", "worker.py:1090", "none", F, "jobs", locs="PG/jobs/worker.py:1090")
H("C-C1", "SJ", "Jobs parked 590-2,031 s: dispatcher started inside the recovery try", "C-C1", "worker startup", "2462042", E, "jobs",
  test="tests/unit/test_dispatch_is_never_blocked_by_recovery.py")
H("C-C2 (cancel)", "RP", "Cancel did not stop the paid call", "028a1099, 55a14429", "worker", "8511553, 2c5b12b", E, "jobs",
  test="tests/unit/test_cancel_actually_stops_the_generation.py; tests/features/plan_generation/jobs/test_displaced_worker_abandons_run.py")
H("C-C8(c)", "WR", "Fence was a process id, so attempt 1 won the terminal write", "agentD test_a2", "job_repo.py:128", "fixed", T, "jobs",
  test="tests/unit/test_agentD_recovery_invariants.py::test_a2_the_fence_is_a_process_id_so_a_same_process_reclaim_passes_it",
  appl="its test is red when run alone (V2-T8, missing notifications table)")
H("CG G8, H2-1.4, H2-1.3, D T-17, H2-2.3, CG G10, H2-5.5, C-C3(b), CG G7, G§2, F§1 (uz-cy), FB regression_criteria, H1-N9, A C-2, E-F11, RL uz-Cyrl warning, RL _operator_free",
  "PF WR TR AC", "Historical fixes present by content without a named regression in v2: premature push after fenced write; reap-on-read; approval UPDATE status guard; approval read-before-claim; invalid CONCURRENTLY index check; record_usage overwrite/double count; usage job_id NULL across threads; author model missing from pricing; 'uz-cy' truncation; regression_criteria never written; quota text vetoing the chain; structured case skipping acute assessment; ru case transliterated; uz-Cyrl warning in Latin; review records stripped",
  "historical audits/ledgers (jobs as recorded there)", "various", "fixed before 6a240767 (per source)", T, "tests",
  appl="fix present by content per the historical pass; each needs a named regression test to count as ELIMINATED")
H("L-01, A7", "HC", "Host evaluations made 384 calls ($65.45) with no ledger row", "forensic L-01", "dispatch without ledger", "a846d18b / 8377a303", E, "provider",
  test="tests/unit/test_no_paid_dispatch_without_a_ledger.py")
H("A0.1, F3a, D-10, F3b, H3 (trace windows)", "HC", "Unlisted stages (link_repair, phase_evidence_query, evidence_query_translation); paid readiness interpretation; trace windows misattributed calls",
  "forensic", "legacy stages / readiness endpoint", "readiness endpoint removed", T, "provider", appl="removal per source; not re-verified here")
H("FA F3, H1 Graph3", "HC RP", "Sibling verify batches billed 8.5 min after the job died (no gather_or_cancel)", "d80a9ca7",
  "candidate_pipeline.py:5854 runs every batch to its end", "9b8d3fd `gather_or_cancel` — ABSENT at 6a240767", F, "verifier",
  locs="PG/application/candidate_pipeline.py:5854")
H("H3§1.1, H1-N4, C-C6", "HC PF", "Raised or truncated calls not booked ($0.6-0.9/job)", "forensic", "call ledger", "v1099 + record_aborted", E, "persistence",
  test="tests/unit/test_g0_call_ledger.py")
H("RL b41e419f, H1-C17", "RF", "Empty-account 429 classed transient and slept on", "staging", "llm_error_classifier", "b41e419f", E, "provider",
  test="tests/unit/test_llm_error_classifier.py", note="H1-C17 (`circuit_open` unclassed) not separately tested.")
H("FA F2, H1-C4, CB§6, R3-01", "SJ LT", "Language-scaled deadlines (22d51efe ran 1,342 s); 429 retry with a stale deadline overran 180 s; old long deadlines",
  "22d51efe", "worker/openai_provider", "G1 900 s watchdog; root-contracts (g); f488f80", E, "jobs",
  test="tests/unit/test_one_generation_deadline_bounds_every_call.py")
H("C-C2 Gap2", "SJ", "Closing the tab leaves the job running at full cost (no client lease)", "C-C2", "design", "none", O, "jobs",
  appl="YES by design (server-side job survives refresh; durable progress is a requirement)")
H("C-C4, D-16, A F8#12", "DG RF", "Identical input re-runs the full chain after failure/hold/cancel or a success >10 min old (17 hashes / 48 jobs / $18.66-20.83)",
  "forensic DB", "PG/api/routes.py:1146-1217", "partial: test_a_completed_generation_is_not_replayed_forever", F, "jobs",
  test="tests/unit/test_a_completed_generation_is_not_replayed_forever.py", appl="completed-success replay is bounded (test passes); failure/hold/cancel re-runs have no cooldown (RC-4)")
H("D (c2)/(d1)", "DG", "The one-in-flight index stops protecting once the job leaves queued/running (e.g. approving)", "agentD c2 PASSES on HEAD = defect pinned",
  "app/models/plan_generation_job.py:24", "none", F, "persistence",
  test="tests/unit/test_agentD_recovery_invariants.py::test_c2_the_index_stops_protecting_the_moment_the_job_leaves_queued_or_running",
  appl="YES: characterisation test asserting the gap passes on cc06a76")
H("D T-1, H2-1.1, H2-5.3", "DG PG", "Episode sequence read-then-write; no per-patient in-flight invariant", "agentD", "generation_episode.py", "advisory lock; v1130",
  T, "persistence", appl="fix present by content; residual false 422 copy at routes.py per source; no named regression")
H("L-03, B-01, D-03, E-02", "TK RF", "Repair bought without the fix in context; 27% of repairs delivered nothing", "forensic L-03", "repair routing", "c976ddcf", E, "verifier",
  test="tests/unit/test_a_repair_is_bought_only_when_the_context_holds_the_fix.py")
H("L-04, E-01, F-G02, E-10", "TK GO", "Repair bought for a refused programme length; refused repaired timeline delivered as authored", "2403fc0e ($0.072), 5ed9e873",
  "repair routing", "3a6c9f26", E, "verifier", test="tests/unit/test_programme_length_is_confirmed_not_repaired.py")
H("L-02, B-20", "TK", "Fast tier on every call", "forensic L-02", "tier policy", "9f88e426", E, "budget",
  test="tests/features/plan_generation/infrastructure/test_fast_tier_only_when_the_deadline_needs_it.py", note="LM-5 (stale constants) remains open.")
H("AB§0, CV", "TK XO", "Cost function had no cached-input term", "forensic", "pricing", "fixed", E, "provider",
  test="tests/features/plan_generation/infrastructure/test_cached_input_pricing.py")
H("L-29", "PF RP", "call_recorder finalise was a single attempt: a DB blip lost a paid answer", "probe C4", "call_recorder.py:374-379", "3a6c9f26", E, "persistence",
  test="tests/features/plan_generation/jobs/test_a_paid_answer_survives_a_database_blip.py")
H("B-09, L-17", "TK EL", "Unread `clarifications_requested` / `plan.actions`; three fact-coverage authorities", "forensic", "author schema", "none", F, "prompts")
H("D-08, F§2.3, A-3", "TK", "Author writes `name`/phase fields the server overwrites", "forensic", "entities.py:298", "none", F, "prompts",
  locs="PG/domain/entities.py:298")
H("B-02.4, C§3, C§6", "TK", "Server-spliced facts billed to the verifier; VERIFY re-asks deterministic assertions", "forensic", "candidate_pipeline.py:3787",
  "none", F, "verifier", locs="PG/application/candidate_pipeline.py:3787")
H("E-14", "TK", "Dead 'repair while HOLD' branch", "code", "candidate_pipeline.py:4245", "none", F, "verifier", locs="PG/application/candidate_pipeline.py:4245")
H("D-11, L-24, F-G07", "ER LT", "Evidence deadline 60 s × ceil(q/3), not tied to the 180 s clock", "forensic", "evidence budget", "evidence_time_budget",
  E, "evidence", test="tests/unit/test_a_spent_generation_budget_is_not_an_evidence_outage.py")
H("A#6", "ER XC", "Hardcoded GRADE rerank with cap 12", "audit A", "evidence_retriever.py:506 rerank", "41f64e6 deleted rerank_evidence_by_strength", NA, "evidence",
  sig=r"def rerank_evidence_by_strength", appl="NO: deleted in v2 41f64e6")
H("A#14-15, A§4.3b, F4a, CC (keyword maps)", "ER RM XC", "Hardcoded `_DOMAIN_INTERVENTION`, `_KEYWORD_EXPANSIONS`, `_REGION_TERMS`; 3-character token floor admits 'hippocampal' for 'hip'",
  "audit A; CC", "evidence_retriever.py:76, 264, 378; exercise_repo.py:225, 583, 717", "partial (fa035f3, 921286f deleted the stopword lists)", T, "registry",
  locs="PG/infrastructure/evidence_retriever.py:76,264,378;PG/infrastructure/exercise_repo.py:225,583,717",
  appl="both files rewritten in v2; tests/independence/test_no_hardcoded_clinical_data.py passes but does not prove these maps gone")
H("C§1#22, CV§9C, CC (recheck statements.N)", "EL", "Whole-object verifier lost 15 claims; 33 verifier-like passes; recheck test never exercises a statements.N replacement",
  "5bec8773", "verifier", "W1 per-field leaves (LM-9)", T, "verifier")
H("H3 F3, CG C-7", "LF", "Plan-author case text silently cut at 15,000 characters (`max_length=15000`)", "H3", "prompt_sanitizer.py:165", "caller removed", T, "pipeline",
  appl="900-word cap bounds normal input; any remaining 15,000 cap on the dispatch path not verified")
H("H3 F8, A#16, F11", "LF", "Silent slices: meds[:5], [:12], [:400], passage [:4000], top-12", "H3", "various", "partial (DPB-8 marker)", F, "pipeline")
H("CB§13 (draft id), CB§19(b), CV§5", "LF GO", "Draft exercise_id popped; client finding_id stored; same-day candidate holes", "CB", "various", "not verified", T, "pipeline")
H("RL 7d61e743", "RM", "Exact-name lookup used canonical_name only", "staging", "exercise_repo", "7d61e743", T, "registry",
  appl="its regression test_registry_owned_name_lookup.py is not in v2; W4 rewrote the lookup",
  note="tests/unit/test_registry_owned_name_roundtrip.py (13 pass) covers the round trip, not this lookup.")
H("F§2.3 (naming)", "RM", "Model-rendered exercise names varied between runs", "F§2.3", "registry naming", "naming contract", E, "registry",
  test="tests/unit/test_registry_naming_contract.py")
H("RL 70440f78 (PR #139)", "RM", "STROKE_STS_001 returned without its version", "staging", "registry provenance", "70440f78", E, "registry",
  test="tests/unit/test_registry_version_provenance.py")
H("F§4.1, F§4.3, CB§8", "TR", "No cross-language meaning check; server string tables never tested in 4 languages; English leaks in short strings; one missing translation fails the job",
  "F; CB§8", "PG/domain/language_detect.py:179", "none", F, "translations", locs="PG/domain/language_detect.py:179")
H("CC, D-21", "VM", "Doctor video answer is a bare URL", "code", "candidate_delivery.py:235", "none", F, "media", locs="PG/application/candidate_delivery.py:235")
H("CB§9 (edit_history)", "VM PF", "Video confirm missing from edit_history; orphan media row", "CB§9", "media confirm", "none", T, "media")
H("F-G09, F-G12, H2-2.4", "PF", "Usage rows upserted twice; ledger HMAC never verified; delivery notification lost on replay", "forensic", "persistence", "none", F, "persistence")
H("F-06, L-36, F-07, L-35, F-08, F-G04", "PG LT PT", "~31 statements per 304 poll; finished plan decrypted before a 304 can answer; jobs list decrypts 100 rows; ETag includes updated_at forcing full 200s",
  "forensic", "job poll path", "none", F, "persistence")
H("C-C8(d)", "PG QR", "No SKIP LOCKED in job claim", "C-C8", "job claim", "none", T, "jobs")
H("F-G14", "LT", "Repeated deterministic work", "forensic", "various", "none", T, "pipeline")
H("RL 09-30 currency", "AC", "Acute state carried certainty, not currency (chest pain, calf swelling)", "staging", "safety_review", "9f1854fb", T, "verifier",
  appl="its regression test_g2d_currency_invariants.py is not in v2; W7 c6ed3cd uses is_active_acute_finding",
  note="Copy or re-create the currency test.")
H("RL PR #125", "AC", "A ru/uz true emergency became DOCTOR_ATTENTION (state read from a list the model left empty)", "staging", "safety state",
  "b41e419f", E, "verifier", test="tests/unit/test_a_current_emergency_is_never_downgraded.py")
H("A C-3/C-4, CC (taxonomy)", "AC", "Acute engine returns PROCEED on an empty or closed taxonomy", "audit A", "PG/policy/engine.py:273-315", "none", F, "policy-config",
  locs="PG/policy/engine.py:273-315")
H("F-G06, L-18", "TK FM", "48.6 KB of doctor view nothing reads", "forensic", "projection", "none", F, "approval-api")
H("C-C8(a)", "FM PF", "Holds stored as `failed`; no outcome column", "C-C8", "job status", "none", F, "persistence")
H("AGENT-E E-05..E-08", "FM", "No link to the patient after approval; JobStatus lacks patient_id/plan_id; job id not persisted", "AGENT-E", "API + FE", "none", F, "approval-api")
H("F8c", "PT GO", "Progression criteria are free prose", "F8c", "author schema", "none", O, "prompts",
  appl="structured progression would need a schema decision (no hardcoded thresholds allowed)")
H("CB§12/14 (sparse complex)", "SP GO", "Complex cases collapse to 1 phase, 1-2 exercises, 0 monitoring", "75c5f973, 7ae85628, cd25e0a6, 2403fc0e, 6a63b1c0",
  "author output under the staging policy", "none", T, "prompts",
  appl="no complex case has been run on v2 live (milestone cases 43-47 words); PL-2 owner decision; needs a live complex-case measurement")
H("CB§12 (goals)", "GO", "Goals exist in the author schema but are not disclosable when absent", "CB§12", "candidate_pipeline.py:1937", "partial", F, "pipeline",
  locs="PG/application/candidate_pipeline.py:1937")
H("L-13", "TK", "Author receives 40 registry rows (2.7 cited) incl. stored instructions and the whole evidence pack (0.75 rows cited)", "forensic L-13",
  "candidate_pipeline.py:2449, 5232, 5236, 6518-6544", "partial (e9dbf85)", O, "prompts",
  appl="kept on evidence (e9dbf85: instructions are the only description for 125/840 rows; cap 12)")
H("L-15", "TK", "Each fact sent with value == source_quote", "forensic L-15", "fact_authority.py:33-35", "e9dbf85", E, "pipeline",
  test="tests/unit/test_author_request_carries_what_the_author_needs.py")
H("L-19", "LT", "Call 2 author is 59% of wall (62 s mean, first token 22-27 s at effort high)", "forensic B6", "model/effort", "none", O, "budget")
H("L-23", "ER", "Staging policy searches supplementary questions (5-8 searches/job vs 1.9)", "forensic", "execution_contract.py:18-20, 41", "none", O, "policy-config")
H("L-25, L-26", "XC GF", "Deploy rewrote ENVIRONMENT to staging (503 CLINICAL_POLICY_NOT_APPROVED); admission shipped with no defaults (503)", "staging 2026-10-01",
  "configured_policy.py; generation_admission.py", "FIXED-LIVE (env restore; 12/6/60 admission)", O, "policy-config",
  appl="same root as CF-1 (draft policy needs approval) and CF-3")
H("L-27", "XL", "Deploy checks probe /health, not /health/ready", "readiness 503 for 44 min unseen", "deploy scripts", "none", NA, "platform", scope="PLAT",
  appl="deploy scripts not in v2")
H("L-30", "VM", "Registry video binds only with a recorded content review (0 reviews)", "959 verified, 0 reviews", "registry_media_authority.py:46-61",
  "3f47f0a0 / d03f5e3b (workflow)", O, "media", appl="same as RG-5 (content review is owner work)")
H("L-34", "PG CK", "36 locked transactions/job, 18 full checkpoint re-encryptions (102→425 KB); ~883 KB kept", "forensic", "candidate_checkpoint.py:308-399",
  "none", O, "persistence", appl="same decision as DB-2 (kept on evidence, 2b65484)")
H("L-38", "FM", "Plain HTTPException(detail={code,message}) rendered as CONFLICT/VALIDATION_ERROR with a stringified dict", "forensic",
  "app/core/exception_handler.py:225-262", "8f04e408 (+ web c125bdc3)", T, "approval-api", locs="app/core/exception_handler.py:225-262",
  appl="fix present per source (FIXED-LOCAL); tests/features/plan_generation/api/test_exception_handlers.py not run here")
H("L-39", "XL", "Legacy validate_plan_safety says '[CRITICAL] no red flags' for every three-layer plan", "forensic", "api/endpoints/plan_approval.py:242-246",
  "none", NA, "host (outside v2)", scope="HOST", appl="legacy endpoint not in v2")
H("CS-1 (CURRENT STATE)", "FM", "Patient workspace 503 (no enrollments); approval → PatientToday delivery not verified live", "recovery ledger", "auth.py:835-846",
  "none", NA, "host (outside v2)", scope="HOST", appl="host auth/patient workspace")
H("CS-6 (CURRENT STATE)", "WR", "Rollback: a new-version job with a decision fails closed on an old worker (`extra='forbid'`)", "recovery ledger", "payload schema",
  "none", O, "jobs", appl="v2 deploy changes contract hash (FIX-LEDGER deploy note); rollback policy is an owner decision")
H("CS-8/9 (CURRENT STATE)", "LF GO", "Per-medication disposition not recorded; 'pain 6/10' filed as comorbidity", "recovery ledger", "fact categories / medication disposition",
  "none", F, "pipeline")
H("CS-9 (shared key)", "XL", "Production shares the staging OpenAI key", "recovery ledger (fcf8656e6dfd)", "host env", "none", NA, "platform", scope="PLAT",
  appl="environment secret, not engine code; open for the owner")
H("CS-10 (checkpoint_readonly_lease)", "CK", "checkpoint_readonly_lease test flaky under load", "recovery ledger", "test", "none", T, "tests")
H("FE historical (RL/AGENT-E/D/CB/FB/CAP)", "FM PT TR LF GO VM", "Frontend historical set: arc fill backwards / step order / screen-reader text / frozen vocabulary; raw acute_activation_review on verdict line; missing locale keys (planDoseSets, MEDICATION_IDENTITY_WITHHELD, 2/6 dial labels); escalation reasons twice; React duplicate keys; 'Progress was preserved' with no checkpoint; media_state unread; disclosure gate without UI; doctor cannot write safety alerts; composer does not prefill from Patient 360; plan screen misses goals/outcomes/conflicts",
  "frontend audits", "myrehab-frontend", "several fixed (cd2227df, 4ecfb47c, 65eb687b, 2f16a648, 8eaaedb7, web PR #239) per the recovery ledger", T, "frontend (outside v2)",
  scope="FE", appl="frontend not in v2; current frontend state not checked in this session")

# Merge source IDs that the historical and omission passes map onto existing canonical rows.
ALSO = {
    "LM-23,": "H2-3.8, H1-C7, R1-05, G-D1, FA F4, H1-C10",
    "CF-2,": "A1, A8, L-05, A2 (preflight twice)",
    "UA-5": "D-14, L-22",
    "OM-58N": "D-14, L-22 (negative cache), audit-3 D7, audit-3 D8, AUDIT-MAIN Q14",
    "OM-99": "audit-7 §69",
    "OM-41,": "live-A §5, deep-3 D3-4, D3-4",
    "OM-39,": "live-A A6, OM-39 residual",
    "OM-3": "R1-04",
    "RC-1,": "C-C3(a), R2-02, R5-06",
    "OM-5": "L-10, R1-02",
    "RC-2,": "H1-N6",
    "C7-1,": "CB§5, H1-N10",
    "UA-1": "AGENT-E E-10",
    "RC-6,": "CV§9G",
    "LM-7,": "§5.3, OM-40 (see own row)",
    "V2-R1": "B-10, E-06, L-16, OM-37 residual, audit-2 H3",
    "LM-2,": "B-22b, L-32",
    "DA-1,": "B-22a",
    "C5-4": "CB§10",
    "LM-12": "F1, CG G5, B-21, L-11",
    "C7-7,": "L-14, L-31",
    "RG-5,": "RL manifest 55×404",
    "C7-9,": "CB§9 (not_required)",
    "RG-6,": "D-20",
    "C4-3,": "A10, B-17",
    "LM-21,": "C-C5",
    "C7-2,": "C-C8(e)",
    "LM-19,": "H1§2.2",
    "C7-5,": "H2-2.1",
    "C6-6,": "C-C2 Gap3",
    "C6-1,": "F2b",
    "OP-3,": "F§6 L4",
    "DB-2,": "F-07, L-35 (decrypt half)",
    "E4-2,": "H2-1.6, H2-5.6",
    "E4-1": "CB v1145",
    "DA-5,": "H2-3.2",
    "LM-4,": "B-13",
    "LM-17": "E-08",
    "LM-18,": "H1-N8",
    "RC-4,": "H2-4.2, H1-N11",
    "OB-2": "CB§7, H1-N5, CAP (progress)",
    "N8,": "H2-4.3",
    "LM-1,": "GS (88% correction rounds), F§2.4, RL repair rate 17/37",
    "RG-3,": "CB 38fa3502",
    "DD-3,": "G-D7",
    "PL-6": "CB§12 (interactions)",
    "LM-14,": "CB§12 (monitoring)",
    "LM-8,": "CV§2",
    "C7-3,": "B§3.3",
    "LM-15,": "C§4",
    "LM-10,": "E-05",
    "LM-20,": "B-12, E-07, E-09, L-15 (see own row)",
    "RG-12": "B-06, D-05",
    "RG-4,": "F4b",
    "C5-7,": "F-15",
    "FE-5,": "F-G15",
    "FE-1,": "CB§2",
    "OM-89H": "F§2.4 (hold)",
}
for _row in ROWS:
    for _key, _extra in ALSO.items():
        if _row["ids"].startswith(_key) or _row["ids"] == _key.rstrip(","):
            _row["ids"] += ", " + _extra
            break
    if _row["ids"].startswith(("FE-W1d", "FE-HDR")):
        _row["status"] = T
        _row["prev"] = ("myrehab-frontend branch fix/finding-headlines-for-engine-v2: 17cfda73 (self-check sender), 594a43d7 "
                        "(headline keys for 9 codes) — reported by the lead, unmerged, not verified in this session")


# Per-area fix waves record their closures in ledger/resolutions/*.json (a list of entries, or {"resolutions": [...]}).
# An entry claims a status for the rows whose source IDs it names; finalise() still demands the evidence: an
# ELIMINATED claim stands only when its tests pass on HEAD and fail on the parent of its fix commit, both measured
# by scripts/run_defect_ledger_tests.py into scripts/defect_ledger_testruns.json.
TEST_PATH = re.compile(r"tests/[\w./-]+?\.py")


def _added_at(path: Path) -> int:
    """When the file entered the repository (unix time of its adding commit); a file not yet committed is newest."""
    out = git("log", "--diff-filter=A", "--format=%ct", "--", path.relative_to(ROOT).as_posix()).split()
    return int(out[-1]) if out else 2**62


def resolution_entries() -> list[tuple[str, dict]]:
    """Every wave's entries, OLDEST WAVE FIRST, so a later wave's status for an ID wins. Name order applied
    spec-a.json (00:51) after b2a.json (02:24) and b2b.json (04:01): SPEC-X1..X5 and NEW-prescription-time kept
    spec-a's open status although b2a/b2b resolved them (measured 2026-10-05)."""
    out = []
    for path in sorted((ROOT / "ledger" / "resolutions").glob("*.json"), key=lambda p: (_added_at(p), p.name)):
        data = json.loads(path.read_text(encoding="utf-8"))
        entries = data.get("resolutions", []) if isinstance(data, dict) else data
        out += [(path.stem, e) for e in entries]
    return out


def bare_id(source_id: str) -> str:
    """'V2-N1 (W4-d)' and 'audit-7 §35 (NCBI retries vs 60 s window)' name V2-N1 and audit-7 §35."""
    # A comma inside the parenthesis ("V2-C85 (C8-5, OM-20)") leaves "V2-C85 (C8-5" and "OM-20)" after a split.
    return re.sub(r"\s*\(.*$", "", source_id).strip().rstrip(")").strip()


def row_ids(row: dict) -> set[str]:
    return {bare_id(i) for i in row["ids"].split(",") if bare_id(i)}


def apply_resolutions() -> None:
    claimed: dict[str, str] = {}
    for wave, entry in resolution_entries():
        ids = entry.get("ids") or [entry.get("id")]
        # An entry may pack several IDs into one string ("NEVER-FAIL-d27, OM-81, C5-6").
        ids = [bare_id(part) for i in (ids if isinstance(ids, list) else [ids]) if i
               for part in str(i).split(",") if bare_id(part)]
        # Short source IDs repeat across audits ("F1" is in both EV-4 and LM-12): an entry belongs to the row of its
        # first (canonical) ID; only an entry whose first ID is on no row falls back to any shared ID.
        hits = [r for r in ROWS if ids[0] in row_ids(r)] or [r for r in ROWS if set(ids) & row_ids(r)]
        # EVERY ID KEEPS A ROW. An ID on no row used to be printed and dropped: measured 2026-10-05, after b2b's
        # entry (d4, d6, d8, d18) took NEVER-FAIL-d4's row, the never-fail entry "d4, d5, d9, d13, d19, d21"
        # matched by d4 and its other IDs left the ledger. The IDs no row carries get one row, with this entry.
        known = set().union(*(row_ids(r) for r in ROWS)) if ROWS else set()
        orphan = [i for i in dict.fromkeys(ids) if i not in known]
        if orphan:
            owner = orphan[0].startswith(OWNER_RULE_PREFIXES)
            # Paths of an owner rule (NEVER-FAIL, the universal spec) are requirements, not inherited defects, and
            # a defect a v2 wave found itself has no older source: the entry that found it is its row.
            ROWS.append(dict(ids=", ".join(orphan), cls="GF", scope="ENGINE", from_resolution=True,
                             issue=str(entry.get("issue") or entry.get("root") or "")[:400],
                             repro=("owner rule inventory (ledger/decisions.md NEVER-FAIL; owner spec 2026-10-04)"
                                    if owner else f"found by v2 wave {wave} (ledger/resolutions/{wave}.json)"),
                             root=str(entry.get("root") or ""), oldfix="none", status=F,
                             area=("never-fail" if orphan[0].startswith("NEVER-FAIL") else "owner-spec") if owner
                             else f"v2-{wave}",
                             prev="", test="", appl="", locs="", sig="", note=""))
            hits = [*hits, ROWS[-1]]
        # A row an earlier ENTRY created groups IDs only because that entry listed them together; an entry that
        # names some of them takes those out to their own row instead of restating the others' status
        # (2026-10-05: b2b's entry for NEVER-FAIL-d4 overwrote d5, d9, d13, d19, d21 on never-fail's row).
        # Rows from the audit registers list aliases of one defect and are never split.
        split = []
        for row in hits:
            if row.get("from_resolution") and not row_ids(row) <= set(ids):
                mine = [i for i in row["ids"].split(", ") if bare_id(i) in set(ids)]
                rest = [i for i in row["ids"].split(", ") if bare_id(i) not in set(ids)]
                row["ids"] = ", ".join(rest)
                ROWS.append({**row, "ids": ", ".join(mine), "note": row["note"]})
                split.append(ROWS[-1])
            else:
                split.append(row)
        hits = split
        ids = set(ids)
        unmatched = ids - set().union(*(row_ids(r) for r in ROWS))
        for row in hits:
            key = row["ids"]
            if key in claimed and claimed[key] != wave:
                row["note"] = (f"also resolved by wave {wave}. " + row["note"]).strip()
            claimed[key] = wave
            claim = entry["status"].strip().upper()
            claim = next((s for s in (E, NA, T, F, O) if claim.startswith(s)), F)
            row["status"] = claim
            fix = entry.get("fix_commit") or ""
            row["prev"] = f"v2 {fix} ({wave})" if fix else f"({wave})"
            tests = list(dict.fromkeys(TEST_PATH.findall(entry.get("test") or "")))
            row["test"] = "; ".join(tests)
            row["fix_shas"] = re.findall(r"\b[0-9a-f]{7,40}\b", fix)
            # A fix that predates v2 (no v2 fix commit) is proven by its own recorded reproduction (old engine
            # export, mutant), never by another row's pre-fix run of a shared test file.
            repro = str(entry.get("fail_before") or "").strip()
            # Only a recorded failing reproduction counts ("n/a", "not reproduced ..." are not one).
            row["predates_v2_repro"] = "" if row["fix_shas"] or re.match(r"(?i)(n/a|not|none|$)", repro) else repro
            row["note"] = " ".join(x for x in (
                f"v2 root: {entry.get('root')}." if entry.get("root") else "",
                f"fail-before: {entry.get('fail_before')}." if entry.get("fail_before") else "",
                f"pass-after: {entry.get('pass_after')}." if entry.get("pass_after") else "",
                entry.get("note") or "", row["note"]) if x).strip()
        if unmatched:
            UNMATCHED.append(f"{wave}: {', '.join(sorted(unmatched))}")


def apply_decisions() -> None:
    """ledger/decisions.md decides every OWNER-DECISION row. A decision to keep or accept the current behaviour closes
    the row (the behaviour is the decided design, named in the note); a decision to change it is work: OPEN-NEEDS-FIX
    until a fix wave's resolution proves it. Applied after the resolutions, to every row they left open."""
    table = (ROOT / "ledger" / "decisions.md").read_text(encoding="utf-8").splitlines()
    for line in table:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 3 or cells[0] in ("Row", "---"):
            continue
        whole = [bare_id(i) for i in cells[0].split(",") if bare_id(i)]
        ids = set(whole) | {bare_id(i) for i in re.split(r"[,/]", cells[0]) if bare_id(i)}  # "OM-23/24" also names OM-23
        keep = re.match(r"(Keep|Accept|The owner's .* stands)", cells[1]) is not None
        for row in ROWS:
            if row["status"] not in (E, NA) and ids & row_ids(row):
                row["status"] = NA if keep else F
                row["note"] = (f"Decided (ledger/decisions.md): {cells[1]}. Why: {cells[2]}. " + row["note"]).strip()


UNMATCHED: list[str] = []
OWNER_RULE_PREFIXES = ("NEVER-FAIL", "SPEC-")
apply_resolutions()
apply_decisions()


# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
# Rendering
# ════════════════════════════════════════════════════════════════════════════════════════════════════════════
def finalise(row: dict) -> dict:
    verdict, loctext = check_locs(row["locs"])
    appl = row["appl"] or ("YES (fixed in v2)" if row["status"] == E else "")
    if row["sig"]:
        appl = (appl + "; " if appl else "") + "v2 code: " + find(row["sig"])
    if loctext:
        appl = (appl + "; " if appl else "") + "mechanical: " + loctext
    if not appl:
        appl = {E: "YES (fixed in v2)", NA: "NO"}.get(row["status"], "YES: no v2 commit names it")
    row["applicable"] = appl
    row["loc_verdict"] = verdict
    tests_out, n_ok, n_red, n_skiponly, fail_any = [], 0, 0, 0, False
    if row["test"]:
        for t in [x.strip() for x in row["test"].split(";") if x.strip()]:
            shas = row.get("fix_shas") or []
            text, ok, fails = run_text(t, parent_of(shas[0]) if shas else None,
                                       predates_v2=bool(row.get("predates_v2_repro")))
            tests_out.append(text)
            r = RUNS.get(t) or RUNS.get(t.split("::", 1)[0]) or {}
            head = r.get("head") or r.get("main")
            if head and head[2] > 0:
                n_red += 1
            elif ok:
                n_ok += 1
                fail_any |= fails
            elif head and head[0] == 0:
                n_skiponly += 1
                fail_any |= fails
    row["test_text"] = " / ".join(tests_out) if tests_out else "MISSING"
    if row["status"] == E:
        if not tests_out:
            row["status"], row["note"] = T, ("no regression test named. " + row["note"]).strip()
        elif n_red:
            row["status"], row["note"] = T, ("a named regression is RED on HEAD in this session. " + row["note"]).strip()
        elif not n_ok:
            row["status"], row["note"] = T, ("named regressions are skip-only here (PostgreSQL/corpus), pass on HEAD not run in this session. " + row["note"]).strip()
        elif not fail_any:
            row["status"], row["note"] = T, ("named tests do not fail on the pre-fix engine. " + row["note"]).strip()
        elif n_skiponly:
            row["note"] = ("PostgreSQL/corpus halves skip here; their fail-before is in the port commit message. " + row["note"]).strip()
    if row["status"] == F and verdict == "changed" and not row["appl"]:
        row["note"] = ("cited region changed by v2: re-check before fixing. " + row["note"]).strip()
    return row


def md_escape(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def main() -> None:
    rows = [finalise(r) for r in ROWS]
    by_status = collections.Counter(r["status"] for r in rows)
    by_class = collections.Counter()
    for r in rows:
        for c in r["cls"].split():
            by_class[c] += 1
    zero = [f"{k} ({v})" for k, v in CLASSES.items() if by_class[k] == 0]
    out = []
    w = out.append
    w("# V2 defect-inheritance ledger")
    w("")
    w(f"Generated by `scripts/build_defect_inheritance_ledger.py` at v2 `{HEAD_SHA}`. Do not edit by hand: change the rows "
      "in the script and re-run it. Machine-readable twin: `V2-DEFECT-INHERITANCE-LEDGER.json`.")
    w("")
    w("**Master rule.** Every historical finding: previous issue → reproduction → proven root → old fix → applicable to v2? → "
      "v2 prevention → regression test → status. Old engine = myrehab-backend 6a240767 (= v2 baseline commit 44d9f78, "
      "byte copy) and rehab-engine 9540bd6.")
    w("")
    w("## How each status was decided")
    w("")
    w("- **ELIMINATED**: a named regression test passes on v2 HEAD and fails (or cannot be collected because the fix's "
      "code does not exist) on the pre-fix engine. Both directions were RUN in this session: the tests at HEAD, and the "
      "same test files copied onto a throwaway worktree of `5d6c0b6` (baseline + test harness, before any fix). Counts "
      "are shown as passed/skipped/failed. PostgreSQL-only halves skip here (no PostgreSQL; Docker barred); their fail-before "
      "is evidenced by the port commit message and the row says so.")
    w("- **NOT APPLICABLE**: the defect cannot occur in the v2 engine: the code is absent from the v2 tree or was deleted "
      "(mechanical check), or the finding was disproved. Host/frontend/platform defects that the engine does not contain are "
      "NOT APPLICABLE *to v2* but remain open in their own repository; they are listed in the summary so they are not lost.")
    w("- **OPEN-NEEDS-FIX**: the defect is present in v2. Where old line numbers are given, `mechanical:` shows that no v2 "
      "hunk touches those lines (`git diff -U0 44d9f78 <ref>`), i.e. the defective code is inherited byte-for-byte.")
    w("- **OPEN-NEEDS-TEST**: v2 changed the code or claims a fix, but no regression test proves the defective behaviour "
      "is gone (or the named test cannot run/pass here).")
    w("- **OWNER-DECISION**: the behaviour is a deliberate choice that conflicts with a requirement, or the owner decided/"
      "must decide; engineering decisions recorded in FIX-LEDGER.md are shown with their evidence.")
    w("- Scope: ENGINE (code in v2), HOST (backend outside the engine closure), FE (myrehab-frontend), PLAT (ops), DATA (registry content).")
    w("")
    w("Source IDs: register v4 (EV/RG/LM/PL/RC/DB/CF/FE/OB/OP/EX/D, C1-C8, DA/DC/DD/DPB, E1-E5); X-codex (N1-N10); Codex "
      "engine-remediation (F1-F11, E-01/02, ER-M*, ER-T1), astra (A01-A08), backend audit (B01-B08, DB02), uzcure review "
      "(UA-*, F01-F61); OM-n = omissions found in the audit reports (gap pass 2026-10-04, numbered as in that pass); W*/L* = "
      "workstream and lead findings (FIX-LEDGER.md); HX-* = historical defects from docs/RECOVERY-LEDGER-2026-09-30.md and the "
      "2026-10-01 forensic ledger; V2-* = found while building this ledger.")
    w("")
    w("## Summary")
    w("")
    w(f"Canonical rows: **{len(rows)}**.")
    w("")
    w("| Status | Rows |")
    w("|---|---|")
    for s in (E, NA, F, T, O):
        w(f"| {s} | {by_status[s]} |")
    w("")
    w("| Class | Rows |")
    w("|---|---|")
    for k, v in {**CLASSES, **EXTRA}.items():
        w(f"| {k} {v} | {by_class[k]} |")
    w("")
    w("**Owner classes with no historical issue (candidates for the fresh audit):** " + (", ".join(zero) if zero else "none") + ".")
    thin = [f"{k} {v} ({by_class[k]})" for k, v in CLASSES.items() if 0 < by_class[k] <= 8]
    w("")
    w("**Thinly covered owner classes (≤ 8 rows; the fresh audit should probe them first):** " + ", ".join(thin) + ".")
    w("")
    w("**Classes the owner list lacks:** privacy, configuration/policy, observability and platform defects exist "
      "(XP/XC/XO/XL above) and have no owner class.")
    w("")
    elim_cls = collections.Counter(c for r in rows if r["status"] == E for c in r["cls"].split())
    open_cls = collections.Counter(c for r in rows if r["status"] in (F, T) for c in r["cls"].split())
    w("| Owner class | ELIMINATED | OPEN (fix+test) |")
    w("|---|---|---|")
    for k, v in CLASSES.items():
        w(f"| {k} {v} | {elim_cls[k]} | {open_cls[k]} |")
    w("")
    w("### OPEN-NEEDS-FIX and OPEN-NEEDS-TEST by area (hand-off to fix agents)")
    w("")
    areas = collections.defaultdict(list)
    for r in rows:
        if r["status"] in (F, T):
            areas[r["area"]].append(r)
    for area in sorted(areas, key=lambda a: (a.endswith("(outside v2)"), a)):
        w(f"**{area}**")
        w("")
        for r in areas[area]:
            tag = "FIX" if r["status"] == F else "TEST"
            w(f"- [{tag}] {r['ids']}: {md_escape(r['issue'])}")
        w("")
    w("### Remaining open outside v2 (NOT APPLICABLE to the engine, open in host/platform)")
    w("")
    for r in rows:
        if r["status"] == NA and r["scope"] in ("HOST", "PLAT") and "disproved" not in r["applicable"] and "closed by" not in r["applicable"]:
            w(f"- {r['ids']}: {md_escape(r['issue'])}")
    w("")
    w("### Owner decisions")
    w("")
    for r in rows:
        if r["status"] == O:
            w(f"- {r['ids']}: {md_escape(r['issue'])}")
    w("")
    w("## Ledger")
    w("")
    w("| ID(s) | class | scope | previous issue | reproduction | proven root (old code) | old fix | applicable to v2? | v2 prevention | regression test | status |")
    w("|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        status = r["status"] + (f" — {r['note']}" if r["note"] else "")
        w("| " + " | ".join(md_escape(x) for x in (
            r["ids"], r["cls"], r["scope"], r["issue"], r["repro"], r["root"], r["oldfix"], r["applicable"],
            r["prev"] or "—", r["test_text"], status)) + " |")
    w("")
    w("## Test runs behind this ledger")
    w("")
    w("All runs on Windows, Python 3.12, SQLite, serial (`-p no:cacheprovider`), no network, no paid call. Replay-corpus "
      "tests used the recorded 2026-10-04 staging generations (kept outside the repository). Per-file results are in "
      "`scripts/defect_ledger_testruns.json` (`head` = v2 HEAD, `pre` = the same files on 5d6c0b6; `null` = collection error; "
      "`historical` = the fix predates 6a240767).")
    w("")
    w("1. Regression set on cc06a76 (55 files incl. replay corpus): 560 tests, 0 failed, 56 skipped (PostgreSQL-only and "
      "size-report tests). The same set on 36642c7 before the split: 318 + replay 29, 0 failed.")
    w("2. Fail-before: the new-test files copied onto a throwaway worktree of 5d6c0b6 (v2 harness, no fix): every file named "
      "by an ELIMINATED row fails or cannot be collected there; replay 24/24 passes there too (it pins call counts, not fixes).")
    w("3. Historical regression files on cc06a76: 33 files, all pass except "
      "test_agentD_recovery_invariants::test_a2 (V2-T8, isolation).")
    w("4. tests/bench/test_staging_failed_job_replay.py with its recordings: 3/3 pass at 74ac844, 3/3 fail at 921286f, 36642c7 "
      "and cc06a76 (V2-T1).")
    w("5. tests/unit/test_rejected_citation_keeps_review_requirements.py: 2 fail under the Windows locale codec, 5/5 pass with "
      "PYTHONUTF8=1 (V2-T5/T6).")
    w("6. Full serial suite on cc06a76 (lead run): 6,710 passed, 6 failed (V2-T2…T7), each also failing in the old backend.")
    w("7. Fix-wave resolutions (`ledger/resolutions/*.json`): `scripts/run_defect_ledger_tests.py` runs every test file an entry "
      "names on HEAD, and the same file (HEAD bytes) on the parent of the entry's first fix commit in a throwaway worktree "
      "(`pre_commit` in the runs file). An entry's ELIMINATED claim is kept only under the rule above; the agent's own "
      "fail-before/pass-after text is carried in the row note as the agent's statement, not as this ledger's proof.")
    w("")
    w("Not run in this session: PostgreSQL/migrated-schema tests (no PostgreSQL, Docker barred), any paid or live call, the "
      "frontend. Historical fix SHAs are absent from the local shallow myrehab-backend clone, so their ancestry is not verified; "
      "presence of each fix is by content.")
    w("")
    (ROOT / "V2-DEFECT-INHERITANCE-LEDGER.md").write_text("\n".join(out) + "\n", encoding="utf-8")
    keep = ("ids", "cls", "scope", "issue", "repro", "root", "oldfix", "applicable", "prev", "test_text", "status", "note", "area", "loc_verdict")
    (ROOT / "V2-DEFECT-INHERITANCE-LEDGER.json").write_text(
        json.dumps({"head": HEAD_SHA, "base": BASE, "counts": dict(by_status), "classes": dict(by_class),
                    "rows": [{k: r[k] for k in keep} for r in rows]}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(len(rows), dict(by_status))
    for line in UNMATCHED:
        print("resolution IDs matching no ledger row:", line)
    if UNMATCHED:
        raise SystemExit("a resolution ID has no ledger row: the ledger would lose a defect")


if __name__ == "__main__":
    main()
