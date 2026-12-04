"""ROOT V1-BOOT: the boot step records rights only; registration is its own command.

Staging a9d9869 attempt 2 (2026-10-11): the boot step `library_media --apply` registered the
959 library videos inside the bootstrap lock at ~8.3 s each; the API never became healthy.
`--rights` (the boot step) never reaches registration; `--register` (run after the API is
healthy) never writes rights and takes no bootstrap lock. The host boot itself is guarded by
tests/unit/test_boot_never_registers_library_videos.py (host-integration/library-media-boot-step.patch).
"""
import inspect

import pytest

from app.scripts import library_media, provision_staging_video_rights, register_owner_approved_videos


@pytest.fixture
def leaves(monkeypatch):
    calls = []
    # ROOT V5: an explicit principal is passed through; otherwise check/verify resolve LIBRARY_MEDIA_ACTOR.
    monkeypatch.setenv("LIBRARY_MEDIA_ACTOR", "1:1")
    monkeypatch.setattr(provision_staging_video_rights, "main",
                        lambda argv=None: calls.append(("rights", tuple(argv or ()))) or 0)
    monkeypatch.setattr(register_owner_approved_videos, "main",
                        lambda argv=None: calls.append(("register", tuple(argv or ()))) or 0)
    monkeypatch.setattr(library_media, "check", lambda strict, principal=None: calls.append(("check", strict, principal)) or 0)
    return calls


def test_the_boot_step_records_rights_and_reads_the_invariant_without_registering(leaves):
    assert library_media.main(["--rights", "--apply"]) == 0
    assert leaves == [("rights", ("--apply",)), ("check", False, None)]


def test_a_rights_dry_run_writes_nothing(leaves):
    assert library_media.main(["--rights"]) == 0
    assert leaves == [("rights", ()), ("check", False, None)]


def test_registration_is_its_own_command_and_writes_no_rights(leaves):
    assert library_media.main(["--register", "--doctor-user-id", "7", "--clinic-id", "3", "--apply"]) == 0
    assert leaves == [("register", ("--doctor-user-id", "7", "--clinic-id", "3", "--apply")), ("check", True, (7, 3))]


def test_registration_names_its_actor(leaves):
    with pytest.raises(SystemExit):
        library_media.main(["--register", "--apply"])
    assert leaves == []


def test_registration_takes_no_bootstrap_lock():
    for module in (library_media, register_owner_approved_videos):
        assert "bootstrap_lock" not in inspect.getsource(module)


def test_the_verification_is_a_read_only_mode(leaves, monkeypatch):
    monkeypatch.setattr(library_media, "verify",
                        lambda strict, principal=None: leaves.append(("verify", strict, principal)) or 0)
    assert library_media.main(["--verify", "--strict"]) == 0
    assert library_media.main(["--verify", "--strict", "--doctor-user-id", "7", "--clinic-id", "3"]) == 0
    assert leaves == [("verify", True, None), ("verify", True, (7, 3))]
