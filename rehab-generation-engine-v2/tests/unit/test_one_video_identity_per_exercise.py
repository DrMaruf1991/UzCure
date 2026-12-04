"""ROOT V4: one media-asset identity and one reviewed exercise association; shared search reads them.

Staging, read-only, 2026-10-11: a "shared video" was any active row whose
canonical name or alias was EXACTLY equal to the request
(asset_discovery.shared_video_candidates, reproduced by shared_video_probe.sql:
0 exact shared hits for the 9 no-video exercises of the 4 plans), plus the legacy
`exercise_videos` table (0 rows), and every candidate carried the raw public
/media/exercise-videos/ address. Video identity lived in 7 places; 113 movement
names are duplicated across registry identities.

Synthetic rows on SQLite; the v1221 migration is executed from its file. No network.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.registry_media_authority import exercise_content_fingerprint
from app.features.plan_generation.application.registry_assets import AssetRequest
from app.models.exercise_library import ExerciseLibrary
from app.models.exercise_video import ExerciseVideo
from tests.fixture_schema import create_tables, drop_tables
from tests.unit.test_catalogue_permissions import catalogue, store  # noqa: F401
from tests.unit.test_owner_approved_video_rights import registry  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
BASE = "https://staging.uzcure.com/media/exercise-videos"


def _migration():
    spec = importlib.util.spec_from_file_location(
        "v1221", ROOT / "alembic/versions/v1221_media_assets_and_associations.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(exercise_id, name, content=None, decision="approved", stale=False, version=3):
    sha = hashlib.sha256(content).hexdigest() if content else None
    url = f"{BASE}/{exercise_id}/{exercise_id}.mp4" if content else None
    row = ExerciseLibrary(exercise_id=exercise_id, canonical_name=name, display_name={"en": name},
                          instructions={"en": f"Instruction of {name}."}, specialty="neuro", is_active=True,
                          approval_status="approved", video_status="verified" if content else "placeholder",
                          video_url=url, video_content_sha256=sha, version=version)
    if content and decision:
        row.video_content_review = {
            "status": decision, "authority": "owner_decision", "reviewed_by": "owner",
            "reviewed_at": "2026-10-09T00:00:00+00:00", "video_url": url, "content_sha256": sha,
            "exercise_fingerprint": "0" * 64 if stale else exercise_content_fingerprint(row),
            **({"reason": "shows another movement"} if decision == "rejected" else {}),
        }
    return row


ROWS = (
    ("SWALLOW_A", "Effortful swallow", b"effortful swallow video", "approved", False),
    # The same movement under another identity (a parenthetical qualifier): no video of its own.
    ("SWALLOW_B", "Effortful swallow (dysphagia)", None, None, False),
    ("STAIRS_A", "Stair negotiation", b"stairs video", "approved", True),       # stale review -> pending
    ("STAIRS_B", "Stair negotiation (post-op)", b"other stairs video", "rejected", False),
    ("SHARED_1", "Sit to stand", b"one file for two exercises", "approved", False),
    ("SHARED_2", "Chair rise practice", b"one file for two exercises", "approved", False),
)


@pytest.fixture
def db():
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    create_tables(engine, ExerciseLibrary, ExerciseVideo)
    drop_tables(engine, ExerciseMediaAssociation, MediaAsset)  # the clean pre-v1221 schema
    Session = sessionmaker(bind=engine)
    with Session() as s:
        for eid, name, content, decision, stale in ROWS:
            s.add(_row(eid, name, content, decision, stale))
        # The legacy table names a video by exact name; it is not an identity any more.
        s.add(ExerciseVideo(video_code="LEGACY", exercise_name="Effortful swallow (dysphagia)",
                            video_url=f"{BASE}/legacy.mp4", is_active=True))
        s.commit()
    yield engine, Session
    engine.dispose()


def _upgrade(engine):
    module = _migration()
    with engine.begin() as conn:
        module.op = Operations(MigrationContext.configure(conn))
        module.upgrade()
    return module


def test_v1221_backfills_one_asset_per_content_and_one_association_per_exercise_version(db):
    engine, Session = db
    before = {r.exercise_id: (r.video_url, r.video_content_sha256, json.dumps(r.video_content_review, sort_keys=True))
              for r in Session().query(ExerciseLibrary).all()}
    _upgrade(engine)
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset, asset_id_for

    with Session() as s:
        assets = s.query(MediaAsset).all()
        # 5 measured rows, 4 distinct contents (SHARED_1/2 are one file).
        assert len(assets) == 4
        assert all(a.id == asset_id_for(a.content_sha256) for a in assets)
        states = {(a.exercise_id, a.exercise_version): a.review_state for a in s.query(ExerciseMediaAssociation)}
        assert states == {("SWALLOW_A", 3): "approved", ("STAIRS_A", 3): "pending", ("STAIRS_B", 3): "rejected",
                          ("SHARED_1", 3): "approved", ("SHARED_2", 3): "approved"}
        shared = {a.asset_id for a in s.query(ExerciseMediaAssociation).filter(
            ExerciseMediaAssociation.exercise_id.in_(["SHARED_1", "SHARED_2"]))}
        assert len(shared) == 1
        # Approved assets and their history are untouched in exercise_library.
        after = {r.exercise_id: (r.video_url, r.video_content_sha256, json.dumps(r.video_content_review, sort_keys=True))
                 for r in s.query(ExerciseLibrary).all()}
        assert after == before
    # Idempotent: a second run (a re-deploy) writes nothing new.
    with engine.begin() as conn:
        assert _migration().backfill(conn) == {"rows": 5, "assets_created": 0, "associations_created": 0}


def test_v1221_creates_what_the_models_declare(db):
    engine, _ = db
    _upgrade(engine)
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset

    inspector = inspect(engine)
    for model in (MediaAsset, ExerciseMediaAssociation):
        assert {c["name"] for c in inspector.get_columns(model.__tablename__)} == set(model.__table__.columns.keys())


def test_the_migration_and_the_runtime_share_the_asset_identity():
    from app.models.media_asset import asset_id_for

    assert _migration().asset_id_for("a" * 64) == asset_id_for("a" * 64)


def test_shared_search_reads_reviewed_associations_never_names_or_addresses(db):
    engine, Session = db
    _upgrade(engine)
    from app.features.plan_generation.infrastructure.asset_discovery import shared_video_candidates

    with Session() as s:
        requests = [AssetRequest("video", "SWALLOW_B", "Effortful swallow (dysphagia)"),
                    AssetRequest("video", "STAIRS_A", "Stair negotiation")]
        found = shared_video_candidates(s, requests)
    text = json.dumps(found)
    # No raw address, and nothing from the legacy exact-name table.
    assert "/media/exercise-videos/" not in text and "source_url" not in text and "legacy" not in text
    swallow = found[requests[0].request_id]
    assert [(c["source_registry_id"], c["association"]) for c in swallow] == [
        ("SWALLOW_A", "reviewed_for_namesake_exercise")]
    assert swallow[0]["preview_path"] == "/api/registry/video-reviews/SWALLOW_A/content"
    # Its own pending association is offered; the rejected namesake never is.
    stairs = found[requests[1].request_id]
    assert [(c["source_registry_id"], c["association"]) for c in stairs] == [
        ("STAIRS_A", "pending_review_for_this_exercise")]


def test_the_registration_unit_of_work_records_the_association(db):
    engine, Session = db
    _upgrade(engine)
    from app.features.plan_generation.infrastructure.library_media import record_association
    from app.models.media_asset import ExerciseMediaAssociation

    with Session() as s:
        row = s.query(ExerciseLibrary).filter_by(exercise_id="SWALLOW_A").one()
        row.version = 4  # a new exercise version needs its own association
        association = record_association(s, row)
        s.commit()
        # The recorded review still names this content (text unchanged): approved for v4 too.
        assert (association.exercise_version, association.review_state) == (4, "approved")
        assert s.query(ExerciseMediaAssociation).filter_by(exercise_id="SWALLOW_A").count() == 2


def test_the_downgrade_refuses_to_drop_recorded_associations(db):
    engine, _ = db
    module = _upgrade(engine)
    with engine.begin() as conn:
        module.op = Operations(MigrationContext.configure(conn))
        with pytest.raises(RuntimeError, match="preserved"):
            module.downgrade()
    assert "exercise_media_associations" in inspect(engine).get_table_names()


def test_no_engine_runtime_path_reads_the_legacy_exercise_videos_table():
    runtime = ROOT / "app" / "features" / "plan_generation"
    readers = [str(p.relative_to(ROOT)) for p in runtime.rglob("*.py")
               if "exercise_video import" in p.read_text(encoding="utf-8")]
    assert readers == []


def test_registration_links_the_managed_copy_to_the_one_asset_and_its_approved_association(registry):
    """The V1 deploy step and the V4 identity are one unit of work: object, asset, association."""
    from app.features.plan_generation.infrastructure.library_media import library_media_readiness
    from app.models.media_asset import ExerciseMediaAssociation, MediaAsset
    from app.scripts.provision_staging_video_rights import provision
    from tests.unit.test_owner_approved_video_rights import STAGING, _register

    db, store_double = registry
    assert _bound_media_readiness(db, (2, 1), alert=False)["without_approved_association"] == 3
    provision(db, database_name="myrehab_staging", apply=True, environ=STAGING)
    _register(db, store_double, apply=True)
    for exercise_id in ("OWNER_A", "OWNER_B"):
        row = db.query(ExerciseLibrary).filter_by(exercise_id=exercise_id).one()
        association = db.query(ExerciseMediaAssociation).filter_by(exercise_id=exercise_id).one()
        asset = db.get(MediaAsset, association.asset_id)
        assert association.review_state == "approved" and association.exercise_version == int(row.version or 1)
        assert asset.content_sha256 == row.video_content_sha256
        assert asset.managed_object_id == row.video_managed_object_id
    assert _bound_media_readiness(db, (2, 1), alert=False)["without_approved_association"] == 1  # CLINICIAN: not registered


def _bound_media_readiness(db, principal, **kwargs):
    """The operator command binds the catalogue principal (app/scripts/library_media._bound)."""
    from app.features.plan_generation.infrastructure.library_media import library_media_readiness
    from app.scripts.library_media import _bound

    with _bound(principal):
        return library_media_readiness(db, principal=principal, **kwargs)


def _bound_media_verification(db, principal, **kwargs):
    from app.features.plan_generation.infrastructure.library_media import library_media_verification
    from app.scripts.library_media import _bound

    with _bound(principal):
        return library_media_verification(db, principal=principal, **kwargs)
