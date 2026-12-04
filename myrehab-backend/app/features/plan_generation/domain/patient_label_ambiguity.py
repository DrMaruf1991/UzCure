"""Patient-label lines that would lose text before dispatch, resolved before it.

A line such as "Patient: john smith, knee pain for 3 weeks." holds a value the
de-identifier cannot split: the name and the clinical clause are not separable
by any rule that knows no clinical vocabulary (app.core.phi_deid). Sending it
would leak the name; withholding it silently loses the clinical clause. Only
the doctor can resolve it, so admission refuses the request and names each such
line by source and line number. For each line the doctor then either

  * confirms it holds no name or other identifier (after removing any), and it
    is sent as written with every clinical fact kept (`release`), or
  * accepts generating without it, and its value is withheld as before
    (`withhold`).

Every decision names a key `<source_id>#<line>#<digest>`, where the digest is a
keyed hash of the line's exact text. A decision therefore applies to that text
only: changed text at the same source and line is a different key and is
refused again, and the digest reveals nothing guessable about the line to the
browser that carries it. The worker re-checks the same keys before the first
provider request and releases only lines whose text still has the released
digest.
"""

from __future__ import annotations

import hashlib
import hmac
import re
from typing import Callable, Iterable, Mapping

from app.core.phi_deid import ambiguous_patient_label_line_texts

CODE = "PATIENT_LABEL_AMBIGUOUS"
KEY = re.compile(r"[A-Za-z0-9_:\-]{1,80}#[1-9][0-9]{0,5}#[0-9a-f]{20}")
KEY_PATTERN = r"^[A-Za-z0-9_:\-]{1,80}#[1-9][0-9]{0,5}#[0-9a-f]{20}$"
MAX_KEYS = 200


def _secret() -> bytes:
    from app.core.config import settings

    secret = str(getattr(settings, "SECRET_KEY", "") or "")
    if not secret:
        # Never an unkeyed digest: it would put a guessable hash of a line of
        # patient text into an HTTP response.
        raise RuntimeError("SECRET_KEY is required to bind patient-label decisions")
    return secret.encode("utf-8")


def line_digest(line_text: str) -> str:
    """Keyed digest of one line's exact text (not of its source or position)."""
    return hmac.new(_secret(), b"patient-label-line\x00" + line_text.encode("utf-8"), hashlib.sha256).hexdigest()[:20]


class PatientLabelAmbiguous(Exception):
    """The request's sources hold patient-label lines the doctor has not resolved."""

    code = CODE

    def __init__(self, keys: list[str]):
        self.keys = list(keys)
        super().__init__(
            f"{CODE}: {len(self.keys)} line(s) begin with a patient label followed by text "
            "that may identify the patient. For each line, confirm it holds no name or other "
            "identifier so it is sent as written, or generate without it."
        )

    def locations(self) -> list[dict[str, object]]:
        return [location(key) for key in self.keys]


def ambiguous_label_keys(sources: Mapping[str, str]) -> list[str]:
    """Every `<source_id>#<line>#<digest>` whose patient-label value would be withheld."""
    return sorted(
        f"{source_id}#{line}#{line_digest(text)}"
        for source_id, source in sources.items()
        for line, text in ambiguous_patient_label_line_texts(source)
    )


def location(key: str) -> dict[str, object]:
    source_id, line, _digest = key.rsplit("#", 2)
    return {"source_id": source_id, "line": int(line), "key": key}


def admission_sources(case_history_text: str, snapshot: Mapping[str, object] | None) -> dict[str, str]:
    """The texts admission checks, keyed as the worker keys `source_texts`.

    `jobs/worker._candidate_source_texts` supplies `case_history` plus every
    snapshot source by its `source_id`; a test holds the two to the same keys,
    so a decision checked here is the one the worker re-checks.
    """
    sources = {"case_history": str(case_history_text or "")}
    for source in (snapshot or {}).get("sources") or []:  # type: ignore[union-attr]
        if isinstance(source, dict) and isinstance(source.get("text"), str):
            sources[str(source["source_id"])] = source["text"]
    return sources


def _digest_of(key: str) -> str:
    return key.rsplit("#", 1)[1]


def unresolved_label_keys(
    sources: Mapping[str, str], withhold: Iterable[str], release: Iterable[str] = (),
) -> list[str]:
    """Detected keys without a consistent decision; [] when every line is decided.

    A key is undecided when it is in neither list, or in both, or when the same
    exact text elsewhere received the other decision (release is applied by
    content, so the two would be indistinguishable at redaction).
    """
    withheld, released = set(withhold), set(release)
    detected = ambiguous_label_keys(sources)
    released_digests = {_digest_of(key) for key in released & set(detected)}
    withheld_digests = {_digest_of(key) for key in withheld & set(detected)}
    conflicting = released_digests & withheld_digests
    return [
        key
        for key in detected
        if (key in withheld) == (key in released) or _digest_of(key) in conflicting
    ]


def require_resolved(
    sources: Mapping[str, str], withhold: Iterable[str], release: Iterable[str] = (),
) -> tuple[list[str], list[str]]:
    """(withheld keys, released keys) when the decisions name exactly the detected lines.

    Refused when any detected line is undecided or decided inconsistently, and
    when a decision names a key not detected in these sources (it was made for
    different text). With nothing detected, nothing is decided.
    """
    detected = ambiguous_label_keys(sources)
    if not detected:
        return [], []
    withheld, released = set(withhold), set(release)
    if unresolved_label_keys(sources, withheld, released) or (withheld | released) - set(detected):
        raise PatientLabelAmbiguous(detected)
    return sorted(withheld), sorted(released)


def release_predicate(release: Iterable[str]) -> Callable[[str], bool] | None:
    """Line text -> True when its exact text carries a released digest."""
    digests = {_digest_of(key) for key in release if KEY.fullmatch(key)}
    if not digests:
        return None
    return lambda line_text: line_digest(line_text) in digests
