"""ROOT V3: automated external video search is disabled (owner media rules, 2026-10-11).

Staging (engine 61743d5, jobs 092c21f0 / 8b29f360 / bdd24020 / 100cedf4): every
video gap went to the Wikimedia Commons step (public_asset_discovery), whose
source authority was never granted, so 10 of 10 video receipts were
BLOCKED_PERMISSION with 0 physical requests - per-plan noise for the doctor
("demonstration assets require source and rights review") and a dead path the
owner has now disabled: no web, LLM or catalogue video search and no API spend.

Invariant: a video the shared library does not hold is answered without any
external request as NO_LIBRARY_VIDEO (the `none` lifecycle state: "No internal
video available -> + Add Video"); other asset types keep their sources; no
runtime module names a video search host.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.features.plan_generation.application.registry_assets import AssetRequest
from app.features.plan_generation.infrastructure.asset_discovery import lookup_assets_with_internal_first
from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery

VIDEO = AssetRequest("video", "HIP_FX_WALKING_001", "Supervised Early Walking After a Hip Fracture")
INSTRUCTION = AssetRequest("instruction", "HIP_FX_WALKING_001", "Supervised walking", language="ru")


class _External:
    def __init__(self):
        self.asked: list[AssetRequest] = []

    async def lookup_assets(self, requests):
        from app.features.plan_generation.application.registry_assets import AssetLookup

        self.asked.extend(requests)
        return [AssetLookup(r.request_id, "NOT_FOUND", "public_asset_sources", external_state="NOT_FOUND")
                for r in requests]


async def _nothing_internal(requests):
    return {}


def test_a_missing_library_video_sends_no_external_request():
    external = _External()
    receipts = asyncio.run(lookup_assets_with_internal_first(
        [VIDEO, INSTRUCTION], internal_read=_nothing_internal, external=external))
    assert [r.asset_type for r in external.asked] == ["instruction"]
    video = next(r for r in receipts if r.request_id == VIDEO.request_id)
    assert (video.state, video.external_state, video.source) == ("NO_LIBRARY_VIDEO", "DISABLED", "none")
    assert video.detail == "doctor_may_add_url" and not video.source_requests and not video.assets


def test_no_blocked_permission_video_receipt_without_any_source_grant():
    """The default external adapter (no permission use, as on staging) is never asked about a video."""
    receipts = asyncio.run(lookup_assets_with_internal_first([VIDEO], internal_read=_nothing_internal))
    assert [r.state for r in receipts] == ["NO_LIBRARY_VIDEO"]
    assert all(r.external_state != "BLOCKED_PERMISSION" for r in receipts)


def test_the_public_source_adapter_never_searches_for_video():
    fetched = []

    def fetch(url, deadline):
        fetched.append(url)
        raise AssertionError("no video source may be fetched")

    [receipt] = asyncio.run(PublicAssetDiscovery(fetch=fetch).lookup_assets([VIDEO]))
    assert fetched == []
    assert receipt.state == "UNSUPPORTED_ASSET_TYPE" and receipt.state != "BLOCKED_PERMISSION"


def test_no_runtime_module_names_a_video_search_host():
    """Guard: the removed step cannot come back silently."""
    root = Path(__file__).resolve().parents[2] / "app"
    offenders = [
        str(path.relative_to(root)) for path in root.rglob("*.py")
        if any(host in path.read_text(encoding="utf-8") for host in ("commons.wikimedia.org", "upload.wikimedia.org"))
    ]
    assert offenders == []
