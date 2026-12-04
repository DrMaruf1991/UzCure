"""Privileged historical receipt settlement; dry-run unless --apply is supplied.

Does not authorize clinical replay or generation. No provider calls are made.
DATABASE_URL must use a PostgreSQL operator role with BYPASSRLS or superuser;
the website application role is intentionally refused.

--abandon-reason settles uncertain dispatches whose reserved calls ended without
an answer (cancelled, timed out, or never finalised and past their deadline) as
abandoned, possibly billed. Technical text only; it is kept on the event.
"""
import argparse
import json
from sqlalchemy import text


def require_operator(db):
    from app.features.plan_generation.infrastructure.historical_settlement import SettlementRefused
    if db.bind.dialect.name != "postgresql" or not db.execute(text(
        "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user"
    )).scalar():
        raise SettlementRefused("privileged_postgresql_operator_required")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("job-id", "operator"):
        parser.add_argument("--" + name, required=True)
    for name in ("clinic-id", "patient-id", "doctor-id"):
        parser.add_argument("--" + name, required=True, type=int)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--expected-proof-hash")
    parser.add_argument("--abandon-reason")
    args = parser.parse_args(argv)
    from app.db.database import SessionLocal
    from app.features.plan_generation.infrastructure.historical_settlement import inspect_or_settle
    with SessionLocal() as db:
        require_operator(db)
        result = inspect_or_settle(db, **vars(args))
        if args.apply:
            db.commit()
        else:
            db.rollback()
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
