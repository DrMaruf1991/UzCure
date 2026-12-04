"""Contract tests for /api/patient/family-access — the Family access screen.

TestClient plus dependency overrides, matching tests/api/test_patient_settings.py.
One class uses a real in-memory SQLite session, because the thing it checks
is which rows a query returns.

What these lock in:

* Permission keys come from ONE list. The screen that grants a permission and
  `GET /api/patient/about-safety`, which reports it, read the same tuple; a
  second private copy is how those two screens start telling the patient
  different things about the same column.
* An unknown permission key is a 422. Ignoring it would return 200 with the
  toggle unmoved and let the patient believe they had revoked something.
* Every change writes a notice to the family member, and a no-op change does
  not — "Kamola is told when you do" has to survive a retry without paging her
  twice.
* The revocation notice is READABLE after the revocation. It is written against
  the link it revokes, and every alert reader filters `is_active`, so without
  the access-notice carve-out the one message that matters most would be
  delivered to nobody.
* The invite token appears on create and nowhere else. It is a bearer
  credential; in the list payload a screenshot of the screen would be an
  access grant.
"""

from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.deps import get_current_clinic_id, get_current_user
from app.api.endpoints import patient_family
from app.db.database import get_db
from app.models.caregiver import (
    ACCESS_NOTICE_TYPES,
    CAREGIVER_PERMISSIONS,
    CaregiverAlert,
    CaregiverLink,
    caregiver_alert_filter,
    permission_map,
)
from app.models.patient import Patient
from app.models.user import User
from tests.fixture_schema import create_tables

CREATED = datetime(2026, 7, 20, 9, 0, tzinfo=timezone.utc)


# ── Fake session ───────────────────────────────────────────────────────


class _FakeQuery:
    def __init__(self, result: Any):
        self._result = result if isinstance(result, list) else ([] if result is None else [result])

    def filter(self, *a, **k):
        return self

    def order_by(self, *a, **k):
        return self

    def all(self) -> List[Any]:
        return self._result

    def first(self):
        return self._result[0] if self._result else None


class _FakeDB:
    def __init__(self):
        self.added: list = []
        self.committed = False
        self._results: Dict[Any, Any] = {}

    def set_result(self, key, result):
        self._results[key] = result

    def query(self, *entities):
        key = entities[0] if len(entities) == 1 else entities
        return _FakeQuery(self._results.get(key, []))

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        self.committed = True

    _next_id = 100

    def refresh(self, obj):
        # A real INSERT is what assigns the primary key, and the invite
        # response reads `link.id` straight after commit.
        if getattr(obj, "id", None) is None:
            _FakeDB._next_id += 1
            obj.id = _FakeDB._next_id

    @property
    def alerts(self) -> List[CaregiverAlert]:
        return [obj for obj in self.added if isinstance(obj, CaregiverAlert)]


def _link(**overrides) -> CaregiverLink:
    link = CaregiverLink(
        patient_id=7,
        caregiver_name="Kamola",
        relation_type="daughter",
    )
    defaults = dict(
        id=12,
        caregiver_user_id=99,
        caregiver_phone=None,
        accepted_at=CREATED,
        created_at=CREATED,
        is_active=True,
        invite_token=None,
        can_view_progress=True,
        can_view_exercises=True,
        can_view_pain_reports=True,
        can_view_observations=True,
        can_receive_alerts=True,
        can_log_exercises=True,
        can_message_doctor=True,
        can_view_labs=False,
    )
    defaults.update(overrides)
    for field, value in defaults.items():
        setattr(link, field, value)
    return link


def _db_with(links=None) -> _FakeDB:
    db = _FakeDB()
    db.set_result(Patient, [SimpleNamespace(id=7, user_id=10, clinic_id=1)])
    db.set_result(User, [SimpleNamespace(id=10, full_name="Anvar")])
    db.set_result(CaregiverLink, list(links or []))
    return db


def _client(db: _FakeDB, role: str = "patient") -> TestClient:
    app = FastAPI()
    app.include_router(patient_family.router, prefix="/api")

    def _db_dep():
        yield db

    async def _user_dep():
        return SimpleNamespace(id=10, role=role)

    app.dependency_overrides[get_db] = _db_dep
    app.dependency_overrides[get_current_user] = _user_dep
    app.dependency_overrides[get_current_clinic_id] = lambda: 1
    return TestClient(app)


# ── The shared vocabulary ──────────────────────────────────────────────


class TestPermissionVocabulary:
    def test_the_screen_and_about_safety_read_the_same_list(self):
        from app.api.endpoints import about_safety

        assert about_safety.CAREGIVER_PERMISSIONS is CAREGIVER_PERMISSIONS

    def test_every_screen_row_has_a_key(self):
        # The five rows in the design, by the name the API uses for each.
        keys = set(patient_family._PERMISSION_KEYS)
        assert {"exercises", "progress", "alerts", "message_doctor", "labs"} <= keys

    def test_labels_and_columns_are_one_to_one(self):
        labels = [label for _column, label in CAREGIVER_PERMISSIONS]
        assert len(labels) == len(set(labels))
        for column, _label in CAREGIVER_PERMISSIONS:
            assert hasattr(CaregiverLink, column), column

    def test_a_link_missing_the_labs_column_reports_it_off(self):
        # A database that has not run v1104 yet must render the screen, not 500.
        assert permission_map(SimpleNamespace())["labs"] is False


# ── GET ────────────────────────────────────────────────────────────────


class TestGetFamilyAccess:
    def test_returns_the_card_the_screen_draws(self):
        response = _client(_db_with([_link()])).get("/api/patient/family-access")
        assert response.status_code == 200
        body = response.json()

        member = body["members"][0]
        assert member["id"] == 12
        assert member["name"] == "Kamola"
        assert member["relation"] == "daughter"
        assert member["status"] == "active"
        assert member["added_at"] == "2026-07-20"
        assert member["permissions"]["progress"] is True
        assert member["permissions"]["labs"] is False
        assert body["permission_keys"] == patient_family._PERMISSION_KEYS

    def test_an_unaccepted_invite_reads_pending(self):
        db = _db_with([_link(accepted_at=None, caregiver_user_id=None)])
        member = _client(db).get("/api/patient/family-access").json()["members"][0]
        assert member["status"] == "pending"

    def test_the_invite_token_is_never_listed(self):
        db = _db_with([_link(invite_token="s3cret-token")])
        assert "s3cret-token" not in _client(db).get("/api/patient/family-access").text

    def test_get_writes_nothing(self):
        db = _db_with([_link()])
        _client(db).get("/api/patient/family-access")
        assert db.added == []
        assert db.committed is False

    def test_a_doctor_cannot_open_the_patient_screen(self):
        response = _client(_db_with([_link()]), role="doctor").get("/api/patient/family-access")
        assert response.status_code == 403


# ── POST ───────────────────────────────────────────────────────────────


class TestInviteFamilyMember:
    def test_an_invite_starts_pending_and_returns_its_token_once(self):
        db = _db_with([])
        response = _client(db).post(
            "/api/patient/family-access",
            json={"name": "Kamola", "relation": "daughter", "phone": "+998901234567"},
        )

        assert response.status_code == 201
        body = response.json()
        assert body["member"]["status"] == "pending"
        assert body["invite_token"]
        assert body["invite_path"].endswith(body["invite_token"])

        link = db.added[0]
        assert link.caregiver_name == "Kamola"
        assert link.invite_token == body["invite_token"]
        assert link.invite_sent_at is not None

    def test_a_blank_invite_grants_the_column_defaults(self, alert_db):
        """The exact set a family member gets when the patient names no toggles.

        Needs a real INSERT: SQLAlchemy `default=` lands at flush, not at
        construction, so an in-memory link reads None on every flag and an
        assertion against it proves nothing about what the API returns.
        """
        link = CaregiverLink(patient_id=7, caregiver_name="Kamola")
        alert_db.add(link)
        alert_db.commit()
        alert_db.refresh(link)

        assert permission_map(link) == {
            "progress": True,
            "exercises": True,
            "pain_reports": True,
            "observations": True,
            "alerts": True,
            "log_exercises": True,
            # The two that stay off until the patient turns them on.
            "message_doctor": False,
            "labs": False,
        }

    def test_requested_permissions_are_applied_at_creation(self):
        db = _db_with([])
        _client(db).post(
            "/api/patient/family-access",
            json={"name": "Kamola", "permissions": {"labs": True, "alerts": False}},
        )
        link = db.added[0]
        assert link.can_view_labs is True
        assert link.can_receive_alerts is False

    def test_an_unknown_permission_is_rejected_at_creation_too(self):
        response = _client(_db_with([])).post(
            "/api/patient/family-access",
            json={"name": "Kamola", "permissions": {"everything": True}},
        )
        assert response.status_code == 422

    def test_a_blank_name_is_rejected(self):
        # An unnamed card on a privacy screen tells the patient nothing about
        # who they just gave access to. `min_length=1` alone let "   " through.
        response = _client(_db_with([])).post("/api/patient/family-access", json={"name": "  "})
        assert response.status_code == 422


# ── PATCH ──────────────────────────────────────────────────────────────


class TestPatchFamilyAccess:
    def test_a_toggle_is_stored_and_the_whole_screen_returned(self):
        link = _link()
        db = _db_with([link])
        response = _client(db).patch(
            "/api/patient/family-access/12",
            json={"permissions": {"progress": False, "labs": True}},
        )

        assert response.status_code == 200
        assert link.can_view_progress is False
        assert link.can_view_labs is True
        # The client re-renders from server truth rather than its own guess.
        assert response.json()["members"][0]["permissions"]["progress"] is False

    def test_an_unknown_permission_is_rejected_not_ignored(self):
        link = _link()
        response = _client(_db_with([link])).patch(
            "/api/patient/family-access/12",
            json={"permissions": {"see_everything": False}},
        )
        assert response.status_code == 422
        assert "see_everything" in response.json()["detail"]

    def test_a_rejected_patch_changes_nothing(self):
        link = _link()
        db = _db_with([link])
        _client(db).patch(
            "/api/patient/family-access/12",
            json={"permissions": {"progress": False, "nonsense": True}},
        )
        # `_apply_permissions` validates every key before writing any of them,
        # so a body with one bad key is not half-applied.
        assert link.can_view_progress is True
        assert db.committed is False

    def test_a_real_change_notifies_the_family_member(self):
        db = _db_with([_link()])
        _client(db).patch(
            "/api/patient/family-access/12", json={"permissions": {"progress": False}}
        )

        assert len(db.alerts) == 1
        alert = db.alerts[0]
        assert alert.alert_type == "access_changed"
        assert alert.caregiver_link_id == 12
        assert "Anvar" in alert.message

    def test_resending_the_same_value_notifies_nobody(self):
        # The screen re-PATCHes on retry and on a double tap. Neither is news.
        db = _db_with([_link(can_view_progress=True)])
        _client(db).patch("/api/patient/family-access/12", json={"permissions": {"progress": True}})
        assert db.alerts == []

    def test_turning_alerts_off_still_announces_itself(self):
        # The notice must not be suppressed by the very setting it announces.
        db = _db_with([_link(can_receive_alerts=True)])
        _client(db).patch("/api/patient/family-access/12", json={"permissions": {"alerts": False}})
        assert [a.alert_type for a in db.alerts] == ["access_changed"]

    def test_an_unaccepted_invite_is_not_notified(self):
        # There is no account to tell, and the invite link already carries it.
        db = _db_with([_link(caregiver_user_id=None, accepted_at=None)])
        _client(db).patch(
            "/api/patient/family-access/12", json={"permissions": {"progress": False}}
        )
        assert db.alerts == []

    def test_another_patients_link_is_not_reachable(self):
        response = _client(_db_with([])).patch(
            "/api/patient/family-access/12", json={"permissions": {"progress": False}}
        )
        assert response.status_code == 404


# ── DELETE ─────────────────────────────────────────────────────────────


class TestRemoveFamilyAccess:
    def test_removal_deactivates_the_link_and_says_so(self):
        link = _link()
        db = _db_with([link])
        response = _client(db).delete("/api/patient/family-access/12")

        assert response.status_code == 200
        assert link.is_active is False
        assert [a.alert_type for a in db.alerts] == ["access_revoked"]
        assert db.alerts[0].severity == "warning"

    def test_removal_is_a_soft_delete(self):
        # The row survives so delivered alerts keep their provenance and the
        # revocation notice has something to hang on.
        link = _link()
        _client(_db_with([link])).delete("/api/patient/family-access/12")
        assert link.id == 12


# ── The notice has to outlive what it announces ────────────────────────


@pytest.fixture
def alert_db():
    """A real session over the two caregiver tables.

    The filter this exercises is an OR of two id lists, and asserting on the
    shape of a SQLAlchemy clause would test the construction rather than the
    result. Writing rows and reading them back is the only evidence that a
    revoked caregiver actually receives the message saying they were revoked.
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.patient import Patient as _Patient

    engine = create_engine("sqlite://")
    # `CaregiverLink.patient` is lazy="joined", so a refresh() emits an outer
    # join to patients even when nothing reads the relationship.
    create_tables(engine, (_Patient.__table__, CaregiverLink.__table__, CaregiverAlert.__table__))
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _seed(session, *, is_active=True, can_receive_alerts=True, accepted=True):
    link = CaregiverLink(
        patient_id=7,
        caregiver_user_id=99,
        caregiver_name="Kamola",
        is_active=is_active,
        can_receive_alerts=can_receive_alerts,
        # Clinical alerts need an ACCEPTED link (backend-o1-caregiver-pending-but-
        # authorized); the fixture used to leave acceptance out.
        accepted_at=datetime.now(timezone.utc) if accepted else None,
    )
    session.add(link)
    session.flush()
    for alert_type in ("medication_missed", "access_revoked"):
        session.add(
            CaregiverAlert(
                caregiver_link_id=link.id,
                patient_id=7,
                alert_type=alert_type,
                severity="info",
                title="t",
                message="m",
            )
        )
    session.commit()
    return link


def _readable(session, *, require_alerts_flag):
    rows = (
        session.query(CaregiverAlert)
        .filter(caregiver_alert_filter(session, 99, require_alerts_flag=require_alerts_flag))
        .all()
    )
    return {row.alert_type for row in rows}


class TestAccessNoticeVisibility:
    def test_an_active_link_reads_everything(self, alert_db):
        _seed(alert_db)
        assert _readable(alert_db, require_alerts_flag=True) == {
            "medication_missed",
            "access_revoked",
        }

    def test_a_revoked_link_still_delivers_its_own_revocation(self, alert_db):
        _seed(alert_db, is_active=False)
        # The clinical history goes; the message explaining why stays.
        assert _readable(alert_db, require_alerts_flag=True) == {"access_revoked"}

    def test_a_pending_invitation_reads_no_clinical_alert(self, alert_db):
        # Shown to the patient as "pending": nothing clinical reaches the caregiver.
        _seed(alert_db, accepted=False)
        assert _readable(alert_db, require_alerts_flag=True) == {"access_revoked"}
        assert _readable(alert_db, require_alerts_flag=False) == {"access_revoked"}

    def test_alerts_switched_off_still_deliver_the_notice(self, alert_db):
        _seed(alert_db, can_receive_alerts=False)
        assert _readable(alert_db, require_alerts_flag=True) == {"access_revoked"}

    def test_the_notifications_reader_keeps_its_own_semantics(self, alert_db):
        # `caregiver_notifications` never filtered on can_receive_alerts, and
        # this change must not retroactively hide history it already showed.
        _seed(alert_db, can_receive_alerts=False)
        assert _readable(alert_db, require_alerts_flag=False) == {
            "medication_missed",
            "access_revoked",
        }

    def test_another_caregivers_alerts_are_never_readable(self, alert_db):
        _seed(alert_db)
        rows = (
            alert_db.query(CaregiverAlert)
            .filter(caregiver_alert_filter(alert_db, 1234, require_alerts_flag=False))
            .all()
        )
        assert rows == []

    def test_only_access_notices_survive_revocation(self):
        assert set(ACCESS_NOTICE_TYPES) == {"access_changed", "access_revoked"}


# ── The one gate every caregiver read goes through ─────────────────────


class TestPermissionGate:
    def _db(self, link):
        db = _FakeDB()
        db.set_result(CaregiverLink, [link] if link else [])
        return db

    def test_a_granted_flag_passes(self):
        from app.api.deps import verify_caregiver_patient_access

        link = _link(can_view_labs=True)
        assert verify_caregiver_patient_access(99, 7, self._db(link), require_flag="labs") is link

    def test_an_ungranted_flag_is_403(self):
        from app.api.deps import verify_caregiver_patient_access

        with pytest.raises(HTTPException) as exc:
            verify_caregiver_patient_access(
                99, 7, self._db(_link(can_view_labs=False)), require_flag="labs"
            )
        assert exc.value.status_code == 403

    def test_an_unknown_flag_denies_rather_than_allows(self):
        # "I could not evaluate this permission" reads as denied, never as
        # allowed — a typo'd flag name must not open a door.
        from app.api.deps import verify_caregiver_patient_access

        with pytest.raises(HTTPException) as exc:
            verify_caregiver_patient_access(99, 7, self._db(_link()), require_flag="typo")
        assert exc.value.status_code == 403
