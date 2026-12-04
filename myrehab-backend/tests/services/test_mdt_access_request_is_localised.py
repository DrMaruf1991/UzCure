"""The MDT access-request notification reads in the clinician's own language.

REPRODUCTION (before the fix): `mdt_coordination.request_remote_patient_access`
wrote a Notification with no `template_key`, so `render()` fell back to the
stored literal and the row read in ENGLISH in all four languages -- including
uz-Cyrl, where every other notification is transliterated.

Both directions: every assertion here fails on the unfixed tree, because
TEMPLATES has no `mdt_access_request` entry and the writer sets no key.
"""
import pytest

from app.services.notification_templates import TEMPLATES, render

KEY = "mdt_access_request"
PARAMS = {"reference": "RP-4471"}


def test_the_template_exists_at_all():
    """Without an entry, render() silently falls back to the English literal."""
    assert KEY in TEMPLATES, (
        "no template for the MDT access request: render() falls back to the "
        "stored literal, which is English in every locale"
    )


@pytest.mark.parametrize("lang", ["en", "ru", "uz", "uz-Cyrl"])
def test_every_supported_language_renders(lang):
    title, body = render(KEY, lang, PARAMS, fallback_title="FB", fallback_body="FB")
    assert title and body
    assert title != "FB" and body != "FB", f"{lang} fell through to the fallback"


def test_russian_and_uzbek_are_not_the_english_string():
    """The defect was that they WERE the English string."""
    en_title, en_body = render(KEY, "en", PARAMS, fallback_title="", fallback_body="")
    for lang in ("ru", "uz", "uz-Cyrl"):
        title, body = render(KEY, lang, PARAMS, fallback_title="", fallback_body="")
        assert title != en_title, f"{lang} title is still the English string"
        assert body != en_body, f"{lang} body is still the English string"


def test_uz_cyrillic_is_cyrillic_not_latin():
    """uz-Cyrl is derived by transliteration; a Latin result means it was skipped."""
    title, body = render(KEY, "uz-Cyrl", PARAMS, fallback_title="", fallback_body="")
    cyrillic = set("абвгдеёжзийклмнопрстуфхцчшъэюяўқғҳ")
    assert any(ch.lower() in cyrillic for ch in title + body), (
        f"uz-Cyrl rendered without Cyrillic characters: {title!r} / {body!r}"
    )


@pytest.mark.parametrize("lang", ["en", "ru", "uz", "uz-Cyrl"])
def test_the_reference_reaches_every_language(lang):
    """A localized string that drops the identifier is worse than an English one."""
    _title, body = render(KEY, lang, PARAMS, fallback_title="", fallback_body="")
    assert PARAMS["reference"] in body, f"{lang} body lost the reference: {body!r}"


def test_no_unsubstituted_placeholder_survives():
    for lang in ("en", "ru", "uz", "uz-Cyrl"):
        title, body = render(KEY, lang, PARAMS, fallback_title="", fallback_body="")
        assert "{" not in title + body, f"{lang} left a placeholder unrendered"


def test_reference_is_a_phi_placeholder():
    """It links back to a person, so a locked screen must not preview it."""
    from app.services.notification_templates import PHI_PLACEHOLDERS

    assert "reference" in PHI_PLACEHOLDERS
