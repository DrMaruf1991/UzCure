"""The compensation rate a doctor reads, against the one the backend would pay.

The reward rate is deliberately data, not code. `billing_rules` holds it,
`resolve_reward_rate` reads the rule in force at a given instant, and
`schedule_change` puts a different rate in force from a future date -- the whole
point being that the rate can change without a deploy. The backend half of that
is already proven: no rate constant survives in the rewards service, and the
legacy constant is documentation rather than a live default.

The UI did not get the message, and it is worse than a stale number. Two keys in
each of the four locale catalogues state a rate, and they do not agree with each
other or, in one case, with themselves:

    auditCompRule  "Eligible doctors may receive 33% of active subscription
                    revenue from their assigned patients..."
    audLoySub      "Loyalty bonus audit -- 30% (1/3) of each patient's
                    subscription, end to end"

So doctor-facing copy carries three different figures for one rate: 33%, 30%,
and "1/3" -- and the last two sit inside a single sentence, where 1/3 is 33.3%
and not 30%. All four languages carry the same contradiction verbatim
(en/ru/uz/uz-Cyrl, lines 303 and 336), so it is not a translation slip; it was
written once and propagated.

On top of that, none of the three can follow a rate change. The moment anyone
schedules one -- the operation the backend exists to support -- every doctor
keeps reading whichever figure their screen shows while being paid something
else. This is a compensation figure shown to the person being compensated, which
is why it is graded rather than noted.

The first test proves the divergence is live rather than theoretical: it
schedules a different rate and shows the backend resolving it, while the strings
in the catalogues cannot move (it alone needs the gate database).

2026-10-09, CLOSED in the web repository (D:/claude-uzcure/rec-web,
apps/web/src/locales/{en,ru,uz,uz-Cyrl}.json): no web source references either key
(git grep over apps/web/src finds them only in the four catalogues), so both are
deleted rather than re-worded; a screen that needs the figure must read it from the
backend's billing rule. The catalogue test is no longer an xfail: any locale that
states a compensation rate as a literal fails it.

The catalogue tests need the frontend locales: the checkout beside the backend, or
MYREHAB_FRONTEND_LOCALES_DIR (the gate sets it to the web candidate's
apps/web/src/locales).
"""
import json
import os
import re
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.db.database import SessionLocal
from app.services import billing_rules

_TEST_DIR = os.path.dirname(__file__)
_ABOVE_REPO = os.path.abspath(os.path.join(_TEST_DIR, "..", "..", ".."))

_LOCALES_DIR = None
for _candidate in (
    os.getenv("MYREHAB_FRONTEND_LOCALES_DIR", ""),
    os.path.join(_ABOVE_REPO, "myrehab-frontend", "apps", "web", "src", "locales"),
    os.path.join(_ABOVE_REPO, "frontend", "apps", "web", "src", "locales"),
):
    if _candidate and os.path.isdir(_candidate):
        _LOCALES_DIR = _candidate
        break


LOCALES = ["en", "ru", "uz", "uz-Cyrl"]

# A percentage literal sitting in copy that also talks about subscription
# revenue: "33%", "33 %", "33.5%".
_RATE_IN_COPY = re.compile(r"\b\d{1,3}(?:[.,]\d+)?\s?%")
_ABOUT_COMPENSATION = re.compile(
    r"subscription|revenue|подписк|obuna|обуна|compensat|вознагражд", re.IGNORECASE
)

JANUARY = datetime(2026, 1, 1, tzinfo=timezone.utc)
JULY = datetime(2026, 7, 1, tzinfo=timezone.utc)


def _load_locale(name):
    with open(os.path.join(_LOCALES_DIR, f"{name}.json"), encoding="utf-8") as fh:
        return json.load(fh)


def _rate_literals(catalogue):
    """Keys whose copy talks about compensation AND states a percentage."""
    found = {}
    for key, value in catalogue.items():
        if not isinstance(value, str):
            continue
        if _ABOUT_COMPENSATION.search(value) and _RATE_IN_COPY.search(value):
            found[key] = _RATE_IN_COPY.findall(value)
    return found


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.mark.skipif(not os.getenv("TEST_DATABASE_URL"), reason="needs the gate database")
class TestTheBackendRateIsData:
    def test_a_scheduled_change_moves_the_rate_the_backend_resolves(self, db):
        """The operation the UI string cannot follow."""
        billing_rules.create_rule(
            db,
            rule_type="doctor_subscription_reward",
            calculation_basis="net_eligible_subscription_revenue",
            rate=Decimal("0.33"),
            effective_from=JANUARY,
            note="rate in force at launch",
        )
        billing_rules.schedule_change(
            db,
            rule_type="doctor_subscription_reward",
            new_rate=Decimal("0.30"),
            effective_from=JULY,
        )
        db.commit()

        before, _ = billing_rules.resolve_reward_rate(db, at=JANUARY)
        after, _ = billing_rules.resolve_reward_rate(db, at=JULY)

        assert before == Decimal("0.33")
        assert after == Decimal("0.30"), (
            "the backend did not honour a scheduled rate change, which would make "
            "the hardcoded UI rate a smaller problem than it is"
        )


@pytest.mark.skipif(
    _LOCALES_DIR is None,
    reason="frontend locales not available; set MYREHAB_FRONTEND_LOCALES_DIR",
)
class TestTheUiDoesNotStateTheRate:
    def test_the_catalogues_are_readable_and_complete(self):
        """Guards the xfail below from passing because a file failed to load."""
        for name in LOCALES:
            catalogue = _load_locale(name)
            assert len(catalogue) > 100, f"{name}.json looks truncated"
            talks_about_pay = [k for k, v in catalogue.items()
                               if isinstance(v, str) and _ABOUT_COMPENSATION.search(v)]
            assert talks_about_pay, (
                f"{name}.json has no compensation copy at all; the scan below would be vacuous"
            )

    def test_no_locale_states_a_compensation_rate_as_a_literal(self):
        offenders = {}
        for name in LOCALES:
            found = _rate_literals(_load_locale(name))
            if found:
                offenders[name] = found
        assert not offenders, (
            "compensation copy states a rate the backend owns: "
            + "; ".join(
                f"{loc}: {key}={rates}"
                for loc, keys in offenders.items()
                for key, rates in keys.items()
            )
        )
