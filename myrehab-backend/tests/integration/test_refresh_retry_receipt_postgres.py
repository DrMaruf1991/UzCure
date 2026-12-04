"""Real PostgreSQL reproductions of deployed duplicate-refresh and cross-tab failures."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response

from app.api.endpoints import auth
from app.core.config import settings
from app.core.security import decode_refresh_token, decode_token, encode_refresh_claims
from app.db.database import SessionLocal
from app.models.clinic import Clinic
from app.models.user_session import UserSession
from app.models.user import User
from app.models.patient import Patient
from app.schemas.auth import RefreshTokenRequest
from tests.integration import test_pilot_refresh_context_postgres as context_contract

enrollment_db = context_contract.enrollment_db
pytestmark = context_contract.pytestmark


def web_request(csrf):
    return SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={"user-agent": "pilot-browser", "X-CSRF-Token": csrf},
        cookies={settings.CSRF_COOKIE_NAME: csrf},
    )


def rotate(db, issued):
    return auth.refresh.__wrapped__(
        request=web_request(issued["csrf_token"]),
        response=Response(),
        payload=RefreshTokenRequest(refresh_token=issued["refresh_token"]),
        db=db,
        clinic=db.get(Clinic, 1),
    )


def test_lost_refresh_acknowledgement_recovers_the_same_rotation(enrollment_db):
    db = enrollment_db
    issued = context_contract.issue(db)
    first = rotate(db, issued)
    # A separate request/worker must recover the acknowledgement from shared DB state.
    with SessionLocal() as another_worker:
        second = rotate(another_worker, issued)
    assert second["refresh_token"] == first["refresh_token"]
    sid = int(decode_refresh_token(first["refresh_token"])["sid"])
    db.expire_all()
    assert db.get(UserSession, sid).is_active is True


@pytest.mark.parametrize("workers", [2, 8])
def test_simultaneous_browser_refreshes_do_not_revoke_the_session(enrollment_db, workers):
    issued = context_contract.issue(enrollment_db)
    barrier = Barrier(workers)

    def request_in_worker():
        with SessionLocal() as db:
            barrier.wait(timeout=5)
            try:
                return {"status": 200, "body": rotate(db, issued)}
            except HTTPException as error:
                return {"status": error.status_code}

    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(executor.map(lambda _: request_in_worker(), range(workers)))
    assert [r["status"] for r in results] == [200] * workers
    assert len({r["body"]["refresh_token"] for r in results}) == 1
    enrollment_db.expire_all()
    sid = int(decode_refresh_token(issued["refresh_token"])["sid"])
    assert enrollment_db.get(UserSession, sid).is_active is True


def test_refresh_keeps_the_valid_csrf_proof_used_by_other_tabs(enrollment_db):
    issued = context_contract.issue(enrollment_db)
    refreshed = rotate(enrollment_db, issued)
    assert refreshed["csrf_token"] == issued["csrf_token"]


def test_waiting_worker_refreshes_stale_orm_identity_before_rotation(enrollment_db):
    issued = context_contract.issue(enrollment_db)
    sid = int(decode_refresh_token(issued["refresh_token"])["sid"])
    with SessionLocal() as waiting_worker:
        stale = waiting_worker.get(UserSession, sid)
        first = rotate(enrollment_db, issued)
        assert stale.token_hash != enrollment_db.get(UserSession, sid).token_hash
        retry = rotate(waiting_worker, issued)
        assert retry["refresh_token"] == first["refresh_token"]


@pytest.mark.parametrize(
    "fault", ["expired", "no_cookie", "no_header", "wrong_proof", "bad_claims"]
)
def test_invalid_retry_still_revokes_session(enrollment_db, fault):
    db = enrollment_db
    issued = context_contract.issue(db)
    rotated = rotate(db, issued)
    sid = int(decode_refresh_token(rotated["refresh_token"])["sid"])
    session = db.get(UserSession, sid)
    req = web_request(issued["csrf_token"])
    if fault in {"expired", "bad_claims"}:
        receipt = dict(session.refresh_retry_receipt)
        if fault == "expired":
            receipt["retry_until"] = 0
        else:
            receipt["claims"] = {**receipt["claims"], "sub": "1"}
        session.refresh_retry_receipt = receipt
        db.commit()
    elif fault == "no_cookie":
        req.cookies = {}
    elif fault == "no_header":
        req.headers = {}
    else:
        from app.core.auth_cookies import issue_csrf_token

        req = web_request(issue_csrf_token(Response()))
    with pytest.raises(HTTPException) as failure:
        auth.refresh.__wrapped__(
            request=req,
            response=Response(),
            payload=RefreshTokenRequest(refresh_token=issued["refresh_token"]),
            db=db,
            clinic=db.get(Clinic, 1),
        )
    assert failure.value.status_code == 401
    assert db.get(UserSession, sid).is_active is False
    assert db.get(UserSession, sid).refresh_retry_receipt is None


def test_only_immediate_parent_can_recover_without_extending_receipt(enrollment_db):
    db = enrollment_db
    issued = context_contract.issue(db)
    first = rotate(db, issued)
    sid = int(decode_refresh_token(first["refresh_token"])["sid"])
    receipt = dict(db.get(UserSession, sid).refresh_retry_receipt)
    for _ in range(3):
        assert rotate(db, issued)["refresh_token"] == first["refresh_token"]
        assert db.get(UserSession, sid).refresh_retry_receipt == receipt
    second = rotate(db, first)
    assert second["refresh_token"] != first["refresh_token"]
    assert rotate(db, first)["refresh_token"] == second["refresh_token"]
    with pytest.raises(HTTPException) as failure:
        rotate(db, issued)
    assert failure.value.status_code == 401


@pytest.mark.parametrize("revoked", ["user", "clinic_grant", "session"])
def test_recovered_rotation_rechecks_current_authority(enrollment_db, revoked):
    db = enrollment_db
    issued = context_contract.issue(db)
    rotated = rotate(db, issued)
    sid = int(decode_refresh_token(rotated["refresh_token"])["sid"])
    if revoked == "user":
        db.get(User, 4).is_active = False
    elif revoked == "clinic_grant":
        db.query(Patient).filter_by(user_id=4, clinic_id=1).one().enrollment_status = "discharged"
    else:
        db.get(UserSession, sid).is_active = False
    db.commit()
    with pytest.raises(HTTPException) as failure:
        rotate(db, issued)
    assert failure.value.status_code == (401 if revoked == "session" else 403)


def test_token_subject_cannot_select_or_revoke_another_users_session(enrollment_db):
    db = enrollment_db
    issued = context_contract.issue(db)
    claims = decode_refresh_token(issued["refresh_token"])
    claims["sub"] = "1"
    unrelated = {**issued, "refresh_token": encode_refresh_claims(claims)}
    with pytest.raises(HTTPException) as failure:
        rotate(db, unrelated)
    assert failure.value.status_code == 401
    assert db.get(UserSession, int(claims["sid"])).is_active is True
    assert rotate(db, issued)["user_id"] == 4


def test_concurrent_users_and_clinics_keep_independent_rotation_receipts(enrollment_db):
    db = enrollment_db
    patient = context_contract.issue(db)
    sessions = [(patient, 4, 1)]
    for uid, clinic_id in [(1, 1), (2, 2)]:
        issued = auth._build_token_response(
            request=context_contract.request(),
            response=Response(),
            db=db,
            user=db.get(User, uid),
            clinic=db.get(Clinic, clinic_id),
            access_context={"has_access": True},
            device_label="workspace:doctor",
            workspace_session=True,
        )
        sessions.append((issued, uid, clinic_id))
    barrier = Barrier(6)

    def worker(case):
        issued, uid, clinic_id = case
        with SessionLocal() as connection:
            barrier.wait(timeout=10)
            result = rotate(connection, issued)
            for token, decoder in [
                ("access_token", decode_token),
                ("refresh_token", decode_refresh_token),
            ]:
                claims = decoder(result[token])
                assert claims["sub"] == str(uid)
                assert claims["current_clinic_id"] == clinic_id
            return uid, result["refresh_token"]

    with ThreadPoolExecutor(max_workers=6) as executor:
        results = list(executor.map(worker, sessions + sessions))
    assert len({token for _, token in results}) == 3
    for uid in (1, 2, 4):
        assert len({token for owner, token in results if owner == uid}) == 1
