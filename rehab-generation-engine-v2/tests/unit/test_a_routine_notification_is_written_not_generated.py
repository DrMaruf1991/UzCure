"""Routine notifications are rendered from a registry, never from a model.

§18 says a routine semantic notification must not cost an LLM call. Nothing
asserted it. The registry in `notification_templates` is a static dict by
design, but "by design" is not evidence: a later contributor adding a
generated fallback for a missing string would break the property silently,
and every existing test would stay green.

These pin the two halves of it:
  * every registry string renders, in every supported language, from local
    data alone — and renders IDENTICALLY twice, which a generator would not;
  * importing the whole notification stack pulls in no LLM provider.
"""

import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from app.services.notification_templates import (
    _CYRILLIC_LANG,
    _SUPPORTED_LANGS,
    TEMPLATES,
    render,
)

LANGS = (*_SUPPORTED_LANGS, _CYRILLIC_LANG)
ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("lang", LANGS)
def test_every_routine_template_renders_from_local_data(lang):
    """95 keys x 4 languages. A key that needed generating would come back
    empty or fall through to the caller's literal."""
    empty = []
    for key in sorted(TEMPLATES):
        title, body = render(key, lang, {}, fallback_title="FALLBACK", fallback_body="FALLBACK")
        if not title.strip() or not body.strip() or "FALLBACK" in (title, body):
            empty.append(key)
    assert not empty, f"{len(empty)} template(s) did not render in {lang}: {empty[:6]}"


@pytest.mark.parametrize("lang", LANGS)
def test_rendering_is_deterministic(lang):
    """The property that separates a registry from a generator: ask twice,
    get the same sentence. A doctor and a patient reading the same alert must
    not be reading two different sentences."""
    once = {key: render(key, lang, {}) for key in sorted(TEMPLATES)}
    twice = {key: render(key, lang, {}) for key in sorted(TEMPLATES)}
    assert once == twice


def test_the_notification_stack_does_not_reach_an_llm():
    """Import the routing/rendering/delivery path in a FRESH interpreter and
    prove no provider came with it. This is the assertion that would fail the
    day someone adds a "just generate the missing string" fallback.

    A subprocess, not an in-process import: pytest's own conftest has already
    imported most of the app, so an in-process check re-imports nothing and
    passes no matter what the module does. (It did, until a mutation run
    showed the check was inert.)
    """
    probe = textwrap.dedent(
        """
        import sys
        import app.services.notification_router
        import app.services.notification_service
        import app.services.notification_surfaces
        import app.services.notification_templates
        print(",".join(sorted(
            n for n in sys.modules
            if n.split(".")[0] in ("openai", "anthropic")
            or n.rsplit(".", 1)[-1] in ("llm_factory", "llm_provider", "llm_client")
        )))
        """
    )
    done = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True, text=True, cwd=ROOT, timeout=180,
    )
    assert done.returncode == 0, f"the probe could not import the stack:\n{done.stderr[-2000:]}"
    reached = [n for n in done.stdout.strip().split(",") if n]
    assert not reached, f"the notification stack imported an LLM provider: {reached}"
