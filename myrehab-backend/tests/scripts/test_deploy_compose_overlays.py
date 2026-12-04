"""compose() applies app.yml plus each existing app.<env>-*.yml overlay, so no deploy drops host-only config."""
from __future__ import annotations

from tests.scripts.test_the_backend_deploy_builds_only_its_commit import REPO, _bash, pytestmark  # noqa: F401


def _compose_args(tmp_path, env: str, overlays: tuple[str, ...]) -> str:
    infra, root = tmp_path / "infra", tmp_path / "root"
    (infra / "compose").mkdir(parents=True)
    (infra / "compose/app.yml").write_text("services: {}\n")
    for name in overlays:
        (infra / "compose" / name).write_text("services: {}\n")
    body = f'INFRA="{infra}"; ROOT="{root}"; docker() {{ echo "$@"; }}; compose {env} config'
    result = _bash(tmp_path, body)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_staging_compose_includes_its_overlays(tmp_path):
    infra, root = tmp_path / "infra", tmp_path / "root"
    out = _compose_args(tmp_path, "staging", ("app.staging-media.yml",))
    assert f"-f {infra}/compose/app.yml -f {infra}/compose/app.staging-media.yml" in out
    assert f"--env-file {root}/env/staging/stack.env" in out


def test_prod_compose_arguments_are_unchanged(tmp_path):
    infra, root = tmp_path / "infra", tmp_path / "root"
    out = _compose_args(tmp_path, "prod", ("app.staging-media.yml",))
    assert out == f"compose --env-file {root}/env/prod/stack.env -f {infra}/compose/app.yml config"


def test_the_repo_ships_the_staging_media_overlay():
    text = (REPO / "deploy/hetzner/compose/app.staging-media.yml").read_text(encoding="utf-8")
    api = text.split("  api:", 1)[1].split("\n  clamav:", 1)[0]
    assert ":/var/lib/myrehab/native-media-source:ro" in api
    assert ":/var/lib/myrehab/native-media\n" in api + "\n"
