"""An application SQL role cannot mint privileged settlement authority."""

# ruff: noqa: F401,F811
import json

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.features.plan_generation.infrastructure.historical_settlement import (
    is_historically_settled,
    receipt_proof,
)
from tests.features.plan_generation.api.test_historical_dispatch_settlement import (
    _disable_rate_limit,
    _pg_truncate_between_tests,
    _seed_fk_targets,
    assigned,
    checkpoint_for,
    clear_owned_receipts,
    client,
    db_session,
    pytestmark,
    settlement_authority,
    unresolved,
)
from tests.unit.test_candidate_durable_recovery import response


def test_restricted_api_sql_role_cannot_insert_exact_settlement_proof(client, db_session):
    job = unresolved(client, db_session)
    row, call = checkpoint_for(db_session, job, policy_mismatch=True)
    call.outcome = "completed"
    call.response_json = response().tool_input
    db_session.commit()
    proof = receipt_proof(db_session, row)
    role = "settlement_forgery_api"
    db_session.execute(text("CREATE ROLE " + role + " NOSUPERUSER NOBYPASSRLS"))
    db_session.execute(text("GRANT USAGE ON SCHEMA public TO " + role))
    db_session.execute(text("GRANT SELECT ON plan_generation_jobs TO " + role))
    db_session.execute(
        text("GRANT SELECT,INSERT,UPDATE,DELETE ON plan_generation_events TO " + role)
    )
    db_session.execute(text("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO " + role))
    db_session.execute(text("SELECT set_config('app.clinic_id','1',true)"))
    db_session.execute(text("SET LOCAL ROLE " + role))
    assert (
        db_session.execute(
            text("SELECT NOT(rolsuper OR rolbypassrls) FROM pg_roles WHERE rolname=current_user")
        ).scalar()
        is True
    )
    # Normal worker events must stay writable: the refusal must be event-specific.
    ordinary = db_session.execute(
        text(
            "INSERT INTO plan_generation_events(job_id,from_state,to_state,event_type,settlement_db_role,settlement_session_role) VALUES(:j,'failed','failed','fixture_ordinary_event','postgres','postgres') RETURNING id"
        ),
        {"j": job},
    ).scalar_one()
    assert db_session.execute(
        text(
            "SELECT settlement_db_role,settlement_session_role FROM plan_generation_events WHERE id=:id"
        ),
        {"id": ordinary},
    ).one() == (None, None)
    try:
        with db_session.begin_nested():
            db_session.execute(
                text(
                    "INSERT INTO plan_generation_events(job_id,from_state,to_state,event_type,meta) VALUES(:j,'failed','failed','historical_dispatch_settled',CAST(:m AS json))"
                ),
                {"j": job, "m": json.dumps({"operator": "claimed-operator", "proof": proof})},
            )
    except DBAPIError as exc:
        assert exc.orig.pgcode == "42501"
    else:
        db_session.execute(text("RESET ROLE"))
        assert not is_historically_settled(db_session, row), (
            "restricted SQL role minted an exact proof accepted as operator settlement"
        )
    db_session.rollback()


@pytest.mark.parametrize(
    "operation", ["promote_ordinary", "change_proof", "demote_settled", "delete_settled"]
)
def test_restricted_role_cannot_rewrite_settlement_authority(client, db_session, operation):
    from app.features.plan_generation.infrastructure.historical_settlement import inspect_or_settle

    job = unresolved(client, db_session)
    row, call = checkpoint_for(db_session, job, policy_mismatch=True)
    call.outcome = "completed"
    call.response_json = response().tool_input
    db_session.commit()
    args = {
        "job_id": job,
        "clinic_id": 1,
        "patient_id": 1,
        "doctor_id": 7,
        "operator": "qa-mutation-control",
    }
    dry = inspect_or_settle(db_session, **args)
    inspect_or_settle(db_session, **args, apply=True, expected_proof_hash=dry["review_hash"])
    db_session.commit()
    settled = db_session.execute(
        text(
            "SELECT id FROM plan_generation_events WHERE event_type='historical_dispatch_settled' AND job_id=:j"
        ),
        {"j": job},
    ).scalar_one()
    ordinary = db_session.execute(
        text(
            "INSERT INTO plan_generation_events(job_id,from_state,to_state,event_type) VALUES(:j,'failed','failed','ordinary_fixture') RETURNING id"
        ),
        {"j": job},
    ).scalar_one()
    role = "settlement_mutation_api"
    db_session.execute(text("CREATE ROLE " + role + " NOSUPERUSER NOBYPASSRLS"))
    db_session.execute(text("GRANT USAGE ON SCHEMA public TO " + role))
    db_session.execute(text("GRANT SELECT ON plan_generation_jobs TO " + role))
    db_session.execute(
        text("GRANT SELECT,INSERT,UPDATE,DELETE ON plan_generation_events TO " + role)
    )
    db_session.execute(text("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO " + role))
    db_session.execute(text("SELECT set_config('app.clinic_id','1',true)"))
    db_session.execute(text("SET LOCAL ROLE " + role))
    queries = {
        "promote_ordinary": "UPDATE plan_generation_events SET event_type='historical_dispatch_settled' WHERE id=:id",
        "change_proof": "UPDATE plan_generation_events SET meta='{}'::json,settlement_db_role='postgres' WHERE id=:id",
        "demote_settled": "UPDATE plan_generation_events SET event_type='ordinary_fixture',settlement_db_role=NULL WHERE id=:id",
        "delete_settled": "DELETE FROM plan_generation_events WHERE id=:id",
    }
    with pytest.raises(DBAPIError) as exc, db_session.begin_nested():
        db_session.execute(
            text(queries[operation]),
            {"id": ordinary if operation == "promote_ordinary" else settled},
        )
    assert exc.value.orig.pgcode == "42501"
    # Ordinary rows cannot carry a forged role marker, even when explicitly supplied.
    db_session.execute(
        text(
            "UPDATE plan_generation_events SET settlement_db_role='postgres',settlement_session_role='postgres' WHERE id=:id"
        ),
        {"id": ordinary},
    )
    assert db_session.execute(
        text(
            "SELECT settlement_db_role,settlement_session_role FROM plan_generation_events WHERE id=:id"
        ),
        {"id": ordinary},
    ).one() == (None, None)
    db_session.execute(text("RESET ROLE"))
    assert is_historically_settled(db_session, row)
    db_session.rollback()


@pytest.mark.parametrize("mutation", ["delete", "rewrite_proof", "demote"])
def test_privileged_set_role_is_database_attributed_and_settled_event_is_append_only(
    client, db_session, mutation
):
    from app.features.plan_generation.infrastructure.historical_settlement import inspect_or_settle

    job = unresolved(client, db_session)
    row, call = checkpoint_for(db_session, job, policy_mismatch=True)
    call.outcome = "completed"
    call.response_json = response().tool_input
    db_session.commit()
    role = "settlement_privileged_operator"
    db_session.execute(text("CREATE ROLE " + role + " NOSUPERUSER BYPASSRLS"))
    db_session.execute(text("GRANT USAGE ON SCHEMA public TO " + role))
    db_session.execute(
        text("GRANT SELECT,INSERT,UPDATE,DELETE ON ALL TABLES IN SCHEMA public TO " + role)
    )
    db_session.execute(text("GRANT USAGE,SELECT ON ALL SEQUENCES IN SCHEMA public TO " + role))
    session = db_session.execute(text("SELECT session_user")).scalar_one()
    db_session.execute(text("SET LOCAL ROLE " + role))
    proof = receipt_proof(db_session, row)
    event_id = db_session.execute(
        text(
            "INSERT INTO plan_generation_events(job_id,from_state,to_state,event_type,meta,settlement_db_role,settlement_session_role) VALUES(:j,'failed','failed','historical_dispatch_settled',CAST(:m AS json),'forged','forged') RETURNING id"
        ),
        {"j": job, "m": json.dumps({"operator": "free-text-not-authority", "proof": proof})},
    ).scalar_one()
    actual = db_session.execute(
        text(
            "SELECT settlement_db_role,settlement_session_role FROM plan_generation_events WHERE id=:id"
        ),
        {"id": event_id},
    ).one()
    assert actual == (role, session)
    assert is_historically_settled(db_session, row)
    mutation_sql = {
        "delete": "DELETE FROM plan_generation_events WHERE id=:id",
        "rewrite_proof": "UPDATE plan_generation_events SET meta='{}'::json WHERE id=:id",
        "demote": "UPDATE plan_generation_events SET event_type='ordinary_fixture' WHERE id=:id",
    }
    with pytest.raises(DBAPIError) as exc, db_session.begin_nested():
        db_session.execute(text(mutation_sql[mutation]), {"id": event_id})
    assert exc.value.orig.pgcode == "42501"
    db_session.rollback()


def test_unattested_pre_migration_event_is_not_implicitly_trusted(client, db_session):
    from tests.frozen_settlement_authority import (
        install_generation_settlement_authority,
        remove_generation_settlement_authority,
    )

    job = unresolved(client, db_session)
    row, call = checkpoint_for(db_session, job, policy_mismatch=True)
    call.outcome = "completed"
    call.response_json = response().tool_input
    db_session.commit()
    proof = receipt_proof(db_session, row)
    remove_generation_settlement_authority(db_session.connection())
    db_session.execute(
        text(
            "INSERT INTO plan_generation_events(job_id,from_state,to_state,event_type,meta) VALUES(:j,'failed','failed','historical_dispatch_settled',CAST(:m AS json))"
        ),
        {"j": job, "m": json.dumps({"operator": "unattested-historical", "proof": proof})},
    )
    install_generation_settlement_authority(db_session.connection())
    assert not is_historically_settled(db_session, row)
    db_session.rollback()
