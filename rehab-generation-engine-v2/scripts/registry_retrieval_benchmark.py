"""Registry retrieval benchmark (UzCure, 2026-10-09): labelled needs x five input forms x six channels.

    # 1. read-only export of the offerable registry rows and stored vectors (run inside the API image):
    python -m scripts.registry_retrieval_benchmark export > registry-export.json
    # 2. PAID, ledgered (purpose query_embedding, ~6.7k tokens, ~$0.00013 with text-embedding-3-small):
    #    embed the 250 benchmark query texts once
    python -m scripts.registry_retrieval_benchmark embed --confirm-paid > query-vectors.json
    # 3. offline, no network: per-channel recall/precision/nDCG/false-relevant/fallback/latency
    python -m scripts.registry_retrieval_benchmark run <label> registry-export.json query-vectors.json <out-dir>

Labels: tests/fixtures/registry_retrieval_benchmark_2026-10-09.json (judged by the retrieval agent, NOT
clinician reviewed). The engine channel is the real RegistryRetrievalService.retrieve.
"""
from __future__ import annotations

import asyncio, json, math, statistics, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
FIXTURE = ROOT / "tests" / "fixtures" / "registry_retrieval_benchmark_2026-10-09.json"
LANGS = ("norm", "en", "ru", "uz", "uzc")
DEPTH = 50


def export() -> None:
    import json, sys, time
    from sqlalchemy import text
    from app.db.database import SessionLocal
    from app.models.exercise_library import ExerciseLibrary
    from app.features.plan_generation.infrastructure.registry_search_document import row_from_library, content_sha256, search_document

    out = {"rows": [], "vectors": {}, "hashes": {}}
    db = SessionLocal()
    try:
        db.execute(text("SET TRANSACTION READ ONLY"))
        db.execute(text("SELECT set_config('app.bypass_rls','on',true)"))
        assert db.execute(text("SELECT current_setting('transaction_read_only')")).scalar() == "on"
        out["database"] = db.execute(text("SELECT current_database()")).scalar()
        t = time.monotonic()
        found = db.query(ExerciseLibrary).filter(*ExerciseLibrary.offerable()).order_by(ExerciseLibrary.exercise_id.asc()).all()
        out["rows_read_ms"] = round((time.monotonic() - t) * 1000, 1)
        for r in found:
            s = row_from_library(r)
            out["rows"].append({
                "exercise_id": s.exercise_id, "canonical_name": s.canonical_name, "names": s.names,
                "aliases": list(s.aliases), "instruction_en": s.instruction_en, "body_region": s.body_region,
                "equipment": list(s.equipment), "supervision": s.supervision, "specialty": s.specialty,
                "instruction_languages": sorted(s.instruction_languages), "has_verified_video": s.has_verified_video,
                "content_sha256": content_sha256(s),
                "structured": {
                    "body_system": r.body_system, "category": r.category, "subcategory": r.subcategory,
                    "allowed_phases": r.allowed_phases, "applicable_conditions": r.applicable_conditions,
                    "contraindications": r.contraindications, "precautions": r.precautions,
                    "safety_level": r.safety_level, "equipment_needed": r.equipment_needed,
                    "equipment_materials": r.equipment_materials, "exercise_tags": r.exercise_tags,
                    "difficulty_rank": r.difficulty_rank,
                },
            })
        t = time.monotonic()
        rows = db.execute(text("SELECT exercise_id, registry_content_sha256, vector::text FROM exercise_registry_embedding WHERE embedding_model='text-embedding-3-small' AND preprocessing_version='registry-search-doc-v1'")).all()
        out["vectors_read_ms"] = round((time.monotonic() - t) * 1000, 1)
        for eid, sha, vec in rows:
            out["vectors"][eid] = json.loads(vec)
            out["hashes"][eid] = sha
    finally:
        db.rollback(); db.close()
    json.dump(out, sys.stdout)

def embed(confirm: bool) -> None:
    from app.features.plan_generation.application import call_ledger
    from app.features.plan_generation.application.ports import QUERY_EMBEDDING_PURPOSE
    from app.features.plan_generation.infrastructure.embedding_provider import build_embedding_provider

    texts = list(dict.fromkeys(n[lang] for n in json.loads(FIXTURE.read_text(encoding="utf-8"))["needs"] for lang in LANGS))
    if not confirm:
        print(f"{len(texts)} query texts; pass --confirm-paid to embed them (ledgered)", file=sys.stderr)
        return

    async def go():
        provider = build_embedding_provider()
        call_ledger.begin_embedding_run("retr-bench-20261009", cap=4)
        try:
            out = {}
            for i in range(0, len(texts), 128):
                chunk = texts[i:i + 128]
                out.update(zip(chunk, await provider.embed(chunk, purpose=QUERY_EMBEDDING_PURPOSE)))
        finally:
            call_ledger.end_embedding_run()
        json.dump({"model": provider.model, "vectors": out}, sys.stdout)

    asyncio.run(go())


# ── channels ──


def _imports():
    global np, TaskPhraseIndex, identity_words, RegistrySearchRow
    import numpy as np
    from app.features.plan_generation.application.registry_targeting import TaskPhraseIndex, identity_words
    from app.features.plan_generation.infrastructure.registry_search_document import RegistrySearchRow


def load(export_path, vectors_path):
    exp = json.load(open(export_path, encoding="utf-8"))
    qv = json.load(open(vectors_path, encoding="utf-8"))["vectors"]
    rows = []
    for r in exp["rows"]:
        rows.append(RegistrySearchRow(
            exercise_id=r["exercise_id"], canonical_name=r["canonical_name"], names=r["names"],
            aliases=tuple(r["aliases"]), instruction_en=r["instruction_en"], body_region=r["body_region"],
            equipment=tuple(r["equipment"]), supervision=r["supervision"], specialty=r["specialty"],
            instruction_languages=frozenset(r["instruction_languages"]), has_verified_video=r["has_verified_video"]))
    rows.sort(key=lambda x: x.exercise_id)
    return exp, rows, exp["vectors"], exp["hashes"], qv


class Channels:
    def __init__(self, rows, vectors):
        self.rows = rows
        self.ids = [r.exercise_id for r in rows]
        self.index = TaskPhraseIndex([frozenset(w for l in r.labels() for w in identity_words(l)) for r in rows])
        m = np.asarray([vectors[i] for i in sorted(self.ids)], dtype=np.float64)
        self.vids = sorted(self.ids)
        n = np.linalg.norm(m, axis=1); n[n == 0] = 1
        self.matrix = m / n[:, None]

    def lexical(self, q, depth=DEPTH):
        shares = self.index.shares(q) if q else {}
        ranked = sorted(((p, s) for p, s in shares.items() if s > 0), key=lambda it: (-it[1], self.rows[it[0]].exercise_id))
        return [self.rows[p].exercise_id for p, _ in ranked[:depth]]

    def vector(self, qvec, depth=DEPTH, allowed=None):
        q = np.asarray(qvec, dtype=np.float64); q = q / (np.linalg.norm(q) or 1)
        s = self.matrix @ q
        order = np.argsort(-s, kind="stable")
        out = []
        for p in order:
            i = self.vids[p]
            if allowed is not None and i not in allowed:
                continue
            out.append(i)
            if len(out) >= depth:
                break
        return out


def run(label: str, export_path: str, vectors_path: str, out_dir: str) -> None:
    _imports()
    from app.features.plan_generation.infrastructure import registry_retrieval as rr
    from app.features.plan_generation.infrastructure.registry_search_document import StaticRegistryRowSource

    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    NEEDS = fixture["needs"]
    L = {n["id"]: {"rel2": set(n["rel2"]), "rel1": set(n["rel1"]), "ci": set(n["ci"])} for n in NEEDS}
    REGION = {n["id"]: set(n["structured_body_regions"]) for n in NEEDS}
    CI_TERMS = {n["id"]: tuple(n["ci_filter_terms"]) for n in NEEDS if n["ci_filter_terms"]}
    region_of = REGION.__getitem__
    LABEL = label
    KS = (5, 10)
    exp, rows, vectors, hashes, qv = load(export_path, vectors_path)
    ch = Channels(rows, vectors)
    by_id = {r["exercise_id"]: r for r in exp["rows"]}

    def ci_excluded(eid, nid):
        terms = CI_TERMS.get(nid)
        if not terms:
            return False
        text = " ".join(map(str, by_id[eid]["structured"]["contraindications"] or [])).lower()
        return any(t in text for t in terms)

    def gains(nid):
        lab = L[nid]
        return {**{i: 1 for i in lab["rel1"]}, **{i: 2 for i in lab["rel2"]}}

    def metrics(ranked, nid, k):
        g = gains(nid); top = ranked[:k]
        rel = set(g)
        hit = int(bool(rel & set(top))) if rel else None
        recall = (len(rel & set(top)) / min(len(rel), k)) if rel else None
        prec = len(rel & set(top)) / k
        dcg = sum(g.get(i, 0) / math.log2(p + 2) for p, i in enumerate(top))
        ideal = sorted(g.values(), reverse=True)[:k]
        idcg = sum(v / math.log2(p + 2) for p, v in enumerate(ideal))
        ndcg = dcg / idcg if idcg else None
        ci = len(L[nid]["ci"] & set(top)) / k if L[nid]["ci"] else None
        return dict(hit=hit, recall=recall, precision=prec, ndcg=ndcg, ci=ci)

    class StaticVectors:
        def vectors(self, *, model, version=None): return vectors
        def stored_hashes(self, *, model, version=None): return hashes

    class StubEmbedder:
        model = "text-embedding-3-small"
        async def embed(self, texts, *, purpose):
            return [qv[t] for t in texts]

    async def run_sync(fn):
        return fn()

    service = rr.RegistryRetrievalService(rows=StaticRegistryRowSource(rows), vectors=StaticVectors(),
                                          embedder=StubEmbedder(), top_k=max(KS), run_sync=run_sync)

    def engine_rank(text):
        res = asyncio.run(service.retrieve([text]))
        return [c.exercise_id for c in res.needs[0].candidates], res.audit

    def rrf_rank(text):
        s = rr.reciprocal_rank_fusion([ch.vector(qv[text]), ch.lexical(text)])
        return [i for i, _ in sorted(s.items(), key=lambda kv: (-kv[1], kv[0]))]

    def sql_region_rank(text, nid):
        allowed = {r.exercise_id for r in rows if r.body_region in region_of(nid)}
        return ch.vector(qv[text], allowed=allowed)

    def vector_ci_rank(text, nid):
        allowed = {r.exercise_id for r in rows if not ci_excluded(r.exercise_id, nid)}
        return ch.vector(qv[text], allowed=allowed)

    CHANNELS = {
        "lexical": lambda t, n: ch.lexical(t),
        "vector": lambda t, n: ch.vector(qv[t]),
        "engine_fused": lambda t, n: engine_rank(t)[0],
        "rrf_equal": lambda t, n: rrf_rank(t),
        "sql_region+vector": sql_region_rank,
        "sql_ci_filter+vector": vector_ci_rank,
    }

    results = {}  # (channel, lang, nid) -> ranked
    latency = {c: [] for c in CHANNELS}
    for cname, fn in CHANNELS.items():
        for n in NEEDS:
            for lang in LANGS:
                t0 = time.perf_counter()
                ranked = fn(n[lang], n["id"])
                latency[cname].append((time.perf_counter() - t0) * 1000)
                results[(cname, lang, n["id"])] = ranked[:max(KS)]

    def agg(cname, lang, needs, k):
        ms = [metrics(results[(cname, lang, n["id"])], n["id"], k) for n in needs]
        out = {}
        for key in ("hit", "recall", "precision", "ndcg", "ci"):
            vals = [m[key] for m in ms if m[key] is not None]
            out[key] = round(sum(vals) / len(vals), 3) if vals else None
        return out

    present = [n for n in NEEDS if gains(n["id"])]
    missing = [n for n in NEEDS if not gains(n["id"])]
    ci_needs = [n for n in NEEDS if L[n["id"]]["ci"]]
    report = {"label": LABEL, "needs": len(NEEDS), "needs_with_registry_items": len(present),
              "needs_genuinely_missing": [n["id"] for n in missing], "tables": {}, "latency_ms": {}, "language": {},
              "laterality": {}, "fallback": {}, "contraindication": {}, "region_filter_survival": {}}
    for cname in CHANNELS:
        for lang in LANGS:
            for k in KS:
                report["tables"][f"{cname}|{lang}|@{k}"] = agg(cname, lang, present, k)
        lat = sorted(latency[cname])
        report["latency_ms"][cname] = {"p50": round(statistics.median(lat), 2), "p95": round(lat[int(0.95 * (len(lat) - 1))], 2)}
        for lang in LANGS:
            # Fallback proxy: a need whose registry HAS relevant rows but none is offered in the top 5 must go external.
            unnecessary = [n["id"] for n in present if not (set(gains(n["id"])) & set(results[(cname, lang, n["id"])][:5]))]
            report["fallback"][f"{cname}|{lang}"] = {"unnecessary_fallback": len(unnecessary), "of": len(present), "needs": unnecessary}
            # Language dependence: overlap of the top 5 with the English-normalized top 5.
            if lang != "norm":
                j = [len(set(results[(cname, lang, n["id"])][:5]) & set(results[(cname, "norm", n["id"])][:5])) / 5 for n in NEEDS]
                report["language"][f"{cname}|{lang}"] = round(sum(j) / len(j), 3)
            a, b = results[(cname, lang, "N6")][:5], results[(cname, lang, "N7")][:5]
            report["laterality"][f"{cname}|{lang}"] = {"same_top5_left_vs_right": len(set(a) & set(b)), "identical_order": a == b}
            report["contraindication"][f"{cname}|{lang}"] = {
                n["id"]: sorted(L[n["id"]]["ci"] & set(results[(cname, lang, n["id"])][:5])) for n in ci_needs}
    for n in present:
        rel = set(gains(n["id"]))
        keep = {i for i in rel if by_id[i]["body_region"] in region_of(n["id"])}
        report["region_filter_survival"][n["id"]] = round(len(keep) / len(rel), 3)
    report["region_filter_survival_mean"] = round(sum(report["region_filter_survival"].values()) / len(present), 3)
    lost_ci = {}
    for n in ci_needs:
        rel = set(gains(n["id"]))
        lost_ci[n["id"]] = {"relevant_removed_by_ci_filter": sorted(i for i in rel if ci_excluded(i, n["id"])),
                            "labelled_ci_without_registry_ci_text": sorted(i for i in L[n["id"]]["ci"] if not ci_excluded(i, n["id"]))}
    report["ci_filter_side_effects"] = lost_ci

    # Engine batch latency, as production calls it (several needs in one retrieve; query vectors in hand).
    batch = [n["norm"] for n in NEEDS]
    times = []
    for i in range(0, len(batch), 8):
        t0 = time.perf_counter()
        res = asyncio.run(service.retrieve(batch[i:i + 8]))
        times.append((time.perf_counter() - t0) * 1000)
    report["engine_batch8_ms"] = {"each": [round(t, 1) for t in times], "audit_timings_last": res.audit["timings_ms"]}
    report["engine_vector_state"] = res.audit["vector_state"]
    json.dump(report, open(f"{out_dir}/bench-{LABEL}.json", "w", encoding="utf-8"), indent=1)
    json.dump({f"{c}|{l}|{n}": r for (c, l, n), r in results.items()}, open(f"{out_dir}/rankings-{LABEL}.json", "w", encoding="utf-8"))

    # Compact console tables.
    print(f"== {LABEL}: {len(present)} needs with registry items; missing={report['needs_genuinely_missing']}")
    print(f"{'channel':<22}{'lang':<6}{'hit@5':>7}{'rec@5':>7}{'P@5':>6}{'nDCG@5':>8}{'hit@10':>7}{'rec@10':>7}{'nDCG@10':>8}{'ci@5':>6}{'fb':>4}{'ovl':>6}")
    for cname in CHANNELS:
        for lang in LANGS:
            a, b = report["tables"][f"{cname}|{lang}|@5"], report["tables"][f"{cname}|{lang}|@10"]
            fb = report["fallback"][f"{cname}|{lang}"]["unnecessary_fallback"]
            ovl = report["language"].get(f"{cname}|{lang}", 1.0)
            print(f"{cname:<22}{lang:<6}{a['hit']:>7}{a['recall']:>7}{a['precision']:>6}{a['ndcg']:>8}{b['hit']:>7}{b['recall']:>7}{b['ndcg']:>8}{a['ci']:>6}{fb:>4}{ovl:>6}")
    print("latency per single need (ms):", report["latency_ms"])
    print("engine batch of 8 (ms):", report["engine_batch8_ms"])
    print("laterality norm:", {c: report["laterality"][f"{c}|norm"] for c in CHANNELS})
    print("region filter relevant survival mean:", report["region_filter_survival_mean"])


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command == "export":
        export()
    elif command == "embed":
        embed("--confirm-paid" in sys.argv)
    elif command == "run" and len(sys.argv) == 6:
        run(*sys.argv[2:6])
    else:
        raise SystemExit(__doc__)
