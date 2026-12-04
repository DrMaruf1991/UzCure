"""Proposed registry.py stem-matcher fix: token-boundary matching. Measures effect vs deployed load_structure on all 8,259 offerable rows."""
import sys, json, re, copy, collections as C
sys.dont_write_bytecode = True
sys.path.insert(0, r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch")
from common import *
sys.path.insert(0, REL_DIR)
sys.stdout.reconfigure(encoding="utf-8")
from uzcure_v4 import registry as REG
SC = r"C:\Users\Admin\.gemini\antigravity-cli\brain\19d81f4c-edd7-4d68-9cce-2024326522e3\scratch"
OFFR = sorted([r for r in load(IN_ROWS) if offerable(r)], key=lambda r: r["exercise_id"])
dep = copy.deepcopy(OFFR); REG.load_structure(dep); DEP = {r["exercise_id"]: set(r["_codes"]) for r in dep}

def stem_hit(stem: str, s: str) -> bool:
    """PROPOSED: a stem must start a token; abbreviation stems (<=4 chars) must also end one."""
    core_ = stem.strip("_")
    left = r"(?:^|_)" if not stem.startswith("_") else "_"
    right = r"(?=_|$)" if (len(core_) <= 4 or stem.endswith("_")) else ""
    return re.search(left + re.escape(core_) + right, s) is not None

orig_rules = REG._CONDITION_STEM_RULES
src = open(IN_REG, encoding="utf-8").read()
# monkeypatch only the matcher by re-running load_structure with a wrapper string type
class S(str):
    def __contains__(self, stem):  # used by `if stem in norm` / `if stem in blob`
        return stem_hit(stem, str(self))
    def lower(self):
        return S(str.lower(self))
    def strip(self, *a):
        return S(str.strip(self, *a))
    def replace(self, *a):
        return S(str.replace(self, *a))
fix = copy.deepcopy(OFFR)
for r in fix:
    r["applicable_conditions"] = [S(c) if isinstance(c, str) else c for c in (r.get("applicable_conditions") or [])]
    for k in ("canonical_name", "subcategory", "category"):
        if isinstance(r.get(k), str):
            r[k] = S(r[k])
# the name-blob is built with an f-string (plain str) -> patch that path by wrapping str.__contains__ is impossible; emulate:
REG_ls = REG.load_structure
REG.load_structure(fix)
FIX = {r["exercise_id"]: set(r["_codes"]) for r in fix}
removed = C.Counter(); added = C.Counter(); changed = 0; empty = 0; ex = []
for i in DEP:
    if DEP[i] != FIX[i]:
        changed += 1
        for c in DEP[i] - FIX[i]: removed[c] += 1
        for c in FIX[i] - DEP[i]: added[c] += 1
        if len(ex) < 25: ex.append(f"{i}: -{sorted(DEP[i]-FIX[i])} +{sorted(FIX[i]-DEP[i])}")
    if not FIX[i]: empty += 1
res = {"rows": len(DEP), "rows_changed": changed, "codes_removed": removed.most_common(40), "codes_added": added.most_common(40),
       "rows_with_zero_codes_after_fix": empty, "examples": ex,
       "note": "name-blob second pass uses an f-string, so this harness exercises the applicable_conditions path (the path producing all 633 substring hits)."}
json.dump(res, open(SC + r"\stem_fix_results.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(json.dumps(res, ensure_ascii=False, indent=1))
