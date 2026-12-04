#!/usr/bin/env python3
"""Runner-reproducible Docker build context builder using ONLY checked-out repo trees.

Zero local D: paths, zero parallel repository:
- Reads the CI-stamped artifact manifest (`stamped-release-manifest.json`), the checked-out
  `DrMaruf1991/myrehab-backend` tree (`ops/releases/backend-overlay/` + `backend-overlay-manifest.json`),
  and the checked-out `DrMaruf1991/rehab-generation-engine-v2` tree at `pinned_engine_commit`.
- Verifies exact byte-for-byte content hashes and clean committed git state.
- Preserves existing production LLM configuration (forbids single_llm overrides in overlay).
- Emits deterministic Docker build contexts (`backend/`, `backend-rescue/`, `engine/`)
  layered strictly on pinned `uzcure-registry-base:<base_image_sha256>` with truthful OCI
  labels and `ENV V4_GIT_COMMIT`, plus `build-plan.json` for `myrehab-deploy prod-release`.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

from stamp_ci_release_artifact import ARTIFACT_SCHEMA, collect_overlay_dir, component_content_sha256, sha256_lf


class RunnerBuildError(RuntimeError):
    """Raised when runner-side source verification or context assembly fails."""


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RunnerBuildError(f"git {' '.join(args)} failed in {repo}: {proc.stderr.strip()}")
    return proc.stdout


def render_dockerfile(
    *,
    base_image: str,
    user: str,
    release_id: str,
    component: str,
    oci_revision: str,
    base_git_revision: str,
    content_sha256: str,
    overlay_revision: str | None = None,
    manifest_sha256: str | None = None,
    engine_git_commit_env: str | None = None,
) -> str:
    base_tag = "uzcure-registry-base:" + base_image.split(":", 1)[1]
    lines = [
        f"FROM {base_tag}",
        "USER root",
        f"COPY --chown={user}:{user} overlay/ /app/",
        f"LABEL com.uzcure.registry-repair={json.dumps(release_id)}",
        f"LABEL com.uzcure.component={json.dumps(component)}",
        f"LABEL com.uzcure.base-image={json.dumps(base_image)}",
        f"LABEL com.uzcure.base-git-revision={json.dumps(base_git_revision)}",
        f"LABEL com.uzcure.component-content-sha256={json.dumps(content_sha256)}",
        f"LABEL org.opencontainers.image.revision={json.dumps(oci_revision)}",
    ]
    if overlay_revision is not None:
        lines.append(f"LABEL com.uzcure.overlay-revision={json.dumps(overlay_revision)}")
    if manifest_sha256 is not None:
        lines.append(f"LABEL com.uzcure.source-manifest-sha256={json.dumps(manifest_sha256)}")
    if engine_git_commit_env is not None:
        lines.append(f"ENV V4_GIT_COMMIT={engine_git_commit_env}")
    lines.append(f"USER {user}")
    return "\n".join(lines) + "\n"


def prepare_runner_build_contexts(
    *,
    backend_repo_root: Path,
    engine_repo_root: Path,
    artifact_manifest_path: Path,
    out_dir: Path,
    engine_subdir: str = "uzcure-v4-engine",
) -> dict[str, Any]:
    doc = json.loads(artifact_manifest_path.read_bytes().decode("utf-8"))
    if doc.get("schema") != ARTIFACT_SCHEMA:
        raise RunnerBuildError(f"Unsupported artifact schema: {doc.get('schema')!r}")
    if doc.get("target_environment") != "prod":
        raise RunnerBuildError("REFUSED: target_environment must be 'prod'")

    att = doc["ci_attestation"]
    release_id = doc["release_id"]
    be_head = _git(backend_repo_root, "rev-parse", "--verify", "HEAD").strip()
    if be_head != att["backend_repo_commit"]:
        raise RunnerBuildError(f"Backend checkout {be_head} != artifact commit {att['backend_repo_commit']}")
    if _git(backend_repo_root, "status", "--porcelain", "--untracked-files=all").strip():
        raise RunnerBuildError("Backend runner checkout is dirty")

    eng_head = _git(engine_repo_root, "rev-parse", "--verify", "HEAD").strip()
    if eng_head != doc["pinned_engine_commit"]:
        raise RunnerBuildError(f"Engine checkout {eng_head} != pinned_engine_commit {doc['pinned_engine_commit']}")
    if _git(engine_repo_root, "status", "--porcelain", "--untracked-files=all").strip():
        raise RunnerBuildError("Engine runner checkout is dirty")

    # 1. Backend & rescue overlays from committed ops/releases/backend-overlay/
    be_files = collect_overlay_dir(backend_repo_root / doc["overlay_dir"])
    be_csha = component_content_sha256(be_files)
    if be_csha != att["backend_content_sha256"]:
        raise RunnerBuildError("Backend overlay content SHA-256 mismatch against CI artifact")

    # Preserve existing production LLM setup: refuse single_llm enablement in committed overlay
    for forbidden_rel in ("app/features/plan_generation/application/generation_strategy.py",):
        if forbidden_rel in be_files and b"single_llm" in be_files[forbidden_rel]:
            raise RunnerBuildError(f"REFUSED: {forbidden_rel} references single_llm (USER_LATEST_ENGINE_SCOPE.md)")

    rescue_files = {k: be_files[k] for k in doc["alembic"]["required_rescue_files"]}
    rescue_csha = component_content_sha256(rescue_files)
    if rescue_csha != att["rescue_content_sha256"]:
        raise RunnerBuildError("Rescue overlay content SHA-256 mismatch against CI artifact")

    # 2. Engine overlay from checked-out engine repo uzcure-v4-engine/uzcure_v4
    eng_pkg_root = engine_repo_root / engine_subdir / "uzcure_v4"
    if not eng_pkg_root.is_dir():
        raise RunnerBuildError(f"Engine package directory missing: {eng_pkg_root}")
    eng_files = {f"uzcure_v4/{k}": v for k, v in collect_overlay_dir(eng_pkg_root).items()}
    eng_csha = component_content_sha256(eng_files)

    base = doc["base_images"]
    specs = {
        "backend": {
            "base_image": base["backend_base_image"],
            "base_git_revision": base["backend_base_git_revision"],
            "user": "appuser",
            "oci_revision": att["backend_oci_revision"],
            "overlay_revision": att["backend_repo_commit"],
            "manifest_sha256": att["overlay_manifest_sha256"],
            "content_sha256": be_csha,
            "engine_git_commit_env": None,
            "files": be_files,
            "tag": f"uzcure-registry-backend:{release_id}",
        },
        "backend-rescue": {
            "base_image": base["backend_base_image"],
            "base_git_revision": base["backend_base_git_revision"],
            "user": "appuser",
            "oci_revision": att["rescue_oci_revision"],
            "overlay_revision": att["backend_repo_commit"],
            "manifest_sha256": att["overlay_manifest_sha256"],
            "content_sha256": rescue_csha,
            "engine_git_commit_env": None,
            "files": rescue_files,
            "tag": f"uzcure-registry-backend-rescue:{release_id}",
        },
        "engine": {
            "base_image": base["engine_base_image"],
            "base_git_revision": base["engine_base_git_revision"],
            "user": "v4",
            "oci_revision": doc["pinned_engine_commit"],
            "overlay_revision": None,
            "manifest_sha256": None,
            "content_sha256": eng_csha,
            "engine_git_commit_env": doc["pinned_engine_commit"],
            "files": eng_files,
            "tag": f"uzcure-registry-engine:{release_id}",
        },
    }

    out_dir.mkdir(parents=True, exist_ok=True)
    plan: dict[str, Any] = {
        "release_id": release_id,
        "backend_repo_commit": att["backend_repo_commit"],
        "engine_repo_commit": doc["pinned_engine_commit"],
        "components": {},
    }
    for comp, s in specs.items():
        cdir = out_dir / comp
        for rel, raw in s["files"].items():
            dst = cdir / "overlay" / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(raw)
        df = render_dockerfile(
            base_image=s["base_image"],
            user=s["user"],
            release_id=release_id,
            component=comp,
            oci_revision=s["oci_revision"],
            base_git_revision=s["base_git_revision"],
            content_sha256=s["content_sha256"],
            overlay_revision=s["overlay_revision"],
            manifest_sha256=s["manifest_sha256"],
            engine_git_commit_env=s["engine_git_commit_env"],
        )
        (cdir / "Dockerfile").write_text(df, encoding="utf-8", newline="\n")
        plan["components"][comp] = {
            "context_dir": str(cdir),
            "tag": s["tag"],
            "base_image": s["base_image"],
            "base_tag": "uzcure-registry-base:" + s["base_image"].split(":", 1)[1],
            "oci_revision": s["oci_revision"],
            "content_sha256": s["content_sha256"],
            "file_count": len(s["files"]),
        }

    (out_dir / "build-plan.json").write_text(json.dumps(plan, indent=2) + "\n", encoding="utf-8", newline="\n")
    return plan


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Build runner-reproducible Docker contexts from checked-out repos.")
    p.add_argument("--backend-repo", type=Path, required=True)
    p.add_argument("--engine-repo", type=Path, required=True)
    p.add_argument("--artifact-manifest", type=Path, required=True)
    p.add_argument("--out-dir", type=Path, required=True)
    p.add_argument("--engine-subdir", default="uzcure-v4-engine")
    args = p.parse_args(argv)
    try:
        plan = prepare_runner_build_contexts(
            backend_repo_root=args.backend_repo,
            engine_repo_root=args.engine_repo,
            artifact_manifest_path=args.artifact_manifest,
            out_dir=args.out_dir,
            engine_subdir=args.engine_subdir,
        )
    except (RunnerBuildError, KeyError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}), file=sys.stderr)
        return 2
    print(json.dumps(plan, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
