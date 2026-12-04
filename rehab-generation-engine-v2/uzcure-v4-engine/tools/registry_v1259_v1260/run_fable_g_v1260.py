"""v1260 deterministic remediation gates (FABLE x ASTRA). Read-only.
Usage: python g_v1260.py [candidate_snapshot.jsonl.gz]   (default: current v1259 live snapshot => expected RED baseline)
Exit 0 only if every gate passes."""
import json, gzip, hashlib, re, sys, collections
S = r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch"
CAND = sys.argv[1] if len(sys.argv) > 1 else S + r"\audit_v1259\live_exercise_library_full.jsonl.gz"
def load(p):
    op = gzip.open if p.endswith(".gz") else open
    with op(p, "rt", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]
rows = load(CAND); prod = load(S + r"\live_prod_baseline\db\prod_exercise_library.jsonl.gz")
v1259 = load(S + r"\audit_v1259\live_exercise_library_full.jsonl.gz")
ma = load(S + r"\live_prod_baseline\db\prod_media_associations.jsonl")
rels = load(S + r"\release_v1260\candidate_v1260_relationships.jsonl.gz")  # replace with candidate edges when available
L = {r["exercise_id"]: r for r in rows}; P = {r["exercise_id"]: r for r in prod}; V = {r["exercise_id"]: r for r in v1259}
OWN = {a["exercise_id"]: a for a in ma}
def offer(r): return bool(r) and r["is_active"] and r.get("approval_status") == "approved"
OFF = {i for i, r in L.items() if offer(r)}
def cp(r): return r.get("clinical_profile") or {}
def en(r): return (r.get("instructions") or {}).get("en", "") or ""
def bt(r, lg="en"): return ((cp(r).get("structured_instructions") or {}).get(lg) or {}).get("breathing_and_tempo", "") or ""
def tempo(r): return str((cp(r).get("fitt_vp") or {}).get("tempo") or "")
def has(p, t): return bool(re.search(p, t or "", re.I))
def tgt(r): return " ".join([r["exercise_id"], r.get("canonical_name") or "", json.dumps(r.get("applicable_conditions") or []), str(r.get("category") or ""), str(r.get("subcategory") or "")]).lower()
def safe(r): return json.dumps([r.get("precautions"), r.get("contraindications"), cp(r).get("safety"), en(r), r.get("progression_criteria")], ensure_ascii=False).lower()
def fp(r): return hashlib.sha256(json.dumps({k: r.get(k) for k in ("exercise_id", "canonical_name", "display_name", "instructions")}, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
G = []
def gate(gid, src, desc, value, expected, ok):
    G.append((gid, src, desc, value, expected, "PASS" if ok else "FAIL"))

# ---- A. Owner-approved video / identity invariants ----
m = sum(fp(L[i]) == a["review"]["exercise_fingerprint"] for i, a in OWN.items() if i in L)
gate("G01", "FABLE-media", "owner exercise_fingerprint reproduced on 957 verified rows", m, 957, m == 957)
vf = ("video_url", "video_status", "video_managed_object_id", "video_content_sha256", "video_content_review")
d = sum(any(L[i].get(k) != V[i].get(k) for k in vf) for i in OWN)
gate("G02", "FABLE-media", "video_* fields changed vs v1259 on verified rows", d, 0, d == 0)
vo = sum(offer(L.get(i)) for i in OWN)
gate("G03", "FABLE+ASTRA", "verified rows still active+approved (no silent demotion/retire)", vo, 957, vo == 957)
idm = sum(fp(L[i]) != fp(P[i]) for i in P)
gate("G04", "FABLE-schema", "identity mutations (name/display/instructions) on 2,461 prod baseline rows", idm, 0, idm == 0)
miss = len(set(P) - set(L))
gate("G05", "FABLE-schema", "prod baseline rows missing from candidate", miss, 0, miss == 0)

# ---- B. ASTRA quarantine predicates on offerable rows ----
def dmd(r): return has(r"duchenne|becker|(?:^|_)dmd(?:_|$)", tgt(r).replace("erb_duchenne_palsy", "erb_palsy").replace("erb-duchenne", "erb"))
def sci(r): return r["specialty"] == "spinal_cord_injury" or has(r"(?:^|[_\W])sci(?:[_\W]|$)|spinal.cord.injur|tetrapleg|parapleg", tgt(r))
def covid(r): return r["specialty"] == "long_covid" or has(r"long.covid|post.covid|post_covid|me.cfs|pese|post.exertional", tgt(r))
Q = collections.defaultdict(set)
for i in OFF:
    r = L[i]; n = r["canonical_name"] or ""
    if dmd(r) and "eccentric" in tempo(r).lower(): Q["S01"].add(i)
    pr = str(r.get("progression_criteria") or "")
    if covid(r) and (pr.startswith("Progress load by 5-10%") or pr.startswith("Increase duration by 2-5 min per week")): Q["S05"].add(i)
    if sci(r) and not has(r"dysreflex|\bAD\b", safe(r)) and has(r"tetrapleg|cervical.sci|c[1-8][-_ ](?:complete|incomplete)|t[1-6].{0,10}(?:sci|injur)|(?:above|at).{0,10}t6", tgt(r)): Q["S09"].add(i)
    if has(r"supraglottic", n) and has(r"hold.{0,12}breath|breath.hold|bearing.down", en(r)) and has(r"without breath.holding|no valsalva", bt(r)): Q["S15"].add(i)
    if dmd(r) and has(r"omni\s*(?:effort\s*)?(?:<=|<|\u2264)\s*4|<=4/10 omni", safe(r)) and "omni rpe 3-6/10" in json.dumps((cp(r).get("fitt_vp") or {}).get("intensity") or {}).lower(): Q["S21"].add(i)
    if "eccentric" in tempo(r).lower() and has(r"\bpassive\b|\bprom\b", n) and has(r"post|repair|reconstruct|orif|tenodesis|arthroplast|tendon", tgt(r)) and not has(r"passive.to.active|passive.active|passive.assisted", n): Q["S22"].add(i)
    if has(r"breath.stack|lung.volume.recruit|stacked.inflation", n) and has(r"hold|without exhal", en(r)) and has(r"without breath.holding", bt(r)): Q["S23"].add(i)
    if "eccentric" in tempo(r).lower() and has(r"\bpassive\b|\bprom\b", n): Q["C02x"].add(i)
for c in ["S01", "S05", "S09", "S15", "S21", "S22", "S23", "C02x"]:
    gate(f"G1{['S01','S05','S09','S15','S21','S22','S23','C02x'].index(c)}", "ASTRA", f"offerable rows matching {c}", len(Q[c]), 0, not Q[c])
# Broadened RC_BREATHING predicate (FABLE extension): universal no-hold text vs prescribed inspiratory hold/pause
P2 = re.compile(r"(inhal\w*|breathe in|deep breath|breath in)[^.;]{0,60}?\b(hold|pause)\b", re.I)
bb = {i for i in OFF if has(r"without breath.holding|no valsalva", bt(L[i])) and (lambda mm: mm and not has(r"(do not|don't|never|avoid|without|no)\s[^.;]{0,20}(hold|pause)", mm.group(0)))(P2.search(en(L[i])))}
gate("G18", "FABLE-ext", "offerable rows: 'without breath-holding' template vs prescribed inspiratory hold/pause", len(bb), 0, not bb)
hi = sum(1 for i in OFF if L[i]["safety_level"] == "high" and i not in OWN)
gate("G19", "ASTRA-S13", "non-verified offerable rows with safety_level=high", hi, 0, hi == 0)

# ---- C. Dose / template ----
tmpl = collections.defaultdict(lambda: [0, set()])
for i in OFF:
    dr = dict(L[i].get("dosage_ranges") or {}); dr.pop("clinical_dosing_profile", None)
    k = json.dumps(dr, sort_keys=True); tmpl[k][0] += 1; tmpl[k][1].add(L[i]["specialty"])
tg = [(c, s) for c, s in tmpl.values() if c >= 20 and len(s) >= 5]
gate("G20", "FABLE+ASTRA", "template dose groups (>=20 rows, >=5 specialties) with clinical_dosing_profile removed", f"{len(tg)} groups/{sum(c for c,_ in tg)} rows", "0", not tg)
self_tag = sum(1 for i in OFF if L[i]["exercise_id"].lower() in str((L[i].get("dosage_ranges") or {}).get("clinical_dosing_profile") or ""))
gate("G21", "FABLE+ASTRA", "offerable rows whose clinical_dosing_profile embeds own exercise_id", self_tag, 0, self_tag == 0)
def num(s):
    m_ = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:-\s*(\d+(?:\.\d+)?))?\s*", str(s or ""))
    return (float(m_.group(1)), float(m_.group(2) or m_.group(1))) if m_ else None
oor = set()
for i in OFF:
    dr = L[i].get("dosage_ranges") or {}
    for u in ("sets", "reps", "hold"):
        iv = num(L[i].get("default_" + u)); lo, hi_ = dr.get(u + "_min"), dr.get(u + "_max")
        if iv and isinstance(lo, (int, float)) and isinstance(hi_, (int, float)) and (iv[0] < lo or iv[1] > hi_): oor.add(i)
gate("G22", "FABLE+ASTRA-D01", "offerable rows with numeric default outside dosage_ranges", len(oor), 0, not oor)
fm = sum(1 for i in OFF if (L[i].get("dosage_ranges") or {}).get("frequency") not in (None, L[i].get("default_frequency")))
gate("G23", "FABLE (ASTRA D04 blind)", "offerable rows dosage_ranges.frequency != default_frequency", fm, 0, fm == 0)

# ---- D. 4-language / schema ----
LANG4 = {"en", "ru", "uz-Latn", "uz-Cyrl"}
ks = collections.Counter()
for r in rows:
    if not r["is_active"]: continue
    if not LANG4 <= set((r.get("instructions") or {}).keys()): ks["instructions"] += 1
    dn = r.get("display_name") or {}
    if not LANG4 <= set(dn.keys()) or dn.get("uz") != dn.get("uz-Latn"): ks["display_name"] += 1
    if set((cp(r).get("structured_instructions") or {}).keys()) != LANG4: ks["structured_instructions"] += 1
gate("G30", "FABLE-ml", "active rows with incomplete 4-language core/structured blocks or uz!=uz-Latn", dict(ks) or 0, 0, not ks)
LAT_RUN = re.compile(r"\b(?:[A-Za-z]{2,}\s+){2,}[A-Za-z]{2,}\b")
ALLOW = re.compile(r"^(?:RPE|Borg|HRR|SpO2|OMNI|PImax|PEmax|FVC|BP|HR|SBP|DBP|ICU|COPD|NICE|WHO|ACSM|AHA|ESC|ERS|ATS|VR|ROM|PNF|CIMT|TENS|FES|IMT|EMST|LVR|MIC|DPI|PEP|ACBT|BIG|LSVT|LOUD)(?:\s|$)")
eng = set()
for i in OFF:
    sf = (cp(L[i]).get("safety") or {}).get("localized") or {}
    for lg in ("ru", "uz-Cyrl"):
        blk = sf.get(lg) or {}
        for f in ("precautions_summary", "contraindications_summary"):
            for mm in LAT_RUN.finditer(str(blk.get(f) or "")):
                if not ALLOW.match(mm.group(0)): eng.add(i); break
gate("G31", "FABLE-ml", "offerable rows with English prose inside ru/uz-Cyrl safety summaries", len(eng), 0, not eng)
CORR = [re.compile(r"[ёЁ][\u02bb\u02bc'’ъ]"), re.compile(r"[гГ][\u02bb\u02bc'’]"), re.compile(r"[\u0400-\u04FF][\u02bb\u02bc]|[\u02bb\u02bc][\u0400-\u04FF]"), re.compile(r"\d\s*°?\s*Ц\b")]
cor = set(); cor_ver = set()
for i in OFF:
    for f in ("display_name", "instructions"):
        t = str((L[i].get(f) or {}).get("uz-Cyrl") or "")
        if any(p.search(t) for p in CORR):
            (cor_ver if i in OWN else cor).add(i)
gate("G32", "FABLE-ml", "non-verified offerable rows with uz-Cyrl transliteration corruption in core fields", len(cor), 0, not cor)
gate("G33", "FABLE-ml", "verified rows with uz-Cyrl corruption (owner re-sign list; must not be auto-edited)", len(cor_ver), "reported", True)
# parity of edits: any clinical_profile.structured_instructions field changed in en vs v1259 must also change in ru/uz-Latn/uz-Cyrl
par = 0
for i, r in L.items():
    if i not in V: continue
    a, b = cp(r).get("structured_instructions") or {}, cp(V[i]).get("structured_instructions") or {}
    for f in ("breathing_and_tempo", "execution", "patient_education", "caregiver_and_therapist_guidance", "compensatory_avoidance"):
        if (a.get("en") or {}).get(f) != (b.get("en") or {}).get(f) and any((a.get(lg) or {}).get(f) == (b.get(lg) or {}).get(f) for lg in ("ru", "uz-Latn", "uz-Cyrl")): par += 1
gate("G34", "FABLE+ASTRA", "fields edited in en without synchronized ru/uz-Latn/uz-Cyrl edit (vs v1259)", par, 0, par == 0)

# ---- E. Duplicates / graph / coverage ----
def nn(s): return re.sub(r"[^a-z0-9]", "", (s or "").lower())
g = collections.defaultdict(list)
for i in OFF: g[nn(L[i]["canonical_name"])].append(i)
dn = {k: v for k, v in g.items() if len(v) > 1}
gate("G40", "FABLE+ASTRA", "offerable exact-normalized canonical_name duplicate groups", f"{len(dn)} groups/{sum(map(len, dn.values()))} rows", "0", not dn)
sc = sum(1 for v in dn.values() if len({L[i]["safety_level"] for i in v}) > 1)
gate("G41", "FABLE", "same-name groups with conflicting safety_level", sc, 0, sc == 0)
dang = sum(1 for e in rels if e["source_exercise_id"] in OFF and e["target_exercise_id"] not in OFF)
gate("G42", "FABLE-graph", "edges offerable -> non-offerable", dang, 0, dang == 0)
pt = sum(1 for i in OFF for f in ("next_exercise_id", "prerequisite_exercise_id") if L[i].get(f) and L[i][f] not in OFF)
gate("G43", "FABLE-graph", "next/prerequisite pointers offerable -> non-offerable", pt, 0, pt == 0)
spec_all = {r["specialty"] for r in prod}
spec_off = collections.Counter(L[i]["specialty"] for i in OFF)
zero = sorted(s for s in spec_all if spec_off[s] == 0)
gate("G44", "NO-REGRESSION", "baseline specialties with 0 offerable rows", zero or 0, 0, not zero)
base_off = sum(1 for i in P if offer(L.get(i)))
gate("G45", "NO-REGRESSION", "prod-baseline rows still offerable (prod active = 2,445)", base_off, ">= 2445 minus owner-signed retirements", base_off >= 2445)

w = max(len(str(x[3])) for x in G)
print(f"candidate={CAND}")
for x in G: print(" | ".join(map(str, x)))
fails = [x for x in G if x[5] == "FAIL"]
print(f"TOTAL={len(G)} PASS={len(G)-len(fails)} FAIL={len(fails)}")
sys.exit(1 if fails else 0)
