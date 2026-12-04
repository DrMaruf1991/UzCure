#!/usr/bin/env bash
# Build the API image from an assembly, byte-reproducibly, and record its RELEASE-MANIFEST.
#
#   host-integration/build_release.sh <assembly-dir> <image-tag> [<out-dir>]
#
# The assembly must come from host-integration/assemble.sh (its ASSEMBLED_FILES.json is verified
# first). BuildKit exports an OCI archive with every file time clamped to SOURCE_DATE_EPOCH, so the
# same assembly gives the same image digest on every build; the archive is loaded under <image-tag>
# and RELEASE-MANIFEST.json (host-integration/release_manifest.py) records components, build inputs
# and the artifact digest. A deploy verifies the running container against that manifest:
#   python3 <assembly>/host-integration/release_manifest.py verify <out-dir>/RELEASE-MANIFEST.json <container>
set -euo pipefail
ASM=$(cd "$1" && pwd); TAG=$2; OUT=${3:-$ASM.release}
mkdir -p "$OUT"
PYTHON=$(command -v python3 || command -v python)
"$PYTHON" - "$ASM" <<'PY'
import runpy, sys
print("assembled files verified:", runpy.run_path(sys.argv[1] + "/host-integration/final_manifest.py")["verify"](sys.argv[1]))
PY
ENGINE=$(sed -n 's/^v2_commit=//p' "$ASM/ASSEMBLY.txt"); HOST=$(sed -n 's/^host_repo_commit=//p' "$ASM/ASSEMBLY.txt")
[[ $ENGINE =~ ^[0-9a-f]{40}$ && $HOST =~ ^[0-9a-f]{40}$ ]] || {
  echo 'REFUSED: assembly component identities must be full 40-hex commits' >&2
  exit 2
}
EPOCH=$(sed -n 's/^ARG SOURCE_DATE_EPOCH=//p' "$ASM/Dockerfile")
docker buildx build --no-cache \
  --build-arg GIT_COMMIT_SHA="${ENGINE}" --build-arg SOURCE_DATE_EPOCH="$EPOCH" \
  --label uzcure.engine.revision="$ENGINE" --label uzcure.host.revision="$HOST" \
  --output "type=oci,dest=$OUT/image.oci.tar,rewrite-timestamp=true" "$ASM"
OCI_DIGEST=$("$PYTHON" -c "import json,sys,tarfile;t=tarfile.open(sys.argv[1]);print(json.load(t.extractfile('index.json'))['manifests'][0]['digest'])" "$OUT/image.oci.tar")
docker load -q -i "$OUT/image.oci.tar" | tee "$OUT/load.txt"
LOADED=$(sed -n 's/^Loaded image ID: //p; s/^Loaded image: //p' "$OUT/load.txt" | tail -1)
docker tag "$LOADED" "$TAG"
"$PYTHON" "$ASM/host-integration/release_manifest.py" write "$ASM" "$TAG" "$OUT/RELEASE-MANIFEST.json" \
  GIT_COMMIT_SHA="${ENGINE}" SOURCE_DATE_EPOCH="$EPOCH" OCI_MANIFEST_DIGEST="$OCI_DIGEST" > /dev/null
sha256sum "$OUT/image.oci.tar" > "$OUT/image.oci.tar.sha256"
echo "release: tag=$TAG oci_manifest=$OCI_DIGEST manifest=$OUT/RELEASE-MANIFEST.json"
