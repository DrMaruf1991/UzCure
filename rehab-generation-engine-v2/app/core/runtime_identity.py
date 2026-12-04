"""The identity of the running build: ONE source for every durable row that must name it (D8).

`GIT_COMMIT_SHA` is the engine commit the image was built from (Dockerfile build
argument, baked into the image environment). `UZCURE_IMAGE_ID` is the image id
(`sha256:<64 hex>`) the deploy started this container from: an image cannot know
its own id, so the deploy procedure that verifies it (`docker image inspect
--format '{{.Id}}'`) passes it in. A value that is not a well-formed identity
(the build default "unknown", an empty or malformed variable) is ABSENT and is
recorded as NULL; it is never invented.

Read per call, not at import, so a test or a reload sees the environment it sets.
"""

from __future__ import annotations

import os
import re

_COMMIT = re.compile(r"^[0-9a-f]{7,40}$")
_IMAGE = re.compile(r"^sha256:[0-9a-f]{64}$")

#: `llm_usage_logs.engine_version` is String(20): it carries the commit's first 12.
ENGINE_VERSION_LABEL_LENGTH = 12


def engine_commit() -> str | None:
    value = (os.environ.get("GIT_COMMIT_SHA") or "").strip().lower()
    if not value:
        try:
            from app.core.config import get_settings

            value = str(getattr(get_settings(), "GIT_COMMIT_SHA", "") or "").strip().lower()
        except Exception:  # noqa: BLE001 - absent settings mean an absent identity
            value = ""
    return value if _COMMIT.match(value) else None


def image_id() -> str | None:
    value = (os.environ.get("UZCURE_IMAGE_ID") or "").strip().lower()
    return value if _IMAGE.match(value) else None


def engine_version_label() -> str | None:
    commit = engine_commit()
    return commit[:ENGINE_VERSION_LABEL_LENGTH] if commit else None


def identity() -> dict[str, str | None]:
    """The two facts, as row values and as event metadata."""
    return {"engine_commit": engine_commit(), "image_id": image_id()}
