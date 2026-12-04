"""C. Graph, schema, video-lock, URL, ICF and equipment audit over 100% of rows and edges (read-only)."""
import re, json, collections as C, sys
from urllib.parse import urlparse
sys.path.insert(0, r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch")
from common import *
sys.stdout.reconfigure(encoding="utf-8")
OUT = r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch\graph_results.json"

rows = load(IN_ROWS); rels = load(IN_RELS); media = load(IN_MEDIA); prod = load(AUX_PROD)
L = {r["exercise_id"]: r for r in rows}; P = {r["exercise_id"]: r for r in prod}; OWN = {a["exercise_id"]: a for a in media}
A = {i: r for i, r in L.items() if r["is_active"] is True}
OFF = {i for i, r in L.items() if offerable(r)}
G = {}; issues = []
def gate(gid, desc, value, expected, ok, examples=None):
    G[gid] = {"desc": desc, "value": value, "expected": expected, "result": "PASS" if ok else "FAIL", "examples": (examples or [])[:15]}
def add(cat, sev, detail, **kw):
    issues.append({"category": cat, "severity": sev, "detail": detail, **kw})

# ---------- population ----------
gate("P00", "row/edge/media population", {"rows": len(rows), "active": len(A), "offerable": len(OFF), "pending_review": len(A) - len(OFF),
     "inactive": len(rows) - len(A), "edges": len(rels), "media_locks": len(media), "prod_baseline_rows": len(P)},
     {"rows": 10539, "active": 10221, "offerable": 8259, "pending_review": 1962, "inactive": 318, "edges": 14123, "media_locks": 957},
     len(rows) == 10539 and len(A) == 10221 and len(OFF) == 8259 and len(rels) == 14123 and len(media) == 957)
dupid = [i for i, c in C.Counter(r["exercise_id"] for r in rows).items() if c > 1]
gate("P01", "duplicate exercise_id in dump", len(dupid), 0, not dupid, dupid)
dupmedia = [i for i, c in C.Counter(a["exercise_id"] for a in media).items() if c > 1]
gate("P02", "duplicate exercise_id in media locks", len(dupmedia), 0, not dupmedia, dupmedia)

# ---------- G01-G05 video / identity ----------
miss_media_rows = [i for i in OWN if i not in L]
fpm = [i for i, a in OWN.items() if i in L and fp(L[i]) == a["review"]["exercise_fingerprint"]]
fpbad = [i for i, a in OWN.items() if i in L and fp(L[i]) != a["review"]["exercise_fingerprint"]]
gate("G01", "owner exercise_fingerprint reproduced (sha256 of exercise_id/canonical_name/display_name/instructions)", len(fpm), 957, len(fpm) == 957, fpbad + miss_media_rows)
vo = [i for i in OWN if offerable(L.get(i))]
gate("G03", "owner-verified rows still is_active AND approved", len(vo), 957, len(vo) == 957, [i for i in OWN if i not in vo])
idm = [i for i in P if i in L and fp(L[i]) != fp(P[i])]
gate("G04", f"identity mutations vs prod baseline ({len(P)} rows)", len(idm), 0, not idm, idm)
miss = sorted(set(P) - set(L))
gate("G05", "prod baseline rows missing from live dump", len(miss), 0, not miss, miss)
vurl = [i for i, a in OWN.items() if i in L and L[i].get("video_url") != a["review"]["video_url"]]
gate("G06", "verified rows: row.video_url == owner review.video_url", 957 - len(vurl), 957, not vurl, vurl)
vsha = [i for i, a in OWN.items() if i in L and L[i].get("video_content_sha256") != a["review"]["content_sha256"]]
gate("G07", "verified rows: row.video_content_sha256 == owner review.content_sha256", 957 - len(vsha), 957, not vsha, vsha)
vst = [i for i in OWN if i in L and L[i].get("video_status") != "verified"]
gate("G08", "verified rows: video_status == 'verified'", 957 - len(vst), 957, not vst, vst)
nonown_verified = [i for i, r in A.items() if r.get("video_status") == "verified" and i not in OWN]
gate("G09", "video_status='verified' rows lacking an owner lock", len(nonown_verified), 0, not nonown_verified, nonown_verified)
mstate = C.Counter((a["review_state"], a["review"].get("status"), a["review"].get("authority"), a["review"].get("contract")) for a in media)
gate("G10", "media locks all approved/owner_decision/registry-video-owner-approval/v1", dict((str(k), v) for k, v in mstate.items()),
     "single state", len(mstate) == 1 and list(mstate)[0][:3] == ("approved", "approved", "owner_decision"))
verdrift = [(i, a["exercise_version"], L[i]["version"]) for i, a in OWN.items() if i in L and a["exercise_version"] != L[i]["version"]]
gate("G11", "media lock exercise_version != live row version (informational: fingerprint is authoritative)", len(verdrift), "informational", True,
     [f"{i}: lock v{a} / live v{b}" for i, a, b in verdrift])
MM = {m["id"]: m for m in load(S + r"\live_prod_baseline\db\prod_managed_media.jsonl")}
vobj = [i for i in OWN if i in L and L[i].get("video_managed_object_id") not in MM]
vobj_sha = [i for i in OWN if i in L and L[i].get("video_managed_object_id") in MM and MM[L[i]["video_managed_object_id"]]["content_sha256"] != L[i].get("video_content_sha256")]
gate("G12", "verified rows: video_managed_object_id resolves to prod_managed_media.id AND its content_sha256 == row.video_content_sha256",
     957 - len(set(vobj) | set(vobj_sha)), 957, not (vobj or vobj_sha), vobj + vobj_sha)
shared = C.Counter(L[i]["video_managed_object_id"] for i in OWN)
gate("G13", "verified rows sharing one managed video object (informational)", {"distinct_objects": len(shared), "rows_on_shared_objects": sum(c for c in shared.values() if c > 1)},
     "informational", True, [f"{k}: {[i for i in OWN if L[i]['video_managed_object_id'] == k]}" for k, c in shared.most_common(5) if c > 1])

# ---------- graph ----------
src_missing = [e["id"] for e in rels if e["source_exercise_id"] not in L]
tgt_missing = [e["id"] for e in rels if e["target_exercise_id"] not in L]
gate("E01", "edges whose source/target id does not exist", len(src_missing) + len(tgt_missing), 0, not (src_missing or tgt_missing), src_missing + tgt_missing)
selfl = [e["id"] for e in rels if e["source_exercise_id"] == e["target_exercise_id"]]
gate("E02", "self-loop edges", len(selfl), 0, not selfl, selfl)
dang = [f'{e["id"]}:{e["source_exercise_id"]}->{e["target_exercise_id"]}' for e in rels if e["source_exercise_id"] in OFF and e["target_exercise_id"] not in OFF]
gate("E03", "edges offerable -> non-offerable (dangling for the engine)", len(dang), 0, not dang, dang)
inact = [e["id"] for e in rels if not (L.get(e["source_exercise_id"]) or {}).get("is_active") or not (L.get(e["target_exercise_id"]) or {}).get("is_active")]
gate("E04", "edges touching an inactive row", len(inact), 0, not inact, inact)
pend_src = [e["id"] for e in rels if e["source_exercise_id"] not in OFF]
gate("E05", "edges whose source is not offerable (pending_review/inactive) - informational", len(pend_src), "informational", True)
dup = [k for k, c in C.Counter((e["source_exercise_id"], e["target_exercise_id"], e["relation_type"]) for e in rels).items() if c > 1]
gate("E06", "duplicate (source,target,relation_type) edges", len(dup), 0, not dup, [str(k) for k in dup])
dupid = [k for k, c in C.Counter(e["id"] for e in rels).items() if c > 1]
gate("E07", "duplicate edge ids", len(dupid), 0, not dupid, dupid)
pairs = C.defaultdict(set)
for e in rels:
    pairs[(e["source_exercise_id"], e["target_exercise_id"])].add(e["relation_type"])
contra = [f"{a}->{b}" for (a, b), ts in pairs.items() if {"progression", "regression"} <= ts]
gate("E08", "same ordered pair labelled both progression and regression", len(contra), 0, not contra, contra)
# reciprocal sanity: A-progression->B and B-progression->A (2-cycle)
prog = {(e["source_exercise_id"], e["target_exercise_id"]) for e in rels if e["relation_type"] == "progression"}
reg = {(e["source_exercise_id"], e["target_exercise_id"]) for e in rels if e["relation_type"] == "regression"}
cyc2 = sorted({tuple(sorted(p)) for p in prog if (p[1], p[0]) in prog})
gate("E09", "progression 2-cycles (A->B and B->A both progression)", len(cyc2), 0, not cyc2, [str(c) for c in cyc2])
cyc2r = sorted({tuple(sorted(p)) for p in reg if (p[1], p[0]) in reg})
gate("E10", "regression 2-cycles", len(cyc2r), 0, not cyc2r, [str(c) for c in cyc2r])
# difficulty monotonicity
def dr_(i): return (L.get(i) or {}).get("difficulty_rank")
nonmono_p = [f'{e["id"]}:{e["source_exercise_id"]}({dr_(e["source_exercise_id"])})->{e["target_exercise_id"]}({dr_(e["target_exercise_id"])})'
             for e in rels if e["relation_type"] == "progression" and isinstance(dr_(e["source_exercise_id"]), int) and isinstance(dr_(e["target_exercise_id"]), int)
             and dr_(e["target_exercise_id"]) <= dr_(e["source_exercise_id"])]
gate("E11", "progression edges with target difficulty_rank <= source", len(nonmono_p), 0, not nonmono_p, nonmono_p)
nonmono_r = [f'{e["id"]}:{e["source_exercise_id"]}({dr_(e["source_exercise_id"])})->{e["target_exercise_id"]}({dr_(e["target_exercise_id"])})'
             for e in rels if e["relation_type"] == "regression" and isinstance(dr_(e["source_exercise_id"]), int) and isinstance(dr_(e["target_exercise_id"]), int)
             and dr_(e["target_exercise_id"]) >= dr_(e["source_exercise_id"])]
gate("E12", "regression edges with target difficulty_rank >= source", len(nonmono_r), 0, not nonmono_r, nonmono_r)
# rationale text vs actual ranks
rat_bad = []
for e in rels:
    m = re.search(r"Difficulty (\d+)->(\d+)", e.get("clinical_rationale") or "")
    if m and (int(m.group(1)), int(m.group(2))) != (dr_(e["source_exercise_id"]), dr_(e["target_exercise_id"])):
        rat_bad.append(f'{e["id"]}: rationale {m.group(0)} vs ranks {dr_(e["source_exercise_id"])}->{dr_(e["target_exercise_id"])}')
gate("E13", "edge clinical_rationale 'Difficulty a->b' disagrees with live difficulty_rank", len(rat_bad), 0, not rat_bad, rat_bad)
# equipment-free alternative must target an equipment-free row
def eqfree(i):
    eq = [x for x in ((L.get(i) or {}).get("equipment_needed") or []) if str(x).strip().lower() not in ("none", "", "no_equipment", "bodyweight", "body_weight")]
    return not eq
efa_bad = [f'{e["id"]}:{e["source_exercise_id"]}->{e["target_exercise_id"]} target_eq={L[e["target_exercise_id"]].get("equipment_needed")}'
           for e in rels if e["relation_type"] == "equipment_free_alternative" and e["target_exercise_id"] in L and not eqfree(e["target_exercise_id"])]
gate("E14", "equipment_free_alternative edges whose target still needs equipment", len(efa_bad), 0, not efa_bad, efa_bad)
# specialty crossing
xs = [f'{e["id"]}:{e["source_exercise_id"]}[{L[e["source_exercise_id"]]["specialty"]}]->{e["target_exercise_id"]}[{L[e["target_exercise_id"]]["specialty"]}]'
      for e in rels if e["source_exercise_id"] in L and e["target_exercise_id"] in L and e["relation_type"] in ("progression", "regression")
      and L[e["source_exercise_id"]]["specialty"] != L[e["target_exercise_id"]]["specialty"]]
gate("E15", "progression/regression edges crossing specialty (informational)", len(xs), "informational", True, xs)
# pointers
for f, gid in (("next_exercise_id", "E20"), ("prerequisite_exercise_id", "E21")):
    orphan = [f"{i}.{f}={r[f]}" for i, r in A.items() if r.get(f) and r[f] not in L]
    gate(gid + "a", f"active rows whose {f} points to a non-existent id", len(orphan), 0, not orphan, orphan)
    nonoff = [f"{i}.{f}={L[i][f]}" for i in OFF if L[i].get(f) and L[i][f] in L and L[i][f] not in OFF]
    gate(gid + "b", f"offerable rows whose {f} points to a non-offerable row", len(nonoff), 0, not nonoff, nonoff)
    selfp = [i for i, r in A.items() if r.get(f) == i]
    gate(gid + "c", f"rows whose {f} points to itself", len(selfp), 0, not selfp, selfp)
both = [i for i, r in A.items() if r.get("next_exercise_id") and r.get("next_exercise_id") == r.get("prerequisite_exercise_id")]
gate("E22", "rows with next_exercise_id == prerequisite_exercise_id", len(both), 0, not both, both)
nx2 = sorted({tuple(sorted((i, r["next_exercise_id"]))) for i, r in A.items() if r.get("next_exercise_id") and (A.get(r["next_exercise_id"]) or {}).get("next_exercise_id") == i})
gate("E23", "next_exercise_id 2-cycles", len(nx2), 0, not nx2, [str(x) for x in nx2])
pr2 = sorted({tuple(sorted((i, r["prerequisite_exercise_id"]))) for i, r in A.items() if r.get("prerequisite_exercise_id") and (A.get(r["prerequisite_exercise_id"]) or {}).get("prerequisite_exercise_id") == i})
gate("E24", "prerequisite_exercise_id 2-cycles", len(pr2), 0, not pr2, [str(x) for x in pr2])
# longer cycles in next-pointer chain
cyc = set()
for s in A:
    seen = []; cur = s
    while cur and cur in A and cur not in seen and len(seen) < 200:
        seen.append(cur); cur = A[cur].get("next_exercise_id")
    if cur in seen:
        k = seen.index(cur); cyc.add(tuple(sorted(seen[k:])))
gate("E25", "cycles of any length in next_exercise_id chains", len(cyc), 0, not cyc, [" > ".join(c) for c in sorted(cyc)][:15])
nx_no_edge = [f'{i}->{r["next_exercise_id"]}' for i, r in A.items() if r.get("next_exercise_id") and (i, r["next_exercise_id"]) not in prog]
gate("E26", "next_exercise_id pointer without matching progression edge (pointer/edge desync)", len(nx_no_edge), 0, not nx_no_edge, nx_no_edge)
pre_no_edge = [f'{i}<-{r["prerequisite_exercise_id"]}' for i, r in A.items() if r.get("prerequisite_exercise_id")
               and (r["prerequisite_exercise_id"], i) not in prog and (i, r["prerequisite_exercise_id"]) not in reg]
gate("E27", "prerequisite pointer without matching progression/regression edge", len(pre_no_edge), 0, not pre_no_edge, pre_no_edge)
nx_rank = [f'{i}({r.get("difficulty_rank")})->{r["next_exercise_id"]}({dr_(r["next_exercise_id"])})' for i, r in A.items()
           if r.get("next_exercise_id") and isinstance(r.get("difficulty_rank"), int) and isinstance(dr_(r["next_exercise_id"]), int)
           and dr_(r["next_exercise_id"]) <= r["difficulty_rank"]]
gate("E28", "next_exercise_id target difficulty_rank <= source", len(nx_rank), 0, not nx_rank, nx_rank)

# ---------- URLs ----------
URL_OK = re.compile(r"^https://[A-Za-z0-9.\-]+(?::\d+)?/[^\s<>\"']*$")
bad_url = []; dom = C.Counter(); vs_vs = C.Counter()
for i, r in A.items():
    for f in ("video_url", "thumbnail_url"):
        u = r.get(f)
        if u is None:
            continue
        dom[(f, urlparse(u).netloc)] += 1
        if not isinstance(u, str) or not URL_OK.match(u) or u != u.strip():
            bad_url.append(f"{i}.{f}={u!r}")
    vs_vs[(r.get("video_status"), bool(r.get("video_url")))] += 1
    for k, s in enumerate((r.get("evidence_provenance") or {}).get("verified_sources") or []):
        u = (s or {}).get("url")
        if u is None:
            continue
        if not isinstance(u, str) or not URL_OK.match(u):
            bad_url.append(f"{i}.verified_sources[{k}].url={u!r}")
        m = re.match(r"^https://pubmed\.ncbi\.nlm\.nih\.gov/(\d+)/?$", u or "")
        if m and str(s.get("pmid") or "") != m.group(1):
            bad_url.append(f"{i}.verified_sources[{k}] url pmid {m.group(1)} != pmid {s.get('pmid')!r}")
gate("U01", "syntactically invalid / mismatched URLs (video, thumbnail, evidence)", len(bad_url), 0, not bad_url, bad_url)
gate("U02", "video_status x has-video_url matrix (active)", {f"{a}|{b}": c for (a, b), c in vs_vs.items()}, "verified<->url only", True)
gate("U03", "URL host distribution (active)", {f"{a}|{b}": c for (a, b), c in dom.items()}, "informational", True)
retired = [i for i, r in A.items() if ((cp(r).get("media_audit") or {}).get("legacy_unrecovered_url_status") or "").endswith("403") and r.get("video_url")]
gate("U04", "rows flagged legacy_unrecovered_url_status=*403 that still carry a video_url", len(retired), 0, not retired, retired)
nonverified_url = [f"{i}:{r.get('video_status')}" for i, r in A.items() if r.get("video_url") and r.get("video_status") != "verified"]
gate("U05", "active rows with video_url but video_status != verified (unreviewed media exposure)", len(nonverified_url), 0, not nonverified_url, nonverified_url)
pmid_bad = [f"{i}:{p!r}" for i, r in A.items() for p in (r.get("evidence_pmids") or []) if not re.fullmatch(r"\d{1,9}", str(p))]
gate("U06", "evidence_pmids not pure digits", len(pmid_bad), 0, not pmid_bad, pmid_bad)
pm_vs = [i for i, r in A.items() if set(map(str, r.get("evidence_pmids") or [])) != {str((s or {}).get("pmid")) for s in ((r.get("evidence_provenance") or {}).get("verified_sources") or []) if (s or {}).get("pmid")}]
gate("U07", "evidence_pmids != set(evidence_provenance.verified_sources[].pmid)", len(pm_vs), 0, not pm_vs, pm_vs)

# ---------- ICF ----------
ICF = re.compile(r"^[bsde]\d{3,5}$")
icf_bad = [f"{i}:{c!r}" for i, r in A.items() for c in (r.get("icf_codes") or []) if not (isinstance(c, str) and ICF.match(c))]
gate("I01", "invalid WHO ICF codes (^[bsde]\\d{3,5}$) on active rows", len(icf_bad), 0, not icf_bad, icf_bad)
icf_dup = [i for i, r in A.items() if len(r.get("icf_codes") or []) != len(set(r.get("icf_codes") or []))]
gate("I02", "rows with duplicate ICF codes", len(icf_dup), 0, not icf_dup, icf_dup)
icf_empty = [i for i in OFF if not L[i].get("icf_codes")]
gate("I03", "offerable rows with empty icf_codes", len(icf_empty), 0, not icf_empty, icf_empty)
icf5 = sorted({c for r in A.values() for c in (r.get("icf_codes") or []) if isinstance(c, str) and re.fullmatch(r"[bsde]\d{5}", c)})
icf5_rows = [i for i in OFF if any(re.fullmatch(r"[bsde]\d{5}", c or "") for c in L[i].get("icf_codes") or [])]
gate("I04", "offerable rows carrying 5-digit ICF codes (engine query regex \\b[bsde]\\d{3,4}\\b cannot match them)", len(icf5_rows), "informational", True, icf5[:15])

# ---------- equipment ----------
eq_dup = [f"{i}:{r['equipment_needed']}" for i, r in A.items() if len(r.get("equipment_needed") or []) != len(set(r.get("equipment_needed") or []))]
gate("Q01", "rows with duplicate equipment_needed codes", len(eq_dup), 0, not eq_dup, eq_dup)
none_plus = [f"{i}:{r['equipment_needed']}" for i, r in A.items() if "none" in [str(x).lower() for x in r.get("equipment_needed") or []] and len(r["equipment_needed"]) > 1]
gate("Q02", "rows whose equipment_needed contains 'none' AND other equipment (conflict)", len(none_plus), 0, not none_plus, none_plus)
def eqn(x): return re.sub(r"^(light|heavy|medium|sturdy|firm|stable|standard|exercise|therapy|small|large|adjustable|foam|soft)_", "", str(x).lower())
near = [f"{i}:{r['equipment_needed']}" for i, r in A.items() if len({eqn(x) for x in r.get("equipment_needed") or []}) != len(set(r.get("equipment_needed") or []))]
gate("Q03", "rows with near-duplicate equipment codes after modifier strip (e.g. mat+exercise_mat)", len(near), 0, not near, near)
lenmm = [f"{i}: codes={len(r.get('equipment_needed') or [])} en_labels={len(((cp(r).get('structured_instructions') or {}).get('en') or {}).get('equipment') or [])}"
         for i, r in A.items() if [x for x in r.get("equipment_needed") or [] if str(x).lower() != "none"]
         and len([x for x in r.get("equipment_needed") or [] if str(x).lower() != "none"]) != len(((cp(r).get("structured_instructions") or {}).get("en") or {}).get("equipment") or [])]
gate("Q04", "equipment_needed (non-none) count != structured_instructions.en.equipment label count", len(lenmm), 0, not lenmm, lenmm)
code2lab = {lg: C.defaultdict(C.Counter) for lg in ("en", "ru", "uz-Latn", "uz-Cyrl")}
for i, r in A.items():
    codes = [x for x in r.get("equipment_needed") or [] if str(x).lower() != "none"]
    for lg in code2lab:
        labs = ((cp(r).get("structured_instructions") or {}).get(lg) or {}).get("equipment") or []
        if codes and len(codes) == len(labs):
            for c, l in zip(codes, labs):
                code2lab[lg][c][l] += 1
conf = {lg: {c: dict(v) for c, v in m.items() if len(v) > 1} for lg, m in code2lab.items()}
gate("Q05", "equipment codes rendered with >1 distinct label (per language, positional mapping)", {lg: len(v) for lg, v in conf.items()}, 0,
     not any(conf.values()), [f"{c}: {v}" for c, v in list(conf["en"].items())[:15]])
lab2code = C.defaultdict(set)
for c, labs in code2lab["en"].items():
    for l in labs:
        lab2code[l].add(c)
syn = {l: sorted(cs) for l, cs in lab2code.items() if len(cs) > 1}
gate("Q06", "one English equipment label fed by >1 distinct code (synonym fragmentation)", len(syn), 0, not syn, [f"{l}: {cs}" for l, cs in list(syn.items())[:15]])
ncode = len({x for r in A.values() for x in r.get("equipment_needed") or []})
gate("Q07", "distinct equipment codes on active rows (vocabulary size, informational)", ncode, "informational", True)
eqm = [f"{i}: equipment_materials={r['equipment_materials']} equipment_needed={r['equipment_needed']}" for i, r in A.items()
       if r.get("equipment_materials") and set(r["equipment_materials"]) - set(r.get("equipment_needed") or [])]
gate("Q08", "equipment_materials items absent from equipment_needed", len(eqm), 0, not eqm, eqm)
efo = [i for i, r in A.items() if (cp(r).get("progression_regression") or {}).get("equipment_free_option") is True and not eqfree(i)
       and not any(e["source_exercise_id"] == i and e["relation_type"] == "equipment_free_alternative" for e in rels)]
gate("Q09", "equipment_free_option=true but row needs equipment and has no equipment_free_alternative edge", len(efo), 0, not efo, efo)

# ---------- schema misc ----------
appr = C.Counter((r["is_active"], r.get("approval_status"), r.get("governance_tier")) for r in rows)
gate("S01", "is_active x approval_status x governance_tier", {str(k): v for k, v in appr.items()}, "informational", True)
hi = [i for i in OFF if L[i].get("safety_level") == "high" and i not in OWN]
gate("S02", "non-verified offerable rows with safety_level=high", len(hi), 0, not hi, hi)
ph = C.Counter(p for r in A.values() for p in (r.get("allowed_phases") or []))
gate("S03", "allowed_phases vocabulary (active)", dict(ph), "informational", True)
nophase = [i for i in OFF if not L[i].get("allowed_phases")]
gate("S04", "offerable rows with empty allowed_phases", len(nophase), 0, not nophase, nophase)
names = C.defaultdict(list)
for i in OFF:
    names[re.sub(r"[^a-z0-9]", "", (L[i]["canonical_name"] or "").lower())].append(i)
dn = {k: v for k, v in names.items() if len(v) > 1}
gate("S05", "offerable exact-normalized canonical_name duplicate groups", f"{len(dn)} groups/{sum(map(len, dn.values()))} rows", "0", not dn, [str(v) for v in dn.values()])
dname = C.defaultdict(list)
for i in OFF:
    dname[(L[i].get("display_name") or {}).get("en", "").strip().lower()].append(i)
dd = {k: v for k, v in dname.items() if len(v) > 1}
gate("S06", "offerable duplicate display_name.en groups", f"{len(dd)} groups/{sum(map(len, dd.values()))} rows", "0", not dd, [f"{k}: {v}" for k, v in list(dd.items())[:15]])
for lg, gid in (("ru", "S07"), ("uz-Cyrl", "S08"), ("uz-Latn", "S09")):
    dl = C.defaultdict(list)
    for i in OFF:
        dl[(L[i].get("display_name") or {}).get(lg, "").strip().lower()].append(i)
    dg = {k: v for k, v in dl.items() if len(v) > 1 and len({re.sub(r"[^a-z0-9]", "", (L[x].get("display_name") or {}).get("en", "").lower()) for x in v}) > 1}
    gate(gid, f"offerable rows sharing display_name.{lg} while normalized display_name.en differs (ru/uz UI cannot distinguish rows)", f"{len(dg)} groups/{sum(map(len, dg.values()))} rows", "0", not dg,
         [f"{k}: {[(x, L[x]['display_name']['en']) for x in v]}" for k, v in list(dg.items())[:10]])
dose_ver = [i for i in A if L[i].get("version") is None]
gate("S10", "active rows with NULL version (FINGERPRINT_SQL coalesces to 0)", len(dose_ver), 0, not dose_ver, dose_ver)
upd_null = [i for i in A if not L[i].get("updated_at")]
gate("S11", "active rows with NULL updated_at", len(upd_null), 0, not upd_null, upd_null)

json.dump({"gates": G}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
for k, v in G.items():
    print(k, v["result"], "|", v["desc"], "|", json.dumps(v["value"], ensure_ascii=False)[:300], "| ex:", json.dumps(v["examples"][:4], ensure_ascii=False)[:400])
