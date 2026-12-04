"""Typed missing assets, separate from the clinical fit of an exercise.

Discovery never authorizes clinical content or media. Existing exercise identity,
instructions and approved media are unchanged; found assets remain quarantined.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Literal, Mapping, Protocol, Sequence

from app.core.exercise_locale import stored_instruction

AssetType = Literal['exercise', 'instruction', 'video']
ASSET_DISCOVERY_CONTRACT_VERSION = "public-sources-quarantined/2"


@dataclass(frozen=True)
class AssetRequest:
    asset_type: AssetType
    registry_id: str
    query: str
    language: str | None = None
    paths: tuple[str, ...] = ()

    @property
    def request_id(self) -> str:
        identity = f'{self.asset_type}|{self.registry_id}|{self.language or ""}|{self.query}'
        return hashlib.sha256(identity.encode()).hexdigest()[:24]

    def public_query(self) -> dict[str, Any]:
        # Only public registry identity goes to a configured catalogue. No
        # patient need text, source facts, job IDs or clinical-case text.
        return dict(request_id=self.request_id, asset_type=self.asset_type,
                    registry_id=self.registry_id, query=self.query, language=self.language)


@dataclass(frozen=True)
class AssetLookup:
    request_id: str
    state: str
    source: str
    assets: tuple[dict[str, Any], ...] = ()
    detail: str | None = None
    internal_state: str = 'NOT_SEARCHED'
    external_state: str = 'NOT_SEARCHED'
    source_requests: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return dict(request_id=self.request_id, state=self.state, source=self.source,
                    assets=[dict(a) for a in self.assets], detail=self.detail,
                    internal_state=self.internal_state, external_state=self.external_state,
                    source_requests=[dict(row) for row in self.source_requests])


class AssetSearchPort(Protocol):
    async def lookup_assets(self, requests: Sequence[AssetRequest]) -> list[AssetLookup]: ...


#: The media states in which an occurrence's video is deliverable or needs none (bind_media).
_DELIVERABLE_MEDIA_STATES = frozenset({'BOUND', 'NOT_REQUIRED'})


def missing_registry_assets(plan: Mapping[str, Any], registry: Mapping[str, Any], *,
                            languages: Sequence[str] = ('en', 'ru', 'uz-Latn', 'uz-Cyrl'),
                            gap_queries: Mapping[str, str] | None = None,
                            media_bindings: Sequence[Mapping[str, Any]] | None = None,
                            kinds: Sequence[str] = ('exercise', 'instruction', 'video')) -> list[dict[str, Any]]:
    """Detect absent assets without relabelling a useful exercise as a gap.

    Missing instructions are checked per locale; an authored fallback never
    proves the registry instruction was retrieved.

    A VIDEO IS MISSING ONLY WHEN IT IS NOT DELIVERABLE (ROOT V2). Whether an
    occurrence's video is deliverable is known only after admission, from its
    final binding (`media_bindings`, bind_media's ledger): every occurrence not
    BOUND or NOT_REQUIRED - a refused reviewed video, an unreviewed one, an
    exercise with no library row - is a video gap. Without bindings (before
    admission) no video is judged missing; the row's `has_verified_video` is
    never the test (staging: 12 of 24 refused reviewed videos reached no gap).
    """
    wanted = frozenset(kinds)
    undeliverable = None if media_bindings is None else {
        str(b.get('claim_path') or '') for b in media_bindings
        if isinstance(b, Mapping) and b.get('media_state') not in _DELIVERABLE_MEDIA_STATES
    }
    requests: dict[tuple[str, str, str | None], dict[str, Any]] = {}
    for pi, phase in enumerate(plan.get('phases') or []):
        for ei, exercise in enumerate(phase.get('exercises') or []):
            identifier = str(exercise.get('exercise_id') or exercise.get('registry_id') or '')
            row = registry.get(identifier)
            path = f'phases.{pi}.exercises.{ei}'
            if row is None:
                # Only an admitted gap's intervention may become a public query.
                # Never infer a search from authored patient-specific prose.
                need_id = str(exercise.get('need_id') or '')
                query = str((gap_queries or {}).get(need_id) or '').strip()
                for kind in ('exercise', 'video'):
                    if kind not in wanted or (kind == 'video' and (undeliverable is None or path not in undeliverable)):
                        continue
                    key = ('gap:' + need_id + ':' + query, kind, None)
                    item = requests.setdefault(key, dict(asset_type=kind, registry_id='',
                        query=query, language=None, need_id=need_id, paths=[]))
                    item['paths'].append(path)
                continue
            absent = [('instruction', lang) for lang in languages
                      if 'instruction' in wanted and not stored_instruction(getattr(row, 'instructions', None), lang)]
            if 'video' in wanted and undeliverable is not None and path in undeliverable:
                absent.append(('video', None))
            for kind, language in absent:
                key = (identifier, kind, language)
                item = requests.setdefault(key, dict(asset_type=kind, registry_id=identifier,
                    query=row.canonical_name, language=language, paths=[]))
                item['paths'].append(path)
    return list(requests.values())


async def discover_missing_assets(repo: Any, plan: Mapping[str, Any], registry: Mapping[str, Any], *,
                                  languages: Sequence[str] = ('en', 'ru', 'uz-Latn', 'uz-Cyrl'),
                                  deadline: float | None = None, gap_queries: Mapping[str, str] | None = None,
                                  known_identifiers: Sequence[str] = (),
                                  media_bindings: Sequence[Mapping[str, Any]] | None = None,
                                  kinds: Sequence[str] = ('exercise', 'instruction', 'video')) -> list[dict[str, Any]]:
    requested = missing_registry_assets(plan, registry, languages=languages, gap_queries=gap_queries,
                                        media_bindings=media_bindings, kinds=kinds)
    if not requested:
        return []
    requests = [AssetRequest(item['asset_type'], item['registry_id'], item['query'], item['language'], tuple(item['paths']))
                for item in requested]
    from app.core.phi_deid import deidentify
    blocked = {}
    for item, request in zip(requested, requests):
        if not request.query:
            blocked[request.request_id] = AssetLookup(request.request_id, 'NOT_SEARCHED_QUERY_UNBOUND', 'none')
        elif not item['registry_id'] and deidentify(request.query, known_identifiers=known_identifiers) != request.query:
            blocked[request.request_id] = AssetLookup(request.request_id, 'NOT_SEARCHED_PRIVACY', 'none')
    searchable = [r for r in requests if r.request_id not in blocked]
    from app.features.plan_generation.application.dispatch_budget import generation_seconds_remaining, VERIFY_RESERVE_SECONDS
    remaining = generation_seconds_remaining(deadline)
    lookup = getattr(repo, 'lookup_assets', None)
    if remaining is not None and remaining <= VERIFY_RESERVE_SECONDS + 5.0:
        return [{**item, **AssetLookup(r.request_id, 'NOT_SEARCHED_DEADLINE', 'none',
                 detail='verification_budget_reserved').to_dict()} for item, r in zip(requested, requests)]
    if lookup is None:
        receipts = [AssetLookup(r.request_id, 'NOT_CONFIGURED', 'none', detail='asset_lookup_unavailable') for r in requests]
    else:
        try:
            receipts = await lookup(searchable) if searchable else []
        except Exception as exc:
            # Discovery availability is not a clinical judgement; retain the
            # exercise and disclose the unavailable lookup. Cancellation is a
            # BaseException and continues to the enclosing job deadline.
            receipts = [AssetLookup(r.request_id, 'UNAVAILABLE', 'none', detail=type(exc).__name__) for r in requests]
    by_id = {**{item.request_id: item for item in receipts}, **blocked}
    return [{**item, **by_id.get(r.request_id, AssetLookup(r.request_id, 'UNAVAILABLE', 'none',
             detail='lookup_receipt_missing')).to_dict()} for item, r in zip(requested, requests)]


def delivered_asset_receipts(receipts: Sequence[Mapping[str, Any]], plan: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Bind discovered sources to final retained occurrences before artifact signing."""
    from copy import deepcopy
    result = []
    for receipt in receipts:
        value = deepcopy(dict(receipt))
        paths = []
        for pi, phase in enumerate(plan.get('phases') or []):
            for ei, exercise in enumerate(phase.get('exercises') or []):
                identifier = str(exercise.get('exercise_id') or '')
                matches = (identifier == value['registry_id'] if value.get('registry_id') else
                    not identifier and bool(value.get('need_id')) and exercise.get('need_id') == value['need_id'])
                if matches:
                    paths.append(f'phases.{pi}.exercises.{ei}')
        value['delivered_paths'] = paths
        result.append(value)
    return result
