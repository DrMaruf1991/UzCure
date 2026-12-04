"""CI guard (class-killer for the v1010 MyHub/education path bug):
every absolute API path the frontend's call layer hits MUST resolve to a real
backend route.

The original defect: clinicalApi.js called `/clinical-cases`, `/cme/events`,
`/cme/fellowships`, `/education`, `/education/{id}/read` (i.e. `/api/...`), but
the backend mounts those under `/api/doctor/education/...` and
`/api/patient/education/...`. Each 404'd; the doctor MyHub + patient Health
panels rendered silently empty. No test compared the two surfaces, so it shipped
green. This test compares them: a frontend path with no backend route fails CI.

Source of truth = `app.openapi()["paths"]` (the canonical registered-path set).
Param names are normalized to a wildcard because the frontend interpolates
values (`${encodeURIComponent(id)}`) and cannot know the backend's param name.

UPDATED 2026-09-16. This test had skipped since the frontend was rewritten:
it looked for a flat `frontend/src/js/*Api.js` directory calling `apiRequest`,
and the frontend is now Next + TypeScript under `apps/web/src` calling
`apiFetch`. Nothing failed -- it simply stopped running, so the very class of
bug it was written to catch went unguarded through the rewrite. It now walks
the source tree for .js/.ts/.tsx and recognises all three helpers.

A call whose FINAL segment is interpolated (`/alerts/${id}/${action}`) cannot
be resolved statically. Those are not skipped: the prefix up to the unknown
segment must still match a real backend route, so a wrong prefix still fails.
"""

import os
import re

import pytest
from app.main import app

_TEST_DIR = os.path.dirname(__file__)
_REPO = os.path.abspath(os.path.join(_TEST_DIR, "..", "..", ".."))
_JS_DIR = None

for _candidate in (
    os.getenv("MYREHAB_FRONTEND_JS_DIR", ""),
    os.path.join(_REPO, "frontend", "src", "js"),
    os.path.join(os.path.dirname(_REPO), "frontend", "src", "js"),
    # _REPO is the directory CONTAINING the checkout, not the checkout itself
    # (tests/api/../../..), so a sibling repo sits directly under it.
    os.path.join(_REPO, "myrehab-frontend", "apps", "web", "src"),
):
    if _candidate and os.path.isdir(_candidate):
        _JS_DIR = _candidate
        break

if _JS_DIR is None:
    _skip_msg = (
        "frontend source dir not available; set MYREHAB_FRONTEND_JS_DIR "
        "when running this backend contract test in a split repo"
    )
    pytestmark = pytest.mark.skip(reason=_skip_msg)

# apiRequest/buildApiUrl prepend VITE_API_BASE_URL, configured as https://host/api
_API_BASE = "/api"

# Grab the first string/template-literal argument (starting with '/') passed to
# apiRequest(...) or buildApiUrl(...). The backreference \1 closes on the SAME
# delimiter that opened, so a template literal like `/x${qs ? '?' : ''}` is
# captured whole (the inner quotes do not terminate the match).
_CALL_RE = re.compile(r"""(?:apiRequest|buildApiUrl|apiFetch)\(\s*(['"`])(/.*?)\1""")

_SRC_SUFFIXES = ("Api.js", ".ts", ".tsx")


def _iter_sources():
    """Every frontend source file that could hold a call, path-sorted.

    The old flat `os.listdir` for `*Api.js` matched nothing once the call
    layer moved into a nested TypeScript tree.
    """
    for root, dirs, files in os.walk(_JS_DIR):
        dirs[:] = [d for d in dirs if d not in {"node_modules", ".next", "out", "dist"}]
        for fn in sorted(files):
            if fn.endswith(_SRC_SUFFIXES):
                yield os.path.join(root, fn)


def _skeleton(path: str) -> str:
    # A `${...}` glued to a path segment (NOT preceded by '/') is a query/suffix
    # builder, e.g. `/cases${q}`, `/x${qs ? '?'+qs : ''}`, `/y${suffix}` where the
    # JS var resolves to '' or '?a=b'. Drop it and everything after it.
    m = re.search(r"(?<!/)\$\{", path)
    if m:
        path = path[: m.start()]
    # Segment-boundary `${...}` become params FIRST. A ternary inside one
    # (`${kind === "accept" ? "accept" : "reject"}`) contains a '?', and
    # stripping the query string before this line truncated the path there --
    # reporting a route that exists (POST /invitations/{id}/accept and /reject,
    # doctor_clinic_requests.py:303 and :364) as missing. A guard that fails for
    # the wrong reason teaches people to ignore it.
    path = re.sub(r"\$\{[^}]*\}", "{*}", path)
    # strip any remaining literal query string, now that no '?' can be hiding
    # inside an interpolation
    path = path.split("?", 1)[0]
    path = re.sub(r"\{[^}]*\}", "{*}", path)
    return path.rstrip("/") or "/"


def _backend_skeletons():
    skel = {}
    for p in app.openapi().get("paths", {}):
        skel.setdefault(_skeleton(p), p)
    return skel


def _backend_methods():
    """skeleton -> set of UPPERCASE HTTP methods the backend serves for it."""
    methods: dict[str, set] = {}
    for p, ops in app.openapi().get("paths", {}).items():
        methods.setdefault(_skeleton(p), set()).update(m.upper() for m in ops)
    return methods


# Capture the path arg AND the method from `apiRequest('/x', { method: 'POST' })`.
# Method sits in the options object right after the path; default is GET
# (api.js: `const method = (options.method || 'GET').toUpperCase()`).
_METHOD_RE = re.compile(r"method\s*:\s*['\"]([A-Za-z]+)['\"]")

# A helper may build the options object instead of inlining it, e.g.
#   apiRequest('/clinic/patients/${id}/assign', clinicMutationOptions('POST', body))
# where `clinicMutationOptions(method, body)` returns `{ method, body }`.
# The literal-only regex above cannot see through that call, so the method was
# silently defaulted to GET and the route reported as a mismatch even though the
# request goes out as POST. Recognise the leading string argument of any
# *Options(...) helper as the method.
_HELPER_METHOD_RE = re.compile(r"\b\w*Options\(\s*['\"]([A-Za-z]+)['\"]")


def _frontend_method_calls():
    """(skeleton, method, raw, file) for every apiRequest(...) call.

    Only apiRequest carries a method; buildApiUrl just builds a URL (EventSource/
    manual fetch) and is left to the path-only test. Method is read from the
    options-object window immediately after the path arg; absent → GET.
    """
    call_re = re.compile(r"(?:apiRequest|apiFetch)\(\s*(['\"`])(/.*?)\1(.*?)\)", re.DOTALL)
    out = []
    for path in _iter_sources():
        text = open(path, encoding="utf-8", errors="replace").read()
        fn = os.path.relpath(path, _JS_DIR)
        for _delim, raw, tail in call_re.findall(text):
            # Inline `{ method: 'POST' }` first; then a helper that takes the
            # method as its leading string arg. Only fall back to GET when
            # neither is present -- api.js does the same
            # (`(options.method || 'GET').toUpperCase()`).
            m = _METHOD_RE.search(tail) or _HELPER_METHOD_RE.search(tail)
            method = m.group(1).upper() if m else "GET"
            full = _API_BASE + raw if not raw.startswith(_API_BASE) else raw
            out.append((_skeleton(full), method, raw, fn))
    return out


def _frontend_calls():
    calls = []  # (skeleton, raw, file)
    for path in _iter_sources():
        text = open(path, encoding="utf-8", errors="replace").read()
        rel = os.path.relpath(path, _JS_DIR)
        for _delim, raw in _CALL_RE.findall(text):
            full = _API_BASE + raw if not raw.startswith(_API_BASE) else raw
            calls.append((_skeleton(full), raw, rel))
    return calls


def _resolves(skel: str, backend) -> bool:
    """True when the backend serves this path, or -- for a call whose final
    segment the frontend computes at run time -- serves anything beneath the
    known prefix. The prefix still has to be real, so a wrong one fails."""
    if skel in backend:
        return True
    if not skel.endswith("/{*}"):
        return False
    prefix = skel[: -len("{*}")]
    return any(b.startswith(prefix) for b in backend)


def _methods_for(skel: str, methods) -> set:
    """Methods the backend serves for this call.

    A trailing `{*}` that came from `${action}` is ONE of several sibling
    routes, not a path parameter: `/patient-medications/${id}/${action}` is
    `/skip` and `/take` (both POST), while the skeleton alone collides with
    `/{patient_id}/{med_id}` (PUT). Comparing against that one arbitrary
    sibling reported a 405 that cannot happen. Take the union under the
    prefix instead -- a method served by NO sibling still fails.
    """
    if skel in methods and not skel.endswith("/{*}"):
        return methods[skel]
    if skel.endswith("/{*}"):
        prefix = skel[: -len("{*}")]
        union = set()
        for backend_skel, backend_methods in methods.items():
            if backend_skel.startswith(prefix):
                union |= backend_methods
        if union:
            return union
    return methods.get(skel, set())


def test_every_frontend_api_path_has_a_backend_route():
    backend = _backend_skeletons()
    assert len(backend) > 100, f"route table looks under-populated ({len(backend)})"
    calls = _frontend_calls()
    assert calls, f"no frontend API calls found under {_JS_DIR} — the matcher has gone stale again"
    missing = []
    for skel, raw, fn in calls:
        if not _resolves(skel, backend):
            missing.append(f"{fn}: frontend calls {raw!r} -> {skel} (no backend route)")
    assert not missing, (
        "frontend calls API paths the backend does not serve "
        "(fix the path in the frontend call, or add the route):\n  "
        + "\n  ".join(sorted(set(missing)))
    )


def test_every_frontend_api_call_uses_a_method_the_backend_serves():
    """Method-aware guard (closes the path-only gap): a frontend apiRequest whose
    PATH resolves but whose HTTP METHOD the backend does not serve for that path
    is a silent 405 in production. Path-unresolved calls are left to the test
    above (not double-reported here)."""
    methods = _backend_methods()
    mismatches = []
    for skel, method, raw, fn in _frontend_method_calls():
        served = _methods_for(skel, methods)
        if not served:
            continue  # path drift — reported by the path-only test
        if method not in served:
            mismatches.append(
                f"{fn}: frontend {raw!r} uses {method} but backend serves "
                f"{sorted(served)} for {skel}"
            )
    assert not mismatches, (
        "frontend calls a resolved path with an HTTP method the backend does not "
        "serve (405 in prod — fix the method in the frontend call, or add the "
        "route method):\n  " + "\n  ".join(sorted(set(mismatches)))
    )
