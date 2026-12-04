"""A templateId the message does not match GUARANTEES rejection.

REPRODUCED FROM PRODUCTION DATA, not imagined. Read off the live database:

    sms_jobs by status : dead_letter 148, sent 8
    93 jobs            : "Internal Error: template validation failed(1): message
                          does not match template pattern. Expected pattern:
                          UzCure saytiga kirish uchun tasdiqlash kodingiz %w+
                          Kodni hech kimga bermang."
    template_name      : account_setup_link
    attempts           : 5   (retried to exhaustion, then dead-lettered)
    silent since       : 2026-07-27

ROOT

`TEXTUP_TEMPLATE_ID` is a SINGLE approved template id, and `_send_once` attached
it to EVERY outgoing message:

    if self.template_id:
        payload["templateId"] = self.template_id

That id belongs to the verification-code template. An account-setup link
("UzCure: Akkountingiz yaratildi ... parolni o'rnating: {url}") can never match
a code template's pattern, so every one of those sends was rejected by the
provider, retried five times, and dead-lettered — 95% of the outbox, for eleven
days, with no alert anywhere.

It is not a provider outage and not a bad number. It is a category error in our
own payload: we told the provider "this is the OTP template" about a message
that plainly is not.

WHAT THESE TESTS PIN

  * the OTP message still gets the id — the flow that WORKS must keep working
  * anything else does NOT get the id, because attaching it is strictly worse
    than omitting it: with it the provider rejects deterministically
  * the matcher is anchored to the real template registry, so editing the
    approved copy without re-approving it upstream fails here rather than in
    production
"""

from __future__ import annotations

import pytest

from app.services.sms_service import TextUpSMSProvider
from app.services.sms_templates import SMS_TEMPLATES


@pytest.fixture
def provider(monkeypatch):
    p = TextUpSMSProvider()
    p.template_id = "APPROVED-OTP-TEMPLATE-ID"
    return p


def _otp_message() -> str:
    return SMS_TEMPLATES["register_otp"]["uz"].replace("{otp}", "123456")


def _setup_link_message() -> str:
    return SMS_TEMPLATES["account_setup_link"]["uz"].replace("{url}", "https://uzcure.com/s/abc")


def test_the_otp_message_still_carries_the_template_id(provider):
    """The one flow that worked must keep working."""
    assert provider._message_matches_configured_template(_otp_message()) is True


def test_the_account_setup_link_does_not_carry_it(provider):
    """This is the 93-job defect: it was stamped with the OTP id and rejected."""
    assert provider._message_matches_configured_template(_setup_link_message()) is False


# `reset_password_otp` is DELIBERATELY the same approved template as
# `register_otp` — the registry documents it as such, and
# `test_reset_password_otp_shares_the_approved_template` below pins it. It is
# excluded here because it legitimately matches; the first version of this test
# listed it and contradicted the other assertion.
@pytest.mark.parametrize(
    "name", [k for k in SMS_TEMPLATES if k not in ("register_otp", "reset_password_otp")]
)
def test_no_other_template_claims_to_be_the_otp_template(provider, name):
    """Every non-OTP template must be excluded — not just the one that broke.

    Fixing only `account_setup_link` would leave the next message type to
    rediscover this the same way: five retries into a dead letter.
    """
    body = SMS_TEMPLATES[name].get("uz")
    if not body:
        pytest.skip(f"{name} has no uz body")
    rendered = body
    for ph in ("{url}", "{otp}", "{code}", "{name}", "{password}", "{link}"):
        rendered = rendered.replace(ph, "XYZ123")
    if rendered == _otp_message():
        pytest.skip(f"{name} is textually the approved template")
    assert provider._message_matches_configured_template(rendered) is False, (
        f"{name} would be sent with the OTP templateId and rejected by the provider"
    )


@pytest.mark.parametrize("bad", ["", None, "hello", "UzCure saytiga kirish uchun"])
def test_junk_and_partial_messages_are_rejected(provider, bad):
    """A partial match must not pass: the provider compares the WHOLE pattern."""
    assert provider._message_matches_configured_template(bad) is False


def test_reset_password_otp_shares_the_approved_template(provider):
    """`reset_password_otp` is documented as the same approved template.

    If that stops being true the provider will start rejecting password resets,
    so it is asserted here rather than assumed from a comment.
    """
    body = SMS_TEMPLATES.get("reset_password_otp", {}).get("uz")
    if not body:
        pytest.skip("reset_password_otp not defined")
    rendered = body.replace("{otp}", "654321")
    assert provider._message_matches_configured_template(rendered) is True


def test_matcher_is_anchored_to_the_registry_not_a_hardcoded_string():
    """The approved copy must come from the registry.

    A hardcoded duplicate would drift from what is registered upstream, which is
    exactly how the original defect became invisible.
    """
    import inspect

    src = inspect.getsource(TextUpSMSProvider._message_matches_configured_template)
    assert "SMS_TEMPLATES" in src
    assert "register_otp" in src


def test_the_send_path_actually_uses_the_matcher():
    """The matcher being correct is worthless if the payload builder ignores it.

    That gap is not hypothetical: hours before this was written, v1058 encrypted
    `sms_jobs.phone` while the model still declared `Column(String)`, so the app
    read ciphertext as a phone number. Both halves were individually fine and
    the pair was broken. This asserts the pair.
    """
    import inspect

    # The gate moved behind `_template_id_for` when per-template ids were added
    # (see test_sms_per_template_ids.py). The guarantee is unchanged and is
    # asserted here as the full chain, so relocating it again cannot quietly
    # drop the matcher.
    send_src = inspect.getsource(TextUpSMSProvider._send_once)
    assert "_template_id_for(message, template_name)" in send_src, (
        "the payload builder must resolve templateId through _template_id_for"
    )
    resolver_src = inspect.getsource(TextUpSMSProvider._template_id_for)
    assert "_message_matches_configured_template(message)" in resolver_src, (
        "the resolver must still gate the legacy single id on the matcher"
    )
    # And it must never be attached unconditionally again.
    assert 'if self.template_id:\n            payload["templateId"]' not in send_src
    assert 'if self.template_id:\n            payload["templateId"]' not in resolver_src
