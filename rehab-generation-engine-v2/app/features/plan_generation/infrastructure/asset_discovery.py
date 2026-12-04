"""Shared-library first, then explicitly configured asset catalogue discovery.

No clinical content is auto-installed and no URL is bound to a patient plan.
Returned source/license/review claims are quarantined discovery metadata.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import threading
import time
from dataclasses import replace
from typing import Any, Sequence
from urllib.parse import urlsplit

from app.features.plan_generation.application.registry_assets import AssetLookup, AssetRequest
from app.features.plan_generation.infrastructure.public_asset_discovery import PublicAssetDiscovery
from app.features.plan_generation.infrastructure.media_ingestion import (
    _connection, _resolve_before_deadline, validate_remote_url,
)

MAX_REQUESTS = 128
MAX_BYTES = 512 * 1024
MAX_SECONDS = 5.0
MAX_RESULTS_PER_REQUEST = 5


def _catalog_request(endpoint: str, requests: Sequence[AssetRequest]) -> dict[str, Any]:
    """One bounded pinned-IP HTTPS request, no redirects or ambient credentials."""
    started = time.monotonic()
    normalized, host = validate_remote_url(endpoint)
    addresses = _resolve_before_deadline(host, MAX_SECONDS)
    remaining = MAX_SECONDS - (time.monotonic() - started)
    if remaining <= 0:
        raise TimeoutError('asset catalogue DNS deadline')
    connection = _connection(host, tuple(addresses), remaining)
    response = None
    def interrupt():
        import socket
        transport = getattr(connection, 'sock', None)
        if transport is None and response is not None:
            transport = getattr(getattr(getattr(response, 'fp', None), 'raw', None), '_sock', None)
        if transport is not None:
            try:
                transport.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        connection.close()
    timer = threading.Timer(remaining, interrupt)
    timer.daemon = True
    timer.start()
    try:
        url = urlsplit(normalized)
        target = url.path + (f'?{url.query}' if url.query else '')
        body = json.dumps({'contract': 'uzcure.asset-discovery/1',
                           'requests': [r.public_query() for r in requests]}).encode()
        connection.request('POST', target, body=body, headers={
            'Content-Type': 'application/json', 'Accept': 'application/json',
            'Accept-Encoding': 'identity', 'User-Agent': 'UzCure-AssetDiscovery/1.0'})
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError('asset_catalogue_http_status')
        if (response.getheader('Content-Type') or '').split(';', 1)[0].strip() != 'application/json':
            raise ValueError('asset_catalogue_content_type')
        if (response.getheader('Content-Encoding') or 'identity').lower() != 'identity':
            raise ValueError('asset_catalogue_content_encoding')
        data = response.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise ValueError('asset_catalogue_response_too_large')
        parsed = json.loads(data)
        if not isinstance(parsed, dict):
            raise ValueError('asset_catalogue_response_shape')
        return parsed
    finally:
        timer.cancel()
        if response is not None:
            response.close()
        connection.close()


def _asset(value: Any, request: AssetRequest, *, source: str) -> dict[str, Any] | None:
    if not isinstance(value, dict) or value.get('asset_type') != request.asset_type:
        return None
    if value.get('registry_id') != request.registry_id:
        return None
    if request.language is not None and value.get('language') != request.language:
        return None
    try:
        source_url, _ = validate_remote_url(str(value.get('source_url') or ''))
    except ValueError:
        return None
    instruction = value.get('text')
    if request.asset_type == 'instruction' and (not isinstance(instruction, str) or not instruction.strip() or len(instruction) > 12000):
        return None
    result = {
        'asset_type': request.asset_type, 'registry_id': request.registry_id,
        'language': request.language, 'source_url': source_url, 'source': source,
        'source_version': str(value.get('source_version') or '')[:200] or None,
        'license_claim': str(value.get('license') or '')[:500] or None,
        'license_state': 'UNVERIFIED', 'clinical_review_state': 'UNREVIEWED',
        'state': 'QUARANTINED', 'association': str(value.get('association') or 'catalogue_claim')[:60],
    }
    if request.asset_type == 'instruction':
        result.update(text=instruction, content_sha256=hashlib.sha256(instruction.encode()).hexdigest())
    else:
        # A URL/discovery response does not prove downloaded video bytes or rights.
        result['content_sha256'] = None
    return result


class ConfiguredAssetDiscovery:
    def __init__(self, *, endpoint: str | None = None, allowed_hosts: Sequence[str] | None = None, transport=None):
        self.endpoint = endpoint if endpoint is not None else os.getenv('PLAN_ASSET_CATALOG_URL', '')
        self.allowed_hosts = {s.strip().lower() for s in (allowed_hosts if allowed_hosts is not None
            else os.getenv('PLAN_ASSET_CATALOG_ALLOWED_HOSTS', '').split(',')) if s.strip()}
        self.transport = transport or _catalog_request

    async def lookup_assets(self, requests: Sequence[AssetRequest]) -> list[AssetLookup]:
        requests = list(requests)
        if not requests:
            return []
        if len(requests) > MAX_REQUESTS:
            return [AssetLookup(r.request_id, 'UNAVAILABLE', 'external_catalogue', detail='asset_request_limit') for r in requests]
        try:
            endpoint, host = validate_remote_url(self.endpoint)
            configured = host in self.allowed_hosts
        except ValueError:
            configured = False
        if not configured:
            return [AssetLookup(r.request_id, 'NOT_CONFIGURED', 'external_catalogue',
                detail='permitted_catalogue_not_configured', external_state='NOT_CONFIGURED') for r in requests]
        try:
            result = await asyncio.wait_for(asyncio.to_thread(self.transport, endpoint, requests), timeout=MAX_SECONDS)
            rows = result.get('results')
            if not isinstance(rows, list) or len(rows) > MAX_REQUESTS:
                raise ValueError('asset_catalogue_response_shape')
            groups: dict[str, list[dict]] = {}
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get('request_id'), str):
                    groups.setdefault(row['request_id'], []).append(row)
            receipts = []
            for request in requests:
                records = groups.get(request.request_id, [])
                if len(records) != 1 or not isinstance(records[0].get('assets'), list):
                    receipts.append(AssetLookup(request.request_id, 'UNAVAILABLE', 'external_catalogue',
                        detail='missing_or_duplicate_receipt', external_state='INVALID_RESPONSE'))
                    continue
                assets = records[0]['assets']
                normalized = tuple(a for value in assets[:MAX_RESULTS_PER_REQUEST]
                    if (a := _asset(value, request, source='external_catalogue')) is not None)
                state = 'DISCOVERED_UNREVIEWED' if normalized else ('NOT_FOUND' if not assets else 'INVALID_RESPONSE')
                receipts.append(AssetLookup(request.request_id, state, 'external_catalogue', normalized,
                    external_state=state))
            return receipts
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return [AssetLookup(r.request_id, 'UNAVAILABLE', 'external_catalogue',
                detail=type(exc).__name__, external_state='UNAVAILABLE') for r in requests]


def movement_key(name: Any) -> str:
    """A registry name without its parenthetical qualifiers (formatting only, no word list).

    The 113 duplicated movement names on staging (identity_dup_probe) differ only by
    such qualifiers ("Effortful swallow (dysphagia)"). Used to FIND namesake
    associations as preview candidates, never to bind one.
    """
    import re

    from app.features.plan_generation.application.registry_targeting import registry_name_key

    return registry_name_key(re.sub(r"\s*\([^)]*\)\s*", " ", str(name or "")))


def shared_video_candidates(db: Any, requests: Sequence[AssetRequest]) -> dict[str, tuple[dict[str, Any], ...]]:
    """Shared internal videos for each video request, read from the ONE association table (ROOT V4).

    Before: any active row whose canonical name or alias was EXACTLY equal to the
    request, plus the legacy `exercise_videos` table (0 rows on staging), each
    returned with its raw public address. Now candidates are reviewed associations:

    * `reviewed_for_this_exercise`  - an association of this exercise (any version)
                                       whose review is approved;
    * `pending_review_for_this_exercise` - an association of this exercise awaiting review;
    * `reviewed_for_namesake_exercise` - an APPROVED association of another registry
                                       identity of the same movement name (qualifiers
                                       removed): a candidate to preview, never a binding.

    A rejected association is never offered. No address is returned: each
    candidate names its asset and the authenticated, rights-checked review
    playback path of the registry exercise it is reviewed for.
    """
    from app.features.plan_generation.infrastructure.catalogue_media import review_playback_path
    from app.models.exercise_library import ExerciseLibrary
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset

    video_requests = [r for r in requests if r.asset_type == 'video']
    if not video_requests:
        return {}
    wanted = {r.registry_id for r in video_requests if r.registry_id}
    rows = db.query(ExerciseLibrary.exercise_id, ExerciseLibrary.canonical_name, ExerciseLibrary.aliases).filter(
        *ExerciseLibrary.offerable()).all()
    # A row's movement names: its canonical name and its maintained aliases (registry data).
    keys_of = {
        row.exercise_id: {movement_key(row.canonical_name)} | {
            movement_key(a) for a in (row.aliases if isinstance(row.aliases, list) else []) if isinstance(a, str)
        } - {""}
        for row in rows
    }
    keys = {k for r in wanted for k in keys_of.get(r, ())} | {
        movement_key(r.query) for r in video_requests if r.query}
    keys.discard("")
    namesakes = {eid for eid, ks in keys_of.items() if ks & keys}
    associations = db.query(ExerciseMediaAssociation, MediaAsset).join(
        MediaAsset, MediaAsset.id == ExerciseMediaAssociation.asset_id,
    ).filter(
        ExerciseMediaAssociation.exercise_id.in_(sorted(wanted | namesakes)),
        ExerciseMediaAssociation.review_state != "rejected",
    ).order_by(ExerciseMediaAssociation.exercise_id, ExerciseMediaAssociation.exercise_version.desc()).all()
    found: dict[str, tuple[dict[str, Any], ...]] = {}
    for request in video_requests:
        own_keys = set(keys_of.get(request.registry_id, ())) | ({movement_key(request.query)} - {""})
        assets: dict[str, dict[str, Any]] = {}
        for association, asset in associations:
            own = association.exercise_id == request.registry_id
            if own:
                kind = ("reviewed_for_this_exercise" if association.review_state == "approved"
                        else "pending_review_for_this_exercise")
            elif association.review_state == "approved" and own_keys & keys_of.get(association.exercise_id, set()):
                kind = "reviewed_for_namesake_exercise"
            else:
                continue
            assets.setdefault(asset.id, {
                'asset_type': 'video', 'registry_id': request.registry_id,
                'source': 'shared_internal_media', 'asset_id': asset.id,
                'content_sha256': asset.content_sha256, 'content_type': asset.content_type,
                'managed_copy': asset.managed_object_id is not None,
                'source_registry_id': association.exercise_id,
                'source_exercise_version': association.exercise_version,
                'association': kind, 'review_state': association.review_state,
                'segment': ({'start_seconds': float(association.segment_start_seconds),
                             'end_seconds': float(association.segment_end_seconds)}
                            if association.segment_start_seconds is not None
                            and association.segment_end_seconds is not None else None),
                'preview_path': review_playback_path(association.exercise_id),
                # Discovery is not a binding: the doctor previews and decides.
                'state': 'QUARANTINED', 'clinical_review_state': (
                    'REVIEWED' if kind == 'reviewed_for_this_exercise' else 'UNREVIEWED_FOR_THIS_EXERCISE'),
            })
        if assets:
            found[request.request_id] = tuple(list(assets.values())[:MAX_RESULTS_PER_REQUEST])
    return found


#: A missing library video is the doctor's to add (owner media rules, V3).
NO_LIBRARY_VIDEO = 'NO_LIBRARY_VIDEO'
EXTERNAL_VIDEO_SEARCH_DISABLED = 'DISABLED'


async def lookup_assets_with_internal_first(requests: Sequence[AssetRequest], *, internal_read, external=None) -> list[AssetLookup]:
    """Shared internal library first; external sources only for non-video assets.

    AUTOMATED EXTERNAL VIDEO SEARCH IS DISABLED (owner media rules, 2026-10-11):
    no web, LLM or catalogue search runs for a video and no request is sent. A
    video the library does not hold is answered here, without I/O, as
    NO_LIBRARY_VIDEO ("No internal video available -> + Add Video"); the doctor
    may add an address through the Add Video flow (doctor_media_url).
    """
    # Internal SQL finishes and releases its session before external I/O.
    found = await internal_read(requests)
    missing = [r for r in requests if not found.get(r.request_id) and r.asset_type != 'video']
    external_rows = await (external or PublicAssetDiscovery()).lookup_assets(missing) if missing else []
    by_id = {r.request_id: r for r in external_rows}

    def unfound(r):
        if r.asset_type == 'video':
            return AssetLookup(r.request_id, NO_LIBRARY_VIDEO, 'none', detail='doctor_may_add_url',
                               internal_state='NOT_FOUND', external_state=EXTERNAL_VIDEO_SEARCH_DISABLED)
        return replace(by_id.get(r.request_id, AssetLookup(r.request_id, 'UNAVAILABLE', 'none',
                                                           detail='missing_lookup_receipt')),
                       internal_state='NOT_FOUND')

    return [AssetLookup(r.request_id, 'DISCOVERED_UNREVIEWED', 'shared_internal_media', found[r.request_id],
                        internal_state='DISCOVERED_UNREVIEWED', external_state='NOT_SEARCHED')
            if found.get(r.request_id) else unfound(r) for r in requests]
