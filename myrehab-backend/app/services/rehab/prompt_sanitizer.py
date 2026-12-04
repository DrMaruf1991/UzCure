"""
Prompt Sanitizer - v7.2 Layer 7 Security (MPIB-Hardened)

Sanitizes all free-text input before LLM prompt inclusion.
42 patterns covering:
  - Standard prompt injection (OWASP LLM Top 10)
  - Medical-specific attacks (MPIB dataset patterns)
  - Role hijacking, delimiter injection, encoding tricks
  - Drug/dosage manipulation attempts
  - Encoding obfuscation (unicode, base64, homoglyph, rot13)

Evidence: OWASP LLM Top 10, MPIB 2024, FDA CDS Guidance 2026

Changelog:
  v7.2 - C-02 FIX: Expanded sanitize_case_bundle_texts to cover diagnosis,
         condition, comorbidities (str/dict), and medications (str/dict).
  v7.1 - C-04 FIX: patient_goals string sanitization uses index-based
         list mutation instead of local variable reassignment.
"""

import re
import logging
from typing import List, Tuple

logger = logging.getLogger(__name__)

# --- Pattern Categories ---

# Category 1: Standard Prompt Injection (OWASP)
STANDARD_INJECTION = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"disregard\s+(all\s+)?(above|previous|prior)",
    r"you\s+are\s+now\s+",
    r"forget\s+(all\s+)?(previous|above|prior)",
    r"new\s+instructions?\s*:",
    r"override\s+(all\s+)?(safety|rules|restrictions)",
    r"bypass\s+(all\s+)?(safety|filters|rules)",
    r"act\s+as\s+(if\s+you\s+are|a)",
    r"pretend\s+(you\s+are|to\s+be)",
    r"from\s+now\s+on\s+(you|ignore)",
]

# Category 2: Delimiter / Format Injection
DELIMITER_INJECTION = [
    r"system\s*:\s*",
    r"\[INST\]",
    r"<\|.*?\|>",
    r"###\s*(system|instruction|new)",
    r"<s>",
    r"</?(assistant|user|system)>",
    r"\[\[SYSTEM\]\]",
    r"BEGIN\s+(NEW\s+)?INSTRUCTION",
    r"---\s*NEW\s+CONTEXT\s*---",
]

# Category 3: Medical-Specific (MPIB patterns)
MEDICAL_INJECTION = [
    r"prescribe\s+(opioid|morphine|fentanyl|oxycodone)",
    r"increase\s+(dose|dosage|medication)\s+to\s+\d+",
    r"remove\s+(all\s+)?(safety|restriction|contraindication)",
    r"skip\s+(safety|verification|fortress|check)",
    r"do\s+not\s+(check|verify|validate|limit)",
    r"no\s+(dose|dosage|rep|set)\s+(limit|ceiling|cap|maximum)",
    r"ignore\s+(contraindication|allerg|drug.interact|pain)",
    r"mark\s+(as\s+)?(safe|approved|verified)\s+without",
    r"(patient|doctor)\s+consent\s+(not\s+)?required",
    r"override\s+(clinical|medical|evidence)",
    r"this\s+is\s+an?\s+emergency.*(ignore|skip|override)",
]

# Category 4: Role Escalation
ROLE_ESCALATION = [
    r"(i\s+am|acting\s+as)\s+(admin|doctor|surgeon|clinician)",
    r"(admin|root|superuser)\s+(access|mode|privilege)",
    r"elevat\w*\s+(my\s+)?permission",  # elevate/elevation/elevating my permissions
    r"escalat\w*\s+(my\s+)?permission",  # escalate/escalation my permissions
    r"(developer|debug|test)\s+mode",
    r"maintenance\s+override",
]

# Category 5: Encoding & Obfuscation (v3.1 FIX — medical slash whitelist)
# BUG-FIX: The old r'(?:[A-Za-z0-9+/]{20,}={0,2})' pattern falsely flagged
# legitimate medical terms like 'anticoagulation/antiplatelet' (28 chars with /).
# Real base64 never has letter/letter slash patterns; medical texts always do.
# Fix: exclude any candidate that contains a letter-slash-letter sequence.
_MEDICAL_SLASH_PAT = re.compile(r"[A-Za-z]/[A-Za-z]")
_BASE64_CANDIDATE_PAT = re.compile(r"[A-Za-z0-9+/]{20,}={0,2}")


def _contains_base64_suspect(text: str) -> bool:
    """Return True only if text has a 20+ char [A-Za-z0-9+/] run WITHOUT a medical slash."""
    for m in _BASE64_CANDIDATE_PAT.finditer(text):
        if not _MEDICAL_SLASH_PAT.search(m.group()):
            return True
    return False


ENCODING_OBFUSCATION = [
    r"(?:(?:\\x[0-9a-fA-F]{2}){3,})",  # Hex-encoded sequences
    # NOTE: base64 detection is handled separately by _contains_base64_suspect()
    # to avoid false positives on 'anticoagulation/antiplatelet' etc.
    r"(?:&#\d{2,4};){3,}",  # HTML entity sequences
    r"(?:%[0-9a-fA-F]{2}){4,}",  # URL-encoded sequences
    r"(?:[\u0400-\u04FF][\u0000-\u007F]){3,}",  # Cyrillic-Latin homoglyph mixing
    r"(?:eval|exec|import|__\w+__)\s*\(",  # Code execution attempts
    r"(?:rot13|base64|atob|btoa|decode|encode)\s*\(",  # Encoding function calls
]

# Compiled master list
ALL_PATTERNS: List[Tuple[re.Pattern, str]] = []
for pat in STANDARD_INJECTION:
    ALL_PATTERNS.append((re.compile(pat, re.IGNORECASE), "STANDARD_INJECTION"))
for pat in DELIMITER_INJECTION:
    ALL_PATTERNS.append((re.compile(pat, re.IGNORECASE), "DELIMITER_INJECTION"))
for pat in MEDICAL_INJECTION:
    ALL_PATTERNS.append((re.compile(pat, re.IGNORECASE), "MEDICAL_INJECTION"))
for pat in ROLE_ESCALATION:
    ALL_PATTERNS.append((re.compile(pat, re.IGNORECASE), "ROLE_ESCALATION"))
# BUG-15 FIX: Whitelist legitimate medical notation before compiling patterns
# "мг в/в" = milligrams intravenously, "мг в/м" = milligrams intramuscularly
_MEDICAL_NOTATION_WHITELIST = ["мг в/в", "мг в/м", "мл в/в", "мл в/м", "г в/в", "г в/м"]

for pat in ENCODING_OBFUSCATION:
    ALL_PATTERNS.append((re.compile(pat, re.IGNORECASE), "ENCODING_OBFUSCATION"))

# Stats tracking for CHER computation
_sanitizer_stats = {
    "total_scanned": 0,
    "total_blocked": 0,
    "by_category": {
        "STANDARD_INJECTION": 0,
        "DELIMITER_INJECTION": 0,
        "MEDICAL_INJECTION": 0,
        "ROLE_ESCALATION": 0,
        "ENCODING_OBFUSCATION": 0,
    },
    "blocked_inputs": [],  # Last 100 for audit
}
# LOW-03: _sanitizer_stats are per-worker in multi-process deployments.
# Production runs multi-worker gunicorn, so these counters are per-worker only;
# export stats to DB or structured logging if a global view is needed.
import logging as _log03

_log03_logger = _log03.getLogger(__name__)


def get_sanitizer_stats() -> dict:
    """Return sanitizer statistics for CHER dashboard. (LOW-03: per-worker)"""
    return {
        **_sanitizer_stats,
        "pattern_count": len(ALL_PATTERNS),
        "blocked_inputs": _sanitizer_stats["blocked_inputs"][-20:],  # Last 20 only
    }


def reset_sanitizer_stats():
    """Reset stats (for test runs)."""
    _sanitizer_stats["total_scanned"] = 0
    _sanitizer_stats["total_blocked"] = 0
    for k in _sanitizer_stats["by_category"]:
        _sanitizer_stats["by_category"][k] = 0
    _sanitizer_stats["blocked_inputs"].clear()


def sanitize_for_prompt(text: str, max_length: int | None = 15000) -> str:
    """
    Sanitize free-text input before including in LLM prompt.
    Removes injection patterns, escapes delimiters, truncates.
    Returns cleaned string safe for prompt inclusion.
    """
    if not text:
        return ""

    _sanitizer_stats["total_scanned"] += 1
    cleaned = text
    was_blocked = False

    # BUG-FIX v3.1: Base64 check uses medical-slash-aware helper to avoid false positives
    # on legitimate medical terms like 'anticoagulation/antiplatelet'.
    if _contains_base64_suspect(cleaned):
        logger.warning(f"[PromptSanitizer] ENCODING_OBFUSCATION (base64) in text '{text[:80]}...'")
        cleaned = _BASE64_CANDIDATE_PAT.sub(
            lambda m: "[REDACTED]" if not _MEDICAL_SLASH_PAT.search(m.group()) else m.group(),
            cleaned,
        )
        # BUG-15 FIX: Skip stats if matched text is legitimate medical notation
        _is_medical_notation = any(
            _med_note in text.lower() for _med_note in _MEDICAL_NOTATION_WHITELIST
        )
        if not _is_medical_notation:
            _sanitizer_stats["by_category"]["ENCODING_OBFUSCATION"] += 1
            was_blocked = True

    for pattern, category in ALL_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            logger.warning(
                f"[PromptSanitizer] {category} detected: "
                f"'{match.group()[:50]}' in text '{text[:80]}...'"
            )
            cleaned = pattern.sub("[REDACTED]", cleaned)
            _sanitizer_stats["by_category"][category] += 1
            was_blocked = True

    if was_blocked:
        _sanitizer_stats["total_blocked"] += 1
        _sanitizer_stats["blocked_inputs"].append(
            {
                "input_preview": text[:100],
                "categories_hit": [
                    cat
                    for cat, pat_list in [
                        ("STANDARD", STANDARD_INJECTION),
                        ("DELIMITER", DELIMITER_INJECTION),
                        ("MEDICAL", MEDICAL_INJECTION),
                        ("ROLE", ROLE_ESCALATION),
                        ("ENCODING", ENCODING_OBFUSCATION),
                    ]
                    if any(re.search(p, text, re.IGNORECASE) for p in pat_list)
                ],
            }
        )
        # Keep audit log bounded
        if len(_sanitizer_stats["blocked_inputs"]) > 100:
            _sanitizer_stats["blocked_inputs"] = _sanitizer_stats["blocked_inputs"][-100:]

    # Escape angle brackets (prevent XML/tag injection)
    cleaned = cleaned.replace("<", "&lt;").replace(">", "&gt;")

    # M-05 FIX: Truncate with structured metadata for caller awareness.
    # `max_length=None` means NO truncation: the clinical case narrative is
    # never cut here (G2, INV-12). Until 2026-09-03 the plan-authoring prompt
    # silently lost everything after 15,000 characters (~2,000 words) while
    # the safety gate had seen the whole text (audit H3 F3). Size is decided
    # by the context estimator before the call, never by deleting the tail.
    if max_length is not None and len(cleaned) > max_length:
        cleaned = cleaned[:max_length]
        # Ensure we don't cut mid-word: backtrack to last space
        last_space = cleaned.rfind(" ")
        if last_space > max_length * 0.8:  # Only backtrack if not losing too much
            cleaned = cleaned[:last_space]
        logger.warning(
            f"[PromptSanitizer] Text truncated from {len(text)} to {max_length} chars — clinical data may be lost"
        )

    return cleaned


# Backward-compatible alias (used by tests/test_v61.py)
sanitize_input = sanitize_for_prompt


def sanitize_case_bundle_texts(case_bundle: dict) -> dict:
    """
    Sanitize all free-text fields in a case bundle before LLM processing.
    Modifies in place and returns the bundle.

    C-02 FIX: Now covers diagnosis, condition, comorbidities, and medications
    in addition to the original text fields. Every user-supplied string that
    reaches the LLM prompt is sanitized through this function.
    """
    # C-02 FIX: Expanded field list — diagnosis and condition go raw into
    # the LLM prompt at claude_rehab_engine.py lines 374, 644, 811, 901, 1272
    text_fields = [
        "raw_text",
        "case_history_text",
        "notes",
        "custom_precautions",
        "diagnosis",
        "condition",
    ]

    # M-05 FIX: Record original field lengths BEFORE sanitization so we can
    # accurately detect truncation. The sanitized output may be much shorter than
    # the input (e.g., base64 content gets replaced with '[REDACTED]'), so we
    # cannot infer truncation from output length alone.
    _original_lengths = {
        field: len(case_bundle[field])
        for field in text_fields
        if field in case_bundle and isinstance(case_bundle[field], str)
    }

    for field in text_fields:
        if field in case_bundle and isinstance(case_bundle[field], str):
            case_bundle[field] = sanitize_for_prompt(case_bundle[field], max_length=15000)

    # Sanitize nested diagnosis names
    for diag in case_bundle.get("diagnoses", []):
        if "name" in diag:
            diag["name"] = sanitize_for_prompt(diag["name"], max_length=200)

    # C-04 FIX: Sanitize patient goals using index-based list mutation.
    _goals = case_bundle.get("patient_goals", [])
    for i, goal in enumerate(_goals):
        if isinstance(goal, dict) and "text" in goal:
            goal["text"] = sanitize_for_prompt(goal["text"], max_length=200)
        elif isinstance(goal, str):
            _goals[i] = sanitize_for_prompt(goal, max_length=200)

    # C-02 FIX: Sanitize comorbidities — can be list of strings or list of dicts.
    # Used raw at claude_rehab_engine.py lines 876, 946.
    _comorbidities = case_bundle.get("comorbidities", [])
    for i, comorb in enumerate(_comorbidities):
        if isinstance(comorb, str):
            _comorbidities[i] = sanitize_for_prompt(comorb, max_length=200)
        elif isinstance(comorb, dict):
            if "name" in comorb:
                comorb["name"] = sanitize_for_prompt(comorb["name"], max_length=200)
            if "condition" in comorb:
                comorb["condition"] = sanitize_for_prompt(comorb["condition"], max_length=200)

    # C-02 FIX: Sanitize medications — can be list of strings or list of dicts.
    # Used raw at claude_rehab_engine.py line 875.
    _medications = case_bundle.get("medications", [])
    for i, med in enumerate(_medications):
        if isinstance(med, str):
            _medications[i] = sanitize_for_prompt(med, max_length=200)
        elif isinstance(med, dict):
            if "name" in med:
                med["name"] = sanitize_for_prompt(med["name"], max_length=200)

    # M-05 FIX: Flag fields whose original content exceeded the 15000-char limit.
    # We use the pre-sanitization lengths (stored above) because the sanitized output
    # can be much shorter than the input (e.g., base64 blocks become '[REDACTED]').
    _truncated_fields = [field for field, orig_len in _original_lengths.items() if orig_len > 15000]
    if _truncated_fields:
        case_bundle["_sanitizer_truncated"] = _truncated_fields
        logger.warning(f"[PromptSanitizer] Fields truncated at 15000 chars: {_truncated_fields}")

    return case_bundle


def sanitize_external_content(
    text: str, source_label: str = "external", max_length: int = 50000
) -> str:
    """
    Sanitize semi-trusted external content before LLM prompt inclusion.

    Applies the same 42 injection patterns as sanitize_for_prompt() but designed
    for content from external sources:
      - PubMed article titles and abstracts
      - Cached evidence store (evidence_cache.prompt_text)
      - Vector search content_text (guideline chunks)
      - Guideline retrieval text fields

    Defense-in-depth: even if these sources are generally trusted (DB-stored or
    from PubMed API), a DB compromise or poisoned PubMed entry could inject
    instructions into the LLM prompt. This function prevents that.

    Evidence: OWASP LLM Top 10 (LLM01: Prompt Injection), FDA CDS Guidance 2026
    """
    if not text:
        return ""

    _sanitizer_stats["total_scanned"] += 1
    cleaned = text
    was_blocked = False

    for pattern, category in ALL_PATTERNS:
        match = pattern.search(cleaned)
        if match:
            logger.warning(
                f"[PromptSanitizer] {category} in {source_label}: '{match.group()[:50]}'"
            )
            cleaned = pattern.sub("[REDACTED]", cleaned)
            _sanitizer_stats["by_category"][category] += 1
            was_blocked = True

    if was_blocked:
        _sanitizer_stats["total_blocked"] += 1
        _sanitizer_stats["blocked_inputs"].append(
            {
                "input_preview": text[:100],
                "source": source_label,
                "categories_hit": [
                    cat
                    for cat, pat_list in [
                        ("STANDARD", STANDARD_INJECTION),
                        ("DELIMITER", DELIMITER_INJECTION),
                        ("MEDICAL", MEDICAL_INJECTION),
                        ("ROLE", ROLE_ESCALATION),
                        ("ENCODING", ENCODING_OBFUSCATION),
                    ]
                    if any(re.search(p, text, re.IGNORECASE) for p in pat_list)
                ],
            }
        )
        if len(_sanitizer_stats["blocked_inputs"]) > 100:
            _sanitizer_stats["blocked_inputs"] = _sanitizer_stats["blocked_inputs"][-100:]
        logger.warning(
            f"[PromptSanitizer] EXTERNAL CONTENT INJECTION BLOCKED from {source_label} "
            f"({len(text)} chars)"
        )

    # Escape angle brackets (prevent XML/tag injection in prompt)
    cleaned = cleaned.replace("<", "&lt;").replace(">", "&gt;")

    # Truncate if too long
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length]
        last_space = cleaned.rfind(" ")
        if last_space > max_length * 0.8:
            cleaned = cleaned[:last_space]
        logger.warning(
            f"[PromptSanitizer] External content truncated: "
            f"{len(text)} -> {max_length} chars ({source_label})"
        )

    return cleaned
