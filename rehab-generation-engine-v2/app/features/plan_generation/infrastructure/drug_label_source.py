"""Regulatory drug labels as a validated evidence source (B2B, SPEC-SOURCES).

MEASURED NEED (replayed staging corpus, 24 jobs, 2026-10-04): 18 jobs name 78
medication facts; Call 1 asked a medication question in 3 of them (46
questions in all); `drug_interactions` was authored in 0 of 22 plans. A
medicine's interactions, warnings / precautions and adverse reactions are
published in its regulatory label, not as systematic reviews: the PubMed
default filter (SR/RCT/MA/guideline, 10 years) cannot return them.

THE SOURCE. openFDA drug labeling (https://api.fda.gov/drug/label.json): the
FDA's structured product labeling (SPL), the same documents DailyMed
publishes, one JSON record per label version with its `set_id`, `version`
and `effective_time`, and the label's sections as text.

PERMISSIONS (recorded on every audit row and every article): openFDA data is
public domain (CC0 1.0, https://open.fda.gov/license/); attribution is
requested, not required; automated access is permitted (rate limits without a
key: 240 requests per minute, 1,000 per day per IP; with a key 120,000 per
day). Nothing proprietary is stored or redistributed.

WHAT THIS ADAPTER NEVER DOES: it chooses no drug (the drugs are Call 1's,
`evidence_queries[].drugs`), judges no interaction, and writes no text. It
returns the label's own section text, cited by set id and version, and the
verifier (Call 3) still decides whether an authored claim is supported by it.
A failed or empty lookup is recorded and is never an outage: PubMed remains
the primary source and an unanswered question is a disclosed gap.

Zero network in tests: the transport is injected (tests/unit/test_drug_label_source.py).
The first real call is verified only at the milestone run.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import os
import re
import time
from functools import lru_cache
from asyncio import CancelledError
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Sequence
from urllib.parse import quote
from uuid import uuid4

from app.features.plan_generation.application.ports import (
    DrugLabelLookup, DrugLabelLookupCancelled, EvidenceArticle,
)
from .source_permission_repo import PermissionAuthorityError

logger = logging.getLogger(__name__)

OPENFDA_LABEL_ENDPOINT = "https://api.fda.gov/drug/label.json"
DAILYMED_SETID_URL = "https://dailymed.nlm.nih.gov/dailymed/lookup.cfm?setid={set_id}"
SOURCE_ID = "openfda_drug_label"
# The id an article from this source carries where a PubMed article carries its PMID.
LABEL_ID_PREFIX = "fdalabel:"

SOURCE_PERMISSIONS: dict[str, dict[str, str]] = {
    SOURCE_ID: {
        "publisher": "U.S. Food and Drug Administration (openFDA drug labeling, SPL)",
        "license": "public domain, CC0 1.0 (https://open.fda.gov/license/)",
        "attribution": "requested, not required",
        "automated_access": "permitted; 240 requests/min and 1,000/day per IP without a key",
        "redistribution": "permitted",
    },
    "pubmed": {
        "publisher": "U.S. National Library of Medicine (PubMed / NCBI E-utilities)",
        "license": "abstracts are the publishers'; citations and PMIDs are public; used under the "
                   "E-utilities usage policy (https://www.ncbi.nlm.nih.gov/books/NBK25497/)",
        "attribution": "PMID and URL cited",
        "automated_access": "permitted; 3 requests/s without a key, 10 with one",
        "redistribution": "abstract text is not republished outside the plan's evidence record",
    },
}

# The label sections a medication safety question can be grounded in. SPL
# section names (openFDA field names), not clinical content.
LABEL_SECTIONS: tuple[str, ...] = (
    "drug_interactions",
    "warnings_and_cautions",
    "warnings",
    "precautions",
    "contraindications",
    "adverse_reactions",
)
# One passage per label section is bounded like a PubMed abstract.
_SECTION_CHARS = 4000
# No per-question bound on medicines. A bound of 4 left the 5th and later
# medicines of every label question unread (staging 092c21f0: amlodipine and
# furosemide, both on openFDA) and each became a doctor-review finding raised
# against the engine's own limit. The case's medicine list bounds the lookups;
# the shared rate limiter and the cross-question memo bound the requests.


@dataclass(frozen=True)
class LabelSection:
    set_id: str
    version: str
    effective_time: str
    generic_name: str
    section: str
    text: str
    shortened: bool = False

    @property
    def evidence_id(self) -> str:
        return f"{LABEL_ID_PREFIX}{self.set_id}:v{self.version}:{self.section}"

    @property
    def url(self) -> str:
        return DAILYMED_SETID_URL.format(set_id=self.set_id)


# (url, params) -> (status, json) or (status, json, headers); injected so no test
# touches the network. Headers carry Retry-After on a 429.
Transport = Callable[[str, Mapping[str, str]], Awaitable[tuple]]

# openFDA pacing (external audit 2026-10-10). Root: PubMed drew every request
# from the shared Redis limiter and honoured 429 Retry-After, while openFDA had
# neither, so concurrent label lookups across workers could exceed openFDA's
# 240/min per-IP budget and a 429 was recorded as a plain failure. Invariant:
# every openFDA request draws from ONE shared budget (the same limiter classes
# PubMed uses, its own key), a 429 publishes its cooldown to peers and is
# retried only within a bounded wait, and a label lookup never fails the job.
_OPENFDA_RATE_PER_SEC = 4.0  # 240 requests/minute without a key
_OPENFDA_THROTTLE_BUDGET_S = 12.0
_OPENFDA_THROTTLE_MAX_ATTEMPTS = 4
_OPENFDA_BACKOFF_BASE_S = 0.5


@lru_cache(maxsize=1)
def get_openfda_rate_limiter():
    """Process-wide openFDA limiter; shared through Redis when one is configured."""
    from app.services.rehab.ncbi_rate_limiter import NcbiRateLimiter, SharedNcbiRateLimiter

    raw = os.environ.get("OPENFDA_MAX_REQUESTS_PER_SECOND")
    try:
        rate = float(raw) if raw else _OPENFDA_RATE_PER_SEC
    except ValueError:
        rate = _OPENFDA_RATE_PER_SEC
    if not math.isfinite(rate) or rate <= 0:
        rate = _OPENFDA_RATE_PER_SEC
    url = os.environ.get("OPENFDA_RATE_LIMIT_REDIS_URL") or os.environ.get("REDIS_URL")
    if not url:
        return NcbiRateLimiter(rate)
    import redis
    from app.core.config import get_settings

    settings = get_settings()
    if not os.environ.get("OPENFDA_RATE_LIMIT_REDIS_URL"):
        url = settings.build_redis_url()
    api_key = os.environ.get("OPENFDA_API_KEY", "") or ""
    identity = hashlib.sha256(api_key.encode()).hexdigest() if api_key else "unkeyed-egress"
    client = redis.Redis.from_url(url, socket_connect_timeout=3, socket_timeout=3)
    return SharedNcbiRateLimiter(rate, client, f"openfda:pacing:default:{identity}")


def _retry_after_seconds(headers: Any, attempt: int) -> float:
    """Retry-After is a lower bound on the backoff; an unreadable value uses the backoff."""
    from email.utils import parsedate_to_datetime

    fallback = _OPENFDA_BACKOFF_BASE_S * (2 ** attempt)
    raw = None
    if headers is not None:
        try:
            raw = headers.get("retry-after") or headers.get("Retry-After")
        except Exception:  # noqa: BLE001
            raw = None
    if not raw:
        return fallback
    try:
        delay = float(raw)
    except (TypeError, ValueError):
        try:
            delay = parsedate_to_datetime(raw).timestamp() - time.time()
        except (TypeError, ValueError, OverflowError):
            return fallback
    return max(fallback, delay) if math.isfinite(delay) else fallback


# THE ONE IDENTITY OF A LABEL SECTION'S EVIDENCE ID (R1g). `LabelSection.evidence_id`
# builds it; every reader recognises and parses it here, never by its own copy of the
# prefix or the pattern (claim provenance, retrieval permissions and their logging
# each re-implemented it).
LABEL_ID_PATTERN = re.compile(r"fdalabel:([A-Za-z0-9-]{1,80}):v([0-9]{1,10}):([a-z_]{1,40})")


def is_label_evidence_id(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(LABEL_ID_PREFIX)


def parse_label_evidence_id(value: Any) -> tuple[str, str, str] | None:
    """(set_id, version, section) of a well-formed label evidence id, else None."""
    found = LABEL_ID_PATTERN.fullmatch(value) if isinstance(value, str) else None
    return (found[1], found[2], found[3]) if found else None


def _text(value: Any) -> str:
    if isinstance(value, list):
        value = " ".join(str(v) for v in value if isinstance(v, str))
    return " ".join(str(value or "").split())


def _bounded(text: str) -> str:
    """The section within the passage bound, saying so when it was shortened (SILENT-4).

    A section cut without a marker read as the label's WHOLE section: an
    interaction listed after the cut read as one the label does not list.
    """
    from app.services.rehab.passage_bound import bounded_passage

    return bounded_passage(text, _SECTION_CHARS, unit="label section")[0]


def parse_label_record(record: Mapping[str, Any], generic_name: str) -> list[LabelSection]:
    """The record's own sections; nothing without a set id and a version is admitted."""
    set_id = str(record.get("set_id") or "").strip()
    version = str(record.get("version") or "").strip()
    if not set_id or not version:
        return []
    effective = str(record.get("effective_time") or "").strip()
    out = []
    for section in LABEL_SECTIONS:
        text = _text(record.get(section))
        if text:
            out.append(LabelSection(
                set_id, version, effective, generic_name, section, _bounded(text), len(text) > _SECTION_CHARS
            ))
    return out


def label_article(section: LabelSection) -> EvidenceArticle:
    return EvidenceArticle(
        pmid=section.evidence_id,
        title=f"{section.generic_name} - {section.section.replace('_', ' ')} (FDA label, version {section.version})",
        journal="FDA structured product label (openFDA)",
        year=section.effective_time[:4],
        url=section.url,
        source=SOURCE_ID,
        passage=section.text,
        publication_types=("Drug Label",),
        # Retraction does not apply to a label; its currency is its version.
        retraction_status="label_version",
    )


class OpenFDADrugLabelSource:
    """The openFDA drug-label endpoint behind the DrugLabelSource port."""

    def __init__(
        self, transport: Transport | None = None, *, api_key: str | None = None,
        limiter: Any = None, sleep: Callable[[float], Awaitable[None]] | None = None,
    ) -> None:
        self._transport = transport or _httpx_transport
        # The real transport always draws from the shared budget; an injected
        # (test) transport is paced only when a limiter is injected with it.
        self._limiter = limiter if limiter is not None else (None if transport else get_openfda_rate_limiter())
        self._sleep = sleep or asyncio.sleep
        self._api_key = api_key
        self.audit: list[dict[str, Any]] = []

    async def sections_for(self, generic_name: str) -> list[LabelSection]:
        sections, row = await self._sections_for(generic_name, lookup_id=uuid4().hex)
        if row:
            self.audit.append(deepcopy(row))
        return sections

    async def _sections_for(
        self, generic_name: str, *, lookup_id: str
    ) -> tuple[list[LabelSection], dict[str, Any]]:
        name = " ".join(str(generic_name or "").split())
        if not name:
            return [], {}
        # Egress guard (audit R7): the drug name is model output over the case;
        # an identifier shape or the patient's name never leaves. Reason only.
        from app.core.outbound_query_guard import refusal_reason

        refused = refusal_reason(name)
        if refused is not None:
            logger.warning("outbound_query_refused source=%s reason=%s", SOURCE_ID, refused)
            return [], {
                "kind": "drug_label_lookup", "source": SOURCE_ID, "physical_request": False,
                "lookup_id": lookup_id, "outcome": "egress_refused", "egress_refusal_reason": refused,
            }
        params = {"search": f'openfda.generic_name:"{name}"', "limit": "1"}
        if self._api_key:
            params["api_key"] = self._api_key
        started = time.monotonic()
        row: dict[str, Any] = {
            "kind": "drug_label_lookup", "source": SOURCE_ID, "physical_request": True,
            "lookup_id": lookup_id, "dispatch_id": uuid4().hex,
            "generic_name": name, "permissions": dict(SOURCE_PERMISSIONS[SOURCE_ID]),
            "request_url": f"{OPENFDA_LABEL_ENDPOINT}?search={quote(params['search'])}&limit=1",
        }
        try:
            status, body = await self._paced_request(params, row)
        except CancelledError as exc:
            row.update(outcome="cancelled", error_class=type(exc).__name__)
            raise DrugLabelLookupCancelled((row,)) from exc
        except PermissionAuthorityError:
            raise
        except Exception as exc:  # noqa: BLE001 - recorded; never an outage
            row.update(outcome="failed", error_class=type(exc).__name__)
            return [], row
        finally:
            row["duration_ms"] = round((time.monotonic() - started) * 1000, 3)
        if status == 429:
            row.update(outcome="rate_limited", http_status=status)
            return [], row
        if status == 404:
            row.update(outcome="empty", http_status=status)  # openFDA answers 404 for no match
            return [], row
        results = body.get("results") if isinstance(body, Mapping) else None
        if status != 200 or not isinstance(results, list):
            row.update(outcome="failed", http_status=status)
            return [], row
        sections = [s for record in results[:1] if isinstance(record, Mapping)
                    for s in parse_label_record(record, name)]
        row.update(
            outcome="returned" if sections else "empty", http_status=status,
            set_id=sections[0].set_id if sections else None,
            version=sections[0].version if sections else None,
            effective_time=sections[0].effective_time if sections else None,
            sections=[s.section for s in sections],
            sections_shortened=[s.section for s in sections if s.shortened],
            evidence_ids=[s.evidence_id for s in sections],
        )
        return sections, row

    async def _paced_request(self, params: Mapping[str, str], row: dict[str, Any]) -> tuple[int, Any]:
        """One label request through the shared budget; a 429 waits out Retry-After within budget."""
        waited = 0.0
        attempt = 0
        while True:
            if self._limiter is not None:
                # A slot beyond the remaining budget raises: recorded as a failed lookup.
                await self._limiter.acquire_async(max_wait=max(0.0, _OPENFDA_THROTTLE_BUDGET_S - waited))
            result = await self._transport(OPENFDA_LABEL_ENDPOINT, params)
            status, body = result[0], result[1]
            headers = result[2] if len(result) > 2 else None
            row["attempts"] = attempt + 1
            if status != 429:
                return status, body
            delay = _retry_after_seconds(headers, attempt)
            row["retry_after_s"] = round(delay, 3)
            if self._limiter is not None:
                await self._limiter.defer_async(min(delay, _OPENFDA_THROTTLE_BUDGET_S))
            if attempt + 1 >= _OPENFDA_THROTTLE_MAX_ATTEMPTS or waited + delay > _OPENFDA_THROTTLE_BUDGET_S:
                return status, body
            logger.warning("openfda_rate_limited attempt=%s wait_s=%.1f", attempt + 1, delay)
            await self._sleep(delay)
            waited += delay
            row["throttle_waited_s"] = round(waited, 3)
            attempt += 1

    async def articles_for(self, drugs: Sequence[str]) -> list[EvidenceArticle]:
        return list((await self.lookup(drugs)).articles)

    async def lookup(self, drugs: Sequence[str]) -> DrugLabelLookup:
        out: list[EvidenceArticle] = []
        audit: list[dict[str, Any]] = []
        lookup_id = uuid4().hex
        seen: set[str] = set()
        named = list(dict.fromkeys(" ".join(str(d).split()).casefold() for d in drugs if str(d).strip()))
        for drug in named:
            try:
                sections, row = await self._sections_for(drug, lookup_id=lookup_id)
            except DrugLabelLookupCancelled as exc:
                audit.extend(exc.audit)
                self.audit.extend(deepcopy(audit))
                raise DrugLabelLookupCancelled(tuple(deepcopy(audit))) from exc
            if row:
                audit.append(row)
            for section in sections:
                if section.evidence_id not in seen:
                    seen.add(section.evidence_id)
                    out.append(label_article(section))
        # Compatibility/diagnostic aggregate only. The caller receives its
        # own snapshot, never a slice of this shared source-wide log.
        self.audit.extend(deepcopy(audit))
        return DrugLabelLookup(tuple(out), tuple(deepcopy(audit)))


async def _httpx_transport(url: str, params: Mapping[str, str]) -> tuple[int, Any]:
    import httpx
    from .retrieval_permissions import bounded_source_request

    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await bounded_source_request(url, lambda: client.get(url, params=dict(params)))
        try:
            body = response.json()
        except ValueError:
            body = None
        return response.status_code, body, response.headers
