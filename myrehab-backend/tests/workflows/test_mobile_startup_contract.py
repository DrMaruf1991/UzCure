import os
import shutil
import subprocess
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[2]



def _api_stop_grace_seconds() -> int:
    import re as _re
    start = (Path(__file__).resolve().parents[2] / "start.sh").read_text(encoding="utf-8")
    return int(_re.search(r"^\s*GRACEFUL_TIMEOUT_S=(\d+)\s*$", start, _re.MULTILINE).group(1)) + 10

def _fake_command(path: Path, name: str) -> None:
    command = path / name
    command.write_text(
        '#!/bin/sh\nprintf "%s\\n" "' + name + ' $*" >> "$CAPTURE"\n',
        encoding="utf-8",
        newline="\n",
    )
    command.chmod(0o755)


def _run_start(tmp_path: Path, **environment: str) -> subprocess.CompletedProcess[str]:
    run_dir = tmp_path / "checkout"
    run_dir.mkdir()
    for script_name in ("start.sh", "start-mobile.sh"):
        (run_dir / script_name).write_text(
            (ROOT / script_name).read_text(encoding="utf-8"), encoding="utf-8", newline="\n"
        )
    # Full startup sources the tracked stop-budget contract before serving.
    budget = Path("deploy/hetzner/deploy/stop-budget.sh")
    (run_dir / budget).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / budget, run_dir / budget)

    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for name in ("python", "gunicorn", "uvicorn"):
        _fake_command(fake_bin, name)

    capture = tmp_path / "commands.log"
    bash = "bash"
    bin_path, capture_path = str(fake_bin), str(capture)
    if os.name == "nt":
        # Windows' bash.exe may be a WSL launcher without an installed distro.
        git = shutil.which("git")
        assert git, "The Windows startup contract requires Git Bash"
        bash = str(Path(git).resolve().parents[1] / "bin" / "bash.exe")
        assert Path(bash).is_file(), "Git Bash must be installed to run startup contracts"
        bin_path = "/" + fake_bin.drive[0].lower() + fake_bin.as_posix()[2:]
        capture_path = "/" + capture.drive[0].lower() + capture.as_posix()[2:]
    env = {
        **os.environ,
        "PATH": f"{bin_path}:/usr/bin:/bin",
        "CAPTURE": capture_path,
        "SCHEDULER_ENABLED": "false",
        "SMS_ENABLED": "false",
        "SMS_ASYNC_ENABLED": "false",
        # The API stop budget that outlasts start.sh's drain (graceful + 10 s margin), read from its owner.
        "MYREHAB_CONTAINER_STOP_GRACE": f"{_api_stop_grace_seconds()}s",
        **environment,
    }
    result = subprocess.run(
        [bash, "start.sh"],
        cwd=run_dir,
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    result.commands = capture.read_text(encoding="utf-8") if capture.exists() else ""  # type: ignore[attr-defined]
    return result


def test_mobile_dispatch_precedes_every_mutating_full_startup_command() -> None:
    source = (ROOT / "start.sh").read_text(encoding="utf-8")

    dispatch = source.index("SERVICE_ROLE")
    assert dispatch < source.index("app.scripts.bootstrap")


def test_mobile_role_runs_only_allowlisted_mobile_commands(tmp_path: Path) -> None:
    result = _run_start(tmp_path, SERVICE_ROLE="mobile_api", SMS_ASYNC_ENABLED="true")

    assert result.returncode == 0, result.stderr
    assert "scripts/test_migrations.py" in result.commands
    assert "-m app.db.schema_head" in result.commands
    assert "app.mobile_main:app" in result.commands
    assert "cleanup_duplicate_current_plans" not in result.commands
    assert "alembic upgrade" not in result.commands
    assert "create_missing_tables" not in result.commands
    assert "app.seeds" not in result.commands


def test_default_role_preserves_full_startup(tmp_path: Path) -> None:
    result = _run_start(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "scripts/test_migrations.py" in result.commands
    assert "-m app.scripts.bootstrap" in result.commands
    assert result.commands.index("app.scripts.bootstrap") < result.commands.index("gunicorn app.main:app")
    assert "gunicorn app.main:app" in result.commands


def test_unknown_role_stops_before_mutating_commands(tmp_path: Path) -> None:
    result = _run_start(tmp_path, SERVICE_ROLE="unexpected")

    assert result.returncode == 2
    assert "unexpected" in result.stderr
    assert result.commands == ""


@pytest.mark.parametrize("flag", ["SCHEDULER_ENABLED", "SMS_ENABLED"])
def test_mobile_role_rejects_worker_ownership_flags(tmp_path: Path, flag: str) -> None:
    result = _run_start(
        tmp_path, SERVICE_ROLE="mobile_api", SMS_ASYNC_ENABLED="true", **{flag: "true"}
    )

    assert result.returncode != 0
    assert flag in result.stderr
    assert "app.mobile_main:app" not in result.commands


def test_mobile_role_allows_async_sms_enqueue(tmp_path: Path) -> None:
    """Enqueueing must be permitted: it is the only way this role delivers OTP.

    Regression guard. While this was rejected, mobile OTP requests returned HTTP
    200 and sent nothing -- false routes /auth/register to the synchronous
    sender, which no-ops under SMS_ENABLED=false.
    """
    result = _run_start(tmp_path, SERVICE_ROLE="mobile_api", SMS_ASYNC_ENABLED="true")

    assert result.returncode == 0, result.stderr
    assert "app.mobile_main:app" in result.commands


def test_mobile_role_warns_but_boots_when_enqueue_is_off(tmp_path: Path) -> None:
    """Boots (so image and setting can be rolled out independently) but says so.

    A strict guard here would deadlock the rollout in both directions: the old
    image rejects true, and a strict new image would reject the false that is
    still set when it first boots.
    """
    result = _run_start(tmp_path, SERVICE_ROLE="mobile_api", SMS_ASYNC_ENABLED="false")

    assert result.returncode == 0, result.stderr
    assert "app.mobile_main:app" in result.commands
    assert "SMS_ASYNC_ENABLED" in result.stderr
    assert "deliver NOTHING" in result.stderr


def test_mobile_role_never_owns_the_sms_worker(tmp_path: Path) -> None:
    """Enqueueing must not also start a sender: the full service owns that."""
    result = _run_start(tmp_path, SERVICE_ROLE="mobile_api", SMS_ASYNC_ENABLED="true")

    assert result.returncode == 0, result.stderr
    assert "app.workers.sms_worker" not in result.commands


@pytest.mark.parametrize("role", ["full", "mobile_api"])
def test_both_roles_size_the_pool_from_the_server_before_serving(tmp_path: Path, role: str) -> None:
    result = _run_start(tmp_path, SERVICE_ROLE=role, SMS_ASYNC_ENABLED="true")

    assert result.returncode == 0, result.stderr
    server = "app.mobile_main:app" if role == "mobile_api" else "app.main:app"
    assert "-m app.db.server_budget" in result.commands
    assert result.commands.index("-m app.db.server_budget") < result.commands.index(server)
