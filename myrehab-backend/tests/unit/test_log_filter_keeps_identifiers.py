"""The PHI log filter masks phone and card numbers, not the digits inside an identifier.

Reproduced 3 Oct 2026. Job ids are uuid4().hex (job_repo.py). The phone pattern
`\\+?[0-9]{10,15}` matched a 10-15 digit run inside an id and rewrote it, so the
worker logged "plan_job_heartbeat_lost_ownership job_id=914***13e4f39aa3cfdb2925a776b".
Of 200,000 sampled uuid4().hex ids, 9.29% were rewritten. Those jobs cannot be
found by id in any server log, and the A-DUR-10 release gate, which proves a
frozen worker woke by finding that line, failed 2 of 10 isolated runs on exactly
such ids although the worker had woken, lost ownership and been fenced out.
"""
from __future__ import annotations

import logging
import random
import uuid

import pytest

from app.core.secure_logging import PHIMaskingFilter

mask = PHIMaskingFilter().mask_sensitive

FAILED_RUN_ID = "914123456" "13e4f39aa3cfdb2925a776b"  # an 11-digit run, the failing runs' shape


def rendered(template: str, *args: object) -> str:
    """A worker log line exactly as it leaves the filter."""
    record = logging.LogRecord("app.features.plan_generation.jobs.worker", logging.WARNING,
                               __file__, 0, template, args, None)
    PHIMaskingFilter().filter(record)
    return record.getMessage()


def test_the_failing_runs_job_id_reaches_the_log_intact():
    line = rendered("plan_job_heartbeat_lost_ownership job_id=%s", FAILED_RUN_ID)
    assert line == f"plan_job_heartbeat_lost_ownership job_id={FAILED_RUN_ID}"


@pytest.mark.parametrize("form", ["hex", "dashed"])
def test_no_uuid4_identifier_is_rewritten(form):
    rng = random.Random(20261003)
    for _ in range(20_000):
        value = uuid.UUID(int=rng.getrandbits(128), version=4)
        text = value.hex if form == "hex" else str(value)
        assert mask(f"job_id={text}") == f"job_id={text}", text


@pytest.mark.parametrize("text,expected", [
    ("call +998901234567 now", "call +99***67 now"),
    ("phone=998901234567", "phone=998***67"),
    ("phone998901234567", "phone998***67"),
    ("тел998901234567", "тел998***67"),
    ("user_998901234567", "user_998***67"),
    ("a998901234567", "a998***67"),  # glued to a letter, but not an identifier
    ("998901234567 and 13e4f39aa3cfdb2925a776b", "998***67 and 13e4f39aa3cfdb2925a776b"),
])
def test_phone_numbers_are_still_masked(text, expected):
    assert mask(text) == expected


def test_a_card_number_is_still_masked_and_one_inside_an_identifier_is_not():
    card = "4111111111111111"  # Luhn-valid
    assert mask(f"card {card}") == "card ****1111"
    identifier = card + "abcdef0123456789"  # 32 hex characters
    assert mask(f"job_id={identifier}") == f"job_id={identifier}"


def test_a_secret_that_looks_like_an_identifier_is_still_masked():
    token = uuid.uuid4().hex
    assert mask(f"token={token}") == "token=***"
