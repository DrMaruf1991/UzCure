"""Bounded public-source discovery; candidates never become clinical authority.

PMC's permitted OAI API supplies an open-access source document, not a
validated exercise instruction or translated variant. Only public registry
identities or privacy-checked, admitted gap intervention terms leave the
application. No media is downloaded.

NO VIDEO SEARCH (owner media rules, 2026-10-11). The Wikimedia Commons video
step is removed: it was permission-blocked on every staging plan (10/10
BLOCKED_PERMISSION receipts, 0 requests) and the owner disabled automated
external video search. A video request here is UNSUPPORTED_ASSET_TYPE; the
caller never sends one (asset_discovery.lookup_assets_with_internal_first).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import threading
import time
import uuid
from dataclasses import replace
from datetime import datetime, timezone
from urllib.parse import urlencode, urlsplit

from xml.etree import ElementTree

from app.features.plan_generation.application.registry_assets import AssetLookup
from app.features.plan_generation.infrastructure.media_ingestion import (
    _connection, _resolve_before_deadline, validate_remote_url,
)
from .retrieval_permissions import (
    ACCESS, STORAGE, PMC_SEARCH, SourceIdentity, require_source_use,
)
from .source_permission_repo import PermissionAuthorityError

PUBLIC_SOURCE_HOSTS = frozenset({"eutils.ncbi.nlm.nih.gov", "pmc.ncbi.nlm.nih.gov"})
MAX_SOURCE_BYTES = 2 * 1024 * 1024
MAX_SOURCE_GROUPS = 3
MAX_SECONDS = 5.0


def _source_xml(body):
    # OAI responses are UTF-8. Reject DTD/entity declarations rather than let
    # an external source expand entities or request any external resource.
    text = body.decode("utf-8-sig")
    if "\x00" in text or "<!DOCTYPE" in text or "<!ENTITY" in text:
        raise ValueError("asset_source_xml_declaration")
    return ElementTree.fromstring(text)


def public_source_get(url: str, deadline: float) -> bytes:
    """Pinned-IP TLS, exact permitted hosts, no redirects/proxies/cookie jar."""
    normalized, host = validate_remote_url(url)
    if host not in PUBLIC_SOURCE_HOSTS:
        raise ValueError("unpermitted_asset_source")
    if host.endswith("ncbi.nlm.nih.gov"):
        from app.services.rehab.ncbi_rate_limiter import get_ncbi_rate_limiter
        get_ncbi_rate_limiter().acquire_sync(max_wait=max(0, deadline - time.monotonic()))
    addresses = _resolve_before_deadline(host, max(0, deadline - time.monotonic()))
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("asset_source_deadline")
    connection = _connection(host, tuple(addresses), remaining)
    response = None
    def interrupt():
        import socket
        transport = getattr(connection, "sock", None)
        if transport is None and response is not None:
            transport = getattr(getattr(getattr(response, "fp", None), "raw", None), "_sock", None)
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
        parsed = urlsplit(normalized)
        target = parsed.path + ("?" + parsed.query if parsed.query else "")
        # Reuse the configured NCBI identity together with its shared rate
        # budget. It never enters receipts, exceptions, or source URLs.
        if host == "eutils.ncbi.nlm.nih.gov":
            from app.core.config import get_settings
            key = getattr(get_settings(), "NCBI_API_KEY", None)
            if key:
                target += "&" + urlencode({"api_key": key})
        connection.request("GET", target, headers={
            "Accept": "application/json, application/xml, text/xml",
            "Accept-Encoding": "identity",
            "User-Agent": "UzCure-AssetDiscovery/1.0 (https://uzcure.com)",
        })
        response = connection.getresponse()
        if response.status != 200:
            raise ValueError(f"asset_source_http_{response.status}")
        if (response.getheader("Content-Encoding") or "identity").lower() != "identity":
            raise ValueError("asset_source_encoding")
        body = response.read(MAX_SOURCE_BYTES + 1)
        if len(body) > MAX_SOURCE_BYTES:
            raise ValueError("asset_source_size")
        return body
    finally:
        timer.cancel()
        if response is not None:
            response.close()
        connection.close()


def _base(request, role, source_url):
    validate_remote_url(source_url)
    return dict(asset_type=request.asset_type, registry_id=request.registry_id,
                candidate_role=role, source_url=source_url, requested_language=request.language,
                clinical_review_state="UNREVIEWED", license_state="UNVERIFIED",
                association="unreviewed_search_result", state="QUARANTINED")


class PublicAssetDiscovery:
    def __init__(self, *, fetch=None, seconds=MAX_SECONDS, permission_use=None):
        self.fetch = fetch or public_source_get
        self.seconds = min(MAX_SECONDS, max(0, seconds))
        self.permission_use = permission_use

    async def authorize_asset_receipts(self, receipts):
        """Replay measured server receipts without a new provider request."""
        from app.core.db_thread import db_in_thread
        for receipt in receipts:
            attempts = receipt.source_requests
            if receipt.assets and not attempts:
                raise PermissionAuthorityError("Historical source candidate has no measured permission receipt")
            for attempt in attempts:
                if attempt.get("state") == "HTTP_200":
                    authority = require_source_use(self.permission_use)
                    await db_in_thread(lambda: authority.recheck_response(
                        attempt.get("permission_receipt"), content_sha256=attempt.get("response_sha256"),
                    ))

    async def lookup_assets(self, requests):
        # Requested translations of one registry instruction share a source
        # lookup; the source language is retained, never stamped as requested.
        deadline = time.monotonic() + self.seconds
        groups = {}
        for request in requests:
            groups.setdefault((request.asset_type, request.registry_id, request.query), []).append(request)
        receipts = []
        for index, group in enumerate(groups.values()):
            request = group[0]
            if index >= MAX_SOURCE_GROUPS or time.monotonic() >= deadline:
                state = "NOT_SEARCHED_DEADLINE" if time.monotonic() >= deadline else "NOT_SEARCHED_BUDGET"
                receipts.extend(AssetLookup(r.request_id, state, "public_asset_sources", external_state=state) for r in group)
                continue
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(self._lookup, request, deadline),
                    timeout=max(0, deadline - time.monotonic()),
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                result = AssetLookup(request.request_id, "UNAVAILABLE", "public_asset_sources",
                                     detail=type(exc).__name__, external_state="UNAVAILABLE")
            for item in group:
                assets = tuple({**asset, "requested_language": item.language} for asset in result.assets)
                state = result.state
                if state == "SOURCE_DOCUMENTS_FOUND" and not any(a.get("source_language") == item.language for a in assets):
                    state = "SOURCE_DOCUMENTS_FOUND_LOCALE_MISSING"
                receipts.append(replace(result, request_id=item.request_id, state=state, assets=assets, external_state=state))
        return receipts

    def _lookup(self, request, deadline):
        attempts = []
        def get(url, identity):
            authority = require_source_use(self.permission_use)
            decision = authority.check(identity, ACCESS, stage="source-access")
            permitted_deadline = deadline
            if decision.recheck_at is not None:
                permitted_deadline = min(deadline, time.monotonic() + max(
                    0, (decision.recheck_at - datetime.now(timezone.utc)).total_seconds(),
                ))
            started = time.monotonic()
            attempt = dict(attempt_id=uuid.uuid4().hex, request_sha256=hashlib.sha256(url.encode()).hexdigest(), source_url=url)
            try:
                body = self.fetch(url, permitted_deadline)
                attempt.update(state="HTTP_200", response_bytes=len(body), response_sha256=hashlib.sha256(body).hexdigest())
                _, receipt = authority.check_with_receipt(identity, STORAGE, content=body, stage="source-response-storage")
                attempt["permission_receipt"] = receipt
                return body
            except Exception as exc:
                attempt.update(state="UNAVAILABLE", error=type(exc).__name__)
                raise
            finally:
                attempt["latency_ms"] = round((time.monotonic() - started) * 1000)
                attempts.append(attempt)
        query = request.query.strip().replace('"', "")
        if not query or len(query) > 300:
            return AssetLookup(request.request_id, "INVALID_QUERY", "public_asset_sources", external_state="NOT_SEARCHED")
        try:
            if request.asset_type in {"instruction", "exercise"}:
                source = "pmc_open_access"
                url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi?" + urlencode(dict(
                    db="pmc", term=f'"{query}" AND open access[filter]', retmode="json", retmax=1, sort="relevance"))
                search = json.loads(get(url, PMC_SEARCH)).get("esearchresult")
                if not isinstance(search, dict) or "idlist" not in search or search.get("ERROR"):
                    raise ValueError("pmc_search_response")
                assets = []
                state = "NOT_FOUND"
                for identifier in search["idlist"]:
                    if not isinstance(identifier, str) or not identifier.isdecimal():
                        raise ValueError("pmc_identifier")
                    full_url = "https://pmc.ncbi.nlm.nih.gov/api/oai/v1/mh/?" + urlencode(dict(
                        verb="GetRecord", identifier="oai:pubmedcentral.nih.gov:" + identifier, metadataPrefix="pmc"))
                    identity = SourceIdentity(
                        "ncbi_pmc", "oai-source-document", "PMC" + identifier,
                        "oai-pmc/1", full_url,
                    )
                    body = get(full_url, identity)
                    document = _source_xml(body)
                    nodes = list(document.iter())
                    def local(node):
                        return node.tag.rsplit("}", 1)[-1]
                    articles = [n for n in nodes if local(n) == "article"]
                    if len(articles) != 1 or any(local(n) == "error" for n in nodes):
                        raise ValueError("pmc_fulltext_response")
                    article = articles[0]
                    front = next((n for n in article if local(n) == "front"), None)
                    front_nodes = list(front.iter()) if front is not None else []
                    ids = {"".join(n.itertext()).strip().removeprefix("PMC") for n in front_nodes
                           if local(n) == "article-id" and n.get("pub-id-type") in {"pmc", "pmcid"}}
                    if identifier not in ids:
                        raise ValueError("pmc_source_identity_mismatch")
                    if article.get("article-type") == "retraction" or any(
                        local(n) == "related-article" and n.get("related-article-type") == "retracted-article" for n in nodes
                    ):
                        state = "SOURCE_RETRACTED"
                        continue
                    source_url = f"https://pmc.ncbi.nlm.nih.gov/articles/PMC{identifier}/"
                    asset = _base(request, "instruction_source_document" if request.asset_type == "instruction" else "exercise_source_document", source_url)
                    titles = [" ".join(n.itertext()).strip() for n in nodes if local(n) == "article-title"]
                    licenses = [{"attributes": dict(n.attrib), "statement": " ".join(n.itertext()).strip()} for n in nodes if local(n) == "license"]
                    # Exact phrase matching is a source excerpt selector, never
                    # a determination that this paragraph gives instructions.
                    passages = [" ".join(n.itertext()).strip() for n in nodes if local(n) == "p"]
                    matches = [p for p in passages if query.casefold() in p.casefold()]
                    excerpt = next((p for p in matches if len(p) <= 12000), None)
                    asset.update(source=source, source_record_id="PMC" + identifier,
                                 source_version=next(("".join(n.itertext()).strip() for n in front_nodes
                                     if local(n) == "article-id" and n.get("pub-id-type") == "pmcid-ver"), None),
                                 source_language=article.get("{http://www.w3.org/XML/1998/namespace}lang"),
                                 title=titles[0] if titles else None, source_rights_metadata=licenses,
                                 source_excerpt=excerpt, excerpt_selection="first_complete_exact_registry_phrase_paragraph",
                                 source_retraction_state="NOT_ESTABLISHED", source_fulltext_url=full_url,
                                 source_document_sha256=attempts[-1]["response_sha256"],
                                 instructions_provided=False, content_sha256=None)
                    assets.append(asset)
                    state = "SOURCE_DOCUMENTS_FOUND"
            else:
                return AssetLookup(request.request_id, "UNSUPPORTED_ASSET_TYPE", "public_asset_sources")
            return AssetLookup(request.request_id, state, source, tuple(assets), external_state=state, source_requests=tuple(attempts))
        except PermissionAuthorityError:
            return AssetLookup(request.request_id, "BLOCKED_PERMISSION", "public_asset_sources",
                               detail="current_source_authority_unavailable",
                               external_state="BLOCKED_PERMISSION", source_requests=tuple(attempts))
        except Exception as exc:
            return AssetLookup(request.request_id, "UNAVAILABLE", "public_asset_sources", detail=type(exc).__name__,
                               external_state="UNAVAILABLE", source_requests=tuple(attempts))
