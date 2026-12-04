"""Durable per-generation reservation at the priced provider wire boundary.

Input and cost are conservative reservations, not a vendor invoice guarantee.
Unknown usage retains its reservation. Recovery never resets these amounts.
The existing call-count reservation and job lock remain authoritative.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import logging
import os
import uuid

from app.core.db_retry import retry_db_outage
from app.core.db_thread import db_in_thread
from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.domain.errors import LLMUpstreamError

logger = logging.getLogger(__name__)


class GenerationSpendCapReached(LLMUpstreamError):
    code = 'GENERATION_SPEND_CAP_REACHED'
    physical_call = False


class GenerationBudgetExceeded(GenerationSpendCapReached):
    """The job's remaining budget cannot hold THIS reservation; nothing was sent.

    `dimensions` names what would be exceeded (cost_usd, input_tokens, output_tokens).
    A subclass, so every existing handler of GenerationSpendCapReached is unchanged;
    the adapter reads it to route a cheaper tier before any request (D1)."""

    def __init__(self, message: str, dimensions: list[str]):
        super().__init__(message)
        self.dimensions = list(dimensions)


def _amount(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise GenerationSpendCapReached('Invalid generation spend configuration') from exc
    if not amount.is_finite() or amount < 0:
        raise GenerationSpendCapReached('Generation spend must be finite and nonnegative')
    return amount


# THE PER-PLAN LIMIT IS THE OWNER'S COST CAP. Every call reserves its own
# worst case - input counted from the request it sends, output from the ceiling
# its content needs - so a simple case reserves little and a complex one more.
# Fixed job-wide token caps added nothing but refusals of valid complex plans
# (150,000 output tokens refused a four-language plan on preview, 2026-10-07);
# dollars include every token. PLAN_GENERATION_MAX_INPUT_TOKENS and
# PLAN_GENERATION_MAX_OUTPUT_TOKENS remain operator limits, applied only when set.
DEFAULT_MAX_COST_USD = "5"
_TOKEN_CAP_ENVIRONMENT = {"input_tokens": "PLAN_GENERATION_MAX_INPUT_TOKENS",
                          "output_tokens": "PLAN_GENERATION_MAX_OUTPUT_TOKENS"}


def _fence(db, ctx) -> None:
    """The claim fence every reservation takes: one writer per job, held to the commit."""
    from app.features.plan_generation.infrastructure.call_recorder import _serialise_evaluation_reservations, ClaimNotCurrentError
    from app.features.plan_generation.infrastructure.job_repo import claim_is_current
    if ctx.get('refresh_id'):
        from .presentation_refresh import refresh_claim_is_current
        if not refresh_claim_is_current(db, ctx):
            raise ClaimNotCurrentError('Refresh claim or master changed before wire reservation')
    elif call_ledger.is_evaluation(ctx):
        _serialise_evaluation_reservations(db, ctx['job_id'])
    elif not claim_is_current(db, job_id=ctx['job_id'], exclusive=True):
        raise ClaimNotCurrentError('Claim lost before wire budget reservation')


def _model_call_spend(rows, row_id, caps, wanted) -> dict:
    """Spend of the job's model calls other than `row_id`; tightens `caps` to any earlier reservation's."""
    used = {key: Decimal(0) for key in wanted}
    for row in rows:
        prior = (row.provider_observation_json or {}).get('budget_reservation')
        if prior:
            # A job's limits never loosen once one of its calls reserved under them.
            for key, value in (prior.get('caps') or {}).items():
                if key in wanted:
                    caps[key] = min(caps.get(key, _amount(value)), _amount(value))
        if row.id == row_id:
            continue
        for key, column in [('input_tokens', 'input_tokens'), ('output_tokens', 'output_tokens'),
                            ('cost_usd', 'estimated_cost_usd')]:
            if key not in used:
                continue
            actual = getattr(row, column)
            if row.outcome == 'pending' or actual is None:
                if prior:
                    actual = prior[key]
                elif row.reservation_token is not None:
                    # OM-16, C4-2: a leaf-era row with no reservation never
                    # reached the wire (the adapter sends only after this
                    # commit): a sibling batch between its row and its
                    # reservation, or a claim that died there. It reserves,
                    # under this same lock, before it can spend anything.
                    actual = 0
                else:
                    # Written before the wire budget: nothing proves it unsent.
                    raise GenerationSpendCapReached('Earlier provider usage is unresolved and unreserved')
            used[key] += _amount(actual)
    return used


def _embedding_spend(db, ctx) -> Decimal:
    """Dollars of this generation's embedding requests: actual cost, or the reservation while unsettled.

    A request refused for budget never left the process. A pending row without a reservation predates
    the embedding reservation and nothing proves it unsent: refuse, as for an unreserved model call."""
    from app.models.retrieval_embedding_call import RetrievalEmbeddingCall
    total = Decimal(0)
    rows = db.query(RetrievalEmbeddingCall.outcome, RetrievalEmbeddingCall.estimated_cost_usd).filter(
        RetrievalEmbeddingCall.ledger_key == str(ctx['job_id'])).all()
    for outcome, cost in rows:
        if outcome == EMBEDDING_BUDGET_REFUSED:
            continue
        if cost is None:
            if outcome == 'pending':
                raise GenerationSpendCapReached('Earlier embedding usage is unresolved and unreserved')
            continue
        total += _amount(cost)
    return total


EMBEDDING_BUDGET_REFUSED = 'budget_refused'


def reserve_embedding_request(values: dict, cost_usd: Decimal) -> int:
    """Write an embedding request's ledger row only if its reservation fits the generation's dollar cap.

    R14: an embedding was ledgered and sent with its cost booked after the answer, outside the cap.
    Under the job's claim fence (the lock every model-call reservation takes) the generation's spend -
    model calls and embeddings - plus this reservation is compared with PLAN_GENERATION_MAX_COST_USD (or
    the tighter cap an earlier call reserved under). Fits: the pending row carries the reservation in
    `estimated_cost_usd` and is returned. Exceeds: a `budget_refused` row is written and
    GenerationSpendCapReached raised; nothing is sent. Synchronous: call it in a database thread."""
    from app.db.database import SessionLocal
    from app.models.plan_generation_call import PlanGenerationCall
    from app.models.retrieval_embedding_call import RetrievalEmbeddingCall
    ctx = call_ledger.current()
    if ctx is None:
        raise GenerationSpendCapReached('No generation ledger: an embedding cannot be reserved')
    wanted = _amount(cost_usd)
    caps = {'cost_usd': _amount(os.getenv('PLAN_GENERATION_MAX_COST_USD', DEFAULT_MAX_COST_USD))}
    with SessionLocal() as db:
        _fence(db, ctx)
        rows = db.query(PlanGenerationCall).filter_by(job_id=ctx['job_id']).all()
        used = _model_call_spend(rows, None, caps, {'cost_usd': wanted})['cost_usd'] + _embedding_spend(db, ctx)
        if used + wanted > caps['cost_usd']:
            db.add(RetrievalEmbeddingCall(**{**values, 'outcome': EMBEDDING_BUDGET_REFUSED,
                                             'estimated_cost_usd': wanted}))
            db.commit()
            logger.warning('embedding_spend_refused job=%s used=%s wanted=%s cap=%s',
                           ctx['job_id'], used, wanted, caps['cost_usd'])
            raise GenerationSpendCapReached('Generation budget exhausted: cost_usd')
        row = RetrievalEmbeddingCall(**{**values, 'outcome': 'pending', 'estimated_cost_usd': wanted})
        db.add(row)
        db.commit()
        return int(row.id)


async def reserve_wire_budget(*, input_tokens: int, output_tokens: int,
                              cost_usd: str, model: str) -> None:
    ctx = call_ledger.current()
    row_id = spend_ledger._PHYSICAL_CALL_ID.get()
    from . import engineering_spend_budget as engineering
    # Direct adapter unit tests have no ledger. The production recording leaf
    # already refuses vendor dispatch without one. Do not invent a second job.
    if ctx is None:
        if engineering.configured():
            raise GenerationSpendCapReached('Engineering dispatch requires a durable physical call identity')
        return
    if row_id is None:
        raise GenerationSpendCapReached('Missing physical reservation identity')
    if type(input_tokens) is not int or type(output_tokens) is not int or min(input_tokens, output_tokens) < 0:
        raise GenerationSpendCapReached('Invalid token reservation')
    wanted = {'input_tokens': _amount(input_tokens), 'output_tokens': _amount(output_tokens),
              'cost_usd': _amount(cost_usd)}
    caps = {'cost_usd': _amount(os.getenv('PLAN_GENERATION_MAX_COST_USD', DEFAULT_MAX_COST_USD))}
    caps.update({key: _amount(os.environ[name]) for key, name in _TOKEN_CAP_ENVIRONMENT.items()
                 if os.environ.get(name, "").strip()})
    # This reservation's own identity: a retry after a lost COMMIT
    # acknowledgement finds it and is not a second dispatch of the row.
    nonce = uuid.uuid4().hex

    def reserve():
        from app.db.database import SessionLocal
        from app.models.plan_generation_call import PlanGenerationCall
        with SessionLocal() as db:
            _fence(db, ctx)
            rows = db.query(PlanGenerationCall).filter_by(job_id=ctx['job_id']).all()
            current = next((row for row in rows if row.id == row_id), None)
            if current is None or current.outcome != 'pending' or current.attempt_no != ctx['attempt_no']:
                raise GenerationSpendCapReached('Physical reservation is not current')
            mine = (current.provider_observation_json or {}).get('budget_reservation')
            if mine:
                if mine.get('nonce') == nonce:
                    return  # this call's own reservation; its acknowledgement was lost
                raise GenerationSpendCapReached('A physical reservation cannot dispatch twice')
            used = _model_call_spend(rows, row_id, caps, wanted)
            # R14: the generation's query embeddings are spend under the same dollar cap.
            used['cost_usd'] += _embedding_spend(db, ctx)
            exceeded = [key for key in caps if used[key] + wanted[key] > caps[key]]
            if exceeded:
                logger.warning('generation_spend_refused job=%s dimensions=%s', ctx['job_id'], exceeded)
                raise GenerationBudgetExceeded('Generation budget exhausted: ' + ', '.join(exceeded), exceeded)
            reservation = {key: str(value) for key, value in wanted.items()}
            reservation.update(model=model, caps={key: str(value) for key, value in caps.items()},
                               nonce=nonce)
            current.provider_observation_json = {
                **(current.provider_observation_json or {}), 'budget_reservation': reservation,
            }
            db.commit()
            logger.info('generation_spend_reserved job=%s call=%s amounts=%s', ctx['job_id'], row_id, reservation)
    # All-or-nothing, so an outage is waited out like every other ledger write
    # (OM-16): one connection reset here failed the call and left an
    # unreserved row behind.
    await retry_db_outage(lambda: db_in_thread(reserve), label='plan_wire_budget_reservation')
    # One shared campaign envelope also covers ordinary preview job APIs.
    # Keep this after the job reservation, but strictly before provider I/O.
    await db_in_thread(lambda: engineering.reserve(f"llm:{ctx['job_id']}:{row_id}", cost_usd))


def reserved_usage(observation) -> dict | None:
    """A call row's wire reservation as usage, or None when it has none.

    The one durable price of what went on the wire: reserved at the final wire
    shape and the service tier requested, before the request was sent. It
    prices possibly billed work whose usage the provider never reported, a
    timeout, a cancelled or broken stream, an abandoned request (C4-4, B-17).
    """
    reservation = observation.get('budget_reservation') if isinstance(observation, dict) else None
    if not isinstance(reservation, dict):
        return None
    try:
        return {
            'input_tokens': int(Decimal(str(reservation['input_tokens']))),
            'output_tokens': int(Decimal(str(reservation['output_tokens']))),
            'estimated_cost_usd': float(Decimal(str(reservation['cost_usd']))),
            'model': str(reservation.get('model') or '') or None,
        }
    except (KeyError, ArithmeticError, ValueError, TypeError):
        return None
