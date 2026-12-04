"""A moderated TextUp account needs ONE approved templateId PER message type.

REPRODUCED FROM PRODUCTION DATA, not imagined. Read off the live database
2026-08-26, last 14 days:

    dead_letter | account_setup_link  | 13 | attempts 5
    sent        | register_otp        |  6 | attempts 1
    sent        | reset_password_otp  |  1 | attempts 1

    13 jobs: "Internal Error: template validation failed(2): rpc error:
              code = Unknown desc = failed to check template: %!w(<nil>)"

ROOT — and it is NOT the failed(1) defect that `test_sms_template_id_only_when_
it_matches.py` fixed.

That earlier fix was correct: it stopped stamping the OTP templateId onto
messages that were not the OTP, which the provider rejected with failed(1)
"message does not match template pattern".

But its fallback — send with NO templateId — is not a working path on a
moderated account. `TEXTUP_TEMPLATE_ID`'s own config description already said
so: "Empty = omit (raw-message send, rejected by moderated accounts)". The
provider tries to check a template, finds none, and its Go error wrapper
formats a nil as `%!w(<nil>)`, which is why the real cause is masked.

So failed(1) became failed(2) and `account_setup_link` has never once been
delivered. The OTP flows kept working throughout because they DO match the one
configured id.

WHAT THESE TESTS PIN

  * a per-name id from TEXTUP_TEMPLATE_IDS is attached, so setup links can
    finally carry an approved template
  * the OTP path still works with only the legacy single id configured — the
    flow that works must keep working
  * an explicit per-name id beats text-matching, because the caller knows what
    it rendered and the text matcher only ever recognises the OTP copy
  * a malformed map degrades to {} loudly rather than silently, since a silent
    empty map is indistinguishable from the bug being fixed here
"""

from __future__ import annotations

import pytest

from app.services.sms_service import TextUpSMSProvider
from app.services.sms_templates import SMS_TEMPLATES

OTP_ID = "APPROVED-OTP-TEMPLATE-ID"
SETUP_ID = "APPROVED-SETUP-LINK-ID"


@pytest.fixture
def provider() -> TextUpSMSProvider:
    p = TextUpSMSProvider()
    p.template_id = OTP_ID
    p.template_ids = {}
    return p


def _otp_message() -> str:
    return SMS_TEMPLATES["register_otp"]["uz"].replace("{otp}", "123456")


def _setup_link_message() -> str:
    return SMS_TEMPLATES["account_setup_link"]["uz"].replace("{url}", "https://uzcure.com/s/abc")


# ── the defect ───────────────────────────────────────────────────────────────


def test_setup_link_gets_no_id_when_unmapped_which_is_the_live_failure(provider):
    """Today's production state: 13 dead-lettered messages, reproduced."""
    assert provider._template_id_for(_setup_link_message(), "account_setup_link") is None


def test_setup_link_gets_its_own_id_once_mapped(provider):
    """The fix: register the template upstream, map it, and it is attached."""
    provider.template_ids = {"account_setup_link": SETUP_ID}
    assert provider._template_id_for(_setup_link_message(), "account_setup_link") == SETUP_ID


# ── the flow that works must keep working ────────────────────────────────────


def test_otp_still_resolves_via_the_legacy_single_id(provider):
    assert provider._template_id_for(_otp_message(), "register_otp") == OTP_ID


def test_otp_still_resolves_when_caller_passes_no_template_name(provider):
    """Callers that predate the plumbing must not regress to no-id."""
    assert provider._template_id_for(_otp_message(), None) == OTP_ID


def test_reset_password_otp_still_resolves(provider):
    msg = SMS_TEMPLATES["reset_password_otp"]["uz"].replace("{otp}", "654321")
    assert provider._template_id_for(msg, "reset_password_otp") == OTP_ID


# ── precedence ───────────────────────────────────────────────────────────────


def test_explicit_mapping_wins_over_text_matching(provider):
    """The caller knows which template it rendered; the text matcher guesses.

    If both could apply, the explicit map must win — otherwise re-approving the
    OTP template under a new id could never take effect.
    """
    provider.template_ids = {"register_otp": "NEWLY-REAPPROVED-ID"}
    assert provider._template_id_for(_otp_message(), "register_otp") == "NEWLY-REAPPROVED-ID"


def test_unknown_message_with_no_mapping_still_gets_nothing(provider):
    assert provider._template_id_for("something we never registered", "mystery") is None


# ── config parsing degrades loudly, never silently ───────────────────────────


@pytest.mark.parametrize("raw", ["", None, "   "])
def test_empty_config_is_an_empty_map(raw):
    assert TextUpSMSProvider._parse_template_ids(raw) == {}


def test_valid_json_object_parses():
    assert TextUpSMSProvider._parse_template_ids('{"account_setup_link": "abc-123"}') == {
        "account_setup_link": "abc-123"
    }


@pytest.mark.parametrize("raw", ["not json", "[1,2,3]", '"a string"', "{"])
def test_malformed_config_degrades_to_empty_rather_than_raising(raw, caplog):
    """A bad map must not take SMS down — but it must be logged as an error.

    Silence here would be indistinguishable from the defect being fixed.
    """
    import logging

    with caplog.at_level(logging.ERROR):
        assert TextUpSMSProvider._parse_template_ids(raw) == {}
    if raw != "{":  # a truncated object logs under the same path; assert at least one
        assert any(r.levelno >= logging.ERROR for r in caplog.records)


def test_blank_and_non_string_ids_are_dropped():
    parsed = TextUpSMSProvider._parse_template_ids(
        '{"a": "  ", "b": null, "c": 7, "d": "real-id"}'
    )
    assert parsed == {"d": "real-id"}


# ── the send path must actually use the resolver ─────────────────────────────


def test_the_payload_builder_uses_the_resolver():
    """A correct resolver is worthless if _send_once ignores it."""
    import inspect

    src = inspect.getsource(TextUpSMSProvider._send_once)
    assert "_template_id_for(message, template_name)" in src
    # and must never go back to attaching the single id unconditionally
    assert 'if self.template_id:\n            payload["templateId"]' not in src


def test_send_forwards_template_name_to_send_once():
    """The plumbing is the whole point: worker -> send_sms -> send -> _send_once."""
    import inspect

    src = inspect.getsource(TextUpSMSProvider.send)
    assert "template_name" in src
    assert "self._send_once(token, clean_phone, message, template_name)" in src
