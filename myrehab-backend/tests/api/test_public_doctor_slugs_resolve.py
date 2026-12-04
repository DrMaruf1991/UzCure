"""Every slug the public doctor directory emits must be openable.

AUD-017. `list_public_doctors()` filled in `public_slug or "dr-{user_id}"`. That
fallback is never persisted, and `get_public_doctor_profile()` resolves strictly
on `Doctor.public_slug == slug`, so every synthesised slug was a dead link.

Live production before the fix:

    GET /api/doctors/public       -> 200 with dr-1, dr-63, dr-155
    GET /api/doctors/public/dr-1  -> 404
    GET /api/doctors/public/dr-63 -> 404

All three rows in the public, unauthenticated directory were broken links.

The invariant pinned here is the listing's contract, not the fallback's absence:
a doctor with no persisted public slug must not be listed at all. Anything the
directory advertises has to be resolvable, or the directory is lying.

The happy-path suite could not catch this — its seeded doctors all have
persisted slugs, so the fallback branch never executed.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.endpoints.doctor_profiles import router as doctor_router
from app.db.database import get_db


class _Query:
    """Records the filters applied, and replays rows the filters would keep."""

    def __init__(self, rows, recorder):
        self._rows = rows
        self._rec = recorder

    def join(self, *a, **kw):
        return self

    def options(self, *a, **kw):
        return self

    def filter(self, *criteria):
        for c in criteria:
            self._rec.append(str(c))
        return self

    def order_by(self, *a, **kw):
        return self

    def limit(self, *a, **kw):
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


def _doctor(user_id, slug):
    return SimpleNamespace(
        user_id=user_id, public_slug=slug, specialty="neuro", experience_years=5,
        rating_avg=4.5, review_count=3, bio="", portfolio_summary="",
        is_public_profile=True,
    )


def _user(user_id, name):
    return SimpleNamespace(id=user_id, full_name=name, is_active=True, role="doctor")


def test_listing_requires_a_persisted_slug_in_the_query():
    """The regression. The listing must filter on public_slug, so a doctor
    without one is never advertised in the first place."""
    applied: list[str] = []

    class _Session:
        def query(self, *entities):
            return _Query([], applied)

    app = FastAPI()
    app.include_router(doctor_router, prefix="/api/doctors")
    app.dependency_overrides[get_db] = lambda: _Session()
    client = TestClient(app)

    resp = client.get("/api/doctors/public")
    assert resp.status_code == 200

    joined = " ".join(applied).lower()
    assert "public_slug is not null" in joined, (
        f"listing does not require a persisted public_slug; filters were: {applied}"
    )


def test_no_synthesised_slug_remains_in_the_module():
    """A slug this endpoint invents is a slug the detail endpoint cannot
    resolve. Pinned as source, because the reachable call site and the dead one
    looked identical and only one was found on the first pass."""
    from pathlib import Path

    import app.api.endpoints.doctor_profiles as mod

    src = Path(mod.__file__).read_text(encoding="utf-8")
    offending = [
        line.strip()
        for line in src.splitlines()
        if 'public_slug=' in line and 'or "dr-' in line
    ]
    assert offending == [], f"synthesised public slug still emitted: {offending}"


def test_listed_slugs_are_exactly_what_the_detail_route_looks_up():
    """Every emitted slug must be the persisted column value verbatim — not a
    derived or prefixed form — because the detail route matches it exactly."""
    rows = [(_user(1, "Real Doctor"), _doctor(1, "dr-real-slug"))]
    applied: list[str] = []

    class _Session:
        def __init__(self):
            self._n = 0

        def query(self, *entities):
            self._n += 1
            # first query = the doctor listing, later = clinic memberships
            return _Query(rows if self._n == 1 else [], applied)

    app = FastAPI()
    app.include_router(doctor_router, prefix="/api/doctors")
    app.dependency_overrides[get_db] = lambda: _Session()
    client = TestClient(app)

    body = client.get("/api/doctors/public").json()
    assert [d["public_slug"] for d in body] == ["dr-real-slug"]
