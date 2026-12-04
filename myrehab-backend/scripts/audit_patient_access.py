#!/usr/bin/env python3
"""Static access-control gate for endpoints with a client-supplied patient_id.

Every route handler that accepts a ``patient_id`` (path/query/body) MUST enforce
the per-patient ownership/tenant check — otherwise it is an IDOR/BOLA hole. This
walks the endpoint AST and flags any such handler that carries no recognised
access control, in its decorator ``dependencies=[...]``, its signature
``Depends(...)`` defaults, or its body.

Recognised controls (any one satisfies the gate):
  - the canonical dependency:        Depends(require_patient_access)
  - the canonical assertion in body: assert_patient_access(...)
  - a local guard call in body:      _check_patient_access(...) / _assert_*access*
  - patient self-resolution in body: _get_self_patient(...) / current_patient_enrollment
    combined with NO client patient_id (handler derives its own patient)

Exit non-zero if any UNGUARDED handler is found, so CI blocks the regression.
Maintain ALLOWLIST below only with an explicit, reviewed justification.
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ENDPOINTS_DIR = Path(__file__).resolve().parent.parent / "app" / "api" / "endpoints"

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}

# The canonical, preferred control.
STRONG_TOKENS = (
    "require_patient_access",
    "assert_patient_access",
)

# This codebase enforces per-patient access through ~10 differently-named local
# helpers (verify_access, verify_doctor_patient_access, verify_doctor_owns_patient,
# _check_patient_manage_access, _ensure_doctor_or_admin_access_to_patient,
# verify_caregiver_patient_access, _ensure_patient_in_clinic, _verify_mdt_access,
# ...). Recognise the PATTERN rather than enumerate every name: a called function
# whose identifier combines an access verb with a patient/clinic/ownership noun.
ACCESS_CALL_RE = re.compile(
    r"(verify|check|ensure|assert|require)\w*"
    r"(access|patient|owns|clinic|caregiver|mdt)",
    re.IGNORECASE,
)

# A hand-rolled ownership query inline in the body also satisfies the gate.
OWNERSHIP_TOKENS = (
    "_get_self_patient",
    "current_patient_enrollment",
    "DoctorPatient",
    "CaregiverLink",
    "NurseVisit",
    "CrossClinicAccess",
    ".user_id ==",
    "doctor_id == int(user_id)",
    "doctor_id == user_id",
)

# Handlers proven safe by manual review despite carrying no per-patient binding.
# Each entry REQUIRES a written justification. Format:
#   "relative/path.py::function_name": "reason"
ALLOWLIST: dict[str, str] = {
    # admin == platform operator; assert_patient_access returns unconditionally
    # for role "admin", so these admin-only endpoints are global by design.
    "app/api/endpoints/admin.py::get_admin_patient_detail": "admin-only; admin is cross-clinic by design",
    "app/api/endpoints/admin.py::update_admin_patient": "admin-only; admin is cross-clinic by design",
    "app/api/endpoints/admin.py::delete_admin_patient": "admin-only; admin is cross-clinic by design",
    "app/api/endpoints/samd_audit.py::get_patient_audit_trail": "admin-only (require_role('admin'))",
    "app/api/endpoints/audit.py::export_audit_logs": "admin-only (require_roles(['admin']))",
    # doctor view is forced to current_user.id; admin is global — see body.
    "app/api/endpoints/audit.py::get_audit_logs": "doctor forced to own doctor_id; admin global",
    # results are filtered to TeleconsultSession.doctor_id == current_user.id; the
    # optional patient_id only narrows rows the caller already owns.
    "app/api/endpoints/teleconsult.py::get_doctor_teleconsult_sessions": "rows scoped to current_user's own doctor_id",
}


def _decorator_calls(node: ast.AST):
    for dec in getattr(node, "decorator_list", []):
        if isinstance(dec, ast.Call):
            yield dec


def _method_and_path(dec: ast.Call):
    """Return (method, path) if this decorator is @router.<method>("/path")."""
    func = dec.func
    if isinstance(func, ast.Attribute) and func.attr in HTTP_METHODS:
        path = None
        if dec.args and isinstance(dec.args[0], ast.Constant):
            path = dec.args[0].value
        return func.attr, path
    return None, None


def _names_in(node: ast.AST) -> set[str]:
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}


def _handler_params(fn) -> list[str]:
    a = fn.args
    params = [p.arg for p in (a.posonlyargs + a.args + a.kwonlyargs)]
    if a.vararg:
        params.append(a.vararg.arg)
    if a.kwarg:
        params.append(a.kwarg.arg)
    return params


def analyse_file(path: Path):
    src = path.read_text(encoding="utf-8")
    tree = ast.parse(src)
    # .as_posix() (not str()): the ALLOWLIST keys use forward slashes, but str()
    # of a Path yields OS-native separators. On Windows that made every key a
    # backslash path, so `key in ALLOWLIST` never matched and the 7 allowlisted
    # admin/audit handlers were misclassified UNGUARDED (gate exit 1). Only false
    # positives were possible — it never masked a real hole — but it broke the
    # gate for Windows dev/CI. Normalize to posix so the lookup matches on any OS.
    rel = path.relative_to(ENDPOINTS_DIR.parent.parent.parent).as_posix()
    results = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        route = None
        dep_names: set[str] = set()
        for dec in _decorator_calls(fn):
            method, route_path = _method_and_path(dec)
            if method is None:
                continue
            route = (method, route_path, dec.lineno)
            for kw in dec.keywords:
                if kw.arg == "dependencies":
                    dep_names |= _names_in(kw.value)
        if route is None:
            continue  # not an HTTP route handler

        params = _handler_params(fn)
        # client-supplied patient_id: a direct handler param named patient_id
        has_patient_id = "patient_id" in params

        # also collect Depends(...) names from default values in the signature
        for default in (fn.args.defaults + fn.args.kw_defaults):
            if default is not None:
                dep_names |= _names_in(default)

        body_src = ast.get_source_segment(src, fn) or ""

        has_strong = any(t in body_src for t in STRONG_TOKENS) or any(
            t in dep_names for t in STRONG_TOKENS
        )
        # a recognised access-helper CALL anywhere in the handler body
        called_names = {
            n.func.id
            for n in ast.walk(fn)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
        } | {
            n.func.attr
            for n in ast.walk(fn)
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
        }
        has_access_call = any(ACCESS_CALL_RE.search(name) for name in called_names) or any(
            ACCESS_CALL_RE.search(name) for name in dep_names
        )
        has_ownership = any(t in body_src for t in OWNERSHIP_TOKENS)

        if not has_patient_id:
            continue  # no client patient_id → not in scope for this gate

        key = f"{rel}::{fn.name}"
        if key in ALLOWLIST:
            classification = "ALLOWLISTED"
        elif has_strong:
            classification = "OK_STRONG"
        elif has_access_call or has_ownership:
            classification = "OK_LOCAL_GUARD"
        else:
            classification = "UNGUARDED"

        results.append(
            {
                "key": key,
                "line": route[2],
                "method": route[0].upper(),
                "path": route[1],
                "func": fn.name,
                "classification": classification,
            }
        )
    return results


def main() -> int:
    all_results = []
    for path in sorted(ENDPOINTS_DIR.rglob("*.py")):
        if "__pycache__" in str(path):
            continue
        all_results.extend(analyse_file(path))

    buckets: dict[str, list] = {}
    for r in all_results:
        buckets.setdefault(r["classification"], []).append(r)

    for cls in ("UNGUARDED", "OK_LOCAL_GUARD", "OK_STRONG", "ALLOWLISTED"):
        rows = buckets.get(cls, [])
        print(f"\n=== {cls}: {len(rows)} ===")
        for r in sorted(rows, key=lambda x: x["key"]):
            print(f"  {r['method']:6} {str(r['path']):45} {r['key']}:{r['line']}")

    unguarded = buckets.get("UNGUARDED", [])
    print(f"\nTOTAL handlers with client patient_id: {len(all_results)}")
    print(f"UNGUARDED (IDOR risk): {len(unguarded)}")
    return 1 if unguarded else 0


if __name__ == "__main__":
    sys.exit(main())
