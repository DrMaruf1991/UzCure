"""Shared read-only loaders + text-unit extraction for the FABLE v1260 triple-check audit."""
import gzip, json, hashlib, sys
sys.dont_write_bytecode = True

S = r"C:\Users\Admin\.gemini\antigravity\brain\a9a2f601-f486-4eda-9c2b-6cf791f1abca\scratch"
IN_ROWS = S + r"\audit_v1260\live_post_v1260.jsonl.gz"
IN_RELS = S + r"\audit_v1260\live_post_v1260_rels.jsonl.gz"
IN_MEDIA = S + r"\live_prod_baseline\db\prod_media_associations.jsonl"
IN_REG = S + r"\release_v1260\uzcure_v4\registry.py"
AUX_PROD = S + r"\live_prod_baseline\db\prod_exercise_library.jsonl.gz"
AUX_DOSE = S + r"\release_v1260\uzcure_v4\dose.py"
REL_DIR = S + r"\release_v1260"
INPUTS = {"rows": IN_ROWS, "rels": IN_RELS, "media": IN_MEDIA, "registry_py": IN_REG,
          "aux_prod_baseline": AUX_PROD, "aux_dose_py": AUX_DOSE}


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load(p):
    op = gzip.open if p.endswith(".gz") else open
    with op(p, "rt", encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


def cp(r):
    return r.get("clinical_profile") or {}


def fp(r):
    return hashlib.sha256(json.dumps({k: r.get(k) for k in ("exercise_id", "canonical_name", "display_name", "instructions")},
                                     sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def offerable(r):
    return bool(r) and r["is_active"] is True and r.get("approval_status") == "approved"


LANG_NORM = {"uz": "uz-Latn"}


def units(r, extended=True):
    """Yield (scope, field_path, lang, text) for every localized text unit of a row.
    scope = 'core' for the fields the owner named, 'ext' for the other localized blocks."""
    for f in ("display_name", "instructions"):
        d = r.get(f) or {}
        if isinstance(d, dict):
            for lg, t in d.items():
                yield "core", f"{f}.{lg}", LANG_NORM.get(lg, lg), t
    c = cp(r)
    for lg, blk in (c.get("structured_instructions") or {}).items():
        for k, v in (blk or {}).items():
            if isinstance(v, list):
                for i, t in enumerate(v):
                    yield "core", f"clinical_profile.structured_instructions.{lg}.{k}[{i}]", lg, t
            else:
                yield "core", f"clinical_profile.structured_instructions.{lg}.{k}", lg, v
    for lg, blk in ((c.get("safety") or {}).get("localized") or {}).items():
        for k, v in (blk or {}).items():
            if isinstance(v, list):
                for i, t in enumerate(v):
                    yield "core", f"clinical_profile.safety.localized.{lg}.{k}[{i}]", lg, t
            else:
                yield "core", f"clinical_profile.safety.localized.{lg}.{k}", lg, v
    yield "core", "progression_criteria", "en", r.get("progression_criteria")
    if not extended:
        return
    pr = (c.get("progression_regression") or {}).get("localized_progression") or {}
    for lg, t in pr.items():
        yield "ext", f"clinical_profile.progression_regression.localized_progression.{lg}", lg, t
    for lg, t in ((c.get("fitt_vp") or {}).get("dosage_descriptions") or {}).items():
        yield "ext", f"clinical_profile.fitt_vp.dosage_descriptions.{lg}", lg, t
    ident = c.get("identification") or {}
    for k in ("functional_purpose", "therapeutic_objectives"):
        v = ident.get(k)
        if isinstance(v, dict):
            for lg, t in v.items():
                yield "ext", f"clinical_profile.identification.{k}.{lg}", lg, t
