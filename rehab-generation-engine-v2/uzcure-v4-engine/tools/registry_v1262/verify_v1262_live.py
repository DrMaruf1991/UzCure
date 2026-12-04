#!/usr/bin/env python3
"""Comprehensive post-v1262 live production verification & dual-strategy retrieval benchmark."""
import json
import subprocess
import time
import urllib.request

PG = "myrehab-prod-postgres-1"
API = "myrehab-prod-api-1"
V4 = "uzcure-v4-prod-api"


def psql_json(sql: str):
    out = subprocess.check_output(
        ["docker", "exec", PG, "psql", "-U", "postgres", "-d", "myrehab", "-t", "-A", "-c", sql],
        text=True,
    )
    lines = [l.strip() for l in out.splitlines() if l.strip()]
    return json.loads("".join(lines)) if lines else None


def main():
    print("=== 1. LIVE PRODUCTION DATABASE COMPLETENESS, INTEGRITY & SYNC METRICS (v1262) ===")
    m = psql_json("""
    SELECT json_build_object(
      'total_rows', COUNT(*),
      'active_total', COUNT(*) FILTER (WHERE is_active),
      'offerable_approved', COUNT(*) FILTER (WHERE is_active AND approval_status='approved'),
      'pending_review_clinician_gated', COUNT(*) FILTER (WHERE is_active AND approval_status='pending_review'),
      'inactive_retired', COUNT(*) FILTER (WHERE NOT is_active),
      'v1262_new_active', COUNT(*) FILTER (WHERE is_active AND exercise_id LIKE 'V1262_%'),
      'v1262_new_offerable', COUNT(*) FILTER (WHERE is_active AND approval_status='approved' AND exercise_id LIKE 'V1262_%'),
      'v1262_new_pending', COUNT(*) FILTER (WHERE is_active AND approval_status='pending_review' AND exercise_id LIKE 'V1262_%'),
      'with_conditions_off', COUNT(*) FILTER (WHERE is_active AND approval_status='approved' AND jsonb_array_length(applicable_conditions) > 0),
      'with_phases_off', COUNT(*) FILTER (WHERE is_active AND approval_status='approved' AND jsonb_array_length(allowed_phases) > 0),
      'with_pmids_off', COUNT(*) FILTER (WHERE is_active AND approval_status='approved' AND json_array_length(evidence_pmids) > 0),
      'with_icf_off', COUNT(*) FILTER (WHERE is_active AND approval_status='approved' AND json_array_length(icf_codes) > 0),
      'with_search_tsv_off', COUNT(*) FILTER (WHERE is_active AND approval_status='approved' AND search_tsv IS NOT NULL),
      'verified_videos_offerable', COUNT(*) FILTER (WHERE is_active AND approval_status='approved' AND video_status='verified'),
      'linked_managed_videos', COUNT(*) FILTER (WHERE is_active AND approval_status='approved' AND video_status='verified' AND video_managed_object_id IS NOT NULL),
      'exercise_conditions_rows', (SELECT COUNT(*) FROM exercise_conditions),
      'exercise_relationships_rows', (SELECT COUNT(*) FROM exercise_relationships),
      'offerable_to_nonofferable_edges', (
        SELECT COUNT(*) FROM exercise_relationships er
        JOIN exercise_library s ON s.exercise_id = er.source_exercise_id
        JOIN exercise_library t ON t.exercise_id = er.target_exercise_id
        WHERE s.is_active AND s.approval_status='approved' AND NOT (t.is_active AND t.approval_status='approved')
      ),
      'verified_specialty_sources', (SELECT COUNT(*) FROM specialty_evidence_sources WHERE verification_status='verified'),
      'content_evidence_links_rows', (SELECT COUNT(*) FROM content_evidence_links),
      'myrehab_app_rel_select', has_table_privilege('myrehab_app', 'public.exercise_relationships', 'SELECT'),
      'myrehab_app_sync_select', has_table_privilege('myrehab_app', 'public.exercise_registry_sync_state', 'SELECT')
    )::text FROM exercise_library;
    """)
    print(json.dumps(m, indent=2))
    assert m["active_total"] >= 15221, f"Expected >= 15,221 active, got {m['active_total']}"
    assert m["v1262_new_active"] >= 5000, f"Expected >= 5,000 net-new v1262, got {m['v1262_new_active']}"
    assert m["verified_videos_offerable"] == 957 and m["linked_managed_videos"] == 957
    assert m["offerable_to_nonofferable_edges"] == 0
    assert m["myrehab_app_rel_select"] and m["myrehab_app_sync_select"]

    print("\n=== 2. NATIVE MYREHAB-PROD-API-1 PGVECTOR + 10-CASE 4-LANGUAGE BENCHMARK ===")
    api_out = subprocess.check_output(
        ["docker", "exec", "-i", API, "python3", "-"],
        input="""
import asyncio, time
from app.db.database import SessionLocal
from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.infrastructure.embedding_provider import build_embedding_provider
from app.features.plan_generation.infrastructure.registry_search_document import SqlRegistryRowSource, content_sha256
from app.features.plan_generation.infrastructure.registry_vector_store import RegistryVectorStore
from app.features.plan_generation.infrastructure.registry_retrieval import RegistryRetrievalService, RetrievalEligibility

async def bench():
    store = RegistryVectorStore(SessionLocal)
    prov = build_embedding_provider()
    with SessionLocal() as db:
        src = SqlRegistryRowSource(db)
        rows = await src.rows()
        id_rep = src.identity_report()
        print(f"Native offerable rows={len(rows)}, RC-031 withheld={len(id_rep.withheld_ids)}")
        assert len(id_rep.withheld_ids) == 0
        cov = store.coverage(model=prov.model, expected={r.exercise_id: content_sha256(r) for r in rows})
        print(f"Native pgvector coverage: {cov}")
        assert cov["current"] == len(rows) and cov["stale"] == 0 and cov["missing"] == 0

        svc = RegistryRetrievalService(rows=src, top_k=6, vectors=store, embedder=prov, meaning_reserve=2)
        scenarios = [
            ("Stroke hemiparesis gait & arm reach", ["stroke hemiparesis gait heel strike", "paretic arm tabletop functional reach"], frozenset({"stroke"}), frozenset({"neuro"}), "en"),
            ("Parkinson freezing of gait & amplitude", ["parkinson big amplitude step freezing gait", "parkinson trunk rotation posture"], frozenset({"parkinsons_disease"}), frozenset({"neuro"}), "ru"),
            ("Distal radius & hip fracture trauma", ["distal radius fracture wrist supination recovery", "hip fracture partial weight bearing transfer"], frozenset({"distal_radius_fracture", "hip_fracture"}), frozenset({"msk"}), "uz"),
            ("TKA knee flexion & THA glute medius", ["total knee arthroplasty terminal knee extension", "total hip arthroplasty gluteus medius gait"], frozenset({"total_knee_arthroplasty", "total_hip_arthroplasty"}), frozenset({"msk"}), "uz-cyrl"),
            ("Post-CABG sternal-safe & heart failure", ["post cabg sternal precaution tube arm mobility", "heart failure small muscle interval conditioning"], frozenset({"cabg", "heart_failure"}), frozenset({"cardiac"}), "en"),
            ("Geriatric osteoporosis & fall prevention", ["osteoporosis spine neutral bone loading", "otago tandem balance reactive stepping"], frozenset({"osteoporosis", "fall_risk"}), frozenset({"geriatric"}), "ru"),
            ("COPD pursed-lip walking & bronchiectasis", ["copd pursed lip paced corridor walking", "bronchiectasis active cycle breathing airway clearance"], frozenset({"copd", "bronchiectasis"}), frozenset({"pulmonary"}), "uz"),
            ("Pediatric cerebral palsy & scoliosis", ["cerebral palsy play sit to stand mobility", "adolescent idiopathic scoliosis auto elongation"], frozenset({"cerebral_palsy", "scoliosis"}), frozenset({"pediatric"}), "uz-cyrl"),
            ("Sports ACL return-to-run & hamstring", ["acl landing mechanics valgus control", "hamstring askling eccentric sprint prep"], frozenset({"acl_reconstruction", "hamstring_strain"}), frozenset({"sports"}), "en"),
            ("Vestibular VOR & RA joint protection", ["vestibular vor x1 gaze stabilization", "rheumatoid arthritis joint protective hand strength"], frozenset({"vestibular_hypofunction", "rheumatoid_arthritis"}), frozenset({"vestibular", "rheumatology"}), "ru"),
        ]
        tot = hits = 0
        t0_all = time.perf_counter()
        call_ledger.begin_embedding_run("v1262-live-bench")
        try:
            for name, qs, conds, specs, lang in scenarios:
                elig = RetrievalEligibility(plan_language=lang, condition_keywords=conds, specialties=specs)
                t0 = time.perf_counter()
                res = await svc.retrieve(qs, eligibility=elig)
                ms = (time.perf_counter() - t0) * 1000
                h = sum(1 for n in res.needs if len(n.candidates) > 0)
                tot += len(res.needs); hits += h
                tops = [n.candidates[0].exercise_id if n.candidates else "NONE" for n in res.needs]
                print(f"  [NATIVE {lang:7s}] {name:42s} -> {h}/{len(res.needs)} ({ms:5.1f} ms) top={tops}")
        finally:
            call_ledger.end_embedding_run()
        print(f"Native coverage: {hits}/{tot} ({100.0*hits/tot:.1f}%) in {(time.perf_counter()-t0_all)*1000:.1f} ms")
        assert hits == tot

asyncio.run(bench())
""",
        text=True,
    )
    print(api_out)

    print("=== 3. UZCURE-V4-PROD-API LIVE PARITY, DENSE LATENCY & 10-CASE RETRIEVAL ===")
    v4_out = subprocess.check_output(
        ["docker", "exec", "-i", V4, "python3", "-"],
        input="""
import collections, json, os, time, urllib.request
from uzcure_v4.config import Settings
from uzcure_v4.registry import Registry, load_rows

tok = os.environ.get("V4_API_TOKEN") or os.environ.get("V4_SERVICE_TOKEN") or os.environ.get("API_TOKEN") or ""
hdr = {"Authorization": f"Bearer {tok}"} if tok else {}
meta = json.loads(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:8080/v1/meta", headers=hdr), timeout=15).read().decode())
print("Live /v1/meta registry:", json.dumps(meta["registry"], indent=2))
s = Settings()
rows = load_rows(s)
reg = Registry(rows)
empty_codes = sum(1 for r in reg.rows if not r.get("_codes"))
dq = collections.Counter((r.get("dose_v1") or {}).get("quality") for r in reg.rows)
print(f"Engine rows={len(reg.rows)}, empty _codes={empty_codes}, dose_v1={dict(dq)}")
assert len(reg.rows) == meta["registry"]["rows"] and empty_codes == 0 and dq.get("template_suspect", 0) == 0

queries = [
    ("stroke", "stroke hemiparesis gait heel strike arm reach"),
    ("parkinson", "parkinson freezing gait big amplitude stepping"),
    ("trauma", "distal radius fracture hip fracture recovery"),
    ("tka", "total knee arthroplasty terminal extension flexion"),
    ("spine", "lumbar disc radiculopathy stabilization"),
    ("cardiac", "post cabg sternal precaution cardiac aerobic"),
    ("geriatric", "osteoporosis spine neutral fall prevention balance"),
    ("pulmonary", "copd pursed lip walking inspiratory muscle"),
    ("pediatric", "cerebral palsy play mobility scoliosis"),
    ("sports", "acl landing plyometric hamstring eccentric"),
]
t0 = time.perf_counter()
ev_hits = ret_hits = 0
for label, q in queries:
    res = reg.bm25(q)[:3]
    top_ids = [reg.rows[i]["exercise_id"] for _, i in res]
    pmids = []
    for _, i in res:
        pmids.extend(reg.rows[i].get("evidence_pmids") or [])
    if top_ids: ret_hits += 1
    if pmids: ev_hits += 1
    print(f"  [V4 {label:10s}] top3={top_ids} pmids={list(dict.fromkeys(pmids))[:3]}")
print(f"V4 retrieval: {ret_hits}/10, PMID hits: {ev_hits}/10 in {(time.perf_counter()-t0)*1000:.1f} ms")
assert ret_hits == 10 and ev_hits == 10
""",
        text=True,
    )
    print(v4_out)

    print("=== 4. LIVE EXTERNAL HTTPS PRODUCTION HEALTH CHECKS ===")
    for url in ("https://api.uzcure.com/health", "https://uzcure.com"):
        t0 = time.perf_counter()
        with urllib.request.urlopen(url, timeout=15) as r:
            body = r.read(100).decode("utf-8", errors="ignore")
            print(f"  GET {url} -> HTTP {r.status} ({(time.perf_counter()-t0)*1000:.1f} ms) body={body!r}")
            assert r.status == 200


if __name__ == "__main__":
    main()
