"""W8 / O5: NICE and PEDro automated ingestion stays disabled, whatever a grant says.

The owner's directive keeps NICE and PEDro automated ingestion unapproved. Before this
guard the permission evaluator would allow every action for a NICE or PEDro source as soon
as an administrator recorded approved source and resource grants, and the shared media
fetcher would dial their hosts: "disabled" rested only on no grant having been written yet.
The block is machine-enforced at three points that share one identity rule:
the evaluator (the single authority consumer), grant/resource issuance, and URL admission.
"""

import pytest
from fastapi import HTTPException

from app.features.plan_generation.domain.source_permissions import (
    PermissionAction as Action,
    GrantScope,
    evaluate_permission,
)
from app.features.plan_generation.infrastructure import media_ingestion as ingest
from tests.unit.test_source_permissions import NOW, grant, request

BLOCKED = ["nice", "nice.org.uk", "uk.nice.guidance", "nice-cks", "pedro", "pedro.org.au", "pedro_trials"]


def _granted(source_id):
    grants = []
    for layer in ("source", "resource"):
        g = grant(layer)
        grants.append(g.model_copy(update={"scope": g.scope.model_copy(update={"source_id": source_id})}))
    return request(source_id=source_id, actions=frozenset(Action)), tuple(grants)


@pytest.mark.parametrize("source_id", BLOCKED)
def test_fully_granted_nice_or_pedro_source_is_denied_for_every_action(source_id):
    req, grants = _granted(source_id)
    for action in Action:
        decision = evaluate_permission(req.model_copy(update={"actions": frozenset({action})}), grants, now=NOW)
        assert decision.state == "denied", (source_id, action)
        assert "owner_blocked_source" in decision.reasons


@pytest.mark.parametrize("source_id", ["reviewed-source", "openfda", "pubmed", "nicety", "pedrosa-lab"])
def test_other_sources_are_unaffected(source_id):
    req, grants = _granted(source_id)
    assert evaluate_permission(req, grants, now=NOW).state == "allowed"
    from app.features.plan_generation.domain.source_permissions import is_owner_blocked_source

    assert not is_owner_blocked_source(source_id)


@pytest.mark.parametrize("source_id", BLOCKED)
def test_blocked_source_cannot_be_registered_or_granted(source_id):
    from app.features.plan_generation.api.source_permission_routes import _provider_identifiers

    with pytest.raises(ValueError):
        _provider_identifiers(GrantScope(source_id=source_id, dataset_id="guidance"))
    with pytest.raises(ValueError):
        _provider_identifiers(GrantScope(source_id="reviewed-source", dataset_id=source_id))


@pytest.mark.parametrize(
    "url",
    [
        "https://www.nice.org.uk/guidance/ng59/video.mp4",
        "https://nice.org.uk/a.mp4",
        "https://cks.nice.org.uk/a.mp4",
        "https://pedro.org.au/a.mp4",
        "https://search.pedro.org.au/a.mp4",
        "https://WWW.PEDRO.ORG.AU./a.mp4",
    ],
)
def test_fetchers_refuse_nice_and_pedro_hosts_before_dns(monkeypatch, url):
    def no_dns(*a, **k):
        raise AssertionError("DNS must not be consulted for an owner-blocked host")

    monkeypatch.setattr(ingest.socket, "getaddrinfo", no_dns)
    with pytest.raises(ingest.MediaImportError):
        ingest.validate_remote_url(url)
    with pytest.raises(ingest.MediaImportError):
        ingest.import_video(url)


@pytest.mark.parametrize("url", ["https://notnice.org.uk/a.mp4", "https://pedro.org.au.example.com/a.mp4"])
def test_lookalike_hosts_are_judged_normally(url):
    assert ingest.validate_remote_url(url)[0].startswith("https://")


def test_issuance_route_maps_the_refusal_to_422():
    import asyncio
    from app.features.plan_generation.api import source_permission_routes as routes

    body = routes.ResourceCreate(scope=GrantScope(source_id="nice", dataset_id="guidance"), public=True)

    class _Db:
        def rollback(self):
            pass

        def commit(self):
            raise AssertionError("nothing may be written")

    async def inline(fn):
        return fn()

    original = routes.db_in_thread
    routes.db_in_thread = inline
    try:
        with pytest.raises(HTTPException) as refused:
            asyncio.run(routes.create_resource(body, db=_Db(), admin=object()))
    finally:
        routes.db_in_thread = original
    assert refused.value.status_code == 422
