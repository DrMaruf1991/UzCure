"""Engine image provenance; host owns build-context exclusions."""
from pathlib import Path

def test_the_image_manifest_names_its_commit():
    dockerfile = Path("Dockerfile").read_text(encoding="utf-8")

    assert dockerfile.index("ARG GIT_COMMIT_SHA") < dockerfile.index(
        "LABEL org.opencontainers.image.revision=${GIT_COMMIT_SHA}"
    )
