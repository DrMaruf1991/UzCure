"""A handler must not return a dict its own response_model rejects.

FastAPI validates the response AFTER the handler ran. A handler that commits and
then returns a literal dict missing a required field of its response_model
persists the write and answers 500 (ResponseValidationError). The client is told
the action failed, and a retry hits the "already done" branch.

Reproduced 2026-09-17 (request backend-o3-caregiver-accept-500-and-observation-
author): POST /api/caregivers/accept committed the acceptance and returned
{"message", "patient_id"} against CaregiverActionResponse, which requires
`status` — 500 INTERNAL_ERROR while the caregiver already had access.

This guard reads every mounted route with a Pydantic response_model and checks
each `return {...}` literal in its handler supplies every required field. It
cannot see dicts built elsewhere; it closes the literal-return class, which is
how all three caregiver handlers broke.
"""

from __future__ import annotations

import ast
import inspect
import textwrap

from fastapi.routing import APIRoute
from pydantic import BaseModel


def _all_api_routes():
    """Every APIRoute of every APIRouter the application imports.

    Collected from the routers themselves rather than `app.routes`, which the
    test harness does not expose in full."""
    import gc

    from fastapi import APIRouter

    import app.main  # noqa: F401 - imports every mounted router

    for obj in gc.get_objects():
        if isinstance(obj, APIRouter):
            yield from obj.routes


def _violations():
    found = []
    seen = set()
    for route in _all_api_routes():
        if not isinstance(route, APIRoute):
            continue
        model = route.response_model
        if not (isinstance(model, type) and issubclass(model, BaseModel)):
            continue
        handler = route.endpoint
        key = (handler.__module__, handler.__qualname__)
        if key in seen:
            continue
        seen.add(key)
        try:
            tree = ast.parse(textwrap.dedent(inspect.getsource(handler)))
        except (OSError, TypeError, SyntaxError):
            continue
        required = {name for name, field in model.model_fields.items() if field.is_required()}
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Return) and isinstance(node.value, ast.Dict)):
                continue
            if any(k is None for k in node.value.keys):  # {**spread} — not statically known
                continue
            keys = {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
            missing = required - keys
            if missing:
                found.append(
                    f"{sorted(route.methods)} {route.path} ({handler.__module__}."
                    f"{handler.__name__}) returns a dict missing {sorted(missing)} "
                    f"required by {model.__name__}"
                )
    return found


def test_every_literal_return_satisfies_its_response_model():
    violations = _violations()
    assert not violations, "\n".join(violations)


# ============================================================================
# The other direction: a key the model DROPS
# ============================================================================
#
# The guard above catches a handler returning LESS than its response_model
# requires, which 500s loudly. This one catches the opposite, which says
# nothing at all: a key the model does not declare -- and does not admit with
# extra="allow" -- is discarded by FastAPI on the way out. The response is a
# well-formed 200 carrying less than the handler computed. Nothing logs it, no
# test sees it, and both API contracts are generated FROM these models, so the
# loss reaches the client as an absence nobody ever asked about.
#
# A sweep on 2026-09-18 found 27 handlers dropping 60 keys. Three answered with
# nothing at all: /outcomes/my/compliance served {"patient_id":null,
# "compliance":null} after building logs and summary; the admin vector search
# served {"results":null,"total":null} every time; and /my/chart-data dropped
# the {"error": ...} branch, so a failure was served as an empty chart.
#
# THREE OF THOSE MODELS WERE NEVER THE RIGHT SHAPE FOR THEIR HANDLER, which is
# what makes this a defect rather than a style rule. PubmedSearchResponse
# declared `query` and `total` while its handler searches on condition +
# intervention and reports result_count. VectorSearchResponse declared
# `results`/`total` against a handler returning `chunks`/`results_count`. A
# model disagreeing with its handler about every field would be caught the
# first time anyone ran it -- if pydantic raised. Because it drops, the two
# drifted apart and stayed that way.
#
# It had been found and half-fixed six times in app/schemas/responses.py alone
# before the sweep: DailyLogStatsResponse ("they were dropped when only the flat
# fields were declared"), ChartDataResponse ("declare them so the real series is
# not stripped out"), SpecialtyExercisesResponse and PromptActionResponse (each
# noting a field that "was required but never emitted"), AdminMutationResponse
# (which exists only because StatusResponse is strict), and audit.py's
# "Q1-FIX: added audit_id for AuditReviewResponse" -- which declared one of that
# handler's four returned keys and left two dropped. Every fix stopped at the
# endpoint in front of it.

# (module, handler, model) for handlers that return extra keys through
# StatusResponse. This repository documents StatusResponse as deliberately
# strict -- "status required, no extras" -- and pairs it with
# AdminMutationResponse for handlers that return a resource alongside a status.
# Choosing between "give this handler its own model" and "move it to the
# permissive envelope" is a contract decision per endpoint, not a sweep, so
# these are recorded rather than silently widened.
AWAITING_A_CONTRACT_DECISION = {
    ("app.api.endpoints.doctor_patient", "add_patient_with_plan", "StatusResponse"),
    ("app.api.endpoints.plan_exercises", "delete_exercise", "StatusResponse"),
    ("app.api.endpoints.plan_exercises", "reorder_exercise", "StatusResponse"),
}

# The ratchet: the size of the set above when it was written. A handler may
# leave it; none may join.
CEILING = 5


def _dropped_keys():
    """{(module, handler, model): sorted keys the model discards}."""
    found: dict[tuple[str, str, str], set[str]] = {}
    seen = set()
    for route in _all_api_routes():
        if not isinstance(route, APIRoute):
            continue
        model = route.response_model
        if not (isinstance(model, type) and issubclass(model, BaseModel)):
            continue
        if (getattr(model, "model_config", {}) or {}).get("extra") == "allow":
            continue
        handler = route.endpoint
        key = (handler.__module__, handler.__qualname__)
        if key in seen:
            continue
        seen.add(key)
        try:
            tree = ast.parse(textwrap.dedent(inspect.getsource(handler)))
        except (OSError, TypeError, SyntaxError):
            continue
        declared = set(model.model_fields)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Return) and isinstance(node.value, ast.Dict)):
                continue
            if any(k is None for k in node.value.keys):  # {**spread}
                continue
            keys = {k.value for k in node.value.keys if isinstance(k, ast.Constant)}
            lost = keys - declared
            if lost:
                slot = (handler.__module__, handler.__name__, model.__name__)
                found.setdefault(slot, set()).update(lost)
    return {k: sorted(v) for k, v in found.items()}


def test_the_sweep_reaches_the_routes():
    """Stated first: an empty route walk would make everything below vacuous."""
    routes = [r for r in _all_api_routes() if isinstance(r, APIRoute)]
    assert len(routes) > 200, f"only {len(routes)} routes collected"


def test_no_handler_returns_a_key_its_model_discards():
    unexpected = {k: v for k, v in _dropped_keys().items()
                  if k not in AWAITING_A_CONTRACT_DECISION}
    assert not unexpected, (
        "these handlers return keys their response_model discards, so the API "
        "answers with less than it computed and nothing says so:\n"
        + "\n".join(f"  {mod}.{fn} via {mdl} loses {keys}"
                    for (mod, fn, mdl), keys in sorted(unexpected.items()))
    )


def test_the_backlog_only_shrinks():
    assert len(AWAITING_A_CONTRACT_DECISION) <= CEILING, (
        f"{len(AWAITING_A_CONTRACT_DECISION)} handlers are exempted, ceiling is "
        f"{CEILING}. Fix the handler or argue the exemption down; do not raise "
        f"the ceiling."
    )


def test_every_exemption_is_still_real():
    """An exemption that no longer applies is a lie the next reader inherits."""
    stale = AWAITING_A_CONTRACT_DECISION - set(_dropped_keys())
    assert not stale, (
        f"these are exempted and no longer drop anything; delete them from the "
        f"allow-list: {sorted(stale)}"
    )


# ============================================================================
# One name, one contract
# ============================================================================
#
# Twenty-nine class names in app/schemas were defined in two modules at once
# -- most of them once in a feature module and again in responses.py. The two copies did not behave the same: the
# responses.py versions mostly carried extra="allow" while the others were
# strict, so the SAME named contract either passed a handler's extra keys
# through or silently discarded them, decided by which module an endpoint
# happened to import from.
#
# That is not a tidiness problem. Anything reasoning about this API by class
# name reads whichever copy it finds first, and the first version of the
# dropped-key sweep above did exactly that: it resolved models by name, read
# the permissive twin, and reported five genuinely broken routes as clean --
# including plans/{id}/schedule-status, a require_patient() route that could
# not tell a patient whether they may start their plan. Only a sweep walking
# the mounted routes found them.
#
# Twenty-five of the responses.py copies were imported by nobody, named by no
# string and referenced nowhere inside responses.py, and were deleted. Four are
# real and are listed below.

# PhaseActionResponse is live on BOTH sides with two different shapes:
# patient_dashboard's lock/unlock use the minimal app.schemas.dashboard copy,
# phase_progression's advance/regress use the richer app.schemas.responses one.
# FastAPI resolves the clash by emitting it into the published contract as
# `app__schemas__dashboard__PhaseActionResponse`, so a generated client gets a
# type carrying a Python module path in its name. Fixing that means renaming
# one or merging the two shapes -- a client-visible decision, deliberately not
# taken here.
NAMES_DEFINED_TWICE = {
    # Live on both sides, different routes, different shapes.
    "PhaseActionResponse",
    "ClinicStatsResponse",
    # Duplicated between other module pairs; plan.py's ExerciseResponse is
    # referenced inside plan.py itself, so neither copy is simply dead.
    "ExerciseResponse",
}


def _response_model_definitions():
    """{class name: {module basenames that define it}} across the schema package."""
    import collections
    import pathlib

    schemas = pathlib.Path(__file__).resolve().parents[2] / "app" / "schemas"
    defined = collections.defaultdict(set)
    for path in sorted(schemas.glob("*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                defined[node.name].add(path.name)
    return defined


def test_the_schema_package_was_actually_read():
    """Stated first: an empty scan would make the assertion below vacuous."""
    defined = _response_model_definitions()
    assert len(defined) > 100, f"only {len(defined)} schema classes found"


def test_no_response_model_name_is_defined_twice():
    twice = {
        name: sorted(mods)
        for name, mods in _response_model_definitions().items()
        if len(mods) > 1 and name not in NAMES_DEFINED_TWICE
    }
    assert not twice, (
        "these class names are defined in more than one schema module, so which "
        "contract an endpoint gets depends on which module it imports from:\n"
        + "\n".join(f"  {name}: {mods}" for name, mods in sorted(twice.items()))
    )


def test_the_one_exception_is_still_genuinely_ambiguous():
    """If PhaseActionResponse ever stops being defined twice, this exemption is
    stale and must go -- an allow-list nobody prunes is a lie the next reader
    inherits."""
    defined = _response_model_definitions()
    for name in NAMES_DEFINED_TWICE:
        mods = defined.get(name, set())
        assert len(mods) > 1, (
            f"{name} is exempted from the one-name-one-contract rule but is now "
            f"defined only in {sorted(mods)}; delete it from NAMES_DEFINED_TWICE"
        )


# ============================================================================
# The same collision, measured where a client actually sees it
# ============================================================================
#
# The guard above reads app/schemas/*.py, which is only where SOME response
# models live; plenty are declared inside the endpoint modules themselves. The
# published contract is the honest place to measure, because that is what
# clients are generated from -- the same reason the fourth-language fix had to
# be tested at the HTTP boundary rather than at the function that was edited.
#
# When two classes share a name, FastAPI does not fail: it disambiguates by
# embedding the Python module path in the schema component name, so the public
# contract ends up carrying types called
# `app__api__endpoints__patient_home__NotificationItem`. That is this
# repository's internal package layout, published to every generated client.
#
# Twenty-four exist today. The list may shrink and must not grow.

MODULE_QUALIFIED_SCHEMA_NAMES = {
    "app__api__endpoints__admin__DoctorVerificationRequest",
    "app__api__endpoints__admin__DoctorVerificationResponse",
    "app__api__endpoints__admin_registry__ExerciseCreate",
    "app__api__endpoints__alerts__AlertItem",
    "app__api__endpoints__caregiver_notifications__CountCard",
    "app__api__endpoints__caregiver_scope__AlertItem",
    "app__api__endpoints__clinics__ClinicDoctorListResponse",
    "app__api__endpoints__clinics__ClinicPatientListResponse",
    "app__api__endpoints__doctor_notifications__CountCard",
    "app__api__endpoints__doctor_notifications__NotificationItem",
    "app__api__endpoints__patient_home__ExerciseItem",
    "app__api__endpoints__patient_home__NotificationItem",
    "app__api__endpoints__patient_notifications__CountCard",
    "app__api__endpoints__patient_notifications__NotificationItem",
    "app__api__endpoints__patient_plan_detail__ExerciseItem",
    "app__api__endpoints__plan_exercises__ExerciseCreate",
    "app__schemas__clinic_admin__ClinicDoctorListResponse",
    "app__schemas__clinic_admin__ClinicPatientListResponse",
    "app__schemas__clinic_admin__ClinicStatsResponse",
    "app__schemas__clinic_admin__DoctorVerificationRequest",
    "app__schemas__clinic_admin__DoctorVerificationResponse",
    "app__schemas__dashboard__PhaseActionResponse",
    "app__schemas__responses__ClinicStatsResponse",
    "app__schemas__responses__PhaseActionResponse",
}
COLLISION_CEILING = 24


def _module_qualified_components():
    """Schema component names carrying a Python module path.

    `Body_*` names are FastAPI's own, generated for multipart form bodies, and
    are not a collision.
    """
    import app.main

    comps = app.main.app.openapi()["components"]["schemas"]
    return {k for k in comps if "__" in k and not k.startswith("Body_")}


def test_the_contract_was_actually_generated():
    """Stated first: an empty schema would make the assertions below vacuous."""
    import app.main

    schema = app.main.app.openapi()
    assert len(schema["components"]["schemas"]) > 300, "the contract did not generate"


def test_no_new_name_collision_reaches_the_published_contract():
    live = _module_qualified_components()
    new = live - MODULE_QUALIFIED_SCHEMA_NAMES
    assert not new, (
        "these schema component names carry a Python module path into the public "
        "contract, because two classes share a name and FastAPI disambiguated "
        "them:\n  " + "\n  ".join(sorted(new))
    )


def test_the_collision_list_only_shrinks():
    assert len(MODULE_QUALIFIED_SCHEMA_NAMES) <= COLLISION_CEILING, (
        f"{len(MODULE_QUALIFIED_SCHEMA_NAMES)} module-qualified names are recorded, "
        f"ceiling is {COLLISION_CEILING}. Rename one of the colliding classes; do "
        f"not raise the ceiling."
    )
    stale = MODULE_QUALIFIED_SCHEMA_NAMES - _module_qualified_components()
    assert not stale, (
        f"these are recorded and no longer collide; delete them from the list: "
        f"{sorted(stale)}"
    )
