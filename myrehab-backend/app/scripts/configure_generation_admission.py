"""Provision measured queue limits with DATABASE_URL's privileged operator role.

This command is never invoked by application startup or migrations. Operators
must derive the explicit numbers from capacity certification and set the same
expected limits in the API environment. Missing/mismatched values refuse new
work; accepted replay and recovery remain available.
"""

import argparse
import json

from app.db.generation_admission import configure_generation_admission


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--global-limit", type=int, required=True)
    parser.add_argument("--clinic-limit", type=int, required=True)
    args = parser.parse_args(argv)
    from app.db.database import engine

    with engine.begin() as connection:
        configure_generation_admission(connection,
            global_limit=args.global_limit, clinic_limit=args.clinic_limit)
    print(json.dumps({"configured": True, "global_limit": args.global_limit,
                      "clinic_limit": args.clinic_limit}))


if __name__ == "__main__":
    main()
