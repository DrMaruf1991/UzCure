"""Offline image gate for the real clinical output-processing dependencies.

Runs with production requirements only. No credentials, database or vendor call.
"""
from pathlib import Path
import base64
import importlib.util
import math
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
# Private values exist only for this offline build-check process. They are not
# Docker ENV settings and never become the application's runtime credentials.
os.environ.update({
    # S1: every process declares its class; this offline fixture check is a test process.
    "MYREHAB_ENV_FILE": "", "DEPLOYMENT_CLASS": "test", "ENVIRONMENT": "test", "LLM_FIXTURE_MODE": "true",
    "SECRET_KEY": os.urandom(32).hex(), "CRON_SECRET": os.urandom(32).hex(),
    "ENCRYPTION_KEY_V1": base64.urlsafe_b64encode(os.urandom(32)).decode(),
    "BLIND_INDEX_KEY_V1": base64.urlsafe_b64encode(os.urandom(32)).decode(),
    "MYREHAB_SIGNING_KEY_V1": os.urandom(32).hex(),
    "DATABASE_URL": "sqlite:///:memory:", "APP_DATABASE_URL": "",
})

from app.features.plan_generation.infrastructure.openai_provider import (
    _restore_strict_optional_omissions,
)
from app.features.plan_generation.policy.failure_policy import schema_violations
from app.features.plan_generation.application.context_estimator import (
    _encoder,
    count_tokens,
)


def _verify_exact_tokeniser() -> None:
    """The pre-send context estimate must use o200k_base, not the fallback.

    `count_tokens` degrades to a character ratio without saying so, and that
    ratio reads Uzbek Latin ~25% short -- `estimate_request` would then call a
    request that does not fit `fits`, and the provider bills the rejection. This
    also pulls the vocabulary into TIKTOKEN_CACHE_DIR so the running container
    never fetches it inside a clinical request.
    """
    assert _encoder() is not None, (
        "tiktoken o200k_base is unavailable in the runtime image; count_tokens "
        "would silently use the character fallback, which under-measures Uzbek"
    )
    # Digraph-heavy Uzbek Latin: the fallback's 3.5 chars/token reads this far
    # shorter than the tokeniser does, so the two disagree by a wide margin.
    uz = "Bemorning o'ng tizza bo'g'imida harakat chegaralangan va og'riq kuchaygan"
    exact = count_tokens(uz)
    fallback = math.ceil(len(uz) / 3.5)  # what the Latin branch of the fallback yields
    assert exact > fallback, (
        f"o200k_base counted {exact} tokens for Uzbek Latin, not more than the "
        f"fallback's {fallback}: the encoder is probably not the real one"
    )


def main() -> None:
    # Validate the exact bytes copied into this image. A correct revision label
    # cannot detect checkout line-ending conversion of a hash-pinned catalogue.
    catalogue_path = Path(__file__).resolve().parents[1] / "alembic/versions/v1141_complete_instruction_locales.py"
    spec = importlib.util.spec_from_file_location("catalogue_image_gate", catalogue_path)
    catalogue = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(catalogue)
    catalogue._catalogues()
    schema = {
        "type": "object",
        "properties": {
            "facts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "quote": {"type": "string", "minLength": 1},
                        "optional_note": {"type": "string"},
                        "nullable_value": {"type": ["number", "null"]},
                    },
                    "required": ["quote", "nullable_value"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["facts"],
        "additionalProperties": False,
    }
    wire = {"facts": [{"quote": "offline contract fixture", "optional_note": None, "nullable_value": None}]}
    restored = _restore_strict_optional_omissions(wire, schema)
    assert restored == {"facts": [{"quote": "offline contract fixture", "nullable_value": None}]}
    assert not schema_violations(restored, schema)
    invalid = {"facts": [{"quote": 14, "nullable_value": None}]}
    assert schema_violations(invalid, schema), "Nested clinical types must not fall back to top-level presence checks"
    _verify_exact_tokeniser()
    print("Clinical runtime output-processing contract passed (offline; no vendor calls)")


if __name__ == "__main__":
    main()
