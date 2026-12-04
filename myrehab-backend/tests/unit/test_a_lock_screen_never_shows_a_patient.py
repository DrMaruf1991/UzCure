"""What a locked phone shows to whoever is holding it.

A push notification's title and body are placed in the provider's
``notification`` block. That block is the LOCK SCREEN PREVIEW: Android and iOS
render it on a locked device, without authentication, to anyone in the room.

There was no redaction between the rendered body and FCM/APNS. ``_send_fcm``
and ``_send_apns`` put both straight in, so every template interpolating a name
or a clinical value published it to a lock screen -- "{patient_name} reported no
improvement", a blood pressure, a drug name, the snippet of a message.

The fix does not hand-label the 95 templates. A hand-maintained list of unsafe
keys is the same failure mode as the erasure cascade in
tests/api/test_erasure_reaches_every_patient_table.py: right the day it is
written, wrong by the next commit, and silent in between. Safety is DERIVED --
a template is unsafe if any of its strings, in any language, interpolates a
placeholder that names a person, a medicine, a measurement or free text.

An unsafe template still sends; it sends a generic preview. The content itself
is untouched in the app, which fetches it by the ``notification_id`` already in
the push data payload. That is why this needs no mobile release: the lock screen
says something happened, and the owner unlocks to find out what.

These tests are pure -- no database, no network.
"""
import re

import pytest

from app.services.notification_templates import (
    PHI_PLACEHOLDERS,
    PRIVATE_PREVIEW_KEY,
    TEMPLATES,
    lock_screen_preview,
    preview_is_safe,
    render,
)

LANGS = ("en", "ru", "uz", "uz-Cyrl")


def _placeholders(text: str) -> set:
    return set(re.findall(r"\{(\w+)\}", text or ""))


def _every_real_template():
    return [k for k in TEMPLATES if k != PRIVATE_PREVIEW_KEY]


def test_the_registry_actually_loaded():
    """Stated first: an empty registry would make every assertion below vacuous."""
    assert len(_every_real_template()) > 80, (
        f"only {len(_every_real_template())} templates found; the registry did not "
        f"load and the sweep below would prove nothing"
    )


@pytest.mark.parametrize("lang", LANGS)
def test_no_lock_screen_preview_carries_a_phi_placeholder(lang):
    """The property the whole change exists for, swept over every template.

    Not "the 27 known bad ones are handled" -- every template in the registry,
    in every supported language, including the Cyrillic transliteration path.
    """
    offenders = []
    for key in _every_real_template():
        title, body = render(key, lang, None)
        preview_title, preview_body = lock_screen_preview(key, lang, title, body)
        still_leaking = (
            _placeholders(preview_title) | _placeholders(preview_body)
        ) & PHI_PLACEHOLDERS
        if still_leaking:
            offenders.append((key, sorted(still_leaking)))
        # A safe template must not be redacted for no reason. Risk is read from
        # the TEMPLATE, never from a params-less render: render() substitutes a
        # "Patient" fallback for a missing patient_name, so rendering without
        # params hides exactly the templates this file exists to catch.
        declared = set()
        for field in ("title", "body"):
            for text_value in (TEMPLATES[key].get(field) or {}).values():
                declared |= _placeholders(text_value)
        if not (declared & PHI_PLACEHOLDERS):
            assert (preview_title, preview_body) == (title, body), (
                f"{key} declares no PHI placeholder but was redacted anyway"
            )
    assert not offenders, (
        f"{len(offenders)} templates would put patient data on a lock screen "
        f"in {lang}: {offenders[:8]}"
    )


def test_the_unsafe_templates_are_actually_found():
    """A redactor that classified everything as safe would pass the sweep above."""
    unsafe = [k for k in _every_real_template() if not preview_is_safe(k)]
    assert len(unsafe) >= 20, (
        f"only {len(unsafe)} templates classified unsafe; {{patient_name}} alone "
        f"appears far more often than that, so the detector is not working"
    )
    assert "task_reminder" in [k for k in _every_real_template() if preview_is_safe(k)], (
        "task_reminder interpolates nothing identifying and must still preview in full"
    )


def test_an_unknown_template_fails_closed():
    """A caller that cannot name its template cannot vouch for its text."""
    assert preview_is_safe(None) is False
    assert preview_is_safe("no_such_template_key") is False
    title, body = lock_screen_preview(None, "en", "Mr Karimov's results", "Pain 9/10")
    assert "Karimov" not in title and "Karimov" not in body
    assert "9/10" not in body


def test_the_generic_preview_says_nothing_clinical():
    """It should be boring. Boring is the feature."""
    for lang in LANGS:
        title, body = render(PRIVATE_PREVIEW_KEY, lang, None)
        assert title and body, f"the generic preview is empty in {lang}"
        assert not _placeholders(title) and not _placeholders(body), (
            "the generic preview interpolates something, so it can carry data"
        )


def test_a_known_offender_is_redacted_end_to_end():
    """One concrete case, named, so the sweep is not the only evidence."""
    offender = next(
        (
            k
            for k in _every_real_template()
            if "patient_name" in _placeholders((TEMPLATES[k].get("body") or {}).get("en", ""))
        ),
        None,
    )
    assert offender, "no template interpolates {patient_name} into its English body"
    title, body = render(offender, "en", {"patient_name": "Aziza Karimova"})
    assert "Aziza Karimova" in body, "precondition: the rendered body names the patient"
    preview_title, preview_body = lock_screen_preview(offender, "en", title, body)
    assert "Aziza Karimova" not in preview_body, (
        f"{offender} put a patient's name on the lock screen"
    )
    assert "Aziza Karimova" not in preview_title
