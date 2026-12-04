"""Source-bound localization within the existing author and verifier calls."""

import hashlib
import json
import re
from collections import Counter
from typing import Any

from .candidate_budget import disclosed_missing_facts

PREFIX = "statements.disclosure_"
CONFLICT_KINDS = frozenset({"FACT_CONTRADICTION", "FACT_INTERNALLY_INCONSISTENT_SOURCE"})
# How a delivered disclosure row says whether its text is the verified
# translation or the server's own source sentence standing in for one.
VERIFIED = "verified"
SERVER_SOURCE_SENTENCE = "server_source_sentence"
_ABSENCE_PREDICATE = re.compile(r"\bnot\s+(stated|recorded|documented|reported|known|available)\b", re.I)


def absence_sentence(item: str) -> str:
    """The server's own disclosure of a missing fact, as a complete sentence.

    Layer 1 names an absence as a bare noun phrase ("Weight, height and recent
    glucose readings or hypoglycaemia history"). Handing that phrase to the
    author as the whole source_text framed the localized claim as a pure
    translation of a noun phrase, so the verifier read the translated "... are
    not stated" as ADDED_ABSENCE_ASSERTION after the repair had fixed the
    first refusal, and the job died claim_unverified (job a4925737, verified
    57/58; 37 such rejections in 13 jobs over 48 h). The absence predicate is
    the server's statement about the record, so it is part of the source. It
    is data provenance, not clinical content: nothing here says what the
    missing value should be.
    """
    text = " ".join(str(item or "").split()).rstrip(".").strip()
    if not text:
        return ""
    if _ABSENCE_PREDICATE.search(text):
        return text + "."
    return f"{text} is not stated in the case."


def conflict_disclosure_sources(findings):
    """The same conflicts already disclosed to the doctor, before localization."""
    sources = []
    for row in findings:
        if str(row.get("rule_kind") or row.get("kind") or "") not in CONFLICT_KINDS:
            continue
        subject = str(row.get("subject") or "").strip()
        detail = re.sub(r";\s*policy:\s*[A-Z]+\s*$", "", str(row.get("detail") or "")).strip()
        sources.append(
            {
                "source_kind": "assessment_conflict",
                "source_text": f"{subject}: {detail}" if subject else detail,
            }
        )
    return sources


def required_disclosures(assessment: dict[str, Any]) -> list[dict[str, str]]:
    sources = [
        {"source_kind": "assessment_missing_fact", "source_text": absence_sentence(text)}
        for text in disclosed_missing_facts(assessment.get("data_quality") or {})
    ]
    sources.extend(assessment.get("_required_context_disclosures") or [])
    snapshot = hashlib.sha256(
        json.dumps(sources, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:32]
    return [
        {"disclosure_id": f"absence_{snapshot}_{index}", **source}
        for index, source in enumerate(sources)
    ]


def disclosure_claims(assessment: dict[str, Any], authored: dict[str, Any]) -> list[dict]:
    """Require exact coverage; no author-owned source or marker is accepted."""
    if any(
        str(s.get("claim_path") or "").startswith(PREFIX)
        for s in authored.get("statements") or []
        if isinstance(s, dict)
    ):
        raise ValueError("reserved disclosure namespace")
    required = required_disclosures(assessment)
    rows = authored.get("localized_disclosures") or []
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("malformed disclosure translations")
    expected = {row["disclosure_id"] for row in required}
    counts = Counter(row.get("disclosure_id") for row in rows)
    if set(counts) != expected or any(count != 1 for count in counts.values()):
        raise ValueError("incomplete or duplicate disclosure translations")
    by_id = {row["disclosure_id"]: row for row in rows}
    claims = []
    for source in required:
        text = by_id[source["disclosure_id"]].get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("blank disclosure translation")
        claims.append(
            {
                "claim_path": PREFIX + source["disclosure_id"],
                "text": text,
                "provenance": {
                    "channel": "DERIVED_STRUCTURE",
                    "derivation_rule_id": "source_localization",
                },
                "disclosure_source": dict(source),
            }
        )
    return claims


def disclosures_for_delivery(assessment, statements, verdicts, withheld=()):
    """Every required disclosure, verified or carried by the server's own sentence.

    Returns (rows, unverified_claim_paths). A disclosure whose translation the
    verifier did not SUPPORT - refused, unanswered, or withheld - is delivered
    with the server's source sentence as its text and `verification` set to
    SERVER_SOURCE_SENTENCE, so the doctor confirms it before approval
    (approval_use_case.disclosures_awaiting_doctor). Two jobs died over 48 h
    on exactly this: verified 57/58 and failed claim_unverified for one
    absence sentence. Only a broken contract still raises: a source missing
    or duplicated among the claims, an altered source, or a verifier that
    answered one claim twice.
    """
    required = required_disclosures(assessment)
    statements_by_path = {}
    verdicts_by_path = {}
    for row in statements:
        statements_by_path.setdefault(row.get("claim_path"), []).append(row)
    for row in verdicts:
        verdicts_by_path.setdefault(row.get("claim_path"), []).append(row)
    result = []
    unverified = []
    for source in required:
        path = PREFIX + source["disclosure_id"]
        claims, checks = statements_by_path.get(path, []), verdicts_by_path.get(path, [])
        # A withheld claim is also pruned from the kept statements, so its
        # absence there is the withhold, not a broken contract.
        withheld_here = path in withheld
        if not (withheld_here and not claims) and (
            len(claims) != 1 or claims[0].get("disclosure_source") != source or len(checks) > 1
        ):
            raise ValueError("required disclosure is not independently verified")
        text = str(claims[0].get("text") or "").strip() if claims else ""
        if (
            not withheld_here
            and len(checks) == 1
            and checks[0].get("verdict") == "SUPPORTED"
            and text
        ):
            result.append({**source, "text": claims[0]["text"], "verification": VERIFIED})
            continue
        result.append(
            {
                **source,
                "text": source["source_text"],
                "verification": SERVER_SOURCE_SENTENCE,
                "claim_path": path,
            }
        )
        unverified.append(path)
    return result, unverified


def verified_disclosures(assessment, statements, verdicts, withheld=()):
    """No required source may be pruned, silently merged, or approved twice."""
    rows, unverified = disclosures_for_delivery(assessment, statements, verdicts, withheld)
    if unverified:
        raise ValueError("required disclosure is not independently verified")
    return rows
