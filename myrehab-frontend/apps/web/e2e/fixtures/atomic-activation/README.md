# Patient-bound atomic approval exchange

`v1/exchange.json` is one complete synthetic exchange captured from backend
`7a59d2b8ab4895237be5a1581493942088e9bfc3` on an isolated, migrated PostgreSQL
database. The real route uses `SqlPlanWriter` and `SqlActivationTransaction`.
The patient identity is declared before canonical plan construction and signing.
No provider calls, live patient data, or application overrides were used.

The capture contains the whole succeeded GET, submitted request, actual 201
activation receipt, whole approved GET, and actual 200 replay receipt. Import
`atomicExchange()` for independent copies; never transplant its readiness or
patient identity onto a different result. Legacy no-review records remain in
`../job-records/v1` as readable, unavailable-review inputs.

The preserved producer is `v1/producer.py`; its SHA-256 and the exact backend
owner hashes are in `exchange.json` provenance. To regenerate, place the producer
at `tests/independence/test_export_bound_atomic_activation.py` in that frozen
backend source and run its recorded pytest command against a disposable,
migrated PostgreSQL database with a private `/proof-logs` output mount. The
producer mutates only that synthetic database. It is not a live-site command.

The capture passed one isolated backend test with zero skips and zero provider
calls. This proves the synthetic fixture's owner path, not release qualification
or a deployed staging approval.
