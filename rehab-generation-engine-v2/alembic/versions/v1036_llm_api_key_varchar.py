"""v1036: correct llm_provider_configs.api_key_encrypted from BYTEA to VARCHAR.

``EncryptedString`` declares ``impl = String``, so every column using it is a
VARCHAR holding Fernet ciphertext (which is urlsafe-base64 ASCII, i.e. text).
``users.encrypted_phone`` and ``users.encrypted_full_name`` are both
``character varying`` and round-trip correctly.

``llm_provider_configs.api_key_encrypted`` was created as ``sa.LargeBinary()`` in
v958 -- BYTEA. psycopg2 returns BYTEA as a ``memoryview``, and
``EncryptedString.process_result_value`` handed that straight to
``FieldEncryption.decrypt``, which called ``.encode("utf-8")`` on it:

    AttributeError: 'memoryview' object has no attribute 'encode'

The failure was invisible for as long as the column was empty. Every row carried
a NULL key -- provider credentials came from App Service environment variables --
so this code path had never executed. It fired the first time a key was actually
stored, on 2026-07-22, and it did not fail gracefully: the exception escaped
during row loading, so *any* SELECT over ``llm_provider_configs`` raised. That is
the exact query ``llm_factory._build_from_db`` runs to assemble the
plan-generation provider chain, so a stored key would have broken plan generation
outright -- and the admin endpoint that writes provider keys
(``admin_llm.py``) is the supported way to set one.

``FieldEncryption.decrypt`` now also accepts bytes/memoryview, so this migration is not
load-bearing for correctness -- it removes the type inconsistency that caused the
mismatch in the first place, rather than leaving a lone binary column behind a
String-typed decorator for the next reader to trip over.

SAFE TO RUN: the column is NULL in every row at the time of writing (verified in
production), so the cast cannot lose data. ``USING`` is still specified so the
statement is correct if a value exists -- Fernet ciphertext is ASCII, so
``encode('escape')`` is a faithful byte->text decoding.

Postgres-only (SQLite test DBs build the schema from the model via create_all).

Revision ID: v1036_llm_api_key_varchar
Revises: v1035_preview_days_not_null
Create Date: 2026-07-22
"""

from __future__ import annotations

from alembic import op

revision = "v1036_llm_api_key_varchar"
down_revision = "v1035_preview_days_not_null"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute(
        """
        ALTER TABLE llm_provider_configs
        ALTER COLUMN api_key_encrypted TYPE VARCHAR(2048)
        USING encode(api_key_encrypted, 'escape')
        """
    )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    op.execute(
        """
        ALTER TABLE llm_provider_configs
        ALTER COLUMN api_key_encrypted TYPE BYTEA
        USING api_key_encrypted::bytea
        """
    )
