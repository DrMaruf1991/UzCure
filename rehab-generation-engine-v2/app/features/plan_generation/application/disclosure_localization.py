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


def absence_sentence(item: str, language: str = "en") -> str:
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

    ONE SHAPE IN EVERY LANGUAGE: the server's lead, then the model's phrase
    ("Not stated in the case: <phrase>."), which reads correctly whatever the
    grammar of the phrase - including a phrase that already says it is not
    documented. An English keyword regex (not stated|recorded|documented...)
    used to decide whether to append the predicate (NEW-absence-predicate:
    a word list reading model text); it is gone. The plan's language picks the
    lead (ledger C7-7).
    """
    text = " ".join(str(item or "").split()).rstrip(".").strip()
    if not text:
        return ""
    lead = _ABSENCE_LEAD.get(str(language or "").strip().lower()) or _ABSENCE_LEAD["en"]
    return f"{lead}: {text}."


def _canonical_absence(item: str) -> str:
    """The language-independent form a disclosure id is hashed over.

    Unchanged from the form ids were recorded under for a phrase without an
    absence predicate, so those recorded ids still match exactly. Identity
    only: never shown to anyone.
    """
    text = " ".join(str(item or "").split()).rstrip(".").strip()
    return f"{text} is not stated in the case." if text else ""


# The server's absence predicate in each plan language, as a lead ("Not
# stated in the case: <phrase>."), which reads correctly whatever the grammar
# of the model's noun phrase. Record provenance, not clinical content.
_ABSENCE_LEAD = {
    "en": "Not stated in the case",
    "ru": "В материалах случая не указано",
    "uz": "Holat ma’lumotlarida ko‘rsatilmagan",
    "uz-cyrl": "Ҳолат маълумотларида кўрсатилмаган",
}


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


def _snapshot(canonical: list[dict[str, str]]) -> str:
    return hashlib.sha256(
        json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()[:32]


def required_disclosures(assessment: dict[str, Any]) -> list[dict[str, str]]:
    """The disclosures every plan must carry, each with its immutable source.

    The source text is in the plan's language (`_disclosure_language`, set by
    the pipeline from target_language). The disclosure id hashes the
    language-independent canonical form (`_canonical_absence`), so an id
    names the same disclosure whatever language it is written in. A run
    whose author answered under an earlier rendering of the same phrases
    carries that snapshot in `_disclosure_snapshot` (see
    `_adopt_recorded_snapshot`).
    """
    language = str(assessment.get("_disclosure_language") or "en")
    missing = disclosed_missing_facts(assessment.get("data_quality") or {})
    context = list(assessment.get("_required_context_disclosures") or [])
    canonical = [
        {"source_kind": "assessment_missing_fact", "source_text": _canonical_absence(text)}
        for text in missing
    ] + context
    sources = [
        {"source_kind": "assessment_missing_fact", "source_text": absence_sentence(text, language)}
        for text in missing
    ] + context
    snapshot = str(assessment.get("_disclosure_snapshot") or "") or _snapshot(canonical)
    return [
        {"disclosure_id": f"absence_{snapshot}_{index}", **source}
        for index, source in enumerate(sources)
    ]


# Ids recorded before 2026-10-05 hashed each phrase in one of two renderings:
# as written ("<phrase>.") when the phrase already carried an absence
# predicate, else with the server's predicate appended. Which one was chosen by
# an English keyword regex, now removed. A recorded answer is matched against
# every rendering of THE SAME phrases in THE SAME order (2^n, n bounded): the
# binding to the run's own sources is unchanged and no text is read for words.
_LEGACY_RENDERING_LIMIT = 16


def _adopt_recorded_snapshot(assessment: dict[str, Any], answered: set[Any]) -> None:
    missing = disclosed_missing_facts(assessment.get("data_quality") or {})
    context = list(assessment.get("_required_context_disclosures") or [])
    total = len(missing) + len(context)
    snapshots = {
        str(identifier).rsplit("_", 1)[0][len("absence_"):]
        for identifier in answered
        if isinstance(identifier, str) and identifier.startswith("absence_")
    }
    if not missing or len(missing) > _LEGACY_RENDERING_LIMIT or len(snapshots) != 1 or len(answered) != total:
        return
    (wanted,) = snapshots
    if {f"absence_{wanted}_{index}" for index in range(total)} != answered:
        return
    texts = [" ".join(str(item or "").split()).rstrip(".").strip() for item in missing]
    for mask in range(1 << len(texts)):
        canonical = [
            {
                "source_kind": "assessment_missing_fact",
                "source_text": (text + "." if mask >> index & 1 else _canonical_absence(text)),
            }
            for index, text in enumerate(texts)
        ] + context
        if _snapshot(canonical) == wanted:
            assessment["_disclosure_snapshot"] = wanted
            return


def disclosure_claims(assessment: dict[str, Any], authored: dict[str, Any],
                      unlocalized: list[str] | None = None) -> list[dict]:
    """Require exact coverage; no author-owned source or marker is accepted.

    `unlocalized` (the pipeline passes it): a required disclosure the answer
    did not localize exactly once with a text - missing, blank or duplicated,
    all of which the wire admits because which disclosures a job requires is
    its identity (S8) - is ONE disclosure, appended by claim path and delivered
    as the server's own source sentence for the doctor to confirm
    (`disclosures_for_delivery`), never a stop of the run (contract
    conformance, 2026-10-12). Ids the server never required are not
    disclosures and are ignored. Without `unlocalized` it raises, as before.
    """
    if any(
        str(s.get("claim_path") or "").startswith(PREFIX)
        for s in authored.get("statements") or []
        if isinstance(s, dict)
    ):
        raise ValueError("reserved disclosure namespace")
    rows = authored.get("localized_disclosures") or []
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError("malformed disclosure translations")
    counts = Counter(row.get("disclosure_id") for row in rows)
    required = required_disclosures(assessment)
    expected = {row["disclosure_id"] for row in required}
    if set(counts) != expected and not assessment.get("_disclosure_snapshot"):
        _adopt_recorded_snapshot(assessment, set(counts))
        required = required_disclosures(assessment)
        expected = {row["disclosure_id"] for row in required}
    if unlocalized is None and (set(counts) != expected or any(count != 1 for count in counts.values())):
        raise ValueError("incomplete or duplicate disclosure translations")
    claims = []
    for source in required:
        matches = [row for row in rows if row.get("disclosure_id") == source["disclosure_id"]]
        text = matches[0].get("text") if len(matches) == 1 else None
        if not isinstance(text, str) or not text.strip():
            if unlocalized is None:
                raise ValueError("blank disclosure translation")
            unlocalized.append(PREFIX + source["disclosure_id"])
            continue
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
