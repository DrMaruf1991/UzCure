"""The admin seed never writes a registry video identity (one source of truth).

Reproduced on a disposable network-none copy of LIVE staging (2026-10-09,
deployed image e6fb709-d46ba5a, D:/claude-uzcure/integrity/seed_repro.sh):
POST /api/admin/registry/seed -> db_seeder.seed_all rewrote 233 offerable
registry rows from video_status 'unavailable' (no reviewed video) to
'placeholder' with a URL from the hardcoded Python video registry. None of the
233 is in the reviewed video manifest or the unrecovered list, none of the 233
files exists on disk, and the staging edge answers 404 for them.

A registry row's video identity comes only from the reviewed manifest
(app/scripts/link_exercise_videos.py) or a recorded review / native managed
object; a second writer turns "this exercise has no video" into "a video is
expected here" and feeds dead addresses into verification.
"""

from __future__ import annotations

from app.models.exercise_library import ExerciseLibrary


class _Query:
    def __init__(self, rows, added):
        self._rows, self._added, self._val = rows, added, None

    def filter(self, clause):
        self._val = getattr(getattr(clause, "right", None), "value", None)
        return self

    def first(self):
        return self._rows.get(self._val)

    def scalar(self):
        return len(self._rows)


class _Db:
    def __init__(self, rows):
        self.rows, self.added = rows, []

    def query(self, *_):
        return _Query(self.rows, self.added)

    def add(self, row):
        self.added.append(row)

    def commit(self):
        pass

    def rollback(self):
        pass


def _ids_the_video_registry_names(n):
    from app.services.registry_index import REGISTRY_METADATA, get_registry
    from app.services.video_registry import FULL_VIDEO_REGISTRY

    out = []
    for key in REGISTRY_METADATA:
        out += [eid for eid in get_registry(key) if eid in FULL_VIDEO_REGISTRY]
    return out[:n]


def test_seed_all_leaves_an_existing_row_without_a_reviewed_video_as_it_is(monkeypatch):
    import app.core.config as config_module
    from app.services import db_seeder

    monkeypatch.setattr(config_module.settings, "VIDEO_BASE_URL", "https://videos.example.com", raising=False)
    monkeypatch.setattr(db_seeder, "seed_evidence_societies", lambda db: 0)
    ids = _ids_the_video_registry_names(3)
    rows = {
        i: ExerciseLibrary(exercise_id=i, canonical_name=i, video_url=None, thumbnail_url=None,
                           video_status="unavailable", is_active=True, approval_status="approved")
        for i in ids
    }
    db = _Db(rows)
    db_seeder.seed_all(db)
    assert [(r.video_url, r.thumbnail_url, r.video_status) for r in rows.values()] == [(None, None, "unavailable")] * 3


def test_a_seeded_row_carries_no_video_address(monkeypatch):
    import app.core.config as config_module
    from app.services import db_seeder

    monkeypatch.setattr(config_module.settings, "VIDEO_BASE_URL", "https://videos.example.com", raising=False)
    db = _Db({})
    db_seeder.seed_exercises(db)
    assert db.added, "the hardcoded registries seed rows into an empty table"
    assert {(r.video_url, r.thumbnail_url, r.video_status) for r in db.added} == {(None, None, "unavailable")}
    assert not hasattr(db_seeder, "reconcile_exercise_videos")
