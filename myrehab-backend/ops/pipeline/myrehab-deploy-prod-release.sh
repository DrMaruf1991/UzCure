#!/usr/bin/env bash
# Hardened V11 (final handoff) root entrypoint for `/srv/myrehab/infra/deploy/myrehab-deploy prod-release`.
#
# Consolidates ALL prior fixes + V10 independent audit closures:
# 1. PRE-SIDE-EFFECT ARGV & PATH CONTAINMENT VALIDATION before ANY mkdir/chmod/trap.
# 2. PRIVILEGED ROOT INDEPENDENT GITHUB CI ARTIFACT AUTHENTICATION (`fetch_and_verify_ci_artifact.py`):
#    - Consumes short-lived read-only `GITHUB_TOKEN` once from fd 0 (`--token-stdin`, delivered by
#      `launch_prod_release_root.py`, NEVER in argv/env/file/logs — no persisted broad root PAT).
#    - Fixed `https://api.github.com` & `DrMaruf1991/myrehab-backend` (no arbitrary endpoint env).
#    - Bounded pagination for runs + artifacts, strict HTTPS-only redirect + full-origin auth strip,
#      exact derived artifact name `prod-release-manifest-{target_sha}-attempt-{run_attempt}`,
#      exact byte comparison against runner manifest.
# 3. INDEPENDENT CI ENGINE TREE/FILE INVENTORY ATTESTATION (ZERO runner-plan fallback).
# 4. PRODUCTION-VALID HERMETIC SETTINGS (`DEPLOYMENT_CLASS=production`, `ARTIFACT_SIGNING_KEY`, etc.)
#    + REAL RUNTIME IMPORTS (`verify_assembled_overlay_runtime.py`).
# 5. Preserves V8 root-owned 0700 staging, strict Dockerfile grammar + root generation, and
#    V8 crash-safe durable `fsync` privilege lease + `SIGKILL` recovery in `release-prod-orchestrate.sh`.
set -euo pipefail

MANIFEST=${1:?manifest.json required}
BUILD_PLAN=${2:?build-plan.json required}
RELEASE=${3:?release_id required}
TARGET_SHA=${4:?40-hex commit sha required}
ARTIFACTS_DIR=${5:?artifacts_dir required}
CI_RUN_ID=${6:?positive integer ci_run_id required}

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
PY=$(command -v python3 || command -v python || true)
[[ -n $PY ]] || { echo "REFUSED: python3/python required" >&2; exit 2; }

if [[ ${ORCH_ISOLATED_TEST_MODE:-0} == 1 ]]; then
  ALLOWED_WORKSPACE_ROOT=${ORCH_ALLOWED_WORKSPACE_ROOT:?ORCH_ALLOWED_WORKSPACE_ROOT required in isolated test mode}
  ORCH_SCRIPT=${ORCH_PROD_SCRIPT:-$SCRIPT_DIR/release-prod-orchestrate.sh}
  CORRECTIONS_CLI_PY=${ORCH_CORRECTIONS_CLI_PY:-$SCRIPT_DIR/registry_corrections_cli.py}
  VERIFY_IMAGES_PY=${ORCH_VERIFY_IMAGES_PY:-$SCRIPT_DIR/verify_assembled_overlay_runtime.py}
  AUTH_CI_PY=${ORCH_AUTH_CI_PY:-$SCRIPT_DIR/fetch_and_verify_ci_artifact.py}
  TEST_API_FIXTURE_DIR=${ORCH_TEST_GITHUB_API_FIXTURE_DIR:?ORCH_TEST_GITHUB_API_FIXTURE_DIR required in isolated test mode}
  DOCKER=${ORCH_DOCKER:-docker}
  PROD_ROOT=${ORCH_ROOT:?ORCH_ROOT required in isolated test mode}
  [[ $PROD_ROOT != /srv/myrehab && $PROD_ROOT != /srv/myrehab/* ]] || { echo "REFUSED: test mode cannot target /srv/myrehab" >&2; exit 2; }
else
  for _v in ORCH_ALLOWED_WORKSPACE_ROOT ORCH_PROD_SCRIPT ORCH_CORRECTIONS_CLI_PY ORCH_VERIFY_IMAGES_PY ORCH_AUTH_CI_PY ORCH_TEST_GITHUB_API_FIXTURE_DIR ORCH_TEST_REQUIRE_TOKEN_STDIN ORCH_DOCKER ORCH_ROOT GITHUB_API_URL; do
    [[ -z ${!_v:-} ]] || { echo "REFUSED: $_v is forbidden in production mode" >&2; exit 2; }
  done
  ALLOWED_WORKSPACE_ROOT=/opt/actions-runner/_work/myrehab-backend
  ORCH_SCRIPT=/srv/myrehab/infra/deploy/release-prod-orchestrate.sh
  CORRECTIONS_CLI_PY=/srv/myrehab/infra/deploy/registry_corrections_cli.py
  VERIFY_IMAGES_PY=/srv/myrehab/infra/deploy/verify_assembled_overlay_runtime.py
  AUTH_CI_PY=/srv/myrehab/infra/deploy/fetch_and_verify_ci_artifact.py
  DOCKER=docker
  PROD_ROOT=/srv/myrehab
fi

[[ -f $ORCH_SCRIPT ]] || { echo "REFUSED: orchestrator script missing: $ORCH_SCRIPT" >&2; exit 2; }
[[ -f $CORRECTIONS_CLI_PY ]] || { echo "REFUSED: corrections CLI missing: $CORRECTIONS_CLI_PY" >&2; exit 2; }
[[ -f $VERIFY_IMAGES_PY ]] || { echo "REFUSED: image verifier missing: $VERIFY_IMAGES_PY" >&2; exit 2; }
[[ -f $AUTH_CI_PY ]] || { echo "REFUSED: root CI authenticator missing: $AUTH_CI_PY" >&2; exit 2; }

# ---- Step 0A: Validate ALL argv and path containment BEFORE ANY filesystem side effect ----
STAGE_ROOT=$("$PY" - "$PROD_ROOT" "$ALLOWED_WORKSPACE_ROOT" "$MANIFEST" "$BUILD_PLAN" "$RELEASE" "$TARGET_SHA" "$ARTIFACTS_DIR" "$CI_RUN_ID" "$$" <<'PY'
import os, pathlib, re, sys

prod_root = pathlib.Path(os.path.realpath(sys.argv[1]))
allowed_root = pathlib.Path(os.path.realpath(sys.argv[2]))
manifest_p = pathlib.Path(os.path.realpath(sys.argv[3]))
plan_p = pathlib.Path(os.path.realpath(sys.argv[4]))
release_id = sys.argv[5]
target_sha = sys.argv[6]
art_dir = pathlib.Path(os.path.realpath(sys.argv[7]))
ci_run_id = sys.argv[8]
pid = sys.argv[9]

if "/" in release_id or "\\" in release_id or ".." in release_id or not re.fullmatch(r"[a-z0-9][a-z0-9._-]{3,63}", release_id):
    raise SystemExit(f"REFUSED: invalid release_id syntax: {release_id!r}")
if any(tok in release_id.lower() for tok in ("staging", "preview", "dev")):
    raise SystemExit(f"REFUSED: forbidden release_id: {release_id!r}")
if not re.fullmatch(r"[0-9a-f]{40}", target_sha):
    raise SystemExit(f"REFUSED: invalid 40-hex commit sha: {target_sha!r}")
if not re.fullmatch(r"[1-9][0-9]{0,19}", ci_run_id):
    raise SystemExit(f"REFUSED: invalid positive integer ci_run_id: {ci_run_id!r}")
if not re.fullmatch(r"[0-9]+", pid):
    raise SystemExit("REFUSED: invalid pid")

for label, p in (("manifest", manifest_p), ("build-plan", plan_p), ("artifacts-dir", art_dir)):
    try:
        p.relative_to(allowed_root)
    except ValueError:
        raise SystemExit(f"REFUSED: {label} ({p}) escapes allowed workspace root ({allowed_root})")
if not manifest_p.is_file() or not plan_p.is_file() or not art_dir.is_dir():
    raise SystemExit("REFUSED: manifest, build-plan, or artifacts-dir missing")

staging_base = (prod_root / "staging").resolve()
leaf = f"{release_id}-{pid}"
stage_candidate = (staging_base / leaf).resolve()
if stage_candidate.parent != staging_base:
    raise SystemExit(f"REFUSED: stage_root ({stage_candidate}) escapes staging base ({staging_base})")
print(str(stage_candidate))
PY
)

# Only AFTER all argv/path validations pass: create private root-owned staging dir
mkdir -p "$STAGE_ROOT"
chmod 0700 "$STAGE_ROOT"
trap 'rm -rf "$STAGE_ROOT"' EXIT

# ---- Step 0B: Privileged root independent GitHub CI run & immutable artifact authentication ----
AUTHENTICATED_MANIFEST="$STAGE_ROOT/authenticated-manifest.json"
if [[ ${ORCH_ISOLATED_TEST_MODE:-0} == 1 ]]; then
  AUTH_EXTRA_ARGS=(--test-api-fixture-dir "$TEST_API_FIXTURE_DIR")
  if [[ ${ORCH_TEST_REQUIRE_TOKEN_STDIN:-0} == 1 ]]; then
    AUTH_EXTRA_ARGS+=(--token-stdin)
  fi
  "$PY" "$AUTH_CI_PY" \
    --ci-run-id "$CI_RUN_ID" \
    --target-sha "$TARGET_SHA" \
    --release-id "$RELEASE" \
    --runner-manifest "$MANIFEST" \
    --out-manifest "$AUTHENTICATED_MANIFEST" \
    "${AUTH_EXTRA_ARGS[@]}" >/dev/null
else
  # Default production path: consume short-lived read-only GITHUB_TOKEN once from stdin (fd 0)
  "$PY" "$AUTH_CI_PY" \
    --ci-run-id "$CI_RUN_ID" \
    --target-sha "$TARGET_SHA" \
    --release-id "$RELEASE" \
    --runner-manifest "$MANIFEST" \
    --out-manifest "$AUTHENTICATED_MANIFEST" \
    --token-stdin >/dev/null
fi

# ---- Step 1: Stage immutable copies, hash ACTUAL overlay bytes against ROOT-AUTHENTICATED manifest ----
STAGED_PLAN_JSON="$STAGE_ROOT/staged-build-plan.json"
PARSED_JSON=$("$PY" - "$ALLOWED_WORKSPACE_ROOT" "$AUTHENTICATED_MANIFEST" "$BUILD_PLAN" "$RELEASE" "$TARGET_SHA" "$ARTIFACTS_DIR" "$STAGE_ROOT" "$STAGED_PLAN_JSON" <<'PY'
import hashlib, json, os, pathlib, re, stat, sys

allowed_root = pathlib.Path(os.path.realpath(sys.argv[1]))
staged_manifest_p = pathlib.Path(os.path.realpath(sys.argv[2]))
plan_p = pathlib.Path(os.path.realpath(sys.argv[3]))
release_id = sys.argv[4]
target_sha = sys.argv[5]
art_dir = pathlib.Path(os.path.realpath(sys.argv[6]))
stage_root = pathlib.Path(os.path.realpath(sys.argv[7]))
staged_plan_out = pathlib.Path(sys.argv[8])

def must_be_inside(p: pathlib.Path, label: str) -> None:
    try:
        p.relative_to(allowed_root)
    except ValueError:
        raise SystemExit(f"REFUSED: {label} ({p}) escapes allowed workspace root ({allowed_root})")

def sha256_lf(raw: bytes) -> str:
    return hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()

def canonical_content_sha256(file_hashes: dict[str, str]) -> str:
    lines = [f"{p}:{h}" for p, h in sorted(file_hashes.items())]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()

if staged_manifest_p.parent != stage_root or not staged_manifest_p.is_file():
    raise SystemExit("REFUSED: root-authenticated manifest missing inside stage_root")
must_be_inside(plan_p, "build-plan")
must_be_inside(art_dir, "artifacts-dir")
if not plan_p.is_file() or not art_dir.is_dir():
    raise SystemExit("REFUSED: build-plan or artifacts-dir missing")

manifest = json.loads(staged_manifest_p.read_text(encoding="utf-8"))
plan = json.loads(plan_p.read_text(encoding="utf-8"))

if manifest.get("schema") != "uzcure-ci-stamped-release-manifest/3":
    raise SystemExit(
        f"REFUSED: V9 requires CI-stamped schema 'uzcure-ci-stamped-release-manifest/3', "
        f"got {manifest.get('schema')!r}"
    )
if manifest.get("target_environment") != "prod":
    raise SystemExit("REFUSED: manifest target_environment must be 'prod'")
if manifest.get("release_id") != release_id or plan.get("release_id") != release_id:
    raise SystemExit("REFUSED: release_id mismatch across args, manifest, and build-plan")
att = manifest.get("ci_attestation") or {}
if att.get("backend_repo_commit") != target_sha or plan.get("backend_repo_commit") != target_sha:
    raise SystemExit("REFUSED: commit SHA mismatch across args, manifest, and build-plan")
eng_commit = manifest.get("pinned_engine_commit", "")
if not re.fullmatch(r"[0-9a-f]{40}", str(eng_commit)) or plan.get("engine_repo_commit") != eng_commit:
    raise SystemExit("REFUSED: engine commit mismatch between build-plan and manifest")
if att.get("engine_repo_commit") != eng_commit:
    raise SystemExit("REFUSED: ci_attestation.engine_repo_commit missing or mismatches pinned_engine_commit")
eng_tree_oid = str(att.get("engine_tree_oid", ""))
if not re.fullmatch(r"[0-9a-f]{40}", eng_tree_oid):
    raise SystemExit("REFUSED: ci_attestation.engine_tree_oid missing or invalid (must be 40-hex git tree OID)")

base = manifest.get("base_images") or {}
hex64 = re.compile(r"^[0-9a-f]{64}$")
img_id_re = re.compile(r"^sha256:[0-9a-f]{64}$")
for k in ("backend_base_image", "engine_base_image"):
    if not img_id_re.match(str(base.get(k, ""))):
        raise SystemExit(f"REFUSED: invalid {k}")

def _validate_attested_file_hashes(label: str, raw_map: object, expected_digest: object) -> tuple[str, dict[str, str]]:
    dig = str(expected_digest or "")
    if not hex64.match(dig):
        raise SystemExit(f"REFUSED: ci_attestation.{label}_content_sha256 missing or invalid (no runner-plan fallback)")
    if not isinstance(raw_map, dict) or not raw_map:
        raise SystemExit(f"REFUSED: ci_attestation.{label}_file_hashes missing or empty (no runner-plan fallback)")
    cleaned: dict[str, str] = {}
    for k, v in raw_map.items():
        if not isinstance(k, str) or not k or ".." in k.split("/") or not hex64.match(str(v)):
            raise SystemExit(f"REFUSED: invalid entry in ci_attestation.{label}_file_hashes: {k!r}")
        cleaned[k] = str(v)
    if canonical_content_sha256(cleaned) != dig:
        raise SystemExit(f"REFUSED: ci_attestation.{label}_file_hashes canonical digest != {label}_content_sha256")
    return dig, cleaned

att_be_sha, att_be_files = _validate_attested_file_hashes("backend", att.get("backend_file_hashes"), att.get("backend_content_sha256"))
att_rescue_sha, att_rescue_files = _validate_attested_file_hashes("rescue", att.get("rescue_file_hashes"), att.get("rescue_content_sha256"))
att_eng_sha, att_eng_files = _validate_attested_file_hashes("engine", att.get("engine_file_hashes"), att.get("engine_content_sha256"))

comps = plan.get("components") or {}
if set(comps.keys()) != {"backend", "backend-rescue", "engine"}:
    raise SystemExit(f"REFUSED: build-plan components must be backend, backend-rescue, engine; got {sorted(comps.keys())}")

expected_specs = {
    "backend": {
        "tag": f"uzcure-registry-backend:{release_id}",
        "base_image": base["backend_base_image"],
        "base_git_revision": base["backend_base_git_revision"],
        "user": "appuser",
        "oci_revision": att["backend_oci_revision"],
        "overlay_revision": target_sha,
        "manifest_sha256": att["overlay_manifest_sha256"],
        "engine_git_commit_env": None,
        "expected_content_sha": att_be_sha,
        "expected_file_hashes": att_be_files,
        "allowed_prefixes": ("app/", "alembic/", "data/", "scripts/"),
        "exact_file_set": set(att_be_files.keys()),
    },
    "backend-rescue": {
        "tag": f"uzcure-registry-backend-rescue:{release_id}",
        "base_image": base["backend_base_image"],
        "base_git_revision": base["backend_base_git_revision"],
        "user": "appuser",
        "oci_revision": att["rescue_oci_revision"],
        "overlay_revision": target_sha,
        "manifest_sha256": att["overlay_manifest_sha256"],
        "engine_git_commit_env": None,
        "expected_content_sha": att_rescue_sha,
        "expected_file_hashes": att_rescue_files,
        "allowed_prefixes": ("alembic/",),
        "allowed_paths": {"app/scripts/provision_canonical_registry.py"},
        "exact_file_set": set(manifest["alembic"]["required_rescue_files"]),
    },
    "engine": {
        "tag": f"uzcure-registry-engine:{release_id}",
        "base_image": base["engine_base_image"],
        "base_git_revision": base["engine_base_git_revision"],
        "user": "v4",
        "oci_revision": eng_commit,
        "overlay_revision": None,
        "manifest_sha256": None,
        "engine_git_commit_env": eng_commit,
        "expected_content_sha": att_eng_sha,
        "expected_file_hashes": att_eng_files,
        "allowed_prefixes": ("uzcure_v4/",),
        "exact_file_set": set(att_eng_files.keys()),
    },
}

def render_exact_dockerfile(cname: str, sp: dict, content_sha: str) -> list[str]:
    base_tag = "uzcure-registry-base:" + sp["base_image"].split(":", 1)[1]
    u = sp["user"]
    lines = [
        f"FROM {base_tag}",
        "USER root",
        f"COPY --chown={u}:{u} overlay/ /app/",
        f"LABEL com.uzcure.registry-repair={json.dumps(release_id)}",
        f"LABEL com.uzcure.component={json.dumps(cname)}",
        f"LABEL com.uzcure.base-image={json.dumps(sp['base_image'])}",
        f"LABEL com.uzcure.base-git-revision={json.dumps(sp['base_git_revision'])}",
        f"LABEL com.uzcure.component-content-sha256={json.dumps(content_sha)}",
        f"LABEL org.opencontainers.image.revision={json.dumps(sp['oci_revision'])}",
    ]
    if sp["overlay_revision"] is not None:
        lines.append(f"LABEL com.uzcure.overlay-revision={json.dumps(sp['overlay_revision'])}")
    if sp["manifest_sha256"] is not None:
        lines.append(f"LABEL com.uzcure.source-manifest-sha256={json.dumps(sp['manifest_sha256'])}")
    if sp["engine_git_commit_env"] is not None:
        lines.append(f"ENV V4_GIT_COMMIT={sp['engine_git_commit_env']}")
    lines.append(f"USER {u}")
    return lines

validated_comps = {}
for cname in ("backend", "backend-rescue", "engine"):
    c = comps[cname]
    sp = expected_specs[cname]
    if c.get("tag") != sp["tag"]:
        raise SystemExit(f"REFUSED: {cname} tag {c.get('tag')!r} != {sp['tag']!r}")
    if c.get("base_image") != sp["base_image"]:
        raise SystemExit(f"REFUSED: {cname} base_image mismatch")
    claimed_sha = str(c.get("content_sha256", ""))
    if not hex64.match(claimed_sha) or claimed_sha != sp["expected_content_sha"]:
        raise SystemExit(f"REFUSED: {cname} claimed content_sha256 mismatch")

    cdir = pathlib.Path(os.path.realpath(c["context_dir"]))
    must_be_inside(cdir, f"{cname}.context_dir")
    src_overlay = cdir / "overlay"
    if not src_overlay.is_dir() or src_overlay.is_symlink():
        raise SystemExit(f"REFUSED: {cname} overlay directory missing or symlink")

    # Stage immutable root-owned copy FIRST (rejecting any symlink, non-regular file, or unlisted path)
    dst_comp = stage_root / cname
    dst_overlay = dst_comp / "overlay"
    dst_overlay.mkdir(parents=True, exist_ok=False)
    file_hashes: dict[str, str] = {}
    for root_str, dirnames, filenames in os.walk(src_overlay, followlinks=False):
        cur_dir = pathlib.Path(root_str)
        for dname in list(dirnames):
            dp = cur_dir / dname
            if dp.is_symlink():
                raise SystemExit(f"REFUSED: symlink directory in {cname} overlay: {dp}")
        for fname in filenames:
            fp = cur_dir / fname
            st = os.lstat(fp)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                raise SystemExit(f"REFUSED: symlink or non-regular file in {cname} overlay: {fp}")
            rel = fp.relative_to(src_overlay).as_posix()
            if ".." in rel.split("/") or not (
                rel.startswith(sp["allowed_prefixes"])
                or (rel in sp.get("allowed_paths", ()) and rel in sp["exact_file_set"])
            ):
                raise SystemExit(f"REFUSED: disallowed overlay path in {cname}: {rel!r}")
            raw = fp.read_bytes()
            dst_f = dst_overlay / rel
            dst_f.parent.mkdir(parents=True, exist_ok=True)
            dst_f.write_bytes(raw)
            file_hashes[rel] = sha256_lf(raw)

    if not file_hashes:
        raise SystemExit(f"REFUSED: {cname} staged overlay is empty")
    if sp["exact_file_set"] is not None and set(file_hashes.keys()) != sp["exact_file_set"]:
        raise SystemExit(f"REFUSED: {cname} file set mismatch: {sorted(file_hashes.keys())} != {sorted(sp['exact_file_set'])}")

    # CRITICAL: Compute ACTUAL canonical content SHA-256 & exact per-file inventory from staged bytes!
    actual_content_sha = canonical_content_sha256(file_hashes)
    if file_hashes != sp["expected_file_hashes"] or actual_content_sha != claimed_sha or actual_content_sha != sp["expected_content_sha"]:
        raise SystemExit(
            f"REFUSED: {cname} actual staged overlay bytes/inventory ({actual_content_sha}) != "
            f"CI-attested ({sp['expected_content_sha']})"
        )

    # Strict COMPLETE line-by-line Dockerfile grammar validation on runner Dockerfile
    runner_df = cdir / "Dockerfile"
    if not runner_df.is_file() or runner_df.is_symlink():
        raise SystemExit(f"REFUSED: missing or symlink Dockerfile in {cdir}")
    expected_df_lines = render_exact_dockerfile(cname, sp, actual_content_sha)
    actual_df_lines = [ln.strip() for ln in runner_df.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if actual_df_lines != expected_df_lines:
        raise SystemExit(
            f"REFUSED: {cname} Dockerfile failed strict exact grammar check "
            f"(no arbitrary COPY/USER/RUN allowed)"
        )

    # Root generates the exact canonical Dockerfile inside the root-owned staging dir!
    (dst_comp / "Dockerfile").write_text("\n".join(expected_df_lines) + "\n", encoding="utf-8", newline="\n")

    validated_comps[cname] = {
        "context_dir": str(dst_comp),
        "tag": sp["tag"],
        "base_image": sp["base_image"],
        "base_tag": "uzcure-registry-base:" + sp["base_image"].split(":", 1)[1],
        "oci_revision": sp["oci_revision"],
        "content_sha256": actual_content_sha,
        "file_hashes": file_hashes,
    }

# Validate & stage data-release artifacts inside root-owned staging dir
data_manifest_p = art_dir / "data-release-artifacts.json"
if not data_manifest_p.is_file() or data_manifest_p.is_symlink():
    raise SystemExit(f"REFUSED: missing or symlink {data_manifest_p}")
dm = json.loads(data_manifest_p.read_text(encoding="utf-8"))
staged_data_dir = stage_root / "data-artifacts"
staged_data_dir.mkdir(parents=True, exist_ok=False)

def stage_plain_file(rel_name: str, label: str) -> pathlib.Path:
    if not isinstance(rel_name, str) or not rel_name or "/" in rel_name or "\\" in rel_name or ".." in rel_name:
        raise SystemExit(f"REFUSED: {label} must be a plain filename, got {rel_name!r}")
    src = pathlib.Path(os.path.realpath(art_dir / rel_name))
    must_be_inside(src, label)
    if not src.is_file() or (art_dir / rel_name).is_symlink():
        raise SystemExit(f"REFUSED: missing or symlink {label}: {src}")
    dst = staged_data_dir / rel_name
    dst.write_bytes(src.read_bytes())
    return dst

resolved_data = {}
for key in ("vector_cache_file", "legacy_old_snapshot_file", "legacy_latest_snapshot_file", "legacy_bindings_file", "zero_jobs_sql_file"):
    resolved_data[key] = str(stage_plain_file(dm.get(key), f"data.{key}"))
for sha_key, file_key in (("vector_cache_sha256", "vector_cache_file"), ("legacy_bindings_sha256", "legacy_bindings_file")):
    exp = str(dm.get(sha_key, ""))
    if not hex64.match(exp) or hashlib.sha256(pathlib.Path(resolved_data[file_key]).read_bytes()).hexdigest() != exp:
        raise SystemExit(f"REFUSED: {file_key} SHA-256 mismatch")
    resolved_data[sha_key] = exp
for hash_key in ("legacy_old_hash", "legacy_latest_hash"):
    if not hex64.match(str(dm.get(hash_key, ""))):
        raise SystemExit(f"REFUSED: invalid {hash_key}")
    resolved_data[hash_key] = dm[hash_key]

corr_cfg = dm.get("registry_corrections") or {}
resolved_corr = {"enabled": False}
if corr_cfg.get("enabled"):
    for key in ("tx_module_file", "patches_file", "correction_manifest_file"):
        resolved_corr[key] = str(stage_plain_file(corr_cfg.get(key), f"registry_corrections.{key}"))
    for sha_key, f_key in (("tx_module_sha256", "tx_module_file"), ("patches_sha256", "patches_file")):
        exp = str(corr_cfg.get(sha_key, ""))
        raw = pathlib.Path(resolved_corr[f_key]).read_bytes()
        if not hex64.match(exp) or exp not in (hashlib.sha256(raw).hexdigest(), sha256_lf(raw)):
            raise SystemExit(f"REFUSED: registry_corrections.{f_key} SHA-256 mismatch")
        resolved_corr[sha_key] = exp
    cm = json.loads(pathlib.Path(resolved_corr["correction_manifest_file"]).read_text(encoding="utf-8"))
    if cm.get("patches_sha256") != resolved_corr["patches_sha256"]:
        raise SystemExit("REFUSED: correction_manifest patches_sha256 disagrees")
    resolved_corr["enabled"] = True
    resolved_corr["expected_changed"] = int(corr_cfg["expected_changed"])
    resolved_corr["expected_pending_review"] = int(corr_cfg["expected_pending_review"])
    resolved_corr["expected_graph_rows"] = int(corr_cfg["expected_graph_rows"])
    # A forward mutation must have its verified recovery artifact before dispatch.
    # Otherwise a committed/ambiguous apply cannot enter guarded clinical rollback.
    inv_dst = stage_plain_file(corr_cfg.get("inverse_patches_file"), "registry_corrections.inverse_patches_file")
    inv_sha = str(corr_cfg.get("inverse_patches_sha256", ""))
    if not hex64.match(inv_sha) or hashlib.sha256(inv_dst.read_bytes()).hexdigest() != inv_sha:
        raise SystemExit("REFUSED: inverse_patches_file SHA-256 mismatch")
    resolved_corr["inverse_patches_file"] = str(inv_dst)
    resolved_corr["inverse_patches_sha256"] = inv_sha

out_doc = {
    "manifest": str(staged_manifest_p),
    "components": validated_comps,
    "data": resolved_data,
    "corrections": resolved_corr,
    "engine_commit": eng_commit,
    "overlay_rev": target_sha,
}
staged_plan_out.write_text(json.dumps(out_doc, indent=2) + "\n", encoding="utf-8", newline="\n")
print(json.dumps(out_doc))
PY
)

jval() {
  "$PY" -c 'import json,sys; cur=json.loads(sys.argv[1]); [cur:=cur[k] for k in sys.argv[2].split(".")]; print(cur)' "$PARSED_JSON" "$1"
}

MANIFEST_STAGED=$(jval manifest)
API_BASE_ID=$(jval components.backend.base_image)
API_BASE_TAG=$(jval components.backend.base_tag)
ENG_BASE_ID=$(jval components.engine.base_image)
ENG_BASE_TAG=$(jval components.engine.base_tag)

API_CTX=$(jval components.backend.context_dir)
RESCUE_CTX=$(jval components.backend-rescue.context_dir)
ENG_CTX=$(jval components.engine.context_dir)

API_TAG=$(jval components.backend.tag)
RESCUE_API_TAG=$(jval components.backend-rescue.tag)
ENGINE_TAG=$(jval components.engine.tag)

# ---- Step 2: Pin exact local base image IDs & build 3 immutable images from ROOT-OWNED staging ----
for pair in "$API_BASE_ID|$API_BASE_TAG" "$ENG_BASE_ID|$ENG_BASE_TAG"; do
  bid=${pair%%|*}; btag=${pair##*|}
  got=$("$DOCKER" image inspect -f '{{.Id}}' "$bid" 2>/dev/null || true)
  [[ $got == "$bid" ]] || { echo "REFUSED: pinned base image $bid not present locally" >&2; exit 1; }
  "$DOCKER" tag "$bid" "$btag"
done

"$DOCKER" build --no-cache -q -t "$API_TAG" "$API_CTX" >/dev/null
"$DOCKER" build --no-cache -q -t "$RESCUE_API_TAG" "$RESCUE_CTX" >/dev/null
"$DOCKER" build --no-cache -q -t "$ENGINE_TAG" "$ENG_CTX" >/dev/null

API_IMAGE_ID=$("$DOCKER" image inspect -f '{{.Id}}' "$API_TAG")
RESCUE_API_IMAGE_ID=$("$DOCKER" image inspect -f '{{.Id}}' "$RESCUE_API_TAG")
ENGINE_IMAGE_ID=$("$DOCKER" image inspect -f '{{.Id}}' "$ENGINE_TAG")

# ---- Step 3: Isolated pre-deploy verification on ALL 3 images (backend, backend-rescue, engine) ---
"$PY" "$VERIFY_IMAGES_PY" \
  --docker-bin "$DOCKER" \
  --staged-plan "$STAGED_PLAN_JSON" \
  --manifest "$MANIFEST_STAGED" >/dev/null

# ---- Step 4: Stage zero-jobs SQL into bundle dir & execute real V10 orchestrator ------------------
BUNDLE_DIR="$PROD_ROOT/registry-releases/$RELEASE"
mkdir -p "$BUNDLE_DIR"
cp -f "$(jval data.zero_jobs_sql_file)" "$BUNDLE_DIR/release-zero-jobs-check.sql"

export RELEASE="$RELEASE"
export CONFIRM="$RELEASE"
export RELEASE_MANIFEST_FILE="$MANIFEST_STAGED"
export API_TAG="$API_TAG"
export RESCUE_API_TAG="$RESCUE_API_TAG"
export ENGINE_TAG="$ENGINE_TAG"
export API_IMAGE_ID="$API_IMAGE_ID"
export RESCUE_API_IMAGE_ID="$RESCUE_API_IMAGE_ID"
export ENGINE_IMAGE_ID="$ENGINE_IMAGE_ID"
export EXPECT_API_OVERLAY_REV="$(jval overlay_rev)"
export EXPECT_API_REVISION="$(jval components.backend.oci_revision)"
export EXPECT_RESCUE_REVISION="$(jval components.backend-rescue.oci_revision)"
export EXPECT_ENGINE_COMMIT="$(jval engine_commit)"
export EXPECT_API_CONTENT_SHA256="$(jval components.backend.content_sha256)"
export EXPECT_RESCUE_CONTENT_SHA256="$(jval components.backend-rescue.content_sha256)"
export EXPECT_ENGINE_CONTENT_SHA256="$(jval components.engine.content_sha256)"
export VECTOR_CACHE_FILE="$(jval data.vector_cache_file)"
export VECTOR_CACHE_SHA256="$(jval data.vector_cache_sha256)"
export LEGACY_OLD_HASH="$(jval data.legacy_old_hash)"
export LEGACY_OLD_SNAPSHOT_FILE="$(jval data.legacy_old_snapshot_file)"
export LEGACY_LATEST_HASH="$(jval data.legacy_latest_hash)"
export LEGACY_LATEST_SNAPSHOT_FILE="$(jval data.legacy_latest_snapshot_file)"
export LEGACY_BINDINGS_FILE="$(jval data.legacy_bindings_file)"
export LEGACY_BINDINGS_SHA256="$(jval data.legacy_bindings_sha256)"

if [[ $(jval corrections.enabled) == True ]]; then
  export CORRECTIONS_CLI_PY="$CORRECTIONS_CLI_PY"
  export TX_MODULE_FILE="$(jval corrections.tx_module_file)"
  export TX_MODULE_SHA256="$(jval corrections.tx_module_sha256)"
  export CORRECTIONS_PATCHES_FILE="$(jval corrections.patches_file)"
  export CORRECTIONS_PATCHES_SHA256="$(jval corrections.patches_sha256)"
  export CORRECTIONS_EXPECTED_CHANGED="$(jval corrections.expected_changed)"
  export EXPECT_PENDING_REVIEW="$(jval corrections.expected_pending_review)"
  export EXPECT_GRAPH_ROWS="$(jval corrections.expected_graph_rows)"
  export CORRECTIONS_RELEASE_ID="$RELEASE"
  if [[ -n $( "$PY" -c 'import json,sys; print(json.loads(sys.argv[1])["corrections"].get("inverse_patches_file",""))' "$PARSED_JSON" ) ]]; then
    export INVERSE_PATCHES_FILE="$(jval corrections.inverse_patches_file)"
    export INVERSE_PATCHES_SHA256="$(jval corrections.inverse_patches_sha256)"
  fi
fi

for phase in preflight backup privileged-grants backend-barrier registry-corrections cache-provision engine barrier-off; do
  bash "$ORCH_SCRIPT" "$phase"
done
