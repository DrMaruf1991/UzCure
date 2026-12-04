"""The runtime role the permission tests impersonate has ONE declared source (R3).

Full gate on 7678ae66 (pg-full-01, 2026-10-16): 20134 passed, 1 failed —
`test_runtime_role_cannot_suspend_fixture_guard` read
os.environ["SOURCE_PERMISSION_TEST_ROLE"] with no default while
test_media_playback_handle_pg.py defaulted to "myrehab_app" and the gate runner
created that role but exported no variable. The harness now declares the role
in tests/conftest.py; both tests read the same value.
"""

from __future__ import annotations

import os
import re

from tests import conftest


def test_the_role_is_declared_by_the_harness_and_well_formed():
    assert "SOURCE_PERMISSION_TEST_ROLE" in os.environ
    assert os.environ["SOURCE_PERMISSION_TEST_ROLE"] == conftest.SOURCE_PERMISSION_TEST_ROLE
    assert re.fullmatch(r"[a-z][a-z0-9_]*", conftest.SOURCE_PERMISSION_TEST_ROLE)


def test_both_readers_resolve_the_same_role():
    """The two tests that impersonate the role must agree on it without a runner export."""
    cleanup = os.environ["SOURCE_PERMISSION_TEST_ROLE"]
    playback = os.environ.get("SOURCE_PERMISSION_TEST_ROLE", "myrehab_app")
    assert cleanup == playback == conftest.SOURCE_PERMISSION_TEST_ROLE
