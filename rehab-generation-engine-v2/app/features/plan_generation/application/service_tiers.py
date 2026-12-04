"""Classify provider transport observations without altering their raw values."""


def service_tiers_match(provider: str, requested: str, returned: str) -> bool:
    """OpenAI documents fast/priority as one mode; other changes stay visible.

    https://developers.openai.com/api/docs/guides/fast-mode
    In particular, ultrafast→priority and fast→default are NOT aliases.
    """
    if requested == returned:
        return True
    return provider == "openai" and {requested, returned} == {"fast", "priority"}
