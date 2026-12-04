"""No network or database: falsify permission authority and action boundaries."""

from datetime import datetime, timedelta, timezone

from app.features.plan_generation.domain.source_permissions import (
    ActionPermission,
    AuthorityEvidence,
    GrantScope,
    PermissionAction as Action,
    PermissionGrant,
    PermissionObligations,
    PermissionRequest,
    UsageContext,
    evaluate_permission,
)

NOW = datetime(2026, 10, 8, 10, tzinfo=timezone.utc)
CONTEXT = UsageContext(
    clinic_id=7, patient_id=11, job_id="job-1", plan_revision=2, exercise_fingerprint="e" * 64
)


def request(**updates):
    values = dict(
        source_id="reviewed-source",
        dataset_id="specific-dataset",
        resource_id="record-1",
        resource_version="v1",
        source_uri_sha256="a" * 64,
        content_sha256="b" * 64,
        actions=frozenset({Action.STORAGE}),
        context=CONTEXT,
        use_scope="plan",
    )
    values.update(updates)
    return PermissionRequest(**values)


def grant(layer="resource", **updates):
    values = dict(
        grant_id=layer + "-grant",
        revision=1,
        layer=layer,
        scope=GrantScope(
            source_id="reviewed-source",
            dataset_id="specific-dataset",
            **(
                dict(
                    resource_id="record-1",
                    resource_version="v1",
                    source_uri_sha256="a" * 64,
                    content_sha256="b" * 64,
                    context=CONTEXT,
                )
                if layer == "resource"
                else {}
            ),
        ),
        state="approved",
        issued_at=NOW - timedelta(days=2),
        valid_from=NOW - timedelta(days=1),
        expires_at=NOW + timedelta(days=1),
        authority=AuthorityEvidence(
            basis="reviewed_terms",
            evidence_reference="private-evidence-ref",
            evidence_sha256="c" * 64,
            reviewed_by="permission-reviewer-1",
            reviewed_at=NOW - timedelta(days=2),
        ),
        permissions=tuple(ActionPermission(action=a, effect="allow") for a in Action),
        obligations=PermissionObligations(allowed_use_scopes=frozenset({"plan"})),
    )
    values.update(updates)
    return PermissionGrant(**values)


def test_exact_resource_needs_both_reviewed_layers():
    result = evaluate_permission(request(), (grant("source"), grant()), now=NOW)
    assert result.state == "allowed"
    assert result.reasons == ()
    assert {(r.grant_id, r.revision) for r in result.grant_references} == {
        ("source-grant", 1),
        ("resource-grant", 1),
    }
    assert result.recheck_at == NOW + timedelta(days=1)


import pytest
from pydantic import ValidationError


def run(req=None, *grants, now=NOW):
    return evaluate_permission(req or request(), grants or (grant("source"), grant()), now=now)


@pytest.mark.parametrize("action", list(Action))
@pytest.mark.parametrize("layer", ["source", "resource"])
@pytest.mark.parametrize(
    "effect,state", [("deny", "denied"), ("unknown", "unknown"), (None, "unknown")]
)
def test_each_action_needs_explicit_permission_in_each_layer(action, layer, effect, state):
    edited = tuple(
        ActionPermission(action=a, effect=effect if a == action else "allow")
        for a in Action
        if a != action or effect is not None
    )
    source = grant("source", **({"permissions": edited} if layer == "source" else {}))
    resource = grant(**({"permissions": edited} if layer == "resource" else {}))
    assert run(request(actions=frozenset({action})), source, resource).state == state


@pytest.mark.parametrize("missing", ["source", "resource", "both"])
def test_no_missing_layer_is_implied_by_another(missing):
    grants = tuple(
        grant(layer) for layer in ("source", "resource") if missing not in (layer, "both")
    )
    assert evaluate_permission(request(), grants, now=NOW).state == "unknown"


def test_empty_actions_cannot_vacuously_allow():
    assert run(request(actions=frozenset())).state == "unknown"


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_id", "other"),
        ("dataset_id", "other"),
        ("resource_id", "other"),
        ("resource_version", "v2"),
        ("source_uri_sha256", "d" * 64),
        ("content_sha256", "d" * 64),
    ],
)
def test_grants_bind_actual_source_and_content(field, value):
    assert run(request(**{field: value})).state != "allowed"


@pytest.mark.parametrize(
    "field,value",
    [
        ("clinic_id", 8),
        ("patient_id", 12),
        ("job_id", "other"),
        ("plan_revision", 3),
        ("exercise_fingerprint", "f" * 64),
    ],
)
def test_plan_scoped_grant_cannot_be_borrowed(field, value):
    values = CONTEXT.model_dump()
    values[field] = value
    assert run(request(context=UsageContext(**values))).state == "unknown"


def test_domain_or_wildcard_is_never_inferred_as_resource_authority():
    scope = grant().scope.model_dump()
    scope["source_id"] = "*"
    assert run(None, grant("source"), grant(scope=GrantScope(**scope))).state == "unknown"


@pytest.mark.parametrize(
    "state,expected",
    [
        ("pending", "unknown"),
        ("rejected", "denied"),
        ("revoked", "revoked"),
        ("suspended", "denied"),
    ],
)
def test_nonapproved_states_never_authorize(state, expected):
    assert run(None, grant("source"), grant(state=state)).state == expected


def test_missing_or_future_review_evidence_is_not_authority():
    assert run(None, grant("source"), grant(authority=None)).state == "unknown"
    evidence = grant().authority.model_dump()
    evidence["reviewed_at"] = NOW + timedelta(seconds=1)
    assert (
        run(None, grant("source"), grant(authority=AuthorityEvidence(**evidence))).state
        == "unknown"
    )


def test_metadata_and_checkbox_are_not_authority_evidence_types():
    evidence = grant().authority.model_dump()
    for basis in ("provider_metadata", "doctor_checkbox", "clinical_confirmation"):
        with pytest.raises(ValidationError):
            AuthorityEvidence(**dict(evidence, basis=basis))
    with pytest.raises(ValidationError):
        AuthorityEvidence(**dict(evidence, basis="delegated_ownership"))


@pytest.mark.parametrize("offset,state", [(-1, "allowed"), (0, "expired"), (1, "expired")])
def test_expiry_is_exclusive_and_uses_explicit_server_time(offset, state):
    expiry = NOW + timedelta(seconds=1)
    assert (
        run(
            None, grant("source"), grant(expires_at=expiry), now=expiry + timedelta(seconds=offset)
        ).state
        == state
    )


def test_not_yet_effective_is_unknown_until_exact_boundary():
    future = NOW + timedelta(seconds=1)
    pending = grant(valid_from=future)
    first = run(None, grant("source"), pending)
    assert first.state == "unknown" and first.recheck_at == future
    assert run(None, grant("source"), pending, now=future).state == "allowed"


@pytest.mark.parametrize("now", [NOW.replace(tzinfo=None), None, "2026-10-08T10:00:00Z"])
def test_untrusted_or_naive_now_fails_closed(now):
    assert run(now=now).state == "unknown"


def test_equivalent_aware_timezones_give_same_decision():
    assert run().fingerprint == run(now=NOW.astimezone(timezone(timedelta(hours=5)))).fingerprint


def test_latest_revision_supersedes_old_allow_and_input_order_does_not_matter():
    source = grant("source")
    old = grant()
    latest = grant(revision=2, state="revoked")
    first = run(None, source, old, latest)
    second = run(None, latest, source, old)
    assert first.state == "revoked" and first == second
    assert {(r.grant_id, r.revision) for r in first.grant_references} == {
        ("source-grant", 1),
        ("resource-grant", 2),
    }


def test_superseded_scope_cannot_fall_back_to_previous_allow():
    newer = grant().scope.model_dump()
    newer["resource_version"] = "v2"
    assert (
        run(None, grant("source"), grant(), grant(revision=2, scope=GrantScope(**newer))).state
        == "unknown"
    )


def test_future_issued_snapshot_never_falls_back_to_old_allow():
    assert (
        run(
            None, grant("source"), grant(), grant(revision=2, issued_at=NOW + timedelta(seconds=1))
        ).state
        == "unknown"
    )


def test_contradictory_same_revision_fails_closed_but_identical_repeat_is_safe():
    assert run(None, grant("source"), grant(), grant(state="revoked")).state == "unknown"
    assert run(None, grant("source"), grant(), grant()).state == "allowed"


def test_explicit_deny_wins_across_applicable_grants():
    denied = grant(
        grant_id="restriction",
        permissions=(ActionPermission(action=Action.STORAGE, effect="deny"),),
    )
    assert run(None, grant("source"), grant(), denied).state == "denied"


@pytest.mark.parametrize(
    "obligation,context",
    [
        ("allowed_processing_regions", "processing_regions"),
        ("allowed_recipient_regions", "recipient_regions"),
    ],
)
def test_restrictive_geography_needs_complete_permitted_context(obligation, context):
    values = grant().obligations.model_dump()
    values[obligation] = frozenset({"UZ"})
    restricted = grant(obligations=PermissionObligations(**values))
    for regions in (frozenset(), frozenset({"US"}), frozenset({"UZ", "US"})):
        assert (
            run(request(**{context: regions}), grant("source"), restricted).state
            == "obligations_unmet"
        )
    assert (
        run(request(**{context: frozenset({"UZ"})}), grant("source"), restricted).state == "allowed"
    )


def test_provider_restrictions_do_not_assume_missing_processor():
    restricted = grant(
        obligations=PermissionObligations(
            allowed_use_scopes=frozenset({"plan"}),
            allowed_processors=frozenset({"approved-provider"}),
        )
    )
    for provider in (None, "other"):
        assert (
            run(request(processor_id=provider), grant("source"), restricted).state
            == "obligations_unmet"
        )
    assert (
        run(request(processor_id="approved-provider"), grant("source"), restricted).state
        == "allowed"
    )


def test_attribution_must_be_satisfied_in_actual_delivery_and_scope_cannot_expand():
    restricted = grant(
        obligations=PermissionObligations(
            allowed_use_scopes=frozenset({"plan"}), attribution_ids=frozenset({"credit-v1"})
        )
    )
    assert run(None, grant("source"), restricted).state == "obligations_unmet"
    assert (
        run(
            request(fulfilled_attribution_ids=frozenset({"credit-v1"})), grant("source"), restricted
        ).state
        == "allowed"
    )
    assert (
        run(
            request(use_scope="shared", fulfilled_attribution_ids=frozenset({"credit-v1"})),
            grant("source"),
            restricted,
        ).state
        == "obligations_unmet"
    )


def test_unknown_byte_hash_only_permits_access_not_content_use():
    assert (
        run(
            request(
                content_sha256=None,
                actions=frozenset({Action.AUTOMATED_ACCESS, Action.COMMERCIAL_USE}),
            )
        ).state
        == "allowed"
    )
    assert run(request(content_sha256=None)).state == "unknown"


def test_fingerprint_is_stable_between_boundaries_changes_on_rights_and_never_exposes_evidence():
    allowed = run()
    assert allowed.fingerprint == run(now=NOW + timedelta(seconds=1)).fingerprint
    assert allowed.fingerprint != run(None, grant("source"), grant(state="revoked")).fingerprint
    assert allowed.fingerprint != run(now=NOW + timedelta(days=1)).fingerprint
    assert "private-evidence-ref" not in allowed.model_dump_json()
    assert "permission-reviewer-1" not in allowed.model_dump_json()
    assert "c" * 64 not in allowed.model_dump_json()


def test_malformed_models_and_raw_client_payloads_do_not_authorize():
    assert (
        evaluate_permission(request().model_dump(), (grant("source"), grant()), now=NOW).state
        == "unknown"
    )
    bad = grant().model_copy(update={"state": "forged"})
    assert run(None, grant("source"), bad).state == "unknown"
    bad_request = request().model_copy(update={"actions": frozenset({"invented_action"})})
    assert run(bad_request).state == "unknown"


@pytest.mark.parametrize("action", list(Action))
def test_explicit_permission_can_cover_each_action_without_enabling_other_actions(action):
    result = run(request(actions=frozenset({action})))
    assert result.state == "allowed"


def test_contradictory_superseded_snapshots_fail_closed_independent_of_order():
    from itertools import permutations

    first = grant()
    conflict = grant(state="revoked")
    latest = grant(revision=2)
    results = [
        run(None, grant("source"), *order) for order in permutations((first, conflict, latest))
    ]
    assert {r.state for r in results} == {"unknown"}
    assert len({r.fingerprint for r in results}) == 1


def test_later_unknown_revision_cannot_be_ignored_in_favour_of_an_old_allow():
    assert (
        run(None, grant("source"), grant(), grant(revision=2, state="pending")).state == "unknown"
    )


def test_all_actions_in_a_request_are_checked_and_plan_scope_cannot_be_missing():
    denied = grant(permissions=(ActionPermission(action=Action.STORAGE, effect="allow"),))
    assert (
        run(
            request(actions=frozenset({Action.STORAGE, Action.TRANSLATION})),
            grant("source"),
            denied,
        ).state
        == "unknown"
    )
    with pytest.raises(ValidationError):
        request(context=UsageContext())


def test_frozen_contract_does_not_allow_mutating_nested_permissions():
    with pytest.raises(ValidationError):
        grant().state = "approved"
    with pytest.raises(ValidationError):
        grant().permissions[0].effect = "deny"
    with pytest.raises(AttributeError):
        grant().obligations.allowed_use_scopes.add("shared")


def test_equivalent_snapshot_timezone_serializations_have_identical_fingerprint():
    original = grant()
    zone = timezone(timedelta(hours=5))
    equivalent = grant(
        issued_at=original.issued_at.astimezone(zone),
        valid_from=original.valid_from.astimezone(zone),
        expires_at=original.expires_at.astimezone(zone),
    )
    first = run(None, grant("source"), original, equivalent)
    second = run(None, equivalent, grant("source"), original)
    assert first.state == second.state == "allowed"
    assert first.fingerprint == second.fingerprint


@pytest.mark.parametrize(
    "action",
    [
        Action.STORAGE,
        Action.AI_RAG,
        Action.EMBEDDINGS,
        Action.TRANSLATION,
        Action.REDISTRIBUTION,
        Action.MODEL_TRAINING,
    ],
)
@pytest.mark.parametrize("digest", ["b" * 64, "d" * 64])
def test_mutable_record_identity_without_resource_digest_cannot_authorize_content(action, digest):
    values = grant().scope.model_dump()
    values["content_sha256"] = None
    version_only = grant(scope=GrantScope(**values))
    result = run(
        request(actions=frozenset({action}), content_sha256=digest), grant("source"), version_only
    )
    assert result.state == "unknown"
    assert "resource_content_binding_required" in result.reasons


@pytest.mark.parametrize("missing", ["patient_id", "job_id", "plan_revision"])
def test_plan_use_requires_patient_job_and_revision_identity(missing):
    context = CONTEXT.model_dump()
    context[missing] = None
    with pytest.raises(ValidationError):
        request(context=UsageContext(**context))


def test_access_admission_can_precede_byte_identity_but_never_implies_content_permission():
    values = grant().scope.model_dump()
    values["content_sha256"] = None
    version_only = grant(scope=GrantScope(**values))
    result = run(
        request(
            actions=frozenset({Action.AUTOMATED_ACCESS, Action.COMMERCIAL_USE}), content_sha256=None
        ),
        grant("source"),
        version_only,
    )
    assert result.state == "allowed"


def test_plan_evidence_before_exercise_selection_still_has_valid_operational_identity():
    context = CONTEXT.model_dump()
    context["exercise_fingerprint"] = None
    broad = grant().scope.model_dump()
    broad["context"] = UsageContext(clinic_id=7)
    assert (
        run(
            request(context=UsageContext(**context)),
            grant("source"),
            grant(scope=GrantScope(**broad)),
        ).state
        == "allowed"
    )
