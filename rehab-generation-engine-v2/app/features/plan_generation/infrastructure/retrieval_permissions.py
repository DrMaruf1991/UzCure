"""Server-owned plan context and measured source-use identity for retrieval.

Operation identities describe exactly which adapter contract a reviewer must
authorize. They are not grants or domain allowlists. Existing content is never
deleted or retrospectively assigned authority by this adapter.
"""

from dataclasses import dataclass
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from urllib.parse import urlsplit
import asyncio
import hashlib
import json
import re

from app.features.plan_generation.domain.source_permissions import (
    PermissionAction as Action, PermissionRequest, UsageContext,
)
from .source_permission_repo import PermissionAuthorityError, SourcePermissionRepository, SourceUseRefused
import logging

logger = logging.getLogger(__name__)

ACCESS = frozenset({Action.AUTOMATED_ACCESS, Action.COMMERCIAL_USE})
STORAGE = frozenset({Action.STORAGE, Action.COMMERCIAL_USE})
GROUNDING = frozenset({Action.AI_RAG, Action.COMMERCIAL_USE})


@dataclass(frozen=True)
class SourceIdentity:
    source_id: str
    dataset_id: str
    resource_id: str
    resource_version: str
    source_url: str

    def request(self, context, actions, *, content=None):
        return PermissionRequest(
            source_id=self.source_id, dataset_id=self.dataset_id,
            resource_id=self.resource_id, resource_version=self.resource_version,
            source_uri_sha256=hashlib.sha256(self.source_url.encode()).hexdigest(),
            content_sha256=hashlib.sha256(content).hexdigest() if content is not None else None,
            context=context,
            use_scope="case" if context.patient_id is None else "plan",
            actions=actions,
        )


PMC_SEARCH = SourceIdentity(
    "ncbi_pmc", "search-metadata", "esearch-pmc-open-access", "adapter/1",
    "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi",
)
PUBMED_SEARCH = SourceIdentity(
    "pubmed", "eutils-search", "search-citations-and-abstracts", "adapter/1",
    "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/",
)
PUBMED_CURRENT_TYPES = SourceIdentity(
    "pubmed", "eutils-publication-types", "current-publication-types", "adapter/1",
    "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi",
)
OPENFDA_LABEL_SEARCH = SourceIdentity(
    "openfda", "drug-label-search", "search-drug-labels", "adapter/1",
    "https://api.fda.gov/drug/label.json",
)

_NETWORK_USE = ContextVar("plan_source_network_use", default=None)


@contextmanager
def source_network_scope(authority, operation):
    token = _NETWORK_USE.set((require_source_use(authority), operation))
    try:
        yield
    finally:
        _NETWORK_USE.reset(token)


async def bounded_source_request(url, fetch):
    """Recheck each production retrieval HTTP attempt and bound its whole body.

    The explicit operation scope is installed by the worker composition. Other
    background consumers are not silently assigned a clinical principal here.
    """
    scope = _NETWORK_USE.get()
    if scope is None:
        raise PermissionAuthorityError("Explicit current source network authority required")
    authority, operation = scope
    endpoints = {
        PUBMED_SEARCH: frozenset("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/" + name + ".fcgi"
                                for name in ("esearch", "esummary", "efetch")),
        PUBMED_CURRENT_TYPES: frozenset({PUBMED_CURRENT_TYPES.source_url}),
        OPENFDA_LABEL_SEARCH: frozenset({OPENFDA_LABEL_SEARCH.source_url}),
    }
    parsed = urlsplit(str(url))
    endpoint = parsed._replace(query="", fragment="").geturl()
    if endpoint not in endpoints.get(operation, ()) or parsed.fragment:
        raise PermissionAuthorityError("Source operation endpoint differs")
    from app.core.db_thread import db_in_thread
    decision = await db_in_thread(lambda: authority.check(operation, ACCESS, stage="provider-http-access"))
    deadline = decision.recheck_at
    seconds = (deadline - datetime.now(timezone.utc)).total_seconds() if deadline else None
    if seconds is not None and seconds <= 0:
        raise PermissionAuthorityError("Source access window ended")
    try:
        response = await asyncio.wait_for(fetch(), seconds) if seconds is not None else await fetch()
    except TimeoutError as exc:
        if deadline is not None and datetime.now(timezone.utc) >= deadline:
            raise PermissionAuthorityError("Source access window ended") from exc
        raise
    # Revocation can precede the recorded expiry while a request is in flight.
    await db_in_thread(lambda: authority.check(operation, ACCESS, stage="provider-http-completed"))
    return response


@dataclass(frozen=True)
class PlanSourceUse:
    context: UsageContext
    session_factory: object
    worker_attempt: int | None = None

    def check(self, identity, actions, *, content=None, stage="read"):
        return self.check_with_receipt(identity, actions, content=content, stage=stage)[0]

    def check_with_receipt(self, identity, actions, *, content=None, stage="read"):
        return self.check_many([(identity, content)], actions, stage=stage)[0]

    def check_many(self, uses, actions, *, stage="read"):
        """(decision, receipt) for each (identity, content) in `uses`, in ONE transaction.

        S7: one session and one commit per record paced evidence retrieval
        (staging 2026-10-10: 139-355 committed transactions, 20-54 s per job).
        Every use is still evaluated against the current grants and recorded
        under its own operation key by the repository, exactly as one use
        alone; they commit together, and a refusal rolls the whole batch back
        (nothing of a refused batch is used).
        """
        requests = [identity.request(self.context, actions, content=content) for identity, content in uses]

        def operation_key_for(request, decision):
            # The operation key includes the effective authority and exact
            # request, so a newly reviewed revision is a distinct use event.
            serialized = request.model_dump(mode="json")
            serialized["actions"] = sorted(serialized["actions"])
            material = stage + "|" + json.dumps(serialized, sort_keys=True) + "|" + decision.fingerprint
            return "retrieval:" + hashlib.sha256(material.encode()).hexdigest()

        with self.session_factory() as db:
            try:
                recorded = SourcePermissionRepository(db).evaluate_and_record_plan_uses(
                    requests, operation_key_for=operation_key_for, worker_attempt=self.worker_attempt,
                )
                out = [
                    (decision, {
                        "operation_key": operation_key,
                        "request": request.model_dump(mode="json", exclude={"context"}),
                    })
                    for request, (decision, operation_key, _) in zip(requests, recorded)
                ]
                db.commit()
                return out
            except BaseException:
                db.rollback()
                raise

    def recheck_response(self, receipt, *, content_sha256):
        if not isinstance(receipt, dict) or not isinstance(receipt.get("request"), dict):
            raise PermissionAuthorityError("Recorded source response authority required")
        material = {**receipt["request"], "context": self.context.model_dump(mode="json")}
        request = PermissionRequest.model_validate_json(json.dumps(material))
        if request.actions != STORAGE or request.content_sha256 != content_sha256 or not content_sha256:
            raise PermissionAuthorityError("Exact measured source response required")
        with self.session_factory() as db:
            try:
                repo = SourcePermissionRepository(db)
                decision = repo.recheck_plan_receipt(
                    request, operation_key=receipt.get("operation_key"), worker_attempt=self.worker_attempt,
                )
                # Preserve the original response receipt, but record the exact
                # current authority used by this replay as a separate use.
                material = receipt["operation_key"] + "|" + decision.fingerprint
                repo.record_usage(
                    request, operation_key="retrieval-replay:" + hashlib.sha256(material.encode()).hexdigest(),
                    worker_attempt=self.worker_attempt,
                )
                db.commit()
                return decision
            except BaseException:
                db.rollback()
                raise

    def admit_evidence(self, records, *, actions=GROUNDING):
        """Indices of the records admitted for `actions`; the rest are EXCLUDED.

        ONE EXTERNAL RECORD NEVER STOPS A GENERATION (owner order 2026-10-10,
        staging job bbc6df55: one record refused at evidence_identity held the
        job four times, then delivered an empty draft). A record whose identity
        or lineage cannot be bound exactly is excluded, logged with its reason
        code, source and PMID only, and is never grounded, cached or cited.
        The source's grant decision and job authority (claim, context) are
        still checked for every admitted record and still raise.
        """
        admitted, uses = [], []
        for index, record in enumerate(records):
            try:
                identity, content = evidence_identity(record)
            except EvidenceRecordExcluded as excluded:
                diagnostic = excluded.permission_diagnostic
                logger.warning(
                    "evidence_record_excluded reason=%s source=%s pmid=%s",
                    ",".join(diagnostic.get("reasons") or ()) or "-",
                    diagnostic.get("source") or "-", excluded.pmid or "-",
                )
                continue
            uses.append((identity, content))
            admitted.append(index)
        if uses:
            # One retrieval batch, one permission transaction (S7).
            self.check_many(uses, actions, stage="evidence-use")
        return admitted

    def check_evidence(self, records, *, actions=GROUNDING):
        """The admitted records (see `admit_evidence`), in their given order."""
        records = list(records)
        return [records[index] for index in self.admit_evidence(records, actions=actions)]


def require_source_use(authority):
    if not isinstance(authority, PlanSourceUse):
        raise PermissionAuthorityError("Current server-owned source-use context is required")
    return authority


def require_background_source_authority():
    """Background source principals are not implemented by the plan-use adapter.

    Scheduler execution and an administrative API role are not access/storage
    grants. Fail before dispatch until a durable service-use principal, scope,
    receipt and revocation contract is implemented; never borrow a plan actor.
    """
    raise PermissionAuthorityError("SOURCE_PERMISSION_REQUIRED: background source authority unavailable")


def _well_formed_evidence_id(value: str) -> bool:
    """A PubMed id or a label evidence id (drug_label_source owns the label's identity, R1g)."""
    from .drug_label_source import parse_label_evidence_id

    return bool(re.fullmatch(r"[0-9]{1,12}", value)) or parse_label_evidence_id(value) is not None


class EvidenceRecordExcluded(PermissionAuthorityError):
    """One evidence record whose identity or lineage cannot be bound exactly.

    A per-RECORD defect, never a job authority failure: consumers exclude the
    record (PlanSourceUse.admit_evidence). The diagnostic carries a stable
    reason code and the source; `pmid` is kept only when it is a well-formed
    identifier, never record content.
    """

    def __init__(self, message, *, reason, source=None, pmid=""):
        super().__init__(message, reasons=(reason,), source=source)
        self.permission_diagnostic["refused_at"] = "retrieval_permissions.evidence_identity"
        pmid = str(pmid or "").strip()
        self.pmid = pmid if _well_formed_evidence_id(pmid) else ""


class EvidenceRecordsExcluded(SourceUseRefused):
    """Every record a question returned was excluded: that question's GAP.

    A SourceUseRefused so the one gap conversion (evidence_gaps.
    classify_source_failure) answers the question with an explicit gap while
    the other questions and the plan continue.
    """


def evidence_identity(record):
    """Bind a cached PubMed evidence payload without inventing publication history.

    The version names this measured representation, not a claimed publisher
    version. Metadata and passage travel together under the same digest.
    Every refusal is an EvidenceRecordExcluded carrying a stable reason code.
    """
    if not isinstance(record, dict):
        raise EvidenceRecordExcluded("Structured evidence lineage required", reason="evidence_not_structured")
    record = dict(record)
    pmid = str(record.get("pmid") or "").strip()
    from .drug_label_source import is_label_evidence_id, parse_label_evidence_id

    label = parse_label_evidence_id(pmid)
    source = "openfda" if is_label_evidence_id(pmid) else "pubmed"

    def refuse(message, reason):
        raise EvidenceRecordExcluded(message, reason=reason, source=source, pmid=pmid)

    if "passage" in record:
        if "abstract" in record and record["abstract"] != record["passage"]:
            refuse("Conflicting evidence content", "evidence_content_conflict")
        record["abstract"] = record["passage"]
    if label:
        from .drug_label_source import LABEL_SECTIONS
        if label[2] not in LABEL_SECTIONS:
            refuse("Unknown label section identity", "label_section_unknown")
        canonical = f"https://dailymed.nlm.nih.gov/dailymed/lookup.cfm?setid={label[0]}"
    else:
        canonical = f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
        if not pmid.isdecimal():
            refuse("Exact source record identity required", "evidence_identity_not_exact")
    if str(record.get("url") or "").strip() != canonical:
        refuse("Exact source URL required", "evidence_url_not_canonical")
    if not isinstance(record.get("abstract"), str) or not record["abstract"].strip():
        refuse("Measured source passage required", "evidence_passage_missing")
    # Stable source representation across raw cache, article and checkpoint.
    # Job-local query IDs, retraction observations and transport audit are not
    # source content. All rendered source text and evidence metadata are bound.
    payload = {k: str(record.get(k) or "") for k in ("pmid", "url", "title", "journal", "year", "abstract")}
    payload.update({k: bool(record.get(k, False)) for k in (
        "is_systematic_review", "is_rct", "is_meta_analysis", "is_guideline",
    )})
    payload["publication_types"] = list(record.get("publication_types") or ())
    content = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(content).hexdigest()
    if label:
        return SourceIdentity("openfda", "label-section", label[0] + "/" + label[2],
                              "v" + label[1] + ":json-sha256:" + digest, canonical), content
    return SourceIdentity("pubmed", "evidence-record", pmid, "json-sha256:" + digest, canonical), content


def exact_answer_identity(identity, records, audit):
    """Bind every source field the exact cache retains, including an empty answer.

    This is a separate stored representation from the smaller grounding
    projection. No projection grant silently licenses additional raw metadata.
    """
    from copy import deepcopy
    raw_audit = deepcopy(audit)
    for field in ("condition", "intervention", "full_query_string", "ncbi_query_translation", "ncbi_warnings"):
        raw_audit.pop(field, None)
    content = json.dumps({"articles": records, "audit": raw_audit}, ensure_ascii=False,
                         sort_keys=True, separators=(",", ":")).encode()
    digest = hashlib.sha256(content).hexdigest()
    return SourceIdentity("pubmed", "exact-answer-cache", identity[0],
                          "exact-pubmed-v1:json-sha256:" + digest, PUBMED_SEARCH.source_url), content


class PermissionedEvidenceRetriever:
    """Production use boundary covering source, memo and checkpoint answers.

    The inner retriever ranks evidence; this boundary never supplies missing
    authority or turns a permission denial into an empty literature result.
    """
    def __init__(self, inner, permission_use):
        self._inner, self.permission_use = inner, permission_use

    async def authorize_articles(self, articles, *, storage=False):
        """The admitted articles; an excluded one is never grounded or stored.

        A question that returned articles but had every one excluded raises
        EvidenceRecordsExcluded: the pipeline records that question's gap.
        """
        from app.core.db_thread import db_in_thread
        from .drug_label_source import is_label_evidence_id
        from .evidence_retriever import _articles_to_cache_results

        authority = require_source_use(self.permission_use)
        articles = list(articles)
        if not articles:
            return []
        # The cache mapper keeps exactly the rows with pmid, url and passage;
        # anything else is excluded here rather than silently dropped there.
        candidates = []
        for a in articles:
            if a.pmid and a.url and a.passage:
                candidates.append(a)
            else:
                logger.warning(
                    "evidence_record_excluded reason=evidence_passage_missing source=%s pmid=%s",
                    "openfda" if is_label_evidence_id(str(a.pmid or "")) else "pubmed",
                    a.pmid if _well_formed_evidence_id(str(a.pmid or "")) else "-",
                )
        rows = _articles_to_cache_results(candidates)
        actions = GROUNDING | STORAGE if storage else GROUNDING
        admitted_index = await db_in_thread(lambda: authority.admit_evidence(rows, actions=actions))
        admitted = [candidates[i] for i in admitted_index]
        if not admitted:
            raise EvidenceRecordsExcluded(
                "Every evidence record was excluded",
                reasons=("evidence_all_records_excluded",), source="pubmed/evidence-record",
            )
        return admitted

    async def retrieve(self, query):
        require_source_use(self.permission_use)
        articles = await self._inner.retrieve(query)
        return await self.authorize_articles(articles)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def worker_source_use(db, *, job_id, patient_id, clinic_id, worker_attempt, session_factory):
    """Read the actual plan revision; every use independently fences the claim."""
    from app.models.plan_generation_job import PlanGenerationJob
    revision = db.query(PlanGenerationJob.edit_count).filter(
        PlanGenerationJob.id == job_id, PlanGenerationJob.patient_id == patient_id,
        PlanGenerationJob.clinic_id == clinic_id,
    ).scalar()
    if type(revision) is not int or revision < 0:
        raise PermissionAuthorityError("Current generation revision required")
    return PlanSourceUse(
        UsageContext(clinic_id=clinic_id, patient_id=patient_id, job_id=job_id, plan_revision=revision),
        session_factory, worker_attempt,
    )
