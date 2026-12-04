"""Final egress guard for every query string sent to an external evidence source.

WHY (audit R7). Outbound literature terms are composed from the assessor's
(LLM Call 1) query fields. That model reads the de-identified case, but
de-identification keeps calendar dates (`keep_dates=True`) and cannot see an
unlabelled name the record does not hold, so a date of birth, a phone-shaped
number or a name could be echoed into `condition`/`intervention`/`drugs` and
leave for NCBI or openFDA in a URL. This module is the last check before the
request: it refuses, it never rewrites.

STRUCTURAL BY CHARTER: no clinical vocabulary. A query passes only when
  * every character is in a fixed character allowlist (Latin letters, digits,
    space and the punctuation PubMed grammar and clinical terms use), and
  * it holds no identifier shape: e-mail, calendar date, passport-style id,
    an unbroken run of 7+ digits, or a phone-shaped number group, and
  * no token matches the current patient's identity (record names), when a
    `patient_identity_scope` is active.

A refusal is logged by reason only; the refused text is never logged.
"""

from __future__ import annotations

import contextvars
import logging
import re
from contextlib import contextmanager
from typing import Iterable, Iterator

from app.core import phi_deid

logger = logging.getLogger(__name__)


class OutboundQueryRefused(ValueError):
    """Raised when a query would carry an identifier shape. Message holds the reason only."""

    def __init__(self, reason: str) -> None:
        super().__init__(f"outbound query refused: {reason}")
        self.reason = reason


_IDENTITY: contextvars.ContextVar[tuple[str, ...]] = contextvars.ContextVar(
    "outbound_patient_identity", default=()
)


@contextmanager
def patient_identity_scope(known_identifiers: Iterable[str] | None) -> Iterator[None]:
    """Make the patient's record names visible to the guard for this context (and tasks it spawns)."""
    token = _IDENTITY.set(tuple(str(item) for item in (known_identifiers or ()) if item))
    try:
        yield
    finally:
        _IDENTITY.reset(token)


# Characters a literature term may contain: PubMed grammar (quotes, field
# tags such as [Title/Abstract], ranges) and clinical-term punctuation. Anything
# else ('@', '#', '$', '~', '_', '|', every non-Latin letter) is refused.
_ALLOWED_PUNCT = set(" -()',./+&;%<>=\"[]:*")

_PHONE_GROUP = re.compile(r"\+?(?:\(\d{1,4}\)[ .-]?)?\d{1,4}(?:[ .-]\d{1,4}){2,}")
_LONG_DIGITS = re.compile(r"\d{7,}")


def _char_allowed(ch: str) -> bool:
    if ch in _ALLOWED_PUNCT or ch.isdigit() and ch.isascii():
        return True
    return ch.isalpha() and ch.isascii()


def refusal_reason(text: str, known_identifiers: Iterable[str] | None = None) -> str | None:
    """None if `text` may leave; otherwise a fixed, PHI-free reason key."""
    text = text or ""
    if any(not _char_allowed(ch) for ch in text):
        return "character_outside_allowlist"
    return identifier_reason(text, known_identifiers)


def identifier_reason(text: str, known_identifiers: Iterable[str] | None = None) -> str | None:
    """The identifier checks alone (no character allowlist), for prose such as an
    embedding query: e-mail, date, id number, phone, the patient's record names."""
    text = text or ""
    if phi_deid._EMAIL.search(text):
        return "email"
    if phi_deid._DATE_NUMERIC.search(text) or phi_deid._DATE_ALPHA.search(text):
        return "date"
    if phi_deid._PASSPORT.search(text):
        return "id_number"
    if _LONG_DIGITS.search(text):
        return "id_number"
    for match in _PHONE_GROUP.finditer(text):
        if phi_deid._is_phone_shaped(match.group(0)):
            return "phone"
    identity = tuple(known_identifiers) if known_identifiers is not None else _IDENTITY.get()
    parts = phi_deid._identity_parts(identity)
    if parts:
        for token in phi_deid._NAME_TOKEN.findall(text):
            if phi_deid._matches_identity(token, parts):
                return "patient_identity"
    return None


def assert_outbound_safe(*texts: str, source: str) -> None:
    """Raise OutboundQueryRefused (and log the reason, never the text) if any part is unsafe."""
    for text in texts:
        reason = refusal_reason(text)
        if reason is not None:
            logger.warning("outbound_query_refused source=%s reason=%s", source, reason)
            raise OutboundQueryRefused(reason)
