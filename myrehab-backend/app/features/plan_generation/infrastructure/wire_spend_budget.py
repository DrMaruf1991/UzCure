"""Durable per-generation reservation at the priced provider wire boundary.

Input and cost are conservative reservations, not a vendor invoice guarantee.
Unknown usage retains its reservation. Recovery never resets these amounts.
The existing call-count reservation and job lock remain authoritative.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
import logging
import os

from app.core.db_thread import db_in_thread
from app.features.plan_generation.application import call_ledger, spend_ledger
from app.features.plan_generation.domain.errors import LLMUpstreamError

logger = logging.getLogger(__name__)


class GenerationSpendCapReached(LLMUpstreamError):
    code = 'GENERATION_SPEND_CAP_REACHED'
    physical_call = False


def _amount(value):
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise GenerationSpendCapReached('Invalid generation spend configuration') from exc
    if not amount.is_finite() or amount < 0:
        raise GenerationSpendCapReached('Generation spend must be finite and nonnegative')
    return amount


async def reserve_wire_budget(*, input_tokens: int, output_tokens: int,
                              cost_usd: str, model: str) -> None:
    ctx = call_ledger.current()
    row_id = spend_ledger._PHYSICAL_CALL_ID.get()
    # Direct adapter unit tests have no ledger. The production recording leaf
    # already refuses vendor dispatch without one. Do not invent a second job.
    if ctx is None:
        return
    if row_id is None:
        raise GenerationSpendCapReached('Missing physical reservation identity')
    if type(input_tokens) is not int or type(output_tokens) is not int or min(input_tokens, output_tokens) < 0:
        raise GenerationSpendCapReached('Invalid token reservation')
    wanted = {'input_tokens': _amount(input_tokens), 'output_tokens': _amount(output_tokens),
              'cost_usd': _amount(cost_usd)}
    caps = {
        'input_tokens': _amount(os.getenv('PLAN_GENERATION_MAX_INPUT_TOKENS', '300000')),
        'output_tokens': _amount(os.getenv('PLAN_GENERATION_MAX_OUTPUT_TOKENS', '150000')),
        'cost_usd': _amount(os.getenv('PLAN_GENERATION_MAX_COST_USD', '5')),
    }

    def reserve():
        from app.db.database import SessionLocal
        from app.models.plan_generation_call import PlanGenerationCall
        from app.features.plan_generation.infrastructure.call_recorder import _serialise_evaluation_reservations, ClaimNotCurrentError
        from app.features.plan_generation.infrastructure.job_repo import claim_is_current
        with SessionLocal() as db:
            if call_ledger.is_evaluation(ctx):
                _serialise_evaluation_reservations(db, ctx['job_id'])
            elif not claim_is_current(db, job_id=ctx['job_id'], exclusive=True):
                raise ClaimNotCurrentError('Claim lost before wire budget reservation')
            rows = db.query(PlanGenerationCall).filter_by(job_id=ctx['job_id']).all()
            current = next((row for row in rows if row.id == row_id), None)
            if current is None or current.outcome != 'pending' or current.attempt_no != ctx['attempt_no']:
                raise GenerationSpendCapReached('Physical reservation is not current')
            if (current.provider_observation_json or {}).get('budget_reservation'):
                raise GenerationSpendCapReached('A physical reservation cannot dispatch twice')
            used = {key: Decimal(0) for key in caps}
            for row in rows:
                prior = (row.provider_observation_json or {}).get('budget_reservation')
                if prior:
                    for key in caps:
                        caps[key] = min(caps[key], _amount(prior['caps'][key]))
                if row.id == row_id:
                    continue
                for key, column in [('input_tokens', 'input_tokens'), ('output_tokens', 'output_tokens'),
                                    ('cost_usd', 'estimated_cost_usd')]:
                    actual = getattr(row, column)
                    if row.outcome == 'pending' or actual is None:
                        if not prior:
                            raise GenerationSpendCapReached('Earlier provider usage is unresolved and unreserved')
                        actual = prior[key]
                    used[key] += _amount(actual)
            exceeded = [key for key in caps if used[key] + wanted[key] > caps[key]]
            if exceeded:
                logger.warning('generation_spend_refused job=%s dimensions=%s', ctx['job_id'], exceeded)
                raise GenerationSpendCapReached('Generation budget exhausted: ' + ', '.join(exceeded))
            reservation = {key: str(value) for key, value in wanted.items()}
            reservation.update(model=model, caps={key: str(value) for key, value in caps.items()})
            current.provider_observation_json = {
                **(current.provider_observation_json or {}), 'budget_reservation': reservation,
            }
            db.commit()
            logger.info('generation_spend_reserved job=%s call=%s amounts=%s', ctx['job_id'], row_id, reservation)
    await db_in_thread(reserve)
