"""The money attributed to a doctor, by day or week, from the reward ledger.

The ledger holds a payment as a positive row and a refund or chargeback as a
separate negative row; nothing is ever marked paid. So the page shows earned,
reversed and a running balance, and nothing about payouts.
"""

import os
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="the ledger's foreign keys are only enforced on PostgreSQL",
    ),
]

from app.db.database import SessionLocal
from app.services import billing_rules
from app.services.doctor_audit_service import DayRange, doctor_finance
from app.services.doctor_rewards_service import aggregate_doctor_audit
from tests.services.doctor_audit_world import build_world, ledger_row, tashkent

SEPTEMBER = DayRange(date(2026, 9, 1), date(2026, 9, 30))


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()


@pytest.fixture
def world(db):
    return build_world(db, assigned_at=tashkent(9, 2))


def _finance(db, world, *, period="daily", currency=None, rng=SEPTEMBER):
    return doctor_finance(db, doctor_id=world.doctor, clinic_id=world.clinic, rng=rng, period=period,
                          currency=currency, page=1, limit=50)


def test_an_empty_ledger_is_zeros_not_negative_zeros(db, world):
    report = _finance(db, world)

    assert report["currencies"] == []
    assert report["currency"] == "UZS"
    assert {k: v for k, v in report["totals"].items() if isinstance(v, str)} == {
        "brought_in": "0.00", "earned": "0.00", "reversed": "0.00", "opening_balance": "0.00", "closing_balance": "0.00",
    }
    assert report["totals"]["new_patients"] == 3  # assigned 2 Sep in this clinic
    assert report["ledger"]["items"] == []


def test_excluded_rows_stay_out_of_every_total_but_are_listed(db, world):
    ledger_row(db, world, patient=world.patient, amount="33.00", at=tashkent(9, 5))
    ledger_row(db, world, patient=world.patient, amount="0.00", at=tashkent(9, 6), eligibility="ineligible")

    report = _finance(db, world)

    assert report["totals"]["earned"] == "33.00"
    assert report["totals"]["paying_patients"] == 1
    assert sorted(i["eligibility_status"] for i in report["ledger"]["items"]) == ["eligible", "ineligible"]


def test_a_refund_is_reversed_as_a_positive_magnitude(db, world):
    ledger_row(db, world, patient=world.patient, amount="33.00", at=tashkent(9, 5))
    ledger_row(db, world, patient=world.patient, amount="-9.90", at=tashkent(9, 8), event_type="refund",
               eligibility="adjustment")

    totals = _finance(db, world)["totals"]

    assert (totals["earned"], totals["reversed"], totals["closing_balance"]) == ("33.00", "9.90", "23.10")


def test_the_closing_balance_is_the_rewards_audit_total(db, world):
    ledger_row(db, world, patient=world.patient, amount="50.00", at=tashkent(8, 20))  # before the range
    ledger_row(db, world, patient=world.patient, amount="33.00", at=tashkent(9, 5))
    ledger_row(db, world, patient=world.second_patient, amount="-10.00", at=tashkent(9, 9), eligibility="adjustment")

    totals = _finance(db, world)["totals"]

    assert totals["opening_balance"] == "50.00"
    assert totals["closing_balance"] == aggregate_doctor_audit(
        db, doctor_user_id=world.doctor, clinic_id=world.clinic
    )["total_attributed"] == "73.00"


def test_brought_in_counts_a_family_member_allocation_not_the_whole_subscription(db, world):
    for patient in (world.patient, world.second_patient):
        ledger_row(db, world, patient=patient, amount="33.00", at=tashkent(9, 5),
                   gross="600.00", net="200.00", allocated="100.00")

    assert _finance(db, world)["totals"]["brought_in"] == "200.00"  # not 2 x 600 gross


def test_weekly_buckets_start_at_from_and_the_last_is_cut_at_to(db, world):
    periods = _finance(db, world, period="weekly")["periods"]

    assert [(p["from"], p["to"]) for p in periods] == [
        ("2026-09-01", "2026-09-07"), ("2026-09-08", "2026-09-14"), ("2026-09-15", "2026-09-21"),
        ("2026-09-22", "2026-09-28"), ("2026-09-29", "2026-09-30"),
    ]


def test_a_row_at_2330_utc_is_earned_on_the_next_tashkent_day(db, world):
    ledger_row(db, world, patient=world.patient, amount="33.00", at=datetime(2026, 9, 4, 23, 30, tzinfo=timezone.utc))

    daily = {p["from"]: p["earned"] for p in _finance(db, world)["periods"]}

    assert (daily["2026-09-04"], daily["2026-09-05"]) == ("0.00", "33.00")


def test_each_currency_is_its_own_ledger_and_a_missing_one_is_zero(db, world):
    ledger_row(db, world, patient=world.patient, amount="33.00", at=tashkent(9, 5))
    ledger_row(db, world, patient=world.patient, amount="5.00", at=tashkent(9, 5), currency="USD")

    assert _finance(db, world, currency="UZS")["totals"]["earned"] == "33.00"
    assert _finance(db, world, currency="USD")["totals"]["earned"] == "5.00"
    eur = _finance(db, world, currency="EUR")
    assert eur["totals"]["earned"] == "0.00" and eur["currencies"] == ["USD", "UZS"]


def test_the_only_currency_is_the_default(db, world):
    ledger_row(db, world, patient=world.patient, amount="5.00", at=tashkent(9, 5), currency="USD")

    assert _finance(db, world)["currency"] == "USD"


def test_another_doctors_and_another_clinics_money_is_invisible(db, world):
    ledger_row(db, world, patient=world.patient, amount="33.00", at=tashkent(9, 5), doctor=world.other_doctor)
    ledger_row(db, world, patient=world.foreign_patient, amount="33.00", at=tashkent(9, 5), clinic=world.other_clinic)

    report = _finance(db, world)

    assert report["totals"]["earned"] == "0.00" and report["ledger"]["items"] == []


def test_the_rate_is_read_from_the_rule(db, world):
    billing_rules.create_rule(
        db, rule_type="doctor_subscription_reward", calculation_basis="net_eligible_subscription_revenue",
        rate=Decimal("0.25"), effective_from=datetime(2024, 1, 1, tzinfo=timezone.utc), note="test",
    )

    policy = _finance(db, world)["policy"]

    assert (policy["rate"], policy["rate_percent"]) == ("0.250000", "25")


def test_ledger_items_name_their_patient(db, world):
    ledger_row(db, world, patient=world.patient, amount="33.00", at=tashkent(9, 5))

    (item,) = _finance(db, world)["ledger"]["items"]

    assert item["patient"] == {"id": world.patient, "name": "Aziz Karimov"}
    assert item["recorded_at"].startswith("2026-09-05T12:00:00+05:00")
