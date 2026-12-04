"""Opening a second market must be rows in a table, not a branch in clinical code.

The claim under test is architectural and it is the one that decides whether
"CIS to global" is a quarter or a rewrite: where the product already knows that
countries differ — which drugs exist, which devices are registered — does it
express that as DATA, or as `if country == "UZ"` scattered through the clinical
path?

The answer is data, and these pin it so it stays that way. `FormularyEngine`'s
own docstring states the invariant the tests below enforce at runtime — "the LLM
NEVER judges local availability" — and the AST scan makes the absence of forks a
red test rather than a thing that happened to be true the day someone looked.

What the tests deliberately do NOT claim: that the mechanism is finished. The
last test pins the opposite — the three-call clinical generator never reaches
this engine at all, so the plan it writes is country-blind. That is a real gap,
and pinning it means the day someone wires them together, this test goes red and
the ledger row gets re-graded on purpose instead of by accident.

Requires Postgres: CountryFormulary.brand_names is a PG ARRAY column.
"""
import ast
import importlib.util
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "app"

# ISO alpha-2 codes and country names, CASE SENSITIVE on purpose: the language
# tags "uz"/"ru" are lowercase and are a legitimate thing to branch on, because
# a language is a property of the reader. A country is a property of the market.
_COUNTRY_LITERALS = {
    "UZ", "RU", "KZ", "KG", "TJ", "TM", "AZ", "GE", "AM", "BY", "UA",
    "PL", "DE", "TR", "US", "GB", "AE", "SA", "IN",
    "Uzbekistan", "Russia", "Kazakhstan", "Kyrgyzstan", "Tajikistan",
    "Turkmenistan", "Azerbaijan", "Belarus", "Ukraine", "Poland", "Germany",
    "Turkey", "India",
}


def _country_forks(tree):
    """Every comparison in `tree` that tests a value against a country literal."""
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        operands = list(node.comparators)
        for operand in list(operands):
            if isinstance(operand, (ast.Tuple, ast.List, ast.Set)):
                operands.extend(operand.elts)
        for operand in operands:
            if isinstance(operand, ast.Constant) and operand.value in _COUNTRY_LITERALS:
                found.append((node.lineno, operand.value))
    return found


class TestTheAbsenceOfForks:
    def test_no_module_branches_on_a_country_literal(self):
        """Not one `== "UZ"` anywhere under app/.

        The failure this forecloses is the one that makes a second market
        expensive: a country test added inside a clinical decision, which then
        has to be found and duplicated for every country that follows.
        """
        offenders = []
        for path in sorted(APP.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for lineno, literal in _country_forks(tree):
                offenders.append(f"{path.relative_to(ROOT)}:{lineno} compares against {literal!r}")
        assert offenders == [], "country is branched on in code:\n  " + "\n  ".join(offenders)


@pytest.mark.skipif(
    "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
    reason="CountryFormulary.brand_names is a PostgreSQL ARRAY column",
)
class TestTheSameCodePathServesTwoCountries:
    """One function, two markets, and the only difference is rows."""

    DRUG = "alendronate"

    def _seed(self, db, country, status, *, reimbursed=False):
        from app.models.country_formulary import CountryFormulary

        db.add(
            CountryFormulary(
                country=country,
                generic_name=self.DRUG,
                status=status,
                reimbursed=reimbursed,
                source=f"{country}_test_fixture",
            )
        )
        db.commit()

    def test_two_countries_get_different_answers_from_one_code_path(self):
        """Available in one market, not registered in the next — same call.

        This is the whole claim of the row, executed: nothing about the second
        country required a code change, and the answer still differs.
        """
        from app.db.database import SessionLocal
        from app.services.formulary_engine import FormularyEngine

        db = SessionLocal()
        try:
            self._seed(db, "UZ", "available", reimbursed=True)
            self._seed(db, "RU", "not_registered")
            engine = FormularyEngine()

            in_uz = engine.check_drug_availability(self.DRUG, "UZ", db)
            in_ru = engine.check_drug_availability(self.DRUG, "RU", db)
        finally:
            db.close()

        assert in_uz["available"] is True and in_uz["status"] == "available"
        assert in_uz["reimbursed"] is True
        assert in_ru["available"] is False and in_ru["status"] == "not_registered"
        assert in_uz["source"] == in_ru["source"] == "country_formulary"

    def test_the_lookup_is_case_insensitive_about_the_country(self):
        """A caller passing `uz` from a locale string must not silently miss.

        `Clinic.country` defaults to "UZ" but is a free String(100); the engine
        upper-cases before matching, so this cannot become a per-caller rule.
        """
        from app.db.database import SessionLocal
        from app.services.formulary_engine import FormularyEngine

        db = SessionLocal()
        try:
            self._seed(db, "UZ", "available")
            lower = FormularyEngine().check_drug_availability(self.DRUG, "uz", db)
        finally:
            db.close()

        assert lower["status"] == "available"

    def test_a_country_nobody_has_seeded_declines_rather_than_guesses(self):
        """The new-market default: say so, don't invent an answer.

        A market with no formulary rows and no WHO entry must come back
        `not_found` from `lookup_failed` — an explicit absence a clinician can
        read — rather than defaulting to available, which would be a safety
        claim nobody made.
        """
        from app.db.database import SessionLocal
        from app.services.formulary_engine import FormularyEngine

        db = SessionLocal()
        try:
            unseeded = FormularyEngine().check_drug_availability("alendronate", "PL", db)
        finally:
            db.close()

        assert unseeded["status"] == "not_found"
        assert unseeded["source"] == "lookup_failed"
        assert unseeded["available"] == "not_confirmed"
        assert unseeded["reimbursed"] is None


class TestTheTwoLookupsThatCannotRun:
    """DEFECT, found by running the engine rather than reading it.

    `FormularyEngine` has three lookups. One works. The other two import modules
    that DO NOT EXIST — `app.models.who_essential_medicine` and
    `app.models.device_availability` — while both classes actually live in
    `app/models/country_formulary.py`. Each import sits inside
    `except (SQLAlchemyError, ImportError)`, so the ModuleNotFoundError is
    swallowed and the caller receives a well-formed "we could not find it".

    The consequence is not a crash, which is why it survived: a REGISTERED,
    AVAILABLE device in a seeded country is reported `not_found` from source
    `lookup_failed`, indistinguishable from a device nobody has ever curated.

    Both tests below are `xfail(strict=True)`: they state what the engine is
    supposed to do, they fail today, and the day the imports are corrected they
    pass — which, being strict, turns the suite red and forces whoever fixed it
    to delete these markers and re-grade the ledger row deliberately.
    """

    def test_every_module_the_engine_imports_can_be_imported(self):
        """The root cause, stated once, where the fix lands."""
        source = (ROOT / "app" / "services" / "formulary_engine.py").read_text(encoding="utf-8")
        targets = sorted(set(re.findall(r"from (app\.models\.[\w.]+) import", source)))
        assert targets, "the engine stopped importing models; re-derive this test"
        missing = [t for t in targets if importlib.util.find_spec(t) is None]
        assert missing == [], f"formulary_engine imports modules that do not exist: {missing}"

    @pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="DeviceAvailability lives in the PostgreSQL schema",
    )
    def test_a_registered_device_is_found_in_the_country_that_registered_it(self):
        """The consequence, executed: seeded, registered, available — and lost."""
        from app.db.database import SessionLocal
        from app.models.country_formulary import DeviceAvailability
        from app.services.formulary_engine import FormularyEngine

        db = SessionLocal()
        try:
            db.add(
                DeviceAvailability(
                    country="UZ",
                    device_name="standing frame",
                    is_available=True,
                    regulatory_status="registered",
                )
            )
            db.commit()
            found = FormularyEngine().check_device_availability("standing frame", "UZ", db)
        finally:
            db.close()

        assert found["source"] == "device_registry"
        assert found["available"] is True

    @pytest.mark.skipif(
        "postgresql" not in os.environ.get("TEST_DATABASE_URL", ""),
        reason="WHOEssentialMedicine lives in the PostgreSQL schema",
    )
    def test_the_who_list_answers_where_a_country_list_does_not(self):
        """The fallback that should make an unseeded market usable on day one.

        WHO Essential Medicines is country-independent, so a market with zero
        formulary rows should still get a defensible answer for the drugs that
        matter most — flagged `likely`, sourced `who_eml`, never presented as a
        local registration. It cannot: the import fails first.
        """
        from app.db.database import SessionLocal
        from app.models.country_formulary import WHOEssentialMedicine
        from app.services.formulary_engine import FormularyEngine

        db = SessionLocal()
        try:
            db.add(WHOEssentialMedicine(generic_name="paracetamol", who_eml_version="23rd (2023)"))
            db.commit()
            answer = FormularyEngine().check_drug_availability("paracetamol", "PL", db)
        finally:
            db.close()

        assert answer["source"] == "who_eml"
        assert answer["status"] == "who_essential"
        assert answer["available"] == "likely", "a WHO listing is not a local registration"


class TestTheGapTheMechanismLeaves:
    def test_the_plan_generator_never_reaches_the_formulary(self):
        """The clinical generator is country-blind, and this pins that it is.

        Written as a fresh-interpreter probe because an in-process check proves
        nothing: by the time this test runs, the suite has imported half the
        application and `sys.modules` no longer says who imported what.

        When someone wires country into generation, this test goes red. That is
        the point — the ledger row is graded on the gap, and the gap closing
        must be a decision, not a drift.
        """
        probe = textwrap.dedent(
            """
            import sys
            import app.features.plan_generation.infrastructure.llm_factory
            import app.features.plan_generation.application.candidate_pipeline
            print("1" if "app.services.formulary_engine" in sys.modules else "0")
            """
        )
        done = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            cwd=ROOT,
            timeout=300,
        )
        assert done.returncode == 0, f"the probe could not import the pipeline:\n{done.stderr[-2000:]}"
        assert done.stdout.strip() == "0", (
            "the plan generator now reaches the formulary engine — re-grade W[0], "
            "which is graded on this being absent"
        )
