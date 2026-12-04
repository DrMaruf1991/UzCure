"""A curated device must not report as one nobody ever curated.

`FormularyEngine` is the component that decides whether a drug or a device can
actually be obtained in a given country. Its own docstring states the rule the
rest of the system relies on: "the LLM NEVER judges local availability" -- the
answer comes from rows, not from a model. Two of its three lookups could not
reach those rows.

`check_device_availability` imported `app.models.device_availability` and the
WHO fallback imported `app.models.who_essential_medicine`. Neither module
exists; both classes live in `app/models/country_formulary.py`. Each import sat
inside `except (SQLAlchemyError, ImportError)`, so the ModuleNotFoundError was
swallowed and the caller received a well-formed answer that happened to be
wrong: a REGISTERED, AVAILABLE device seeded for UZ came back
not_found / lookup_failed, indistinguishable from a device nobody has curated.

That distinction is the whole safety property. "We have not curated this" and
"this is not obtainable here" are different clinical statements, and a broad
except clause was quietly converting the first into the second for every device
in every market.

These tests seed a real row and require the engine to find it, so the failure
mode cannot come back by reverting an import. The third lookup
(`country_formulary`) was always correct and is asserted alongside the other
two, because a test that only covers what was broken cannot show the three
paths agreeing.

Requires Postgres.
"""
import os
import uuid

import pytest

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="exercises real tables and a real session",
    ),
]

from app.db.database import SessionLocal
from app.services.formulary_engine import FormularyEngine


@pytest.fixture
def seeded_market():
    """One curated drug and one curated device, both for UZ."""
    from app.models.country_formulary import (
        CountryFormulary,
        DeviceAvailability,
        WHOEssentialMedicine,
    )

    tag = uuid.uuid4().hex[:8]
    names = {
        "drug": f"Baclofen{tag}",
        "device": f"Rollator{tag}",
        "who_drug": f"Diazepam{tag}",
    }
    db = SessionLocal()
    try:
        db.add(
            CountryFormulary(
                country="UZ",
                generic_name=names["drug"],
                status="available",
                reimbursed=True,
            )
        )
        db.add(
            DeviceAvailability(
                country="UZ",
                device_name=names["device"],
                is_available=True,
                regulatory_status="registered",
            )
        )
        db.add(WHOEssentialMedicine(generic_name=names["who_drug"]))
        db.commit()
    finally:
        db.close()
    return names


def _engine_call(fn_name, item, country="UZ"):
    db = SessionLocal()
    try:
        return getattr(FormularyEngine(), fn_name)(item, country, db)
    finally:
        db.close()


def test_a_registered_device_is_reported_as_registered(seeded_market):
    """The half that was dead. A curated row must reach the caller."""
    result = _engine_call("check_device_availability", seeded_market["device"])
    assert result["source"] == "device_registry", (
        f"a seeded, registered device answered source={result['source']!r} "
        f"status={result['status']!r} -- the device registry was not consulted"
    )
    assert result["status"] == "registered"
    assert result["available"] is True


def test_the_who_essential_list_is_consulted_when_the_country_has_no_row(seeded_market):
    """The other dead half: the WHO fallback for an uncurated market."""
    result = _engine_call("check_drug_availability", seeded_market["who_drug"])
    assert result["source"] == "who_eml", (
        f"a WHO Essential Medicines drug answered source={result['source']!r} "
        f"-- the fallback was not reached"
    )
    assert result["status"] == "who_essential"


def test_the_country_formulary_still_answers(seeded_market):
    """The path that was always correct, so all three are covered together."""
    result = _engine_call("check_drug_availability", seeded_market["drug"])
    assert result["source"] == "country_formulary"
    assert result["available"] is True
    assert result["reimbursed"] is True


def test_an_uncurated_item_still_declines_explicitly():
    """The safety property that must survive the fix.

    Reaching the tables must not turn "nobody curated this" into "available".
    An unseeded item still declines, and declines distinguishably.
    """
    result = _engine_call("check_device_availability", f"NoSuchDevice{uuid.uuid4().hex[:8]}")
    assert result["status"] == "not_found"
    assert result["available"] == "not_confirmed"
    assert result["source"] == "lookup_failed"
