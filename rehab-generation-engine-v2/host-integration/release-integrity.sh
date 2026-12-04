#!/usr/bin/env bash
# Release composition integrity. A release may never silently drop code that was
# accepted, or that the release it replaces already runs.
#
# Measured root (2026-10-09): engine e6fb709 + host d46ba5a1 were promoted to preview
# and staging from a lineage that never contained 34 accepted commits (labs RC-030,
# D4 write-ahead ledger, the host stop budget, reliability RC-A/RC-B, owner decision 4
# host copy, the native review half); some of them had already run on preview in
# 7fb7bfd/c8728dea. Nothing compared the candidate with what was accepted or running.
#
#   release-integrity.sh accepted <manifest> <host-repo> <host-commit> <engine-repo> <engine-commit>
#       every `host <sha>` / `engine <sha>` line of the manifest is an ancestor of the
#       candidate's commit in that repository.
#   release-integrity.sh lineage <running-ASSEMBLY.txt> <host-repo> <host-commit> <engine-repo> <engine-commit>
#       the running release's host_repo_commit and v2_commit are ancestors of the
#       candidate's (a release descends from the release it replaces).
# Exit 5 with every missing commit listed; 0 when complete. Unknown objects count as missing.
set -uo pipefail
mode=${1:-}; shift || true
missing=0
need() { # repo commit candidate label
  if ! git -C "$1" merge-base --is-ancestor "$2" "$3" 2>/dev/null; then
    echo "refusing: $4 $2 is not in the candidate ($3)" >&2; missing=$((missing + 1))
  fi
}
case "$mode" in
  accepted)
    manifest=$1 host_repo=$2 host_commit=$3 engine_repo=$4 engine_commit=$5
    [ -f "$manifest" ] || { echo "refusing: accepted-commit manifest $manifest absent" >&2; exit 5; }
    while read -r repo sha _; do
      case "$repo" in
        ''|'#'*) continue ;;
        host) need "$host_repo" "$sha" "$host_commit" "accepted host commit" ;;
        engine) need "$engine_repo" "$sha" "$engine_commit" "accepted engine commit" ;;
        *) echo "refusing: manifest line names unknown repository '$repo'" >&2; missing=$((missing + 1)) ;;
      esac
    done < <(tr -d '\r' < "$manifest")
    ;;
  lineage)
    running=$1 host_repo=$2 host_commit=$3 engine_repo=$4 engine_commit=$5
    run_host=$(tr -d '\r' < "$running" | sed -n 's/^host_repo_commit=//p')
    run_engine=$(tr -d '\r' < "$running" | sed -n 's/^v2_commit=//p')
    [ -n "$run_host" ] && [ -n "$run_engine" ] || { echo "refusing: $running names no running commits" >&2; exit 5; }
    need "$host_repo" "$run_host" "$host_commit" "running host commit"
    need "$engine_repo" "$run_engine" "$engine_commit" "running engine commit"
    ;;
  *) echo "usage: release-integrity.sh accepted|lineage ..." >&2; exit 2 ;;
esac
[ "$missing" -eq 0 ] || { echo "refusing: $missing commit(s) would be dropped" >&2; exit 5; }
