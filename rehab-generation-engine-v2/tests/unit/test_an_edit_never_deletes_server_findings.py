"""C7-2: a doctor edit cannot delete the server's verification findings.

The edit restored only `case_facts` and `__meta` from the stored plan and took
`findings` from the client, while the edit history treats `findings` as
server-owned and never diffs it. Replayed on staging 561aa188: 6 findings
(2 ACUTE_SIGNAL_PRESENT) became 0, and the history recorded nothing.
"""
from __future__ import annotations

from tests.unit.test_candidate_delivery_path_edit import _SERVER_META, _edit, _plan

_FINDINGS = [
    {"finding_id": "a1x", "code": "ACUTE_SIGNAL_PRESENT", "message_key": "finding.ACUTE_SIGNAL_PRESENT"},
    {"finding_id": "c1", "code": "CLINICAL_SAFETY_REVIEW", "message_key": "finding.CLINICAL_SAFETY_REVIEW"},
]


def test_an_edit_that_omits_the_findings_keeps_them():
    stored = _plan(__meta=_SERVER_META, findings=_FINDINGS)
    sent = {key: value for key, value in stored.items() if key != "findings"}
    assert _edit(stored, sent)["findings"] == _FINDINGS


def test_an_edit_that_rewrites_the_findings_keeps_the_servers():
    stored = _plan(__meta=_SERVER_META, findings=_FINDINGS)
    assert _edit(stored, {**stored, "findings": []})["findings"] == _FINDINGS


def test_a_plan_without_findings_does_not_gain_client_ones():
    stored = _plan(__meta=_SERVER_META)
    written = _edit(stored, {**stored, "findings": [{"finding_id": "x", "code": "INVENTED", "message_key": "finding.INVENTED"}]})
    assert "findings" not in written
