"""F6: a first declaration that lands confirmed records when it was confirmed.

External review finding 6, reproduced on Postgres. A verified doctor with an approved
membership in an active clinic declares their first specialty through PUT /eb-feed/profession;
it is stored "verified" but specialty_confirmed_at stayed NULL, unlike assignment and
automatic confirmation, and reconciliation never revisits a verified row.

Requires Postgres; skips on SQLite.
"""

import os

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "sqlite" in os.environ.get("DATABASE_URL", "sqlite:///").lower(),
        reason="specialty review journey requires Postgres",
    ),
]

from tests.features.api_health._specialty_world import (  # noqa: E402
    build_world,
    doctor_row,
    login,
)

READY, NOT_VERIFIED = "+998955360001", "+998955360002"


@pytest.fixture
def world():
    return build_world(
        {
            READY: {"verified": True, "membership": "active"},
            NOT_VERIFIED: {"verified": False, "membership": "active"},
        }
    )


def _declare(phone, specialty):
    client, headers = login(phone)
    response = client.put("/api/eb-feed/profession", json={"specialty": specialty}, headers=headers)
    assert response.status_code == 200, response.text[:300]


def test_an_eligible_first_declaration_is_confirmed_with_a_timestamp(world):
    _declare(READY, "neurology")
    row = doctor_row(world[READY])
    assert (row.specialty, row.specialty_status) == ("neurology", "verified")
    assert row.specialty_confirmed_at is not None


def test_a_pending_first_declaration_has_no_confirmation_timestamp(world):
    _declare(NOT_VERIFIED, "neurology")
    row = doctor_row(world[NOT_VERIFIED])
    assert row.specialty_status == "pending"
    assert row.specialty_confirmed_at is None
