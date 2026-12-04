"""One external evidence record never stops a rehab generation (owner order 2026-10-10).

Staging job bbc6df55 (build 18c27c3): evidence retrieval raised
PermissionAuthorityError at retrieval_permissions.evidence_identity with no
reason code, the worker held the job four times and delivered an empty draft.
A record whose identity/lineage cannot be bound is now EXCLUDED with a stable
reason code; a question whose every record is excluded is that question's gap;
job authority (claim, context, grant decision) still raises.
"""

import logging
from dataclasses import asdict, dataclass

import pytest

from app.features.plan_generation.application.ports import EvidenceArticle, EvidenceQuery
from app.features.plan_generation.domain.source_permissions import UsageContext
from app.features.plan_generation.infrastructure.retrieval_permissions import (
    EvidenceRecordExcluded, EvidenceRecordsExcluded, PermissionedEvidenceRetriever, PlanSourceUse,
    evidence_identity,
)
from app.features.plan_generation.infrastructure.source_permission_repo import PermissionAuthorityError

GOOD = {"pmid": "123", "url": "https://pubmed.ncbi.nlm.nih.gov/123/",
        "title": "Synthetic", "abstract": "Synthetic source passage."}
CONTEXT = UsageContext(clinic_id=1, patient_id=10, job_id="job-1", plan_revision=0)


@dataclass(frozen=True)
class RecordingUse(PlanSourceUse):
    """The real admit logic; the grant check is recorded instead of a DB.

    S7: admission checks the admitted records as ONE batch (`check_many`, one
    permission transaction per retrieval batch) instead of one `check` per record;
    this double records at that seam. The assertions are unchanged.
    """
    refuse_job: bool = False

    def check_many(self, uses, actions, *, stage="read"):
        if self.refuse_job:
            raise PermissionAuthorityError("Current worker claim required")
        self.session_factory.extend(identity.resource_id for identity, _ in uses)
        return [("allowed", {}) for _ in uses]


def use(**kw):
    return RecordingUse(CONTEXT, [], **kw)


RULES = [
    ("not_a_dict", "evidence_not_structured", None),
    ({**GOOD, "passage": "other text"}, "evidence_content_conflict", "pubmed"),
    ({**GOOD, "pmid": "PMC123"}, "evidence_identity_not_exact", "pubmed"),
    ({**GOOD, "url": "https://pubmed.ncbi.nlm.nih.gov/123"}, "evidence_url_not_canonical", "pubmed"),
    ({**GOOD, "abstract": ""}, "evidence_passage_missing", "pubmed"),
    ({**GOOD, "pmid": "fdalabel:abc-1:v2:not_a_section",
      "url": "https://dailymed.nlm.nih.gov/dailymed/lookup.cfm?setid=abc-1"}, "label_section_unknown", "openfda"),
]


@pytest.mark.parametrize("record,code,source", RULES)
def test_every_identity_rule_names_its_reason_code(record, code, source):
    with pytest.raises(EvidenceRecordExcluded) as raised:
        evidence_identity(record)
    diagnostic = raised.value.permission_diagnostic
    assert diagnostic["refused_at"] == "retrieval_permissions.evidence_identity"
    assert diagnostic["reasons"] == (code,)
    assert diagnostic["source"] == source


@pytest.mark.parametrize("record,code,source", RULES)
def test_a_failing_record_is_excluded_not_a_job_failure(record, code, source, caplog):
    authority = use()
    with caplog.at_level(logging.WARNING):
        admitted = authority.check_evidence([record, GOOD])
    assert admitted == [GOOD]
    assert authority.session_factory == ["123"], "an excluded record is never granted for use"
    message = " ".join(r.getMessage() for r in caplog.records)
    assert f"reason={code}" in message
    assert "Synthetic source passage" not in message and "other text" not in message


def test_job_authority_failures_still_raise():
    with pytest.raises(PermissionAuthorityError, match="worker claim"):
        use(refuse_job=True).check_evidence([GOOD])


def test_root_shape_a_pubmed_article_without_an_abstract_no_longer_stops_the_search():
    """PubMedService.search sets `abstract = abstracts.get(pmid, "")`; the raw
    after-source hook checked every returned article, so ONE abstract-less
    record (or an EFetch body missing abstracts) refused the whole search."""
    from app.services.rehab.pubmed_service import ArticleResult
    good = ArticleResult("123", "T", [], "J", "2020", "https://pubmed.ncbi.nlm.nih.gov/123/", abstract="Passage")
    bare = ArticleResult("456", "T", [], "J", "2020", "https://pubmed.ncbi.nlm.nih.gov/456/")
    authority = use()
    assert [r["pmid"] for r in authority.check_evidence([asdict(good), asdict(bare)])] == ["123"]


async def test_shared_search_hands_on_only_admitted_records():
    from app.features.plan_generation.infrastructure.evidence_retriever import PubMedEvidenceRetriever
    from app.services.rehab.pubmed_service import ArticleResult, SearchAuditRecord

    good = ArticleResult("123", "T", [], "J", "2020", "https://pubmed.ncbi.nlm.nih.gov/123/", abstract="Passage")
    bare = ArticleResult("456", "T", [], "J", "2020", "https://pubmed.ncbi.nlm.nih.gov/456/")

    class Service:
        db = None

        async def search(self, condition, intervention, **kw):
            return [good, bare], SearchAuditRecord(condition="", intervention="", full_query_string="")

    async def after_source(articles):
        return [articles[i] for i in use().admit_evidence([asdict(a) for a in articles])]

    retriever = PubMedEvidenceRetriever(after_source=after_source)
    articles, _audit, _shared = await retriever._shared_pubmed_search(Service(), "knee arthroplasty", "exercise")
    assert [a.pmid for a in articles] == ["123"]


def article(pmid, passage="Passage"):
    return EvidenceArticle(pmid, "T", "J", "2020", f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", passage=passage)


async def test_authorize_articles_returns_only_admitted():
    boundary = PermissionedEvidenceRetriever(None, use())
    admitted = await boundary.authorize_articles([article("123"), article("456", passage=""), article("PMC9")])
    assert [a.pmid for a in admitted] == ["123"]


async def test_a_question_whose_records_are_all_excluded_is_a_gap_and_the_pipeline_continues():
    from app.features.plan_generation.application.evidence_gaps import classify_source_failure
    from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointEvidenceRetriever

    class Inner(PermissionedEvidenceRetriever):
        async def retrieve(self, query):
            return [article("456", passage="")]

    class Checkpoint:
        def __init__(self):
            self.writes = {}

        async def read(self, key):
            return self.writes.get(key)

        async def write(self, key, entry):
            self.writes[key] = entry

    checkpoint = Checkpoint()
    retriever = CheckpointEvidenceRetriever(Inner(None, use()), checkpoint)
    query = EvidenceQuery("synthetic")
    with pytest.raises(EvidenceRecordsExcluded) as raised:
        await retriever.retrieve(query)
    failure = classify_source_failure(raised.value)
    assert failure is not None, "an all-excluded question must become a gap, not a job hold"
    assert "evidence_all_records_excluded" in failure["permission"]["reasons"]

    # The pipeline's gap conversion: the question answers [] and is persisted.
    from app.features.plan_generation.application.evidence_gaps import source_gap_row
    await retriever.record_gap(query, source_gap_row(query, failure, stage="question"))
    assert await retriever.retrieve(query) == []


async def test_only_admitted_records_are_checkpointed():
    from app.features.plan_generation.infrastructure.candidate_checkpoint import CheckpointEvidenceRetriever

    class Inner(PermissionedEvidenceRetriever):
        async def retrieve(self, query):
            return [article("123"), article("456", passage="")]

    class Checkpoint:
        entry = None

        async def read(self, key):
            return self.entry

        async def write(self, key, entry):
            Checkpoint.entry = entry

    found = await CheckpointEvidenceRetriever(Inner(None, use()), Checkpoint()).retrieve(EvidenceQuery("s"))
    assert [a.pmid for a in found] == ["123"]
    assert [row["pmid"] for row in Checkpoint.entry["articles"]] == ["123"]


def test_a_retrieval_batch_is_one_permission_transaction(monkeypatch):
    """S7 (staging 2026-10-10: 139-355 committed permission transactions, 20-54 s per job): the
    admitted records of one batch are evaluated and recorded in ONE session and ONE commit,
    each still under its own request (PG proof: tests/migrations/test_retrieval_permission_consumers_pg.py
    ::test_pg_a_batch_of_evidence_records_is_one_permission_transaction)."""
    from contextlib import contextmanager

    from app.features.plan_generation.infrastructure import retrieval_permissions as rp

    events: list[str] = []

    class _Session:
        def commit(self):
            events.append("commit")

        def rollback(self):
            events.append("rollback")

    @contextmanager
    def factory():
        events.append("session")
        yield _Session()

    class _Repo:
        def __init__(self, db):
            pass

        def evaluate_and_record_plan_uses(self, requests, *, operation_key_for, worker_attempt=None):
            events.append(f"batch:{len(requests)}")
            return [("allowed", operation_key_for(r, type("D", (), {"fingerprint": "f"})()), None) for r in requests]

    monkeypatch.setattr(rp, "SourcePermissionRepository", _Repo)
    records = [{**GOOD, "pmid": str(n), "url": f"https://pubmed.ncbi.nlm.nih.gov/{n}/"} for n in range(100, 140)]
    admitted = PlanSourceUse(CONTEXT, factory, 1).check_evidence(records)
    assert admitted == records
    assert events == ["session", "batch:40", "commit"], events
