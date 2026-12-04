import re, os, sys, json, hashlib, urllib.parse
sys.path.insert(0, r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch")
sys.dont_write_bytecode = True
from common import *
sys.stdout.reconfigure(encoding="utf-8")
INITIAL = {"rows": "3398e9dfe08119b3623c9d9776a3dd2ea310af34c29a8de9695e165df7980fe0", "rels": "17823fc0d121d763e885b96524a60b1f90d190404d5af31d23675607ab92f90e",
           "media": "58b799dd8cea2070354b3f829c203fb8d4f0994998bac245bc28628595261fde", "registry_py": "0e854d0b0cfb367875a259eb119a0b88f540ae1339c8315acc5ae45726c8cee8",
           "aux_prod_baseline": "51fd98b72b2225b9f3ab48dd3b9db9324b0375b3c6da7ecebb6352ed762a7a07", "aux_dose_py": "eda074ac7e85bb19e75115c64b55da8c401a517461b99c20f06a8d2b1177fba7"}
for k, p in INPUTS.items():
    print("HASH", k, "OK" if sha(p) == INITIAL[k] else "CHANGED!!", sha(p)[:16])
md = S + r"\audit_v1260\fable_v1260_triplecheck.md"
t = open(md, encoding="utf-8").read()
links = re.findall(r"\]\((file:///[^)\s]+)\)", t)
bad = 0
for l in links:
    path, _, frag = l[len("file:///"):].partition("#")
    path = urllib.parse.unquote(path).replace("/", "\\")
    if not os.path.exists(path):
        print("MISSING", path); bad += 1; continue
    if frag:
        m = re.fullmatch(r"L(\d+)-L(\d+)", frag)
        n = len(open(path, encoding="utf-8").read().split("\n"))
        if not m or not (1 <= int(m.group(1)) <= int(m.group(2)) <= n):
            print("BADRANGE", l, n); bad += 1
print("links", len(links), "bad", bad)
# symbol-at-line assertions
R = REL_DIR + r"\uzcure_v4"
expect = {("registry.py", 150): "def verify_registry_integrity", ("registry.py", 605): "def load_structure", ("registry.py", 654): "if stem in norm",
          ("registry.py", 666): "if stem in blob", ("registry.py", 238): "_CONDITION_STEM_RULES", ("registry.py", 57): "FINGERPRINT_SQL", ("registry.py", 683): "self.integrity = verify_registry_integrity",
          ("registry.py", 169): 'dn = r.get("display_name")', ("registry.py", 817): '(r.get("instructions") or {}).get("en", "")[:350]', ("registry.py", 636): "m = vmap.get(raw)",
          ("api.py", 83): "rows = load_rows(self.s)", ("api.py", 99): "postgres_catalog_fingerprint(self.s.database_url)", ("api.py", 58): "Registry(load_rows(settings)", ("api.py", 61): "postgres_catalog_fingerprint(settings.database_url)",
          ("dose.py", 126): "def build_dose", ("dose.py", 135): 'hold = num_range(d, "hold_max"', ("dose.py", 141): "sched = parse_frequency", ("dose.py", 132): 'time_from_text(r.get("default_reps"))',
          ("engine.py", 600): "q_icf = set(re.findall", ("engine.py", 620): "order = sorted(fused"}
for (f, n), sym in expect.items():
    line = open(R + "\\" + f, encoding="utf-8").read().split("\n")[n - 1]
    print("SYM", f, n, "OK" if sym in line else "MISMATCH: " + line.strip())
for w in ("perhaps", "possibly", "maybe", "likely", "should work"):
    hits = [m.start() for m in re.finditer(r"\b" + w + r"\b", t, re.I)]
    print("HEDGE", w, len(hits))
F = json.load(open(S + r"\audit_v1260\fable_v1260_triplecheck_findings.json", encoding="utf-8"))
print("JSON keys", list(F.keys()))
print("JSON counts", {k: len(F[k]) for k in ("uz_cyrl_defects", "uz_latn_defects", "ru_defects", "dose_v1_issues", "schema_graph_engine_issues")}, F["inputs_sha256"]["unchanged"])
