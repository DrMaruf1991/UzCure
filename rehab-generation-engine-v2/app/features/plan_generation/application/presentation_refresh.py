"""Translate one explicitly edited master without authoring new clinical content."""
from copy import deepcopy
import json
from types import SimpleNamespace

from pydantic import ValidationError

from app.core.phi_deid import deidentify
from app.features.plan_generation.domain.entities import GeneratedPlan
from app.features.plan_generation.policy import engine as policy_engine
from .plan_presentations import (
    LANGUAGES, _authored_texts, _verified_texts, empty_presentations,
    materialize_presentation, pending_localized_edit, presented_schema_valid, registry_proofs, reusable_texts,
    reusable_numeric_evidence,
)

PRESENTATION_DISPATCH_FIELDS = ("master_revision", "source", "translations")


class PresentationRefreshRefused(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _assert_private_text_safe(value, known_identifiers):
    if isinstance(value, dict):
        for text in value.values():
            _assert_private_text_safe(text, known_identifiers)
    elif isinstance(value, list):
        for text in value:
            _assert_private_text_safe(text, known_identifiers)
    elif isinstance(value, str):
        if deidentify(value, keep_dates=True, known_identifiers=known_identifiers) != value:
            raise PresentationRefreshRefused("PRESENTATION_REFRESH_PRIVACY_REFUSED")


def _valid_body(body):
    try:
        GeneratedPlan.model_validate(body)
        return True
    except ValidationError:
        return False


async def refresh_master_presentations(*, master: dict, requested_language: str,
                                      call, record, deadline: float,
                                      policy, provider: str, known_identifiers=(),
                                      previous_presentations: dict | None = None,
                                      normalized: dict | None = None) -> dict:
    """Caller owns durable operation identity, quota, checkpoint and compare-and-set.

    The policy must explicitly classify the actual presentation payload keys.
    Unknown classification refuses dispatch; a generation's old permit cannot
    authorize a newly edited narrative. Text is never silently redacted here.

    `previous_presentations` is the invalidated set the edit left: the verified
    sentences it carries for the exact English this master still states are
    reused, so only changed or new sentences are translated and verified.

    A master holding a doctor's localized edit (localized_edit.py) is first put
    into verified English; the presentations are then built for that English
    master, which the caller publishes in place of the pending one. `normalized`
    receives {"master": the English master, "provenance": the doctor's words,
    their language and the English}. A normalization that does not verify
    refuses the whole refresh: nothing pending reaches a presentation.
    """
    snapshot = deepcopy(master)
    pending_snapshot = snapshot if pending_localized_edit(snapshot) else None
    try:
        if pending_snapshot is None:
            views = empty_presentations(snapshot, requested_language)
            body = materialize_presentation(snapshot, views["presentations"]["en"], expected_language="en")
            if not _valid_body(body):
                raise ValueError("invalid body")
    except (ValueError, KeyError, TypeError):
        raise PresentationRefreshRefused("PRESENTATION_REFRESH_MASTER_INVALID") from None
    identifiers = tuple(known_identifiers)
    _assert_private_text_safe(_authored_texts(snapshot), identifiers)
    privacy_refused = False

    async def guarded_call(request):
        nonlocal privacy_refused
        payload = json.loads(request.user_message)
        if not isinstance(payload, dict):
            raise PresentationRefreshRefused("PRESENTATION_REFRESH_POLICY_REFUSED")
        actual_permitted, _ = policy_engine.provider_dispatch_permitted(policy, provider=provider,
            classifications=[{"field": key, "classification": policy.classification_of(key)}
                             for key in payload])
        if not actual_permitted:
            raise PresentationRefreshRefused("PRESENTATION_REFRESH_POLICY_REFUSED")
        try:
            _assert_private_text_safe(payload, identifiers)
        except PresentationRefreshRefused:
            privacy_refused = True
            raise
        return await call(request)

    # THE MINIMUM TO PROPAGATE AN EDIT (presentation_propagation.py): no request
    # when no presented sentence changed, otherwise one translation request and
    # one independent equivalence check for every changed sentence and language.
    from .presentation_propagation import PropagationRefused, propagate

    reuse = {}
    if isinstance(previous_presentations, dict) and previous_presentations.get("master_revision") == snapshot.get("revision"):
        for language in LANGUAGES[1:]:
            reuse[language] = reusable_texts(snapshot, _verified_texts(snapshot, previous_presentations, language) or {})
    try:
        views, final, provenance = await propagate(
            master=snapshot, requested=requested_language, reuse=reuse, call=guarded_call, record=record,
            outcome=SimpleNamespace(calls=[]), deadline=deadline, validate_body=presented_schema_valid,
            registry_proofs={language: registry_proofs(previous_presentations or {}, language)
                             for language in LANGUAGES[1:]},
            numeric_evidence=reusable_numeric_evidence(snapshot, previous_presentations or {}),
            # The one writer of the complete view set carries the doctor-facing review scope
            # (and applies a checked review attestation to it); nothing is re-attached here.
            review=(previous_presentations or {}).get("review") if isinstance(previous_presentations, dict) else None)
    except PropagationRefused as refused:
        if privacy_refused:
            raise PresentationRefreshRefused("PRESENTATION_REFRESH_PRIVACY_REFUSED") from None
        raise PresentationRefreshRefused(refused.code) from None
    if pending_snapshot is not None:
        body = materialize_presentation(final, empty_presentations(final, requested_language)["presentations"]["en"],
                                        expected_language="en")
        if not _valid_body(body):
            raise PresentationRefreshRefused("PRESENTATION_REFRESH_MASTER_INVALID")
        if normalized is not None:
            normalized["master"] = final
            normalized["provenance"] = provenance
    if privacy_refused:
        raise PresentationRefreshRefused("PRESENTATION_REFRESH_PRIVACY_REFUSED")
    return views
