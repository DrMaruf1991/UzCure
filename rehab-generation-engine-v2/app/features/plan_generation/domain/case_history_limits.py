"""How long a doctor's free-text case history may be.

The owner's rule (2026-09-29): the doctor-entered case history is 20 to 900
words. It is enforced at admission, where the doctor can still act on it, and
it is never met by truncation: an over-long history is refused with its word
count so the doctor shortens it, because silently cutting clinical text would
drop facts the plan must honour. The limit is on the free text only; structured
Patient360 information is not counted against it.

Words are whitespace-separated tokens, the same count the composer shows live,
so the number the doctor sees is the number the server enforces.
"""

CASE_HISTORY_MIN_WORDS = 20
CASE_HISTORY_MAX_WORDS = 900


def case_history_word_count(text: str | None) -> int:
    return len(str(text or "").split())


def case_history_word_problem(text: str | None) -> str | None:
    """None when admissible; otherwise the stable reason and the measured count."""
    words = case_history_word_count(text)
    if words < CASE_HISTORY_MIN_WORDS:
        return (
            f"CASE_HISTORY_TOO_SHORT: the case history has {words} words; "
            f"at least {CASE_HISTORY_MIN_WORDS} are required"
        )
    if words > CASE_HISTORY_MAX_WORDS:
        return (
            f"CASE_HISTORY_TOO_LONG: the case history has {words} words; "
            f"at most {CASE_HISTORY_MAX_WORDS} are allowed. Shorten it - it is never truncated"
        )
    return None
