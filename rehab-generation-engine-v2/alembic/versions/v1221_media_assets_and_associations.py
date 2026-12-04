"""v1221: one media-asset table and one exercise-association table (root V4).

Root (staging, read-only, 2026-10-11): an exercise's video identity was spread
over seven places (exercise_library.video_url / video_content_sha256 /
video_content_review / video_managed_object_id, exercise_media_registrations,
the legacy exercise_videos table with 0 rows, and each plan's ledger), and a
"shared video" was any row with an EXACTLY equal name or alias (113 duplicated
movement names). Nothing named "this file demonstrates this exercise at this
version" as one record.

Additive only:
1. ``media_assets``: one row per video CONTENT (sha256, unique), with its
   private managed copy when one is registered (a PUBLIC managed object whose
   bytes are exactly this sha256; any other link is not inferred).
2. ``exercise_media_associations``: (exercise_id, exercise_version, asset_id,
   optional segment, review_state approved|rejected|pending, the recorded
   review). Unique per exercise identity+version+asset.
3. Backfill from every exercise_library row that measured its video
   (video_content_sha256 set): its asset, and its association whose
   review_state is the row's recorded decision when that decision names the
   row's CURRENT file, address and exercise text (the
   registry_media_authority rule, inlined here because a migration never
   imports live application code), else ``pending``. Idempotent; nothing in
   exercise_library is changed or removed, so every approved asset and its
   history stay where they were.

Downgrade refuses while any association exists (recorded reviews are history).
Registry data, not tenant data: no RLS (as exercise_library).

Revision ID: v1221_media_assets_and_associations
Revises: v1220_accounting_survives_job_deletion
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

import sqlalchemy as sa
from alembic import op

revision = "v1221_media_assets_and_associations"
down_revision = "v1220_accounting_survives_job_deletion"
branch_labels = None
depends_on = None

ASSET_NAMESPACE = uuid.UUID("6f1d5c2e-8a43-4f0e-9a51-3c2b7d9e4a18")


def asset_id_for(content_sha256: str) -> str:
    """Deterministic asset identity of one content hash (the backfill is idempotent)."""
    return str(uuid.uuid5(ASSET_NAMESPACE, "media-asset:" + content_sha256))


def _json(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _fingerprint(row) -> str:
    content = {
        "exercise_id": row["exercise_id"], "canonical_name": row["canonical_name"],
        "display_name": _json(row["display_name"]), "instructions": _json(row["instructions"]),
    }
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def review_state(row) -> tuple[str, dict | None]:
    """approved / rejected only for a complete decision naming the row's current content."""
    review = _json(row["video_content_review"])
    if not isinstance(review, dict):
        return "pending", None
    current = (
        review.get("content_sha256") == row["video_content_sha256"]
        and review.get("video_url") == row["video_url"]
        and review.get("exercise_fingerprint") == _fingerprint(row)
        and isinstance(review.get("reviewed_by"), str) and review["reviewed_by"].strip()
        and isinstance(review.get("reviewed_at"), str) and review["reviewed_at"]
    )
    status = review.get("status")
    if current and status == "approved":
        return "approved", review
    if current and status == "rejected" and isinstance(review.get("reason"), str) and review["reason"].strip():
        return "rejected", review
    return "pending", review


def _reviewed_at(review):
    try:
        value = datetime.fromisoformat(str((review or {}).get("reviewed_at") or "").replace("Z", "+00:00"))
    except ValueError:
        return None
    return value if value.tzinfo is not None else None


def backfill(bind) -> dict[str, int]:
    """Assets and associations for every measured registry video. Idempotent."""
    rows = bind.execute(sa.text(
        "SELECT exercise_id, version, canonical_name, display_name, instructions, video_url, "
        "video_content_sha256, video_content_review, video_managed_object_id "
        "FROM exercise_library WHERE video_content_sha256 IS NOT NULL ORDER BY exercise_id"
    )).mappings().all()
    now = datetime.now(timezone.utc)
    counts = {"rows": len(rows), "assets_created": 0, "associations_created": 0}
    for row in rows:
        sha = row["video_content_sha256"]
        if not isinstance(sha, str) or len(sha) != 64:
            continue
        asset_id = asset_id_for(sha)
        exists = bind.execute(sa.text("SELECT 1 FROM media_assets WHERE content_sha256 = :s"), {"s": sha}).first()
        if exists is None:
            managed = None
            if row["video_managed_object_id"]:
                managed = bind.execute(sa.text(
                    "SELECT id FROM managed_media_objects WHERE id = :i AND clinic_id IS NULL AND content_sha256 = :s"
                ), {"i": row["video_managed_object_id"], "s": sha}).scalar()
            url = str(row["video_url"] or "").lower().split("?", 1)[0]
            content_type = "video/webm" if url.endswith(".webm") else "video/mp4" if url.endswith(".mp4") else None
            bind.execute(sa.text(
                "INSERT INTO media_assets (id, content_sha256, content_type, managed_object_id, origin, created_at) "
                "VALUES (:id, :sha, :ct, :mo, 'registry_library', :now)"
            ), {"id": asset_id, "sha": sha, "ct": content_type, "mo": managed, "now": now})
            counts["assets_created"] += 1
        else:
            asset_id = bind.execute(sa.text("SELECT id FROM media_assets WHERE content_sha256 = :s"),
                                    {"s": sha}).scalar()
        version = int(row["version"] or 1)
        present = bind.execute(sa.text(
            "SELECT 1 FROM exercise_media_associations WHERE exercise_id = :e AND exercise_version = :v "
            "AND asset_id = :a"), {"e": row["exercise_id"], "v": version, "a": asset_id}).first()
        if present is not None:
            continue
        state, review = review_state(row)
        bind.execute(sa.text(
            "INSERT INTO exercise_media_associations (exercise_id, exercise_version, asset_id, review_state, "
            "review, reviewed_at, created_at) VALUES (:e, :v, :a, :st, :rv, :ra, :now)"
        ).bindparams(sa.bindparam("rv", type_=sa.JSON())), {
            "e": row["exercise_id"], "v": version, "a": asset_id, "st": state, "rv": review,
            "ra": _reviewed_at(review) if state != "pending" else None, "now": now,
        })
        counts["associations_created"] += 1
    return counts


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    if "media_assets" not in tables:
        op.create_table(
            "media_assets",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("content_sha256", sa.String(64), nullable=False),
            sa.Column("content_type", sa.String(40), nullable=True),
            sa.Column("managed_object_id", sa.String(36), sa.ForeignKey("managed_media_objects.id"), nullable=True),
            sa.Column("origin", sa.String(40), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("content_sha256", name="uq_media_assets_content_sha256"),
            sa.CheckConstraint("length(content_sha256) = 64", name="ck_media_asset_sha"),
        )
    if "exercise_media_associations" not in tables:
        op.create_table(
            "exercise_media_associations",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("exercise_id", sa.String(100), sa.ForeignKey("exercise_library.exercise_id"), nullable=False),
            sa.Column("exercise_version", sa.Integer(), nullable=False),
            sa.Column("asset_id", sa.String(36), sa.ForeignKey("media_assets.id"), nullable=False),
            sa.Column("segment_start_seconds", sa.Numeric(8, 2), nullable=True),
            sa.Column("segment_end_seconds", sa.Numeric(8, 2), nullable=True),
            sa.Column("review_state", sa.String(20), nullable=False),
            sa.Column("review", sa.JSON(), nullable=True),
            sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("exercise_id", "exercise_version", "asset_id", name="uq_exercise_media_association"),
            sa.CheckConstraint("review_state IN ('approved','rejected','pending')",
                               name="ck_exercise_media_review_state"),
            sa.CheckConstraint(
                "segment_start_seconds IS NULL OR segment_end_seconds IS NULL "
                "OR segment_start_seconds < segment_end_seconds",
                name="ck_exercise_media_segment",
            ),
        )
        op.create_index("ix_exercise_media_associations_exercise_id", "exercise_media_associations",
                        ["exercise_id"])
        op.create_index("ix_exercise_media_associations_asset_id", "exercise_media_associations", ["asset_id"])
    backfill(bind)


def downgrade() -> None:
    bind = op.get_bind()
    # A recorded association is review history; refuse rather than drop it.
    _history().refuse_if_present(bind, "exercise_media_associations", "TRUE",
                                 "Exercise media associations must be preserved; downgrade refused")
    _history().refuse_if_present(bind, "media_assets", "TRUE",
                                 "Media assets must be preserved; downgrade refused")
    op.drop_index("ix_exercise_media_associations_asset_id", table_name="exercise_media_associations")
    op.drop_index("ix_exercise_media_associations_exercise_id", table_name="exercise_media_associations")
    op.drop_table("exercise_media_associations")
    op.drop_table("media_assets")


def _history():
    """alembic/frozen/history_preservation_20261009.py, by path (DD-9)."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "frozen" / "history_preservation_20261009.py"
    spec = importlib.util.spec_from_file_location("_history_preservation_20261009", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
