"""Actual restricted PostgreSQL role through the worker retrieval adapter."""

from contextlib import contextmanager
import hashlib
import pytest
from sqlalchemy import text

from app.features.plan_generation.domain.source_permissions import UsageContext, GrantScope
from app.features.plan_generation.infrastructure.retrieval_permissions import PlanSourceUse, SourceIdentity, STORAGE
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError
from tests.migrations.test_v1197_source_permissions import pg as _pg, identity, proposal
from tests.fixture_schema import create_tables

pg = _pg
SOURCE = SourceIdentity("synthetic", "reviewed-response", "record", "v1", "https://fixture.invalid/source")
BODY = b"Synthetic reviewed source response"
CONTEXT = UsageContext(clinic_id=1, patient_id=10, job_id="job-1", plan_revision=0)


def adapter(pg, *, context=CONTEXT, attempt=None):
    @contextmanager
    def factory():
        with pg[3]() as (db, _):
            yield db
    return PlanSourceUse(context, factory, attempt)


def review(pg, source=SOURCE, body=BODY):
    grants = []
    request = source.request(CONTEXT, STORAGE, content=body)
    with identity(1), pg[3]() as (_, repo):
        for layer in ("source", "resource"):
            scope = GrantScope(source_id=source.source_id, dataset_id=source.dataset_id,
                               context=UsageContext(clinic_id=1),
                               **({k: getattr(request, k) for k in (
                                   "resource_id", "resource_version", "source_uri_sha256", "content_sha256",
                               )} if layer == "resource" else {}))
            resource = repo.create_resource(scope.model_copy(update={"context": UsageContext()}), public=True)
            grants.append(repo.issue(resource.id, proposal(layer, 1).model_copy(update={"scope": scope})))
    return grants


def test_pg_actual_retrieval_receipt_replay_and_revocation(pg):
    grants = review(pg)
    with identity(2):
        authority = adapter(pg)
        _, receipt = authority.check_with_receipt(SOURCE, STORAGE, content=BODY)
        assert authority.recheck_response(receipt, content_sha256=hashlib.sha256(BODY).hexdigest()).state == "allowed"
    with identity(1), pg[3]() as (_, repo):
        repo.revoke(grants[-1].grant_id, expected_revision=1, reason_reference="synthetic withdrawal")
    with identity(2):
        with pytest.raises(PermissionAuthorityError, match="revoked"):
            adapter(pg).recheck_response(receipt, content_sha256=hashlib.sha256(BODY).hexdigest())


@pytest.mark.parametrize("failure", ["missing_actor", "wrong_clinic", "wrong_patient", "stale_revision", "erased"])
def test_pg_actual_retrieval_never_inherits_wrong_or_erased_context(pg, failure):
    review(pg)
    context = CONTEXT
    actor, clinic = 2, 1
    if failure == "missing_actor":
        actor = None
    elif failure == "wrong_clinic":
        actor, clinic = 4, 2
        context = UsageContext(clinic_id=2, patient_id=20, job_id="job-2", plan_revision=0)
    elif failure == "wrong_patient":
        context = CONTEXT.model_copy(update={"patient_id":20})
    elif failure == "stale_revision":
        context = CONTEXT.model_copy(update={"plan_revision":1})
    else:
        with pg[3](runtime=False) as (db, _):
            db.execute(text("UPDATE patients SET source_permission_erased_at=now() WHERE id=10"))
    with identity(actor, clinic), pytest.raises(PermissionAuthorityError):
        adapter(pg, context=context).check(SOURCE, STORAGE, content=BODY)


def test_pg_retrieval_worker_must_keep_the_actual_attempt(pg):
    from app.features.plan_generation.jobs.identity import get_worker_id
    review(pg)
    with pg[3](runtime=False) as (db, _):
        db.execute(text("UPDATE plan_generation_jobs SET status='running', worker_id=:worker, "
                        "heartbeat_at=now(),attempt_count=1 WHERE id='job-1'"), {"worker":get_worker_id()})
    with identity(None):
        assert adapter(pg, attempt=1).check(SOURCE, STORAGE, content=BODY).state == "allowed"
    with pg[3](runtime=False) as (db, _):
        db.execute(text("UPDATE plan_generation_jobs SET attempt_count=2 WHERE id='job-1'"))
    with identity(None), pytest.raises(PermissionAuthorityError, match="worker claim"):
        adapter(pg, attempt=1).check(SOURCE, STORAGE, content=BODY)


def test_pg_live_worker_cache_read_then_revoked_warm_cache_is_blocked(pg):
    from app.models.evidence_cache import EvidenceCache
    from app.services import cached_evidence_store as cache
    from app.features.plan_generation.infrastructure.retrieval_permissions import evidence_identity
    from app.features.plan_generation.jobs.identity import get_worker_id
    record = {"pmid": "123", "url": "https://pubmed.ncbi.nlm.nih.gov/123/",
              "title": "Synthetic source", "abstract": "Synthetic source passage."}
    source, content = evidence_identity(record)
    grants = review(pg, source, content)
    with pg[3](runtime=False) as (db, _):
        create_tables(db.connection(), EvidenceCache)
        db.execute(text(f"GRANT SELECT ON evidence_cache TO {pg[2]}"))
        cache.store_evidence_rows(db, "synthetic", "task", [record])
        db.execute(text("UPDATE plan_generation_jobs SET status='running', worker_id=:worker, "
                        "heartbeat_at=now(),attempt_count=1 WHERE id='job-1'"), {"worker": get_worker_id()})
    with cache._l1_lock:
        cache._l1_cache.clear()
    try:
        with identity(None), pg[3]() as (db, _):
            assert cache.get_cached_evidence(db, "synthetic", "task", permission_use=adapter(pg, attempt=1))["results"] == [record]
        with identity(1), pg[3]() as (_, repo):
            repo.revoke(grants[-1].grant_id, expected_revision=1, reason_reference="synthetic withdrawal")
        with identity(None), pg[3]() as (db, _), pytest.raises(PermissionAuthorityError, match="revoked"):
            cache.get_cached_evidence(db, "synthetic", "task", permission_use=adapter(pg, attempt=1))
    finally:
        with cache._l1_lock:
            cache._l1_cache.clear()


def test_pg_a_batch_of_evidence_records_is_one_permission_transaction(pg):
    """S7 (staging 2026-10-10, staging-probes/S7/before.txt): job 100cedf4 wrote 222 usage rows in
    222 committed transactions over 35.4 s of a 35.8 s retrieve_evidence stage (139-355 rows,
    20-54 s per job): each admitted record opened a session, took the patient, dataset and job
    locks twice, wrote one row and committed. One retrieval batch is one transaction: every
    record still gets its own decision and its own usage row, and they commit together."""
    import time

    from app.features.plan_generation.infrastructure.retrieval_permissions import evidence_identity
    from app.features.plan_generation.jobs.identity import get_worker_id

    records = [{"pmid": str(9000 + i), "url": f"https://pubmed.ncbi.nlm.nih.gov/{9000 + i}/",
                "title": "Synthetic", "abstract": f"Synthetic source passage {i}."} for i in range(24)]
    for record in records:  # resource grants name one exact record each
        review(pg, *evidence_identity(record))
    with pg[3](runtime=False) as (db, _):
        db.execute(text("UPDATE plan_generation_jobs SET status='running', worker_id=:worker, "
                        "heartbeat_at=now(),attempt_count=1 WHERE id='job-1'"), {"worker": get_worker_id()})
    started = time.monotonic()
    with identity(None):
        admitted = adapter(pg, attempt=1).check_evidence(records)
    elapsed = time.monotonic() - started
    assert admitted == records
    with pg[3](runtime=False) as (db, _):
        rows, transactions = db.execute(text(
            "SELECT count(*), count(DISTINCT xmin::text) FROM source_permission_usage WHERE job_id='job-1'"
        )).one()
    print(f"S7 batch: {rows} usage rows, {transactions} write transactions, {elapsed:.3f}s")
    assert rows == len(records), "every admitted record keeps its own usage row"
    assert transactions == 1, f"{transactions} committed transactions for one retrieval batch"
