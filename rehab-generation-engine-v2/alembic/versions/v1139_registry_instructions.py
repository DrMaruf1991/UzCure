"""Preserve existing canonical instructions without generating clinical content."""
import hashlib
import json
from pathlib import Path
from alembic import op
import sqlalchemy as sa

revision = "v1139_registry_instructions"
down_revision = "v1138_provider_observation"
branch_labels = None
depends_on = None


def upgrade():
    raw = (Path(__file__).parent.parent / "data/registry_instructions_v1139.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != "a4e161f3e6804f4bf3e03afebe35e67583e59f3f65f5145292038d11e498a42b":
        raise ValueError("Canonical instruction baseline mismatch")
    baseline = json.loads(raw)
    op.add_column("exercise_library", sa.Column("instructions", sa.JSON(), nullable=True))
    table = sa.table("exercise_library", sa.column("exercise_id", sa.String()), sa.column("instructions", sa.JSON()))
    connection = op.get_bind()
    for exercise_id, instructions in baseline.items():
        connection.execute(table.update().where(table.c.exercise_id == exercise_id).values(instructions=instructions))


def downgrade():
    op.drop_column("exercise_library", "instructions")
