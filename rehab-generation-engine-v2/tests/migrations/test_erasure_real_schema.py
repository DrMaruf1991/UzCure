"""Erasure and retention of generation records on the real migrated schema (DB-1, E4-3).

Everything here runs on a database built by ``alembic upgrade head`` -- the live
triggers (``trg_immutable_ledger``, the settlement authority), the live column
types (``doctor_signoffs.plan_id`` is the ledger UUID) and the v1145 tenant guard
-- because the ORM schema has none of them and passed while staging failed.

The erasure is driven through the API's own runtime principal (the v1145 guarded,
non-bypass role) with the request's clinic context, exactly as
``POST /api/gdpr/delete`` runs it. Synthetic data only; no network.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from tests.migrations.test_schema_drift_gate import _PG_TEST_URL, _throwaway_migrated_db

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not _PG_TEST_URL, reason="requires isolated test PostgreSQL"),
]

_API_PASSWORD = "erasure-gate-api-role"
# Clinical content seeded into every erasable place, so a survivor is visible.
_MARKER = "SYNTHETIC-CLINICAL-MARKER"


@pytest.fixture(scope="module")
def migrated():
    """(owner_url, api_url) of one throwaway database at alembic head."""
    with _throwaway_migrated_db() as (url, _tables):
        parsed = make_url(url)
        api_role = parsed.database + "_api"
        owner = create_engine(url, isolation_level="AUTOCOMMIT")
        with owner.connect() as c:
            c.execute(text(f'ALTER ROLE "{api_role}" LOGIN PASSWORD \'{_API_PASSWORD}\''))
            c.execute(text(f'GRANT USAGE ON SCHEMA public TO "{api_role}"'))
            c.execute(
                text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "{api_role}"')
            )
            c.execute(text(f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "{api_role}"'))
        owner.dispose()
        api_url = parsed.set(username=api_role, password=_API_PASSWORD).render_as_string(
            hide_password=False
        )
        yield url, api_url


def _one(conn, sql, **params):
    return conn.execute(text(sql), params).scalar_one()


def _seed_delivered_patient(owner_url: str) -> dict:
    """The rows one engine delivery leaves for one patient, plus their neighbours."""
    eng = create_engine(owner_url)
    tag = uuid.uuid4().hex[:10]
    now = datetime.now(timezone.utc)
    with eng.begin() as c:
        cid = _one(c, "INSERT INTO clinics (name, slug) VALUES ('Erasure', :s) RETURNING id", s="er_" + tag)
        doc = _one(
            c,
            "INSERT INTO users (role, is_active, hashed_password) VALUES ('doctor', true, 'x') RETURNING id",
        )
        uid = _one(
            c,
            "INSERT INTO users (role, is_active, hashed_password) VALUES ('patient', true, 'x') RETURNING id",
        )
        pid = _one(
            c,
            "INSERT INTO patients (clinic_id, user_id, enrollment_status) VALUES (:cl, :u, 'active') RETURNING id",
            cl=cid,
            u=uid,
        )
        plan = _one(
            c,
            "INSERT INTO rehab_plans (patient_id, clinic_id, diagnosis, diagnosis_hash, version_number) "
            "VALUES (:p, :cl, 'ciphertext', :h, 1) RETURNING id",
            p=pid,
            cl=cid,
            h="d" * 64,
        )
        c.execute(text("INSERT INTO plan_exercises (plan_id) VALUES (:pl)"), {"pl": plan})
        ledger = uuid.uuid4()
        c.execute(
            text(
                "INSERT INTO evidence_ledger (plan_id, patient_id, guideline_pack_ids, safety_rules_fired, "
                "drug_verification, exercise_ids_prescribed, is_fully_compliant, requires_doctor_review, "
                "plan_hash, ledger_signature, signing_key_version, delivery_decision, pubmed_queries, "
                "llm_provider, llm_model_version, doctor_review_reasons, unresolved_drugs) VALUES "
                "(:id, :p, ARRAY['PMID1'], ARRAY[:rule], CAST(:dv AS json), ARRAY['EX1'], false, true, "
                ":ph, :sig, 1, 'REVIEW_REQUIRED', CAST(:pq AS json), 'anthropic', 'm', ARRAY[:m], ARRAY[:m])"
            ),
            {
                "id": ledger,
                "p": pid,
                "rule": f"DRUG:{_MARKER}:Caution",
                "dv": json.dumps({"drug_interactions": [{"title": _MARKER}]}),
                "ph": "a" * 64,
                "sig": "b" * 64,
                "pq": json.dumps({"queries": [_MARKER]}),
                "m": _MARKER,
            },
        )
        c.execute(
            text(
                "INSERT INTO doctor_signoffs (plan_id, doctor_user_id, action, edit_rationale, "
                "override_justification, drug_alerts_reviewed, edits_made, plan_hash_at_signoff) "
                "VALUES (:l, :d, 'APPROVE', :m, :m, ARRAY[:m], CAST(:e AS json), :ph)"
            ),
            {"l": ledger, "d": doc, "m": _MARKER, "e": json.dumps({"note": _MARKER}), "ph": "a" * 64},
        )
        c.execute(
            text(
                "INSERT INTO plan_expiration (plan_id, patient_id, phase_duration_days, expires_at) "
                "VALUES (:l, :p, 14, :t)"
            ),
            {"l": ledger, "p": pid, "t": now + timedelta(days=14)},
        )
        c.execute(
            text(
                "INSERT INTO plan_item_evidence (plan_id, item_id, item_type, evidence_tier) "
                "VALUES (:l, :i, 'exercise', 1)"
            ),
            {"l": ledger, "i": uuid.uuid4()},
        )
        first = _one(
            c,
            "INSERT INTO plan_generation_episodes (patient_id, clinic_id, opened_by_user_id, episode_type, "
            "sequence, status, attempt_limit, refresh_reason) VALUES (:p, :cl, :d, 'initial', 1, 'superseded', 2, :m) "
            "RETURNING id",
            p=pid, cl=cid, d=doc, m=_MARKER,
        )
        episode = _one(
            c,
            "INSERT INTO plan_generation_episodes (patient_id, clinic_id, opened_by_user_id, episode_type, "
            "sequence, status, attempt_limit, supersedes_episode_id) VALUES (:p, :cl, :d, 'refreshed', 2, 'open', "
            "2, :f) RETURNING id",
            p=pid, cl=cid, d=doc, f=first,
        )
        job = str(uuid.uuid4())
        c.execute(
            text(
                "INSERT INTO plan_generation_jobs (id, doctor_id, clinic_id, patient_id, request_payload, "
                "request_hash, status, plan_id, approved_at, episode_id) VALUES (:j, :d, :c, :p, 'ciphertext', "
                ":h, 'approved', :pl, :t, :ep)"
            ),
            {"j": job, "d": doc, "c": cid, "p": pid, "h": "e" * 64, "pl": plan, "t": now, "ep": episode},
        )
        for i, stage in enumerate(("assess", "author", "verify")):
            c.execute(
                text(
                    "INSERT INTO plan_generation_calls (job_id, stage, call_index, outcome, request_json) "
                    "VALUES (:j, :s, :i, 'completed', 'ciphertext')"
                ),
                {"j": job, "s": stage, "i": i},
            )
        for ev in ("enqueued", "running", "succeeded", "approved"):
            c.execute(
                text(
                    "INSERT INTO plan_generation_events (job_id, from_state, to_state, event_type) "
                    "VALUES (:j, 'queued', 'running', :e)"
                ),
                {"j": job, "e": ev},
            )
        # A privileged operator settlement: the owner role here is the test
        # superuser, which the settlement authority accepts.
        c.execute(
            text(
                "INSERT INTO plan_generation_events (job_id, from_state, to_state, event_type, meta) "
                "VALUES (:j, 'failed', 'failed', 'historical_dispatch_settled', '{}')"
            ),
            {"j": job},
        )
        c.execute(
            text(
                "INSERT INTO plan_generation_media (id, job_id, clinic_id, doctor_id, patient_id, "
                "exercise_path, exercise_fingerprint, preview_revision, source_url, source_url_sha, "
                "preview_token, content_type, content_sha256, content_size, content_base64, expires_at) "
                "VALUES (:id, :j, :c, :d, :p, 'x', 'f', 1, 'ct', 's', 'ct', 'video/mp4', 'h', 1, 'ct', :t)"
            ),
            {"id": str(uuid.uuid4()), "j": job, "c": cid, "d": doc, "p": pid, "t": now + timedelta(days=1)},
        )
        c.execute(
            text(
                "INSERT INTO plan_generation_request_receipts (clinic_id, doctor_id, key_sha256, patient_id, "
                "client_request_hash, request_hash, job_id, created_at) VALUES (:c, :d, :k, :p, 'h', 'h', :j, :t)"
            ),
            {"c": cid, "d": doc, "k": tag.ljust(64, "0"), "p": pid, "j": job, "t": now},
        )
        c.execute(
            text(
                "INSERT INTO notifications (user_id, patient_id, notification_type, title, body) "
                "VALUES (:d, :p, 'plan_ready', 't', 'b')"
            ),
            {"d": doc, "p": pid},
        )
        c.execute(
            text(
                "INSERT INTO llm_usage_logs (provider, model, patient_id, clinic_id, job_id) "
                "VALUES ('anthropic', 'm', :p, :c, :j)"
            ),
            {"p": pid, "c": cid, "j": job},
        )
        team = _one(
            c,
            "INSERT INTO mdt_teams (clinic_id, patient_id, lead_doctor_id) VALUES (:cl, :p, :d) RETURNING id",
            cl=cid,
            p=pid,
            d=doc,
        )
        meeting = _one(
            c,
            "INSERT INTO mdt_meetings (team_id, meeting_date, created_by) VALUES (:t, :n, :d) RETURNING id",
            t=team,
            n=now,
            d=doc,
        )
        c.execute(
            text(
                "INSERT INTO mdt_notes (team_id, meeting_id, author_id, content) VALUES (:t, :m, :d, :x)"
            ),
            {"t": team, "m": meeting, "d": doc, "x": _MARKER},
        )
        # A reviewed education card (v1192): the review row references the job and
        # the plan without ON DELETE CASCADE, so it must go before either does.
        card = _one(
            c,
            "INSERT INTO patient_education_cards (patient_id, theme_type, title_en, content_en) "
            "VALUES (:p, 'condition_explainer', :x, :x) RETURNING id",
            p=pid, x=_MARKER,
        )
        c.execute(
            text(
                "INSERT INTO patient_education_reviews (card_id, patient_id, clinic_id, plan_id, job_id, "
                "job_edit_count, plan_revision, content_hash, evidence_hash, evidence_ids, "
                "reviewer_user_id, valid_until) VALUES (:card, :p, :cl, :pl, :j, 0, :r, :h, :h, '[]', :d, :t)"
            ),
            {"card": card, "p": pid, "cl": cid, "pl": plan, "j": job, "r": "f" * 64, "h": "f" * 64,
             "d": doc, "t": now + timedelta(days=30)},
        )
    eng.dispose()
    return {"clinic": cid, "user": uid, "patient": pid, "ledger": ledger, "job": job, "team": team}


def _api_session_factory(api_url: str):
    from app.db.rls_session import install_rls_session_listener

    factory = sessionmaker(bind=create_engine(api_url), expire_on_commit=False)
    install_rls_session_listener(factory)
    return factory


def _erase(migrated, monkeypatch, seed):
    """POST /api/gdpr/delete's function, as the API role inside the patient's clinic."""
    from app.api.endpoints import gdpr
    from app.db import database, rls_session
    from app.models.user import User

    owner_url, api_url = migrated
    monkeypatch.setenv("API_DATABASE_CONTEXT_GUARD", "true")
    factory = _api_session_factory(api_url)
    # The permission-history lifecycle uses the separate maintenance engine.
    # Bind BOTH pools to this throwaway migrated database: leaving the global
    # engine unchanged sends this step to a different database/patient identity.
    #
    # The swap is scoped to this call and undone in `finally` (RC-026). Left to
    # monkeypatch, the global engine still pointed at the throwaway database
    # when the autouse `_pg_truncate_between_tests` teardown ran (it runs
    # before monkeypatch's own undo), and its destructive-target guard
    # correctly refused that unmarked database: two teardown errors per run.
    owner_engine = create_engine(owner_url)
    previous_engine, previous_factory = database.engine, database.SessionLocal
    database.engine = owner_engine
    # The usage erasure opens its own system session from database.SessionLocal.
    database.SessionLocal = factory
    try:
        tokens = (
            rls_session.set_current_clinic(seed["clinic"]),
            rls_session.set_current_user(seed["user"]),
            rls_session.set_web_scope(True),
        )
        db = factory()
        try:
            user = db.query(User).filter(User.id == seed["user"]).one()
            return gdpr.request_data_deletion(db=db, current_user=user, clinic_id=seed["clinic"])
        finally:
            db.close()
            rls_session.reset_web_scope(tokens[2])
            rls_session.reset_current_user(tokens[1])
            rls_session.reset_current_clinic(tokens[0])
    finally:
        database.engine, database.SessionLocal = previous_engine, previous_factory
        factory.kw["bind"].dispose()
        owner_engine.dispose()


def _survivors(owner_url: str, seed: dict) -> dict:
    eng = create_engine(owner_url)
    p, j, t = seed["patient"], seed["job"], seed["team"]
    queries = {
        "rehab_plans": ("SELECT count(*) FROM rehab_plans WHERE patient_id=:p", {"p": p}),
        "plan_expiration": ("SELECT count(*) FROM plan_expiration WHERE patient_id=:p", {"p": p}),
        "plan_item_evidence": (
            "SELECT count(*) FROM plan_item_evidence WHERE plan_id=:l",
            {"l": seed["ledger"]},
        ),
        "plan_generation_jobs": ("SELECT count(*) FROM plan_generation_jobs WHERE id=:j", {"j": j}),
        "plan_generation_calls": ("SELECT count(*) FROM plan_generation_calls WHERE job_id=:j", {"j": j}),
        "plan_generation_events": ("SELECT count(*) FROM plan_generation_events WHERE job_id=:j", {"j": j}),
        "plan_generation_media": ("SELECT count(*) FROM plan_generation_media WHERE job_id=:j", {"j": j}),
        "plan_generation_request_receipts": (
            "SELECT count(*) FROM plan_generation_request_receipts WHERE job_id=:j",
            {"j": j},
        ),
        "notifications": ("SELECT count(*) FROM notifications WHERE patient_id=:p", {"p": p}),
        "llm_usage_logs": ("SELECT count(*) FROM llm_usage_logs WHERE patient_id=:p", {"p": p}),
        "plan_generation_episodes": (
            "SELECT count(*) FROM plan_generation_episodes WHERE patient_id=:p",
            {"p": p},
        ),
        "mdt_meetings": ("SELECT count(*) FROM mdt_meetings WHERE team_id=:t", {"t": t}),
        "mdt_notes": ("SELECT count(*) FROM mdt_notes WHERE team_id=:t", {"t": t}),
        "patient_education_reviews": (
            "SELECT count(*) FROM patient_education_reviews WHERE patient_id=:p",
            {"p": p},
        ),
    }
    with eng.connect() as c:
        out = {name: c.execute(text(sql), params).scalar_one() for name, (sql, params) in queries.items()}
    eng.dispose()
    return out


def test_erasure_of_a_delivered_patient_leaves_no_generation_record_and_says_so(migrated, monkeypatch):
    owner_url, _ = migrated
    seed = _seed_delivered_patient(owner_url)

    answer = _erase(migrated, monkeypatch, seed)

    assert answer["incomplete_steps"] == [], answer
    assert answer["status"] == "completed", answer
    survivors = {k: v for k, v in _survivors(owner_url, seed).items() if v}
    assert survivors == {}, f"rows the erasure left behind: {survivors}"


def test_the_ledger_and_sign_off_keep_their_integrity_facts_and_lose_the_clinical_content(
    migrated, monkeypatch
):
    owner_url, _ = migrated
    seed = _seed_delivered_patient(owner_url)
    _erase(migrated, monkeypatch, seed)

    eng = create_engine(owner_url)
    with eng.connect() as c:
        row = c.execute(
            text("SELECT to_jsonb(l) FROM evidence_ledger l WHERE plan_id=:l"), {"l": seed["ledger"]}
        ).scalar_one()
        signoff = c.execute(
            text("SELECT to_jsonb(s) FROM doctor_signoffs s WHERE plan_id=:l"), {"l": seed["ledger"]}
        ).scalar_one()
    eng.dispose()
    # The audit facts survive and still verify: hash, signature, key version, model.
    assert row["plan_hash"] == "a" * 64 and row["ledger_signature"] == "b" * 64
    assert row["signing_key_version"] == 1 and row["llm_model_version"] == "m"
    assert row["erased_at"] is not None
    # Nothing clinical survives anywhere in either row.
    assert _MARKER not in json.dumps(row), row
    assert _MARKER not in json.dumps(signoff), signoff
    assert signoff["action"] == "APPROVE" and signoff["plan_hash_at_signoff"] == "a" * 64


def test_the_ledger_stays_immutable_outside_the_erasure_shape(migrated):
    owner_url, _ = migrated
    seed = _seed_delivered_patient(owner_url)
    eng = create_engine(owner_url)
    for sql in (
        "UPDATE evidence_ledger SET plan_hash = repeat('f', 64) WHERE plan_id=:l",
        # Erasing while forging an integrity column at the same time.
        "UPDATE evidence_ledger SET erased_at = now(), safety_rules_fired = '{}', "
        "ledger_signature = repeat('f', 64) WHERE plan_id=:l",
        # Writing clinical content under the erasure marker.
        "UPDATE evidence_ledger SET erased_at = now(), safety_rules_fired = ARRAY['new'] WHERE plan_id=:l",
        "DELETE FROM evidence_ledger WHERE plan_id=:l",
    ):
        with pytest.raises(DBAPIError, match="IMMUTABLE"):
            with eng.begin() as c:
                c.execute(text(sql), {"l": seed["ledger"]})
    eng.dispose()


def test_retention_takes_the_jobs_calls_and_events_with_it(migrated, monkeypatch):
    """Retention deleted job rows only; the prompts and responses stayed (DB-1)."""
    from app.services.plan_job_retention import cleanup_plan_generation_jobs

    owner_url, api_url = migrated
    seed = _seed_delivered_patient(owner_url)
    old = datetime.now(timezone.utc) - timedelta(days=400)
    eng = create_engine(owner_url)
    with eng.begin() as c:
        c.execute(text("DELETE FROM plan_generation_media WHERE job_id=:j"), {"j": seed["job"]})
        c.execute(
            text("UPDATE plan_generation_jobs SET approved_at=:t, created_at=:t WHERE id=:j"),
            {"t": old, "j": seed["job"]},
        )
    eng.dispose()
    monkeypatch.setenv("API_DATABASE_CONTEXT_GUARD", "true")
    factory = _api_session_factory(api_url)
    db = factory()
    try:
        summary = cleanup_plan_generation_jobs(db, terminal_days=30, abandoned_draft_days=60)
    finally:
        db.close()
        factory.kw["bind"].dispose()
    assert summary["deleted_total"] >= 1
    left = _survivors(owner_url, seed)
    assert left["plan_generation_jobs"] == 0
    assert left["plan_generation_calls"] == 0, "the job's prompts and responses outlived it"
    assert left["plan_generation_events"] == 0


def test_generation_records_reference_their_job_and_patient(migrated):
    """The schema itself states the linkage, so no deletion path can orphan them.

    REWRITTEN (S6): this asserted plan_generation_calls -> plan_generation_jobs ON DELETE CASCADE,
    which deleted the paid-call accounting with every patient (staging 2026-10-11: 14 of 1,673
    call rows left, staging-probes/S6/before.txt). Since v1220 the reference is NO ACTION and the
    job's BEFORE DELETE trigger detaches its calls (payload erased, job_id pseudonymised;
    tests/migrations/test_v1220_accounting_survives_job_deletion.py); a call can still not
    reference a job that does not exist."""
    owner_url, _ = migrated
    eng = create_engine(owner_url)
    with eng.connect() as c:
        rules = dict(
            c.execute(
                text(
                    "SELECT conrelid::regclass::text || '->' || confrelid::regclass::text, confdeltype "
                    "FROM pg_constraint WHERE contype='f' AND confrelid IN "
                    "('plan_generation_jobs'::regclass, 'patients'::regclass) AND conrelid IN "
                    "('plan_generation_jobs'::regclass, 'plan_generation_calls'::regclass, "
                    "'plan_generation_events'::regclass)"
                )
            ).all()
        )
    assert rules.get("plan_generation_jobs->patients") == "c", rules
    assert rules.get("plan_generation_calls->plan_generation_jobs") == "a", rules
    assert rules.get("plan_generation_events->plan_generation_jobs") == "c", rules
    # An evaluation run reserves calls under eval:<run_id> with no job row, by design.
    with eng.begin() as c:
        c.execute(
            text(
                "INSERT INTO plan_generation_calls (job_id, stage, call_index) VALUES ('eval:run-1', 'author', 0)"
            )
        )
    # A call for a job that does not exist is refused instead of stored forever.
    with pytest.raises(DBAPIError):
        with eng.begin() as c:
            c.execute(
                text(
                    "INSERT INTO plan_generation_calls (job_id, stage, call_index) VALUES ('no-such-job', 'author', 0)"
                )
            )
    eng.dispose()
