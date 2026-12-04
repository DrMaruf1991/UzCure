"""ABSOLUTE NO-HARDCODED-CLINICAL-DATA guard (owner invariant, 2026-10-04).

The only curated clinical content the engine may carry is the canonical exercise registry, its four-language
instructions and its video/media mappings. This guard scans every runtime file of the engine (all Python under
app/, and the policy bundles) for clinical knowledge written into code or configuration: clinical thresholds,
post-event timelines, disease-keyed rules, emergency/drug keyword collections and disease-laden prompt examples.

The detector vocabulary below lives ONLY in this test file. It is never importable at runtime.
"""
import ast
import json
import re
from pathlib import Path

import pytest
from tests._engine_scope import engine_python_files

ROOT = Path(__file__).resolve().parents[2]

# NO FILE IS EXEMPT BY PATH (S9c, 2026-10-11). The permitted static clinical content is the exercise
# registry, and it is the DATABASE registry (exercise_library, provisioned from the reviewed catalogue
# and its pinned metadata under data/), never Python. The three prefixes this held exempted a second,
# Python registry (app/services/registries/, registry_index.py, video_registry.py: 57,279 lines of
# "data-as-code") that the engine loaded at every `app.services` import and the host seeded into the
# database at every boot. It is deleted; a new runtime Python file under those paths is scanned.
ALLOWED_PATH_PREFIXES: tuple[str, ...] = ()

_MEASURE = r"(?:sbp|dbp|systolic|diastolic|blood\s*pressure|heart\s*rate|resting\s*hr|spo2|saturation|inr|hba1c|" \
           r"glucose|creatinine|egfr|nyha|borg|rpe|vo2|ejection\s*fraction|lvef)"
THRESHOLD = re.compile(
    rf"(?i)\b{_MEASURE}\b[^\n]{{0,24}}(?:[<>≤≥]=?|\babove\b|\bbelow\b|\bover\b|\bunder\b|less\s+than|greater\s+than|exceed\w*)[^\n]{{0,12}}\d"
)
TIMELINE = re.compile(
    r"(?i)\b\d+\s*(?:-\s*\d+\s*)?(?:weeks?|days?|months?)\s*(?:post|after)[- ]?"
    r"(?:op\b|operative|surgery|sternotomy|stroke|injury|fracture|mi\b|infarction|arthroplasty|replacement)"
)
DISEASES = {
    "stroke", "myocardial infarction", "heart failure", "copd", "diabetes", "hypertension", "osteoarthritis",
    "parkinson", "multiple sclerosis", "spinal cord injury", "traumatic brain injury", "knee replacement",
    "hip replacement", "sternotomy", "cabg", "pneumonia", "covid", "lymphedema", "osteoporosis",
    "rheumatoid arthritis", "ankylosing spondylitis", "cerebral palsy", "pulmonary embolism", "dvt",
    "deep vein thrombosis", "aortic stenosis", "angina", "arrhythmia", "atrial fibrillation", "sepsis",
    "cauda equina", "subdural", "aneurysm", "guillain", "amputation", "fracture", "tendinopathy",
}
EMERGENCY = {
    "chest pain", "syncope", "fainting", "shortness of breath", "dyspnea", "dyspnoea", "hemoptysis",
    "suicidal", "seizure", "slurred speech", "facial droop", "severe headache", "loss of consciousness",
    "sudden weakness", "bleeding", "palpitations",
}
DRUGS = {
    "warfarin", "apixaban", "rivaroxaban", "heparin", "metformin", "insulin", "baclofen", "aspirin",
    "clopidogrel", "atorvastatin", "metoprolol", "bisoprolol", "amiodarone", "digoxin", "furosemide",
    "prednisolone", "methotrexate", "gabapentin", "pregabalin", "amitriptyline", "levodopa", "tizanidine",
}


def _runtime_files():
    for path in engine_python_files("app"):
        rel = path.relative_to(ROOT).as_posix()
        if not rel.startswith(ALLOWED_PATH_PREFIXES):
            yield rel, path


def _string_constants(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            yield node.lineno, node.value


def _flat_strings(node):
    """Every string of a collection, through nested tuples/lists/sets/dicts: a table of (condition, intervention)
    pairs is a collection of conditions even though no element of the outer list is a string constant."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value.lower()]
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return [s for e in node.elts for s in _flat_strings(e)]
    if isinstance(node, ast.Dict):
        return [s for part in (*node.keys, *node.values) if part is not None for s in _flat_strings(part)]
    return []


def _collections(tree):
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)):
            continue
        if isinstance(parents.get(node), (ast.List, ast.Tuple, ast.Set, ast.Dict)):
            continue  # read once, as part of its outermost collection
        items = _flat_strings(node)
        if items:
            yield node.lineno, items


def _hits(text: str, vocabulary: set[str]) -> set[str]:
    low = text.lower()
    return {term for term in vocabulary if re.search(rf"(?<![a-z]){re.escape(term)}(?![a-z])", low)}


def scan() -> list[str]:
    findings = []
    for rel, path in _runtime_files():
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for line, text in _string_constants(tree):
            if THRESHOLD.search(text):
                findings.append(f"{rel}:{line} clinical threshold: {THRESHOLD.search(text).group(0)!r}")
            if TIMELINE.search(text):
                findings.append(f"{rel}:{line} clinical timeline rule: {TIMELINE.search(text).group(0)!r}")
            if len(text) > 150 and len(_hits(text, DISEASES)) >= 3:
                findings.append(f"{rel}:{line} disease-laden prompt/text: {sorted(_hits(text, DISEASES))}")
        for line, items in _collections(tree):
            joined = " | ".join(items)
            for name, vocabulary in (("emergency keyword", EMERGENCY), ("drug", DRUGS), ("disease-keyed", DISEASES)):
                found = _hits(joined, vocabulary)
                if len(found) >= 3:
                    findings.append(f"{rel}:{line} {name} collection: {sorted(found)}")
    for bundle in sorted((ROOT / "policy_bundles").glob("*.json")):
        text = json.dumps(json.loads(bundle.read_text(encoding="utf-8")), ensure_ascii=False)
        for name, vocabulary in (("disease", DISEASES), ("drug", DRUGS), ("emergency", EMERGENCY)):
            found = _hits(text, vocabulary)
            if found:
                findings.append(f"policy_bundles/{bundle.name} {name} terms: {sorted(found)}")
        if THRESHOLD.search(text) or TIMELINE.search(text):
            findings.append(f"policy_bundles/{bundle.name} clinical threshold/timeline")
    return findings


# B2B: the two NEW files this held (eb_ingestion_service.py, specialty_domains.py) are host features,
# exempted by symbol in HOST_ONLY_FUNCTIONS below. A newly found file goes here as a strict xfail.
PENDING_FILES: dict[str, str] = {}
# Host code this repository carries only because a HOST module imports it (host-integration/
# host_import_contract.json), restored byte-identical and never imported by the generation engine
# (tests/independence/test_host_import_contract.py, test_host_features_stay_outside_the_engine.py).
# Exempted by (file, function or module-level name), line range read from the code.
HOST_ONLY_FUNCTIONS: dict[tuple[str, str], str] = {
    ("app/services/cached_evidence_store.py", "bulk_ingest_common_conditions"):
        "host admin_evidence_cache.py:69 and background_scheduler.py:495 weekly pre-ingest (ledger EV-10/OM-58, host)",
    ("app/services/eb_ingestion_service.py", "SPECIALTY_QUERIES"): "host feature outside the engine closure (doctor evidence feed); owner scope postponed; not on the generation path",
    ("app/services/specialty_domains.py", "SPECIALTY_DOMAINS"): "host feature outside the engine closure (doctor evidence feed); owner scope postponed; not on the generation path",
}


def _defines(node, name: str) -> bool:
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        return node.name == name
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return any(isinstance(t, ast.Name) and t.id == name for t in targets)
    return False


def _host_only_lines() -> set[tuple[str, int]]:
    lines: set[tuple[str, int]] = set()
    for (rel, name) in HOST_ONLY_FUNCTIONS:
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        for node in tree.body:
            if _defines(node, name):
                lines.update((rel, n) for n in range(node.lineno, (node.end_lineno or node.lineno) + 1))
    return lines


def test_every_host_only_function_exists():
    present = set()
    for (rel, name) in HOST_ONLY_FUNCTIONS:
        tree = ast.parse((ROOT / rel).read_text(encoding="utf-8"))
        if any(_defines(node, name) for node in tree.body):
            present.add((rel, name))
    missing = sorted(set(HOST_ONLY_FUNCTIONS) - present)
    assert missing == [], f"host-only exemptions with nothing left to exempt: {missing}"


def test_engine_runtime_carries_no_hardcoded_clinical_knowledge():
    host_only = _host_only_lines()
    findings = [f for f in scan() if f.split(":", 1)[0] not in PENDING_FILES
                and (f.split(":", 1)[0], int(f.split(":", 2)[1].split()[0])) not in host_only]
    assert findings == [], "hardcoded clinical knowledge in the engine runtime:\n" + "\n".join(findings)


def test_a_table_of_pairs_is_read_through_its_rows():
    """SPEC-X9: `CONDITIONS = [("stroke", "rehabilitation"), ...]` has no string element at its top level, so the
    collection scan read nothing out of it while it held 30 disease pairs."""
    sample = 'CONDITIONS = [("stroke", "rehabilitation"), ("copd", "pulmonary rehabilitation"), ("heart failure", "x")]\n'
    assert any(len(_hits(" | ".join(i), DISEASES)) >= 3 for _, i in _collections(ast.parse(sample)))


def test_the_guard_detects_what_it_must():
    sample = 'RULES = {"stroke": "x", "copd": "y", "diabetes": "z"}\nTXT = "SBP above 180 stop; 6 weeks post sternotomy"\n'
    tree = ast.parse(sample)
    assert any(len(_hits(" | ".join(i), DISEASES)) >= 3 for _, i in _collections(tree))
    assert any(THRESHOLD.search(t) for _, t in _string_constants(tree))
    assert any(TIMELINE.search(t) for _, t in _string_constants(tree))


# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
# Rule classes the string scan above cannot see (2026-10-08, host-rule-guard; Claude Opus 5.5 subagent).
#
# MEASURED: host patient_labs.py held CRITICAL_THRESHOLDS = {"creatinine": {"high": 4.0, "unit": "mg/dL"}, ...}, a
# unit-blind numeric table that flagged normal SI lab results critical on preview. Nothing above reads a number that is
# a dict value or a comparison operand, nor an emergency-call sentence, nor a 3x10 dose default, nor a one-keyword
# `"anticoagul" in text` router. And the scan read engine files only: host runtime files were never scanned at all.
#
# The four classes below read the AST (and JSON/TXT runtime data) for:
#   numeric-threshold       a clinical measure compared with, or keyed to, a number;
#   disease-keyword-router  a clinical keyword tested against text, or a collection of disease/drug terms;
#   emergency-text          an instruction to call an emergency number/service, a red-flag symptom text, a number list;
#   dose-default            a numeric sets/reps/hold/rest/frequency default.
# `classified_findings` serves the engine (below) and the host twin (host tests/independence/), each against its own
# classified inventory that may only shrink.
# ═══════════════════════════════════════════════════════════════════════════════════════════════════════════════════
from typing import Iterable, NamedTuple

NEW_RULE_CLASSES = ("numeric-threshold", "disease-keyword-router", "emergency-text", "dose-default")

# Identifier/key tokens naming a clinical measure (identifiers are split on _ and camelCase).
MEASURE_PHRASES = (
    ("sbp",), ("dbp",), ("systolic",), ("diastolic",), ("blood", "pressure"), ("heart", "rate"), ("resting", "hr"),
    ("spo2",), ("saturation",), ("inr",), ("hba1c",), ("glucose",), ("creatinine",), ("egfr",), ("nyha",), ("borg",),
    ("rpe",), ("vo2",), ("lvef",), ("ejection", "fraction"), ("potassium",), ("sodium",), ("hemoglobin",),
    ("haemoglobin",), ("troponin",), ("bnp",), ("platelets",), ("platelet",), ("wbc",), ("crp",), ("d", "dimer"),
    ("ddimer",), ("pain",), ("fatigue",), ("bmi",), ("age",), ("falls",), ("adherence",), ("mcid",), ("temperature",),
    ("respiratory", "rate"), ("dyspnea",), ("dyspnoea",), ("completion", "rate"), ("weeks", "post"), ("days", "post"),
    ("post", "op"),
)
# `age` of a cache entry, a token or a page is not a patient's age.
_NOT_PATIENT_AGE = {"seconds", "second", "secs", "sec", "minutes", "minute", "mins", "hours", "hour", "hrs", "ms",
                    "ttl", "cache", "token", "page", "message", "file"}
# A table key is a limit when it says so (or IS one: mcid).
THRESHOLD_KEY_TOKENS = {"max", "min", "high", "low", "threshold", "limit", "cutoff", "critical", "mcid", "exceeds",
                        "above", "below", "upper", "lower", "target", "at", "alert", "warn", "stop", "ceiling", "floor"}
DOSE_PHRASES = (("sets",), ("reps",), ("repetitions",), ("dosage",), ("hold", "seconds"), ("hold", "sec"),
                ("hold", "max"), ("rest", "seconds"), ("sessions", "per", "week"), ("times", "per", "day"),
                ("days", "per", "week"))
CLINICAL_STEMS = sorted(DISEASES | DRUGS | EMERGENCY | {
    "anticoagul", "antiplatelet", "beta-block", "beta block", "betablock", "opioid", "steroid", "diuretic", "nsaid",
    "statin", "anticonvuls", "sternotom", "arthroplast", "pregnan", "chemotherap", "dialysis", "pacemaker",
    "thrombo", "hypoglyc", "hyperglyc"})
_APOS = "['ʻ’`]?"
EMERGENCY_CALL = re.compile(
    r"(?i)\b(?:call|dial|ring)\b[^.\n]{0,40}(?:(?<!\d)(?:103|112|911|999)(?!\d)|emergency|ambulance)"
    r"|(?:звоните|позвоните|вызовите|вызывайте|звонить)[^.\n]{0,40}(?:103|112|скор|экстрен)"
    r"|(?:(?<!\d)(?:103|112)(?!\d)|tez\s+yordam)[^.\n]{0,25}(?:qo" + _APOS + "ng" + _APOS + r"iroq|chaqir)"
    r"|(?:(?<!\d)(?:103|112)(?!\d)|тез\s+ёрдам)[^.\n]{0,25}(?:қўнғироқ|чақир)"
)
EMERGENCY_NUMBER_VALUES = {"103", "112", "911", "999"}


class Finding(NamedTuple):
    file: str
    line: int
    symbol: str
    klass: str
    detail: str


def _tokens(name: str) -> list[str]:
    name = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name))
    return [t for t in re.split(r"[^A-Za-z0-9]+", name.lower()) if t]


def _phrase(tokens: list[str], phrases):
    for phrase in phrases:
        for i in range(len(tokens) - len(phrase) + 1):
            if tuple(tokens[i:i + len(phrase)]) == phrase:
                return phrase
    return None


def _measure(name):
    if not isinstance(name, str):
        return None
    tokens = _tokens(name)
    found = _phrase(tokens, MEASURE_PHRASES)
    if found == ("age",) and _NOT_PATIENT_AGE & set(tokens):
        return None
    return found


def _number(node):
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        inner = _number(node.operand)
        return -inner if inner is not None else None
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    return None


def _name_of(node):
    """The identifier a value is read through: x, obj.x, d["x"], d.get("x")."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Subscript):
        key = node.slice
        if isinstance(key, ast.Constant) and isinstance(key.value, str):
            return key.value
        return _name_of(node.value)
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
            and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
        return node.args[0].value
    return None


def _limit_table(key: str, value) -> bool:
    """`"potassium": {"high": 6.0}`, `"mcid": 4`, `"pain_check_at_angle": 90`: a measure keyed to a literal limit."""
    tokens = set(_tokens(key))
    if _number(value) not in (None, 0):
        return bool(tokens & THRESHOLD_KEY_TOKENS)
    if isinstance(value, ast.Dict):
        return any(isinstance(k, ast.Constant) and isinstance(k.value, str)
                   and set(_tokens(k.value)) & THRESHOLD_KEY_TOKENS and _number(v) not in (None, 0)
                   for k, v in zip(value.keys, value.values))
    if isinstance(value, (ast.List, ast.Tuple)):
        return bool(tokens & THRESHOLD_KEY_TOKENS) and any(_number(e) not in (None, 0) for e in value.elts)
    return False


def _bindings(node):
    """(name, value) pairs a node binds: assignments, keywords, parameter defaults, Field(default=...), .get(k, d)."""
    if isinstance(node, ast.Assign):
        return [(_name_of(t), node.value) for t in node.targets]
    if isinstance(node, ast.AnnAssign) and node.value is not None:
        return [(_name_of(node.target), node.value)]
    if isinstance(node, ast.keyword) and node.arg:
        return [(node.arg, node.value)]
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        a = node.args
        positional = a.posonlyargs + a.args
        pairs = list(zip([p.arg for p in positional[len(positional) - len(a.defaults):]], a.defaults))
        pairs += [(p.arg, d) for p, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None]
        return pairs
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get"
            and len(node.args) == 2 and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
        return [(node.args[0].value, node.args[1])]
    return []


def _field_default(value):
    if isinstance(value, ast.Call) and getattr(value.func, "id", getattr(value.func, "attr", None)) == "Field":
        return next((k.value for k in value.keywords if k.arg == "default"), value.args[0] if value.args else None)
    return value


def _text_findings(text: str):
    if THRESHOLD.search(text):
        yield "numeric-threshold", f"threshold text {THRESHOLD.search(text).group(0)!r}"
    if TIMELINE.search(text):
        yield "numeric-threshold", f"timeline text {TIMELINE.search(text).group(0)!r}"
    if EMERGENCY_CALL.search(text):
        yield "emergency-text", f"call instruction {EMERGENCY_CALL.search(text).group(0)!r}"
    symptoms = _hits(text, EMERGENCY)
    if len(symptoms) >= 2:
        yield "emergency-text", f"red-flag symptom text {sorted(symptoms)}"
    if len(text) > 150 and len(_hits(text, DISEASES)) >= 3:
        yield "disease-keyword-router", f"disease-laden text {sorted(_hits(text, DISEASES))}"


def _symbols(tree):
    spans = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            spans.append((node.lineno, node.end_lineno or node.lineno, node.name))
        elif isinstance(node, ast.ClassDef):
            spans.extend((m.lineno, m.end_lineno or m.lineno, f"{node.name}.{m.name}") for m in node.body
                         if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)))
            spans.append((node.lineno, node.end_lineno or node.lineno, node.name))
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            names = [t.id for t in targets if isinstance(t, ast.Name)]
            if names:
                spans.append((node.lineno, node.end_lineno or node.lineno, names[0]))
    return spans


def _symbol_at(spans, line: int) -> str:
    best = None
    for start, end, name in spans:
        if start <= line <= end and (best is None or end - start < best[1] - best[0]):
            best = (start, end, name)
    return best[2] if best else "<module>"


def python_findings(rel: str, source: str) -> list:
    """Every rule-class hit in one Python source, with the top-level symbol that holds it."""
    tree = ast.parse(source)
    spans = _symbols(tree)
    raw = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
                    continue
                if _measure(key.value) and _limit_table(key.value, value):
                    raw.append((key.lineno, "numeric-threshold", f"limit table key {key.value!r}"))
                if _phrase(_tokens(key.value), DOSE_PHRASES) and _number(value) not in (None, 0):
                    raw.append((key.lineno, "dose-default", f"{key.value!r}: {_number(value)}"))
                if (re.search(r"(?i)number|phone|tel", key.value) and isinstance(value, ast.Constant)
                        and value.value in EMERGENCY_NUMBER_VALUES):
                    raw.append((key.lineno, "emergency-text", f"emergency number {value.value!r}"))
        if isinstance(node, ast.Compare):
            operands = [node.left, *node.comparators]
            measured = [o for o in operands if _measure(_name_of(o))]
            limits = [_number(o) for o in operands if _number(o) not in (None, 0)]
            if measured and limits:
                raw.append((node.lineno, "numeric-threshold", f"{_name_of(measured[0])!r} compared with {limits}"))
            if (any(isinstance(op, (ast.In, ast.NotIn)) for op in node.ops) and isinstance(node.left, ast.Constant)
                    and isinstance(node.left.value, str)
                    and any(s in node.left.value.lower() for s in CLINICAL_STEMS)):
                raw.append((node.lineno, "disease-keyword-router", f"{node.left.value!r} in <text>"))
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("startswith", "endswith", "find", "count", "index")):
            for arg in node.args:
                if (isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                        and any(s in arg.value.lower() for s in CLINICAL_STEMS)):
                    raw.append((node.lineno, "disease-keyword-router", f".{node.func.attr}({arg.value!r})"))
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and isinstance(node.value, ast.Dict):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            named = [_name_of(t) for t in targets if _measure(_name_of(t))]
            if named and sum(_number(v) not in (None, 0) for v in node.value.values) >= 2:
                raw.append((node.lineno, "numeric-threshold", f"measure map {named[0]!r}"))
        for name, value in _bindings(node):
            value = _field_default(value)
            if name and value is not None and _phrase(_tokens(name), DOSE_PHRASES) and _number(value) not in (None, 0):
                raw.append((getattr(node, "lineno", None) or value.lineno, "dose-default", f"{name} = {_number(value)}"))
    for line, text in _string_constants(tree):
        raw.extend((line, klass, detail) for klass, detail in _text_findings(text))
    for line, items in _collections(tree):
        joined = " | ".join(items)
        for label, vocabulary, klass in (("emergency keyword", EMERGENCY, "emergency-text"),
                                         ("drug", DRUGS, "disease-keyword-router"),
                                         ("disease-keyed", DISEASES, "disease-keyword-router")):
            found = _hits(joined, vocabulary)
            if len(found) >= 3:
                raw.append((line, klass, f"{label} collection {sorted(found)}"))
    return sorted({Finding(rel, line, _symbol_at(spans, line), klass, detail) for line, klass, detail in raw})


def data_findings(rel: str, text: str) -> list:
    """JSON / text runtime data (configs, prompt files): the same classes, keyed by the top-level JSON key."""
    if not rel.endswith(".json"):
        return sorted({Finding(rel, 0, "<text>", k, d) for k, d in _text_findings(text)})
    out = set()

    def numeric(value):
        return isinstance(value, (int, float)) and not isinstance(value, bool) and value != 0

    def walk(node, top, path):
        if isinstance(node, dict):
            for key, value in node.items():
                here = top or key
                where = ".".join(path + [str(key)])
                if _measure(key) and numeric(value) and set(_tokens(key)) & THRESHOLD_KEY_TOKENS:
                    out.add(Finding(rel, 0, here, "numeric-threshold", f"{where} = {value}"))
                if _phrase(_tokens(key), DOSE_PHRASES) and numeric(value):
                    out.add(Finding(rel, 0, here, "dose-default", f"{where} = {value}"))
                walk(value, here, path + [str(key)])
        elif isinstance(node, list):
            for item in node:
                walk(item, top, path)
        elif isinstance(node, str):
            for klass, detail in _text_findings(node):
                out.add(Finding(rel, 0, top or "<root>", klass, detail))

    walk(json.loads(text), None, [])
    return sorted(out)


def classified_findings(files: Iterable) -> list:
    findings = []
    for rel, path in files:
        text = path.read_text(encoding="utf-8")
        if rel.endswith(".py"):
            try:
                findings.extend(python_findings(rel, text))
            except SyntaxError:
                continue
        else:
            findings.extend(data_findings(rel, text))
    return findings


def grouped(findings: Iterable) -> dict:
    """Inventory identity is (file, symbol, class) with a count: it survives unrelated line shifts."""
    groups = {}
    for f in findings:
        g = groups.setdefault((f.file, f.symbol, f.klass), {"count": 0, "lines": set(), "details": []})
        g["count"] += 1
        g["lines"].add(f.line)
        g["details"].append(f.detail)
    return groups


INVENTORY_FIELDS = ("file", "symbol", "class", "count", "lines", "reachability", "evidence", "owner_decision")
REACHABILITY = ("WEB", "web-API-no-UI-caller", "scheduler", "mobile", "dead", "library", "startup-seed",
                "fixture-mode", "admin-script")


def ratchet_violations(groups: dict, inventory: list) -> list:
    """A hit outside the inventory, a count that grew, or an entry that no longer matches its count: each fails.

    The inventory may only shrink, and a shrink must be recorded (a stale entry fails until it is removed or lowered),
    so the file always states exactly what remains for an owner decision.
    """
    problems = []
    keyed = {}
    for entry in inventory:
        label = f"{entry.get('file')}::{entry.get('symbol')}"
        missing = [f for f in INVENTORY_FIELDS if entry.get(f) in (None, "", [])]
        if missing:
            problems.append(f"inventory entry {label} lacks {missing}")
        if entry.get("class") not in NEW_RULE_CLASSES:
            problems.append(f"inventory entry {label} has unknown class {entry.get('class')!r}")
        if str(entry.get("reachability", "")).split(" ")[0] not in REACHABILITY:
            problems.append(f"inventory entry {label} has unclassified reachability")
        keyed[(entry.get("file"), entry.get("symbol"), entry.get("class"))] = entry
    for key, group in sorted(groups.items()):
        entry = keyed.get(key)
        sample = group["details"][0]
        if entry is None:
            problems.append(f"NEW {key[2]} at {key[0]}:{min(group['lines'])} ({key[1]}): {sample}")
        elif group["count"] > entry["count"]:
            problems.append(f"GREW {key[2]} at {key[0]} ({key[1]}): {group['count']} > inventoried {entry['count']}")
        elif group["count"] < entry["count"]:
            problems.append(f"SHRANK {key[2]} at {key[0]} ({key[1]}): lower the inventoried count to {group['count']}")
    for key in sorted(set(keyed) - set(groups)):
        problems.append(f"GONE {key[2]} at {key[0]} ({key[1]}): remove it from the inventory")
    return problems


ENGINE_INVENTORY = Path(__file__).with_name("engine_clinical_rule_inventory.json")


def engine_rule_class_groups() -> dict:
    host_only = _host_only_lines()
    findings = [f for f in classified_findings(_runtime_files()) if (f.file, f.line) not in host_only]
    return grouped(findings)


def test_engine_runtime_rule_classes_only_shrink():
    inventory = json.loads(ENGINE_INVENTORY.read_text(encoding="utf-8"))["entries"]
    problems = ratchet_violations(engine_rule_class_groups(), inventory)
    assert problems == [], "engine runtime clinical-rule inventory:\n" + "\n".join(problems)


SYNTHETIC_NEW_HITS = {
    "numeric-threshold": [
        'CRITICAL = {"creatinine": {"high": 4.0, "unit": "mg/dL"}}\n',
        "def f(p):\n    return p.pain_score >= 7\n",
        'def f(level):\n    fatigue_map = {"low": 2, "medium": 5, "high": 8}\n    return fatigue_map[level]\n',
        "def f(weeks_post_op):\n    return weeks_post_op < 4\n",
        "def f(completion_rate):\n    return completion_rate < 40\n",
        'MCID = {"mcid": 4}\n',
        'NOTE = "stop if SBP above 180"\n',
    ],
    "disease-keyword-router": [
        'def f(text):\n    return "anticoagul" in text.lower()\n',
        'def f(name):\n    return name.startswith("warfarin")\n',
        'ROUTES = {"stroke": "neuro", "copd": "pulm", "heart failure": "cardio"}\n',
    ],
    "emergency-text": [
        'BODY = "If it feels serious, call 103."\n',
        'BODY = "Если он серьёзный — '
        'звоните 103."\n',
        'BODY = "Agar jiddiy boʻlsa, 103 ga qoʻngʻiroq qiling."\n',
        'BODY = "For chest pain or fainting, seek help."\n',
        'NUMBERS = ({"label": "x", "number": "103"},)\n',
    ],
    "dose-default": [
        "def prescribe(sets=3, reps=10):\n    return sets, reps\n",
        'DEFAULT = {"sets": 3, "reps": 10}\n',
        "class Item:\n    hold_seconds: int = 30\n",
    ],
}
NON_CLINICAL_LOOKALIKES = [
    'RULES = {"adherence_nudge": {"tier": 2, "dedup_minutes": 60}}\n',
    'POINTS = {"pain_improved": 50}\n',
    "def f(entry):\n    return entry.cache_age_seconds > 300\n",
    'ROW = {"stop_if_pain_exceeds": row[7], "adherence_pct": round(x, 4)}\n',
    'DOSE = {"dose_modifier": 1.0}\n',
    'TITLE = "UzCure is not an emergency service"\n',
]


@pytest.mark.parametrize("klass", NEW_RULE_CLASSES)
def test_every_rule_class_turns_a_synthetic_new_hit_red(klass):
    for sample in SYNTHETIC_NEW_HITS[klass]:
        found = [f for f in python_findings("app/synthetic.py", sample) if f.klass == klass]
        assert found, f"{klass} not detected in {sample!r}"
        assert ratchet_violations(grouped(found), [])[0].startswith(f"NEW {klass}"), sample


def test_non_clinical_lookalikes_stay_green():
    for sample in NON_CLINICAL_LOOKALIKES:
        assert python_findings("app/synthetic.py", sample) == [], sample


def test_json_runtime_data_is_read_for_dose_and_limits():
    found = data_findings("app/config/x.json", '{"envelopes": {"strength": {"sets_max": 4, "rpe_max": 15}}}')
    assert {f.klass for f in found} == {"dose-default", "numeric-threshold"}


def test_the_ratchet_refuses_growth_and_stale_entries():
    findings = python_findings("app/synthetic.py", "def prescribe(sets=3, reps=10):\n    return 1\n")
    entry = {"file": "app/synthetic.py", "symbol": "prescribe", "class": "dose-default", "count": 2, "lines": [1],
             "reachability": "dead", "evidence": "synthetic", "owner_decision": "synthetic"}
    assert ratchet_violations(grouped(findings), [entry]) == []
    assert ratchet_violations(grouped(findings), [dict(entry, count=1)])[0].startswith("GREW")
    assert ratchet_violations(grouped(findings), [dict(entry, count=3)])[0].startswith("SHRANK")
    assert ratchet_violations({}, [entry])[0].startswith("GONE")
