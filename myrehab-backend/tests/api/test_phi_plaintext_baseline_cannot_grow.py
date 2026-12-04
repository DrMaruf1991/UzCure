"""Zero-tolerance regression gate for unreviewed plaintext PHI."""

from __future__ import annotations

from app.core.phi_at_rest import audit


def test_no_plaintext_phi_column_may_appear():
    plaintext = audit()["plaintext"]
    assert not plaintext, f"plaintext PHI column(s): {plaintext}"


def test_the_gate_is_not_vacuous():
    result = audit()
    assert result["checked"] > 10, "the audit walked too little to be meaningful"
    assert result["encrypted"] == result["checked"]
    assert result["ok"] is True
