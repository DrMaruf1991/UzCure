#!/usr/bin/env bash
# Assemble a deployable backend from the read-only host backend and this engine.
#
#   host-integration/assemble.sh <host-backend-repo> <host-commit> <v2-commit> <out-dir>
#
# 1. the host backend at <host-commit> (git archive: the host checkout is only read);
# 2. this engine's tracked files at <v2-commit> laid over it;
# 3. the files this engine deleted on purpose (the legacy word-list evidence tests) removed;
# 4. the host-integration patches applied (shutdown drain, W6 host tests, DD-3 registry metadata,
#    W6-3 notice readers, the reviewed-text chain host test, R2 superseded plan not executable);
# 5. the engine-only test deselection emptied: in a full backend the host tests run.
# Writes <out-dir>/ASSEMBLY.txt with every input commit and patch hash.
set -euo pipefail
HOST_REPO=$1; HOST_COMMIT=$2; V2_COMMIT=$3; OUT=$4
V2_REPO=$(cd "$(dirname "$0")/.." && pwd)
[ -e "$OUT" ] && { echo "refusing: $OUT exists" >&2; exit 2; }
mkdir -p "$OUT"
# Linux line endings whatever the machine. Measured (2026-10-04): this workstation's SYSTEM git config
# sets core.autocrlf=true, and `git apply` honours it when it writes files, so applying the host patches
# rewrote start.sh (and app/main.py) with CRLF although the blobs and the archive are LF. The first
# shadow image died at boot that way (start.sh: "set: -: invalid option"). Every git call here runs
# with the line-ending settings of a Linux checkout.
ARCHIVE=(git -c core.autocrlf=false -c core.eol=lf)
"${ARCHIVE[@]}" -C "$HOST_REPO" archive "$HOST_COMMIT" | tar -x -C "$OUT"
"${ARCHIVE[@]}" -C "$V2_REPO" archive "$V2_COMMIT" | tar -x -C "$OUT"
# The selected engine declares its minimum compatible host, so historical assemblies
# retain their own requirements and removed patches cannot silently weaken old hosts.
if [ -f "$OUT/host-integration/minimum-host-commit" ]; then
  REQUIRED_HOST=$(tr -d '\r\n' < "$OUT/host-integration/minimum-host-commit")
  if ! git -C "$HOST_REPO" merge-base --is-ancestor "$REQUIRED_HOST" "$HOST_COMMIT"; then
    echo "refusing: selected engine requires host descendant of $REQUIRED_HOST" >&2
    exit 4
  fi
fi
# Release integrity: nothing accepted is silently dropped, and (when the deploy names the
# running release) the candidate descends from it. host-integration/release-integrity.sh.
if [ -f "$OUT/host-integration/accepted-commits.txt" ]; then
  bash "$OUT/host-integration/release-integrity.sh" accepted "$OUT/host-integration/accepted-commits.txt"     "$HOST_REPO" "$HOST_COMMIT" "$V2_REPO" "$V2_COMMIT" || exit 5
fi
if [ -n "${RELEASE_REPLACES_ASSEMBLY:-}" ]; then
  bash "$OUT/host-integration/release-integrity.sh" lineage "$RELEASE_REPLACES_ASSEMBLY"     "$HOST_REPO" "$HOST_COMMIT" "$V2_REPO" "$V2_COMMIT" || exit 5
fi
# The engine's own file list: its guards (tests/_engine_scope.py) govern these files, not the host's.
"${ARCHIVE[@]}" -c core.quotepath=off -C "$V2_REPO" ls-tree -r --name-only "$V2_COMMIT" > "$OUT/ENGINE_FILES.txt"
# The engine also deleted files the host still carries (provider adapters, dormant clinical-rule models,
# tests of removed symbols, ...); host-integration/engine-removed-files.txt names each with its reason.
while IFS=$'\t' read -r kind f _; do
  if [ "$kind" = remove ]; then rm -f -- "${OUT:?}/${f:?}"; fi
done < <(tr -d '\r' < "$OUT/host-integration/engine-removed-files.txt")
# THE ONE LIST OF HOST PATCHES, in apply order: the apply loop and ASSEMBLY.txt both read it
# (it was written out twice; candidate 46 learned what two copies of one list do).
HOST_PATCHES=(rc1-shutdown-drain.patch w6-host-tests.patch dd3-registry-clinical-metadata.patch w6-3-notice-readers.patch e4-2-host-engine-tests.patch rls-ledger-test-doctors.patch reviewed-text-chain-host-tests.patch login-clinic-context.patch superseded-plan-not-executable.patch host-tests-follow-engine.patch host-hermetic-gate.patch library-media-boot-step.patch no-second-registry.patch patient360-host.patch)
( cd "$OUT" && for name in "${HOST_PATCHES[@]}"; do
    # git apply resolves paths against an ENCLOSING repository when $OUT sits inside one, and then
    # only reports "Skipped patch" and exits 0 (measured 2026-10-11: 8 of 12 patches missing from an
    # assembly under D:/NewMyRehab while this script printed "Final assembled files verified").
    # The ceiling stops that discovery; a skipped patch refuses the assembly.
    p="host-integration/$name"
    out=$(GIT_CEILING_DIRECTORIES="$(dirname "$PWD")" "${ARCHIVE[@]}" apply -v --unsafe-paths "$p" 2>&1) \
      || { printf "%s\n" "$out"; echo "REFUSED: $p does not apply"; exit 6; }
    if grep -q "^Skipped patch" <<< "$out"; then printf "%s\n" "$out"; echo "REFUSED: $p was skipped, not applied"; exit 6; fi
  done )
printf '# assembled full backend: no deselection (host code is present)\n' > "$OUT/tests/v2_non_engine_tests.txt"
{
  echo "host_repo_commit=$(git -C "$HOST_REPO" rev-parse "$HOST_COMMIT")"
  echo "v2_commit=$(git -C "$V2_REPO" rev-parse "$V2_COMMIT")"
  for p in "${HOST_PATCHES[@]}"; do
    echo "patch_sha256 $p=$(sha256sum "$OUT/host-integration/$p" | cut -d' ' -f1)"
  done
} > "$OUT/ASSEMBLY.txt"
# No shell script or Python file may carry a carriage return: they run on Linux.
PYTHON=$(command -v python3 || command -v python)
"$PYTHON" "$OUT/host-integration/migration_identity.py" "$OUT"
if "$PYTHON" - "$OUT" <<'PY'
import pathlib, sys
bad = [str(p) for p in pathlib.Path(sys.argv[1]).rglob("*")
       if p.suffix in (".sh", ".py") and p.is_file() and b"\r" in p.read_bytes()]
print("\n".join(bad[:10]))
sys.exit(1 if bad else 0)
PY
then cat "$OUT/ASSEMBLY.txt"; else echo "refusing: CR line endings in scripts (listed above)" >&2; exit 3; fi

# Attest the final overlaid and patched tree, not merely the base host.
"$PYTHON" "$OUT/host-integration/final_manifest.py" "$OUT"
