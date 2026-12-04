"""Provider-neutral release identity and build-context privacy."""
from pathlib import Path

def test_the_image_manifest_names_its_commit():
    dockerfile = Path("Dockerfile").read_text(encoding="utf-8")

    assert dockerfile.index("ARG GIT_COMMIT_SHA") < dockerfile.index(
        "LABEL org.opencontainers.image.revision=${GIT_COMMIT_SHA}"
    )

def test_the_build_context_leaves_local_secrets_and_state_behind():
    """Container build contexts exclude secrets, local state and developer caches."""
    lines = Path(".dockerignore").read_text(encoding="utf-8").splitlines()
    rules = {line.strip() for line in lines if line.strip() and not line.strip().startswith("#")}

    assert not any(rule.endswith("/") for rule in rules), rules
    assert {
        "firebase",
        "**/*.db",
        ".env.*",
        ".claude",
        "logs",
        "app/uploads",
        ".hypothesis",
        ".mypy_cache",
        ".pytest_cache",
        ".playwright-mcp",
        "scratchpad",
        "docs",
    } <= rules
