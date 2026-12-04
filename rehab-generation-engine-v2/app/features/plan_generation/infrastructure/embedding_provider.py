"""Embedding providers for registry retrieval.

* `OpenAIEmbeddingProvider` — the paid adapter. Admitted exactly as the
  generation provider is (llm_factory): the `openai` row of
  `llm_provider_configs` when the table has rows (enabled, tier-admitted),
  OPENAI_API_KEY only on an empty table; the same per-credential client; the
  same REAL_API_GATE. The model is the setting PLAN_GENERATION_EMBEDDING_MODEL,
  whose default is the measured model (MEASURED_EMBEDDING_USD_PER_MTOK).
* `RecordingEmbeddingProvider` — the write-ahead ledger leaf. Every physical
  request is reserved in `retrieval_embedding_calls` before it leaves the
  process and finalised with tokens, cost, latency and the provider's request
  id. No ledger context, no dispatch (call_ledger.embedding_ledger).
* `FixtureEmbeddingProvider` — deterministic vectors from text for tests and
  local development. NOT semantic: it hashes words and character trigrams, so
  recall measured with it measures plumbing only. It refuses to construct
  outside development/test, mirroring LLM_FIXTURE_MODE.

None of these ever receives the registry at retrieval time: a retrieval embeds
only its need queries; registry rows are embedded by the offline refresh.
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
import uuid
from dataclasses import dataclass
from contextvars import ContextVar
from decimal import ROUND_CEILING, Decimal
from datetime import datetime, timezone
from typing import Any

from app.features.plan_generation.application import call_ledger
from app.features.plan_generation.application.ports import EMBEDDING_PURPOSES, QUERY_EMBEDDING_PURPOSE
from app.features.plan_generation.application.registry_targeting import identity_words
from app.features.plan_generation.domain.errors import LLMUpstreamError

logger = logging.getLogger(__name__)
_ENGINEERING_RESERVATION = ContextVar("engineering_embedding_reservation", default=None)



#: Measured list prices, USD per million input tokens. One entry per model this
#: engine has actually run and reconciled: text-embedding-3-small embedded the
#: 2,461 registry search documents on 2026-10-05 for a ledgered $0.0095; those
#: documents are 475,187 cl100k tokens, and 475,187 x $0.02 / 1M = $0.0095.
#: A model not listed here is never priced by guess (its cost stays unknown).
MEASURED_EMBEDDING_USD_PER_MTOK: dict[str, float] = {"text-embedding-3-small": 0.02}


def embedding_usd_per_mtok(model: str, configured: float | None) -> float | None:
    """The price a request is recorded at: the operator's setting, else the measured price."""
    if configured is not None:
        return float(configured)
    return MEASURED_EMBEDDING_USD_PER_MTOK.get((model or "").strip())


class EmbeddingUnavailableError(LLMUpstreamError):
    """No admissible embedding provider is configured; nothing was dispatched."""

    code = "EMBEDDING_UNAVAILABLE"
    physical_call = False


class UnledgeredEmbeddingError(LLMUpstreamError):
    """An embedding request with no ledger context or over its cap; not dispatched."""

    code = "UNLEDGERED_EMBEDDING"
    physical_call = False


class EmbeddingRequestError(LLMUpstreamError):
    """The provider refused or failed an embedding request."""

    code = "EMBEDDING_REQUEST_FAILED"


@dataclass(frozen=True)
class EmbeddingBatch:
    """What one physical request returned, before accounting."""

    vectors: list[list[float]]
    model: str
    input_tokens: int | None
    request_id: str | None


# ── Fixture (development/test only) ────────────────────────────────────────


class FixtureEmbeddingProvider:
    """Deterministic, offline, non-semantic vectors. Development/test only."""

    def __init__(self, *, dims: int = 256) -> None:
        from app.core.deployment_class import deployment_class, real_deployment

        if real_deployment():
            raise EmbeddingUnavailableError(
                "The fixture embedding provider is local/test only; "
                f"DEPLOYMENT_CLASS={deployment_class() or 'undeclared'!r} refuses it."
            )
        if dims < 8:
            raise ValueError("dims must be at least 8")
        self.dims = dims
        self.model = f"local-fixture-hash-v1-{dims}"

    def vector(self, text: str) -> list[float]:
        values = [0.0] * self.dims
        words = identity_words(text)
        features = list(words)
        for word in words:
            padded = f"#{word}#"
            features.extend(padded[i : i + 3] for i in range(len(padded) - 2))
        for feature in features:
            digest = hashlib.sha256(feature.encode("utf-8")).digest()
            slot = int.from_bytes(digest[:4], "big") % self.dims
            values[slot] += 1.0 if digest[4] & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in values))
        return [v / norm for v in values] if norm else values

    async def embed_batch(self, texts: list[str]) -> EmbeddingBatch:
        return EmbeddingBatch(
            vectors=[self.vector(t) for t in texts], model=self.model, input_tokens=0, request_id=None
        )


# ── OpenAI adapter ─────────────────────────────────────────────────────────


class OpenAIEmbeddingProvider:
    """One embeddings request per call; retries are the caller's decision."""

    def __init__(self, *, model: str, client: Any) -> None:
        if not model:
            raise EmbeddingUnavailableError("PLAN_GENERATION_EMBEDDING_MODEL is not set.")
        if client is None:
            raise EmbeddingUnavailableError("No OpenAI credential is configured for embeddings.")
        self.model = model
        self._client = client

    async def embed_batch(self, texts: list[str]) -> EmbeddingBatch:
        from app.features.plan_generation.infrastructure import real_api_gate

        real_api_gate.check("openai", "embedding")
        from . import engineering_spend_budget as engineering
        if engineering.configured() and _ENGINEERING_RESERVATION.get() is None:
            raise engineering.EngineeringSpendRefused("Engineering embedding has no shared spend reservation")
        try:
            response = await self._client.embeddings.create(
                model=self.model, input=list(texts), encoding_format="float"
            )
        except Exception as exc:  # noqa: BLE001 - typed for the ledger, re-raised
            raise EmbeddingRequestError(f"embedding request failed: {type(exc).__name__}") from exc
        data = sorted(getattr(response, "data", None) or [], key=lambda item: item.index)
        vectors = [list(map(float, item.embedding)) for item in data]
        if len(vectors) != len(texts):
            raise EmbeddingRequestError(
                f"embedding response carried {len(vectors)} vectors for {len(texts)} inputs"
            )
        # A3 (2026-10-13): count alone admitted a duplicate index, another model's answer, and zero, NaN or
        # mixed-dimension vectors, which then ranked the registry. Accept only the exact answer asked for.
        if [item.index for item in data] != list(range(len(texts))):
            raise EmbeddingRequestError("embedding response does not answer each input exactly once")
        answered = str(getattr(response, "model", None) or self.model)
        if answered != self.model:
            raise EmbeddingRequestError(f"embedding response came from {answered!r}, not {self.model!r}")
        dims = {len(v) for v in vectors}
        if len(dims) > 1 or 0 in dims:
            raise EmbeddingRequestError(f"embedding response vectors have dimensions {sorted(dims)}")
        if any(not all(math.isfinite(x) for x in v) or not any(v) for v in vectors):
            raise EmbeddingRequestError("embedding response carried a zero or non-finite vector")
        usage = getattr(response, "usage", None)
        tokens = getattr(usage, "prompt_tokens", None) if usage is not None else None
        return EmbeddingBatch(
            vectors=vectors,
            model=answered,
            input_tokens=int(tokens) if tokens is not None else None,
            request_id=getattr(response, "_request_id", None),
        )


# ── Write-ahead ledger leaf ────────────────────────────────────────────────


class RecordingEmbeddingProvider:
    """The `EmbeddingProvider` the engine uses: inner adapter + ledger."""

    def __init__(self, inner: Any, *, provider_name: str, usd_per_mtok: float | None) -> None:
        self._inner = inner
        self._provider_name = provider_name
        self._usd_per_mtok = usd_per_mtok
        self.model = inner.model

    @property
    def is_fixture(self) -> bool:
        return isinstance(self._inner, FixtureEmbeddingProvider)

    def _cost(self, tokens: int | None) -> float | None:
        if self.is_fixture:
            return 0.0
        if tokens is None:
            return None
        if self._usd_per_mtok is None:
            logger.warning(
                "embedding_pricing_unset model=%s tokens=%s: cost recorded as unknown; "
                "set PLAN_GENERATION_EMBEDDING_USD_PER_MTOK",
                self.model,
                tokens,
            )
            return None
        return round(tokens / 1_000_000 * self._usd_per_mtok, 6)

    async def embed(self, texts: list[str], *, purpose: str) -> list[list[float]]:
        if purpose not in EMBEDDING_PURPOSES:
            raise ValueError(f"purpose must be one of {sorted(EMBEDDING_PURPOSES)}; got {purpose!r}")
        texts = [str(t) for t in texts]
        if not texts:
            return []
        if purpose == QUERY_EMBEDDING_PURPOSE:
            # Egress guard (external audit 2026-10-10, as R7): a query embedding is
            # case-derived text. Refuse, never rewrite; the caller falls back to
            # lexical retrieval. Reason code only, never the text.
            from app.core.outbound_query_guard import OutboundQueryRefused, identifier_reason

            for text in texts:
                reason = identifier_reason(text)
                if reason is not None:
                    logger.warning("outbound_query_refused source=embedding reason=%s", reason)
                    raise OutboundQueryRefused(reason)
        ledger = call_ledger.embedding_ledger()
        if ledger is None:
            if self.is_fixture:
                return (await self._inner.embed_batch(texts)).vectors
            raise UnledgeredEmbeddingError(
                f"{purpose}: no call ledger is open, so this embedding request would leave no "
                "durable record. Open a generation ledger (call_ledger.begin) or an embedding "
                "run (call_ledger.begin_embedding_run). No request was dispatched."
            )
        if ledger["requests"] >= ledger["cap"]:
            raise UnledgeredEmbeddingError(
                f"{purpose}: this context has made {ledger['requests']} embedding requests; "
                f"the limit is {ledger['cap']}. No request was dispatched."
            )
        # R14: inside a generation the request is reserved against the generation's dollar cap
        # before it leaves the process, priced at its upper bound: a byte-level BPE token is at
        # least one UTF-8 byte, so the UTF-8 byte count bounds the input tokens.
        reserved = None
        if not self.is_fixture and not call_ledger.embedding_run_active():
            if self._usd_per_mtok is None:
                raise UnledgeredEmbeddingError(
                    f"{purpose}: model {self.model!r} has no price, so its spend cannot be reserved "
                    "against the generation's cap. No request was dispatched."
                )
            upper_tokens = sum(len(t.encode("utf-8")) for t in texts)
            reserved = (Decimal(upper_tokens) * Decimal(str(self._usd_per_mtok)) / Decimal(1_000_000)).quantize(
                Decimal("0.000001"), rounding=ROUND_CEILING
            )
        index = ledger["requests"]
        ledger["requests"] = index + 1
        token = uuid.uuid4().hex
        sha = hashlib.sha256("\x00".join(texts).encode("utf-8")).hexdigest()
        row_id = await _insert_pending(
            reserved,
            reservation_token=token,
            ledger_key=ledger["ledger_key"],
            job_id=ledger["job_id"],
            purpose=purpose,
            request_index=index,
            provider=self._provider_name,
            model=self.model,
            input_count=len(texts),
            input_chars=sum(len(t) for t in texts),
            inputs_sha256=sha,
        )
        started = time.monotonic()
        batch: EmbeddingBatch | None = None
        error: BaseException | None = None
        from . import engineering_spend_budget as engineering
        reservation = None
        reservation_token = None
        try:
            if not self.is_fixture and engineering.configured():
                from app.core.db_thread import db_in_thread
                if self.model not in MEASURED_EMBEDDING_USD_PER_MTOK:
                    raise engineering.EngineeringSpendRefused("Engineering embedding tokenizer/price model is not supported")
                # UTF-8 bytes bound byte-tokenizer inputs conservatively, with
                # one extra token per item. Unknown prices never become zero.
                bound = sum(len(text.encode("utf-8")) + 1 for text in texts)
                price = None if self._usd_per_mtok is None else Decimal(str(self._usd_per_mtok))
                cost = None if price is None else Decimal(bound) * price / 1_000_000
                reservation = await db_in_thread(lambda: engineering.reserve("embedding:" + token, cost))
                reservation_token = _ENGINEERING_RESERVATION.set(reservation)
            batch = await self._inner.embed_batch(texts)
            return batch.vectors
        except BaseException as exc:  # noqa: BLE001 - finalised below, always re-raised
            error = exc
            raise
        finally:
            if reservation_token is not None:
                _ENGINEERING_RESERVATION.reset(reservation_token)
            if reservation is not None:
                try:
                    from app.core.db_thread import db_in_thread
                    await db_in_thread(lambda: engineering.settle(
                        reservation, self._cost(batch.input_tokens) if batch else None,
                        never_sent=bool(error is not None and getattr(error, "physical_call", True) is False)))
                except Exception:
                    # Retain the reservation if settlement cannot be written.
                    logger.exception("engineering_embedding_settlement_failed")
            unsent = error is not None and getattr(error, "physical_call", True) is False
            await _finalise(
                row_id,
                token,
                outcome=("completed" if error is None else "budget_refused" if unsent else _outcome(error)),
                input_tokens=(batch.input_tokens if batch else 0 if unsent else None),
                # Never sent: nothing spent. Unknown usage (no answer, or no token count) keeps the
                # generation-cap reservation (R14), as a model call does.
                estimated_cost_usd=_settled_cost(
                    self._cost(batch.input_tokens) if batch else 0 if unsent else None, reserved
                ),
                latency_ms=int((time.monotonic() - started) * 1000),
                dims=(len(batch.vectors[0]) if batch and batch.vectors else None),
                model=(batch.model if batch else self.model),
                error_class=(type(error).__name__ if error is not None else None),
                provider_request_id=(batch.request_id if batch else None),
            )


def _outcome(exc: BaseException) -> str:
    import asyncio

    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return "timeout"
    return "provider_error"


def _settled_cost(actual: float | None, reserved: Decimal | None) -> Decimal | float | None:
    return actual if actual is not None else reserved


async def _insert_pending(reserved: Decimal | None, **values: Any) -> int:
    """Reserve the row; no row, no request (fails closed). With `reserved` the row is written only if
    the generation's dollar cap admits it (wire_spend_budget.reserve_embedding_request)."""
    from app.core.db_retry import retry_db_outage
    from app.core.db_thread import db_in_thread

    if reserved is not None:
        from app.features.plan_generation.infrastructure.wire_spend_budget import reserve_embedding_request

        return await retry_db_outage(
            lambda: db_in_thread(lambda: reserve_embedding_request(values, reserved)),
            label="embedding_budget_reservation",
        )

    def _write() -> int:
        from app.db.database import SessionLocal
        from app.models.retrieval_embedding_call import RetrievalEmbeddingCall

        with SessionLocal() as db:
            row = RetrievalEmbeddingCall(outcome="pending", **values)
            db.add(row)
            db.commit()
            return int(row.id)

    return await retry_db_outage(lambda: db_in_thread(_write), label="embedding_ledger_insert")


async def _finalise(row_id: int, token: str, **values: Any) -> None:
    from app.core.db_retry import retry_db_outage
    from app.core.db_thread import db_in_thread

    def _write() -> None:
        from app.db.database import SessionLocal
        from app.models.retrieval_embedding_call import RetrievalEmbeddingCall

        with SessionLocal() as db:
            db.query(RetrievalEmbeddingCall).filter(
                RetrievalEmbeddingCall.id == row_id,
                RetrievalEmbeddingCall.reservation_token == token,
                RetrievalEmbeddingCall.outcome == "pending",
            ).update(
                {**values, "ended_at": datetime.now(timezone.utc)}, synchronize_session=False
            )
            db.commit()

    try:
        await retry_db_outage(lambda: db_in_thread(_write), label="embedding_ledger_finalise")
    except Exception:  # noqa: BLE001 - the answer is in hand; the row stays pending
        logger.exception("embedding_ledger_finalise_failed row_id=%s", row_id)


# ── Factory ────────────────────────────────────────────────────────────────


def _openai_credential() -> str:
    """The credential the generation chain itself admits for `openai`.

    Rows present: only the enabled, tier-admitted `openai` row (its key, else
    OPENAI_API_KEY as llm_factory does). Empty table: OPENAI_API_KEY bootstrap.
    """
    from app.core.config import get_settings
    from app.db.database import SessionLocal
    from app.features.plan_generation.infrastructure.llm_factory import _tier_admitted
    from app.models.llm_provider_config import LlmProviderConfig

    env_key = (getattr(get_settings(), "OPENAI_API_KEY", "") or "").strip()
    with SessionLocal() as db:
        rows = db.query(LlmProviderConfig).all()
        if not rows:
            return env_key
        row = next((r for r in rows if r.name == "openai"), None)
        if row is None or not row.is_enabled or not _tier_admitted("openai"):
            return ""
        return (row.api_key_encrypted or "").strip() or env_key


def build_embedding_provider() -> RecordingEmbeddingProvider:
    """The configured embedding provider, wrapped in the ledger leaf."""
    from app.features.plan_generation.settings import get_plan_v2_settings

    settings = get_plan_v2_settings()
    if settings.PLAN_GENERATION_EMBEDDING_FIXTURE:
        logger.warning("PLAN_GENERATION_EMBEDDING_FIXTURE is on: registry retrieval ranks by hashed words.")
        return RecordingEmbeddingProvider(
            FixtureEmbeddingProvider(), provider_name="local-fixture", usd_per_mtok=0.0
        )
    model = settings.PLAN_GENERATION_EMBEDDING_MODEL.strip()
    if not model:
        raise EmbeddingUnavailableError(
            "PLAN_GENERATION_EMBEDDING_MODEL is not set; registry semantic retrieval has no "
            "embedding model. Nothing was dispatched."
        )
    from app.features.plan_generation.infrastructure.llm_factory import _shared_openai_client

    key = _openai_credential()
    client = _shared_openai_client(key) if key else None
    return RecordingEmbeddingProvider(
        OpenAIEmbeddingProvider(model=model, client=client),
        provider_name="openai",
        usd_per_mtok=embedding_usd_per_mtok(model, settings.PLAN_GENERATION_EMBEDDING_USD_PER_MTOK),
    )
