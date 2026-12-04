"""v1186: a registry row whose contraindications are the null placeholder has not recorded them.

Audit 2026-10-06 (P6). The seed registries (app/services/registries/*.py) wrote the null placeholder as a
contraindication list, and the stored rows sent it to the model as a stated fact. Nothing about those
entries records a review, so the placeholder is not a recorded "none": it is unknown (NULL). Two shapes:

* `["None"]`: 99 seed entries plus CR_EXT_MED_DIET_001, which staging holds and no repository file
  defines (measured on staging 2026-10-06): 100 ids. The row's contraindications become NULL.
* `["None (<qualifier>)"]`: 23 seed entries (21 measured on staging; CR_EXT_ISO_QUAD_001 and
  RHEUM_RA_FLARE_001 ship the same shape in the seed data). The contraindications become NULL and the
  qualifier, verbatim, is appended to the row's precautions so no stored word is lost. Its words are
  never read; the data file pins each id's exact placeholder and qualifier.

The seed entries no longer state the placeholder (the re-pinned exercise_registry_clinical_metadata.csv
leaves contraindications blank and carries the qualifier in precautions), so `registry_clinical_metadata
--apply` never writes it back.

registry_contraindications_v1186_none_placeholder.json lists the exact ids (hash-pinned). Each change is
made only where its inverse is unambiguous, so the downgrade restores both fields exactly, and an edit
made since is kept:

* placeholder: upgrade only while the row holds exactly the pinned placeholder; downgrade only while
  contraindications is still NULL.
* qualified: upgrade only while contraindications are exactly the pinned placeholder AND precautions are
  a list that does not already contain the qualifier. Otherwise the row is left as it is (the qualifier is
  then already in precautions, or precautions are NULL and an appended one-item list could not be told
  apart from an appended empty list); the engine reads the left placeholder as not recorded either way
  (domain/registry_recording.py). Downgrade only while contraindications are NULL and the qualifier is the
  last precaution and occurs once: it restores the placeholder and removes that last item.

Idempotent.

Revision ID: v1186_contraindications_none_placeholder_is_not_recorded
Revises: v1185_uzbek_latin_follows_v1156
"""

import hashlib
import json
from pathlib import Path

import sqlalchemy as sa

from alembic import op

revision = "v1186_contraindications_none_placeholder_is_not_recorded"
down_revision = "v1185_uzbek_latin_follows_v1156"
branch_labels = None
depends_on = None

LISTED_SHA256 = "c29faf57edf6fb5ba775ac20d482c28d4ad8c3a04e52028ec9962f0f4809a8c2"


def listed() -> dict:
    raw = (Path(__file__).parent.parent / "data" / "registry_contraindications_v1186_none_placeholder.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != LISTED_SHA256:
        raise ValueError("registry_contraindications_v1186_none_placeholder.json hash mismatch")
    return json.loads(raw)


def _table():
    return sa.table(
        "exercise_library",
        sa.column("exercise_id", sa.String()),
        sa.column("contraindications", sa.JSON()),
        sa.column("precautions", sa.JSON()),
    )


def _stored(value):
    """The stored JSON value, whichever way the driver returns it."""
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _rows(connection, table, ids):
    if not ids:
        return []
    return connection.execute(
        sa.select(table.c.exercise_id, table.c.contraindications, table.c.precautions).where(
            table.c.exercise_id.in_(list(ids))
        )
    ).all()


def _set(connection, table, exercise_id, **values):
    connection.execute(
        table.update()
        .where(table.c.exercise_id == exercise_id)
        .values(**{k: sa.null() if v is None else v for k, v in values.items()})
    )


def _apply(upgrade: bool) -> None:
    data = listed()
    table = _table()
    connection = op.get_bind()

    placeholder = data["placeholder"]["contraindications"]
    for exercise_id, contraindications, _ in _rows(connection, table, data["placeholder"]["exercise_ids"]):
        stored = _stored(contraindications)
        if upgrade and stored == placeholder:
            _set(connection, table, exercise_id, contraindications=None)
        elif not upgrade and stored is None:
            _set(connection, table, exercise_id, contraindications=placeholder)

    qualified = data["qualified_placeholder"]
    for exercise_id, contraindications, precautions in _rows(connection, table, qualified):
        spec = qualified[exercise_id]
        stored = _stored(contraindications)
        listed_precautions = _stored(precautions)
        if not isinstance(listed_precautions, list):
            continue
        qualifier = spec["precaution"]
        if upgrade and stored == spec["contraindications"] and qualifier not in listed_precautions:
            _set(
                connection, table, exercise_id,
                contraindications=None, precautions=[*listed_precautions, qualifier],
            )
        elif (
            not upgrade
            and stored is None
            and listed_precautions
            and listed_precautions[-1] == qualifier
            and listed_precautions.count(qualifier) == 1
        ):
            _set(
                connection, table, exercise_id,
                contraindications=spec["contraindications"], precautions=listed_precautions[:-1],
            )


def upgrade() -> None:
    _apply(True)


def downgrade() -> None:
    _apply(False)
