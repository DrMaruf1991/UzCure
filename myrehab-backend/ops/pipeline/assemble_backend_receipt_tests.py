"""Bind engine receipt tests to committed backend + hash-verified release overlay."""
import argparse
import io
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
import xml.etree.ElementTree as ET
from stamp_ci_release_artifact import component_content_sha256, sha256_lf


def assemble(repo, output):
    repo, output = Path(repo).resolve(), Path(output).resolve()
    if output.exists() or output.is_relative_to(repo):
        raise ValueError("Output must be new and outside the source checkout")
    raw = subprocess.check_output(["git", "-C", str(repo), "archive", "HEAD"])
    files = {}
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        for member in archive.getmembers():
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts or member.issym() or member.islnk():
                raise ValueError("Unsafe committed source path")
            if member.isfile():
                files[str(name)] = archive.extractfile(member).read()
    template = json.loads(files["ops/releases/prod-release-template.json"])
    if template.get("target_environment") != "prod":
        raise ValueError("Production template required")
    prefix = template["overlay_dir"].rstrip("/") + "/"
    overlay = {k[len(prefix):]: v for k, v in files.items() if k.startswith(prefix)}
    manifest = json.loads(files[template["overlay_manifest_path"]])
    if not overlay or component_content_sha256(overlay) != manifest["overlay_content_sha256"]:
        raise ValueError("Committed overlay content digest mismatch")
    required = "app/services/registry_dose_review_export.py"
    if required not in overlay:
        raise ValueError("Reviewed backend receipt implementation missing from overlay")
    assembled = {k:v for k,v in files.items() if k.startswith("app/")}
    assembled.update({k:v for k,v in overlay.items() if k.startswith("app/")})
    # Include source-pinned frozen packets used by the real backend exporter.
    assembled.update({k:v for k,v in files.items() if k.startswith("alembic/frozen/")})
    assembled.update({k:v for k,v in overlay.items() if k.startswith("alembic/frozen/")})
    for name, data in assembled.items():
        target = output / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    return {"backend_commit": subprocess.check_output(["git","-C",str(repo),"rev-parse","HEAD"],text=True).strip(),
            "overlay_content_sha256": component_content_sha256(overlay),
            "receipt_sha256": sha256_lf(assembled[required]), "path": str(output)}


def require_receipt_report(path):
    cases = list(ET.parse(path).getroot().iter("testcase"))
    expected = {"test_every_backend_envelope_is_accepted_and_every_unreceipted_row_stays_unreceipted",
                "test_backend_and_engine_digest_the_stored_dose_columns_identically",
                "test_the_stored_rows_are_the_captured_rows"}
    names = {c.attrib.get("name") for c in cases}
    if not expected.issubset(names) or any(c.find(tag) is not None for c in cases for tag in ("skipped","failure","error")):
        raise ValueError("Required backend receipt tests absent, skipped or failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root")
    parser.add_argument("--output")
    parser.add_argument("--check-report")
    args = parser.parse_args()
    if args.check_report:
        require_receipt_report(args.check_report)
    else:
        print(json.dumps(assemble(args.repo_root, args.output), sort_keys=True))
