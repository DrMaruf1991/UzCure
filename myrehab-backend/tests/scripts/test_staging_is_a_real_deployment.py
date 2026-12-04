"""S1 (host half): staging declares itself a real deployment, and the deploy refuses one that does not.

Staging, measured 2026-10-11 (staging-probes/S1): the api container runs
ENVIRONMENT=development with no DEPLOYMENT_CLASS, written by
deploy/hetzner/bootstrap/staging-env.sh (`ENVIRONMENT=development`, "what lets
the unsigned draft clinical policy load"). Every gate that read the label took
its development branch: the unsigned DRAFT policy (no generation_mode, so
doctor proposals were off - MED-1), no LLM preflight, credentialed localhost
CORS, legacy unkeyed signatures, inert fixture guards.

Invariant: the staging bootstrap writes ENVIRONMENT=staging and
DEPLOYMENT_CLASS=staging and nothing a real deployment refuses (fixture-mode
generation); myrehab-deploy refuses to roll out an env file that lacks the
host's DEPLOYMENT_CLASS or runs ENVIRONMENT=development.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
STAGING_ENV = ROOT / "deploy/hetzner/bootstrap/staging-env.sh"
DEPLOY = ROOT / "deploy/hetzner/deploy/myrehab-deploy"
LIBRARY = DEPLOY.with_name("stop-budget.sh")
BASH = "C:/Program Files/Git/bin/bash.exe" if os.name == "nt" else shutil.which("bash")


def _staging_settings() -> dict[str, str]:
    """The settings `common()` writes, with its shell variables given dummy values."""
    text = STAGING_ENV.read_text(encoding="utf-8")
    block = text.split("cat <<EOF\n", 1)[1].split("\nEOF\n", 1)[0]
    out = {}
    for line in block.splitlines():
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        out[key] = value
    return out


def test_the_staging_bootstrap_declares_a_real_deployment():
    settings = _staging_settings()
    assert settings["ENVIRONMENT"] == "staging"
    assert settings["DEPLOYMENT_CLASS"] == "staging"
    assert "LLM_FIXTURE_MODE" not in settings, "fixture-mode generation is refused in a real deployment"
    # The staging postgres serves TLS (deploy/hetzner/postgres/staging.conf).
    assert settings["DB_SSLMODE"] == "require"
    assert settings["PLAN_V3_APPROVED_POLICY_HASH"] == "$APPROVED_POLICY"


def test_the_staging_bootstrap_refuses_to_run_without_a_signed_policy_hash():
    text = STAGING_ENV.read_text(encoding="utf-8")
    assert re.search(r"\[\[ -n \$APPROVED_POLICY \]\] \|\| \{ .*exit 1; \}", text)


def test_the_app_accepts_the_staging_settings_as_a_real_deployment(monkeypatch):
    """The production validator, run on exactly what the bootstrap writes: a
    real deployment that refuses an unsafe value fails here, not at boot."""
    # The test process's own switches, never part of a deployment's env.
    for name in ("DISABLE_RATE_LIMIT", "OTP_DEV_BYPASS_ENABLED", "LLM_FIXTURE_MODE"):
        monkeypatch.delenv(name, raising=False)
    from app.core.config import Settings
    from app.core.deployment_class import real_deployment

    raw = _staging_settings()
    values = {k: v for k, v in raw.items() if "$" not in v}
    values.update(
        DATABASE_URL="postgresql://u:s3cretLongPw@db:5432/x",  # pragma: allowlist secret -- deployment-settings test fixture
        SECRET_KEY="k" * 64,
        CSRF_SECRET="c" * 64,
        CRON_SECRET="r" * 64,
    )
    built = Settings(_env_file=None, **values)
    assert built.ENVIRONMENT == "staging"
    assert real_deployment(values["DEPLOYMENT_CLASS"]) is True


@pytest.mark.parametrize("declared", [None, "staging", "unknown"])
def test_production_rollout_requires_its_declared_class(tmp_path, declared):
    # The retired cloud-migration helper no longer provisions production.
    # The native rollout owns admission of both current service env files.
    app_env = "ENVIRONMENT=production\n"
    if declared is not None:
        app_env += f"DEPLOYMENT_CLASS={declared}\n"
    done = _check(tmp_path, "prod", app_env)
    assert done.returncode != 0
    assert "DEPLOYMENT_CLASS=production" in done.stderr
    assert "accepted" not in done.stdout


def _check(tmp_path: Path, env: str, app_env: str, mobile_env: str | None = None):
    assert BASH, "bash is required for the real deployment-script test"
    definitions = DEPLOY.read_text(encoding="utf-8").split("\ncase ${1:-} in\n", 1)[0]
    definitions = definitions.replace(
        'source "$INFRA/deploy/stop-budget.sh"', f'source "{LIBRARY.as_posix()}"'
    )
    folder = tmp_path / "env" / env
    folder.mkdir(parents=True)
    (folder / "app.env").write_text(app_env, encoding="utf-8", newline="\n")
    (folder / "mobile.env").write_text(
        app_env if mobile_env is None else mobile_env, encoding="utf-8", newline="\n"
    )
    script = definitions + f'\nROOT="{tmp_path.as_posix()}"\ncheck_deployment_class {env}\necho accepted\n'
    (tmp_path / "check.sh").write_text(script, encoding="utf-8", newline="\n")
    return subprocess.run(
        [BASH, str(tmp_path / "check.sh")], capture_output=True, text=True, timeout=60
    )


def test_the_deploy_refuses_the_env_staging_runs_today(tmp_path):
    done = _check(tmp_path, "staging", "ENVIRONMENT=development\nDEBUG=false\n")
    assert done.returncode != 0
    assert "DEPLOYMENT_CLASS=staging" in done.stderr
    assert "accepted" not in done.stdout


def test_the_deploy_refuses_a_development_label_even_with_the_class(tmp_path):
    done = _check(tmp_path, "staging", "ENVIRONMENT=development\nDEPLOYMENT_CLASS=staging\n")
    assert done.returncode != 0
    assert "ENVIRONMENT=development" in done.stderr


def test_the_deploy_refuses_when_only_one_container_env_declares_it(tmp_path):
    done = _check(
        tmp_path, "staging", "ENVIRONMENT=staging\nDEPLOYMENT_CLASS=staging\n", "ENVIRONMENT=staging\n"
    )
    assert done.returncode != 0
    assert "mobile.env" in done.stderr


@pytest.mark.parametrize("env, declared", [("staging", "staging"), ("prod", "production")])
def test_the_deploy_accepts_a_declared_class(tmp_path, env, declared):
    done = _check(tmp_path, env, f"ENVIRONMENT={'staging' if env == 'staging' else 'production'}\nDEPLOYMENT_CLASS={declared}\n")
    assert done.returncode == 0, done.stderr
    assert "accepted" in done.stdout


def test_every_rollout_checks_the_class_before_touching_a_container():
    text = DEPLOY.read_text(encoding="utf-8")
    body = text.split("roll_out() {", 1)[1]
    assert body.index("check_deployment_class") < body.index("docker image inspect")
