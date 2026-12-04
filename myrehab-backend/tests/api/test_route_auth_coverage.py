"""Route authentication-coverage gate.

Every API route must enforce authentication via a dependency (so an unauthenticated
request is rejected) UNLESS it is in the reviewed public allowlist. This freezes the
public surface: a new route added without an auth dependency, and not deliberately
allowlisted, fails CI -- preventing an accidentally-exposed endpoint on a clinical
platform.

Auth is detected by recursing each route's FULL dependency tree for any identity /
role / tenant dependency (get_current_user, the *_checker functions, etc.). Recursing
matters: an endpoint may depend on a small closure (e.g. an admin check) that itself
Depends(get_current_user) -- a shallow scan would miss it. The presence of such a
dependency is a reliable proxy for enforcement, verified by black-box probes against
the running app (GET /api/patients/{id} -> 401, GET /api/admin/users -> 401, while
GET /health/live -> 200). One route is secured by a non-dependency mechanism (the
X-Cron-Secret header on /cron/daily-tasks) and is allowlisted with a note.
"""

# Identity / role / tenant dependencies. A route whose dependency tree contains ANY of
# these requires an authenticated principal, so an unauthenticated request is rejected.
_AUTH_DEPS = frozenset(
    {
        "get_current_user",
        "_require_internal_probe",  # constant-time internal secret dependency; HTTP denial tested
        "get_current_clinic_id",
        "verified_doctor_checker",
        "admin_checker",
        "role_checker",
        "patient_checker",
        "clinic_admin_checker",
        "roles_checker",
        "doctor_checker",
        "require_patient_access",
        "caregiver_only_checker",
        "require_patient",
        # Protected plan-media playback handles (engine media_routes.py): the handle
        # selects; the SAME live session cookie authenticates through the shared
        # authenticate_session_in_clinic. HTTP denial (no cookie 401, foreign
        # session/handle 404) is tested in the engine playback-handle suites.
        "playback_session_user",
    }
)

# Routes that legitimately have NO dependency-based auth -- public by design or secured
# by another mechanism. Entries are (methods_tuple, path). Keep minimal and reviewed:
# adding an entry is a deliberate decision to expose a route without an auth dependency.
_PUBLIC_ALLOWLIST = frozenset(
    {
        # --- auth flow (must be reachable unauthenticated) ---
        (("POST",), "/login"),
        # Reviewer workspace bootstrap. Disabled by default and resolves only
        # deployment-allowlisted accounts into short-lived, non-refreshable,
        # server-enforced read-only sessions; covered by test_auth_login.py.
        (("POST",), "/workspace-access"),
        (("POST",), "/register"),
        (("POST",), "/register/verify"),
        (("POST",), "/refresh"),
        (("POST",), "/otp/resend"),
        (("POST",), "/password/forgot"),
        (("POST",), "/password/verify"),
        (("POST",), "/password/reset"),
        (("POST",), "/setup-password"),
        (("POST",), "/accept"),  # invite acceptance (token supplied in body)
        (("GET",), "/validate/{token}"),  # invite / email token validation
        # --- PWA kill switch (reviewed 2026-07-21) ---
        # Deliberately unauthenticated: the switch must work for a client that
        # cannot authenticate (expired session, wedged service worker, offline
        # boot). Returns ONLY booleans + two schema integers -- no PHI, and no
        # version/commit/infrastructure detail, so it does not reopen L-01.
        # Payload shape is pinned by tests/api/test_public_client_config.py.
        (("GET",), "/client-config"),
        # --- landing catalogue (reviewed 2026-07-26) ---
        # Deliberately public so the signed-out web landing can render. Returns
        # only aggregate exercise/video counts and the product-owned plan
        # catalogue; its schema has an explicit sensitive-field regression test.
        (("GET",), "/landing-data"),
        # --- specialty vocabulary (reviewed 2026-09-17, ADD-SPEC-001/008) ---
        # GET /eb-feed/specialties was made public in 7748dbd9 so every screen that
        # shows a doctor's specialty (patient care team, caregiver, public doctor
        # profile) reads one set of titles. Keys and four-language titles only: no
        # PHI, no per-user data; payload pinned by test_specialty_vocabulary_endpoints.
        (("GET",), "/specialties"),
        # --- health + API docs ---
        (("GET",), "/health/live"),
        (("GET",), "/health/ready"),
        (("GET",), "/docs"),
        (("GET",), "/docs/oauth2-redirect"),
        # --- public content / non-sensitive reference data ---
        (("GET",), "/public"),
        (("GET",), "/public/{slug}"),
        (("GET",), "/metadata"),  # FHIR capability statement (public by FHIR spec)
        (("GET",), "/checklists"),  # baseline-assessment checklist templates
        (("GET",), "/common"),  # common certification reference list
        (("GET",), "/roles"),  # MDT role reference list
        # --- secured by a non-dependency mechanism ---
        (("GET",), "/cron/daily-tasks"),  # X-Cron-Secret header, hmac-compared to CRON_SECRET
        # Same mechanism, reviewed 2026-08-05: runs the doctor journal-feed
        # ingestion on demand instead of waiting for the weekly Saturday job.
        # It spends LLM tokens and calls NCBI, so reachability is the security
        # property — the guard is hmac-compared and has its own tests in
        # tests/api/test_cron_journal_feed_trigger.py, including a mutation
        # check that removing it turns those tests red. Returns no PHI: only
        # ingest counts and the PubMed query that was issued.
        (("POST",), "/cron/doctor-journal-feed"),
        # Same mechanism, reviewed 2026-08-05: back-fills uz/ru translations
        # onto clinical cases created before v1054 added the columns. Spends
        # LLM tokens per case, so the guard is the security property. Returns
        # case ids, titles and whether each translation was accepted — no PHI.
        (("POST",), "/cron/backfill-clinical-case-translations"),
        # Same mechanism, reviewed 2026-08-06: generates clinical cases on
        # demand so a change to the exam-item format can be proven against
        # production instead of waiting up to seven days for the weekly cron.
        # Each item is an LLM call, so reachability is the security property.
        # Returns counts per specialty — no PHI.
        (("POST",), "/cron/generate-clinical-cases"),
        # Same mechanism, reviewed 2026-08-07: rewrites journal-feed briefings
        # that were written by the old prompt, which framed every article as
        # rehabilitation regardless of the doctor's specialty. Needed because
        # ingestion dedupes by PMID, so the corrected prompt never reaches rows
        # already in the table — a re-run reported `pmids_returned: 10,
        # ingested: 0`. One LLM call per row, so reachability is the security
        # property, and `limit` is capped at 50. Returns feed ids, specialties
        # and per-row outcomes — no PHI, and no patient data is involved: a
        # journal feed row is a published article, not a record about a person.
        (("POST",), "/cron/backfill-journal-briefings"),
    }
)

# If route introspection breaks (e.g. a routing-layer change makes the recursion miss
# sub-routers) the discovered set collapses; this guard fails the test loudly instead of
# passing vacuously.
_MIN_ROUTES = 500


def _discover_routes():
    """Return ``[(path, methods_tuple, recursive_dep_names)]`` for every API route.

    Recurses the app's included-router wrappers via ``original_router`` and walks each
    route's full (nested) dependency tree, so auth provided by a wrapper dependency is
    detected.
    """
    import os

    os.environ.setdefault("DISABLE_RATE_LIMIT", "1")
    os.environ.setdefault("RATE_LIMIT_ENABLED", "false")
    from fastapi.routing import APIRoute

    from app.main import app

    def dep_names(dependant) -> set[str]:
        names: set[str] = set()
        for sub in dependant.dependencies:
            call = getattr(sub, "call", None)
            if call is not None:
                names.add(getattr(call, "__name__", ""))
            names |= dep_names(sub)
        return names

    seen: set[tuple[str, tuple[str, ...]]] = set()
    out: list[tuple[str, tuple[str, ...], frozenset[str]]] = []

    def walk(routes, prefix: str = "") -> None:
        for r in routes:
            if isinstance(r, APIRoute):
                methods = tuple(sorted(m for m in r.methods if m != "HEAD"))
                key = (prefix + r.path, methods)
                if key not in seen:
                    seen.add(key)
                    out.append((key[0], methods, frozenset(dep_names(r.dependant))))
            else:
                orig = getattr(r, "original_router", None)
                if orig is not None and hasattr(orig, "routes"):
                    walk(orig.routes, prefix + getattr(orig, "prefix", ""))

    walk(app.routes)
    return out


def test_route_introspection_is_not_broken():
    routes = _discover_routes()
    assert len(routes) >= _MIN_ROUTES, (
        f"Route introspection found only {len(routes)} routes (< {_MIN_ROUTES}). The "
        "routing layer likely changed and the recursion no longer reaches every "
        "sub-router; fix _discover_routes before trusting the auth-coverage assertion."
    )


def test_every_route_is_authenticated_or_explicitly_public():
    routes = _discover_routes()
    # Same tuple shape as _PUBLIC_ALLOWLIST: (methods_tuple, path).
    unauthenticated = {
        (methods, path) for (path, methods, deps) in routes if not (deps & _AUTH_DEPS)
    }

    exposed = unauthenticated - _PUBLIC_ALLOWLIST
    assert not exposed, (
        "These routes have NO authentication dependency and are not in the reviewed "
        "public allowlist -- they may be accidentally exposed. Add an auth dependency, "
        "or allowlist them deliberately in _PUBLIC_ALLOWLIST:\n"
        + "\n".join(f"  {'/'.join(m)} {p}" for m, p in sorted(exposed))
    )

    stale = _PUBLIC_ALLOWLIST - unauthenticated
    assert not stale, (
        "These allowlist entries no longer match an unauthenticated route (the route "
        "gained auth, was removed, or changed path/method). Remove them so the allowlist "
        "stays an exact, honest mirror of the public surface:\n"
        + "\n".join(f"  {'/'.join(m)} {p}" for m, p in sorted(stale))
    )
