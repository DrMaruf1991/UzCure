"""Four published routes that cannot answer, and the scan that found them.

FastAPI validates every response against the handler's `response_model` on the
way out. When the two disagree the route raises ResponseValidationError, the
app's exception handler turns it into a 500, and the client sees
INTERNAL_ERROR. The handler is correct on its own terms and the model is
correct on its own terms, so nothing short of calling the route catches it.
Three routes are broken this way, unconditionally — no input makes them work:

  /api/exercises/registry/search        ExerciseSearchResponse requires `total`;
                                        the handler returns `total_matches`.
  /api/exercises/registry/{id}          ExerciseDetailResponse requires
                                        `exercise_id`; the handler returns
                                        {exercise, registry, has_video}.
  /api/services/personalization/age-adjustments
                                        AgeAdjustmentsResponse declares
                                        `adjustments: List[Dict]`;
                                        get_age_adjustments returns a dict of
                                        scaling factors, not a list.

The fourth is the same disagreement one layer out, in the published parameter
values rather than the response. `/personalization/environment` documents
"home_basic, home_equipped, clinic_basic, clinic_full, outdoor"; EnvironmentType
is {home, clinic, gym, outdoor}. Four of the five documented values are
rejected with 400, and `outdoor` works only because the two lists happen to
overlap there.

The first of these was found at runtime on deployed staging
(myrehab-api:0935f872d8d7) while verifying the registry repair, then reproduced
here. The rest came from the scan in TestNoOtherRouteIsBornBroken, which calls
every GET route that takes no path parameter.

SCAN LIMITS, stated because they bound what "no others" means. It covers GET
only, and only routes with no path parameter — a broken detail route reachable
only as /thing/{id} is exactly how the second defect above hid, and the scan
cannot see its siblings. It runs as a stub admin that exists in no database, so
routes that load the caller's own rows answer 503 and are not exercised. What
the scan proves is a floor, not a ceiling: at least these are broken, and no
OTHER no-path-param GET returns 500.

Also pinned here: /registry/neuro caps `limit` at le=251 against 465 neuro
exercises and takes no `offset`, so 214 of them cannot be listed. The same
file's /library endpoint does take `offset`, so this is an omission rather than
house style.

Requires Postgres (the scan's DB-backed routes need a reachable database to
return anything other than an error).
"""
import os
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.api.deps import get_current_user
from app.main import app
from app.services.personalization import EnvironmentType

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL"),
    reason="needs a database for the route scan",
)

# Known-broken, proven below. The scan asserts the 500 set is exactly this.
# EMPTY, and it should stay that way. /api/exercises/registry/search left this set
# when its response_model was corrected (`total` -> `total_matches`), and
# age-adjustments -- the last one standing -- left it when AgeAdjustmentsResponse
# stopped declaring a mapping of scaling factors as a list. A route joining this
# set again means a published route answers 500 for every input, which is a defect
# and not a fact to be recorded here.
KNOWN_BROKEN_500: set[str] = set()


@pytest.fixture
def client():
    # No context manager: the app's lifespan starts a background scheduler whose
    # event loop outlives the test. These routes need no startup.
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(
        id=1, role="admin", is_active=True, clinic_id=1
    )
    yield TestClient(app, raise_server_exceptions=False)
    app.dependency_overrides.pop(get_current_user, None)


class TestRoutesThatCannotAnswer:
    """Two of the four are fixed and now assert plainly; two still 500 and stay pinned.

    `/registry/search` (response_model wanted `total`, handler returned `total_matches`)
    and `/registry/{id}` (wanted `exercise_id`, returned {exercise, registry, has_video})
    were repaired on fix/outcomes-summary-no-data-truth. Their strict xfails XPASSed on
    the merge, which is the signal this file exists to produce, so they became ordinary
    assertions and their ledger rows were re-graded. age-adjustments and environment are
    unchanged and still pinned below.
    """

    @pytest.mark.parametrize(
        "path", ["/registry/search?query=squat", "/registry/NEURO_X", "/registry/neuro", "/registry/stats",
                 "/registry/cardiac/post-sternotomy?weeks_post_op=3"],
    )
    def test_the_specialty_registry_is_retired(self, client, path):
        """S9: the specialty-partitioned registry views (and the post-sternotomy week template)
        are retired; the canonical registry is browsed through /api/exercises/library."""
        r = client.get(f"/api/exercises{path}")
        assert r.status_code == 410, r.text
        assert "SPECIALTY_REGISTRY_RETIRED" in r.text

    @pytest.mark.parametrize("age", [8, 35, 70, 95])
    def test_age_adjustments_answers_for_any_age(self, client, age):
        """Was a strict xfail: AgeAdjustmentsResponse declared adjustments as a
        list while get_age_adjustments returns a mapping of scaling factors, so
        every age in 1..120 failed response validation and 500d. The model now
        declares Dict[str, float], and `age` -- which the handler also returned
        and the model also did not declare -- survives serialisation too."""
        r = client.get("/api/services/personalization/age-adjustments", params={"age": age})
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["age"] == age, f"the age asked about was dropped: {body}"
        assert body["adjustments"] is None, body
        assert body["status"] == "unavailable", body
        assert body["code"] == "PATIENT_SPECIFIC_RECOMMENDATION_REQUIRED", body


class TestParametersTheApiDocumentsButRejects:
    @staticmethod
    def _documented_values():
        schema = app.openapi()["paths"]["/api/services/personalization/environment"]["get"]
        description = next(
            p.get("description", "")
            for p in schema["parameters"]
            if p["name"] == "environment"
        )
        return [v.strip() for v in description.split(",") if v.strip()]

    def test_the_documented_values_are_the_ones_described(self):
        """Pins what the served OpenAPI actually promises, so the xfail is about code."""
        documented = self._documented_values()
        assert documented, "the environment parameter documents no values at all"
        assert "outdoor" in documented

    def test_every_documented_environment_is_accepted(self, client):
        """Was a strict xfail: the parameter documented home_basic, home_equipped,
        clinic_basic, clinic_full and outdoor, while EnvironmentType is
        {home, clinic, gym, outdoor} -- so the documentation and the
        implementation overlapped on exactly one value, and the three that worked
        were undocumented."""
        rejected = []
        for value in self._documented_values():
            r = client.get(
                "/api/services/personalization/environment",
                params={"environment": value},
            )
            if r.status_code != 200:
                rejected.append((value, r.status_code))
        assert not rejected, (
            f"documented values rejected: {rejected}; "
            f"EnvironmentType accepts {[e.value for e in EnvironmentType]}"
        )

    def test_the_environment_answer_carries_the_recommendation(self, client):
        """EnvironmentExercisesResponse declared only `exercises`, which the
        handler never returns, so every accepted request answered
        {"exercises": null} -- a 200 with no recommendation in it."""
        r = client.get(
            "/api/services/personalization/environment", params={"environment": "home"}
        )
        assert r.status_code == 200, r.text
        body = r.json()
        # The inputs are accepted but do not establish patient equipment or
        # evidence-grounded exercise suitability. Unavailable is not all-clear.
        assert body["environment"] == "home", body
        assert body["status"] == "unavailable", body
        assert body["code"] == "PATIENT_SPECIFIC_RECOMMENDATION_REQUIRED", body
        assert body["equipment"] is None and body["exercise_types"] is None, body
        assert body["avoid"] is None, body


class TestTheRegistryListing:
    def test_the_library_endpoint_does_paginate(self):
        """The counter-example that made the missing offset an omission rather than
        house style: this endpoint in the same module always took both."""
        params = {
            p["name"]
            for p in app.openapi()["paths"]["/api/exercises/library"]["get"]["parameters"]
        }
        assert {"offset", "limit"} <= params



class TestNoOtherRouteIsBornBroken:
    """Call every no-path-param GET. The 500 set must be exactly the known two."""

    def test_the_only_unconditional_500s_are_the_known_ones(self, client, monkeypatch):
        # This schema sweep exercises real handlers but not external provider
        # availability. Bound the PubMed adapter explicitly; the global offline
        # guard remains active for every unexpected network attempt.
        from app.services.rehab.pubmed_service import PubMedService

        async def no_articles(self, condition, intervention):
            return [], {}

        monkeypatch.setattr(PubMedService, "search", no_articles)

        def fill(p):
            sch = p.get("schema", {}) or {}
            if "default" in sch:
                return sch["default"]
            if sch.get("enum"):
                return sch["enum"][0]
            return {"integer": 1, "number": 1, "boolean": False}.get(sch.get("type"), "test")

        swept, five_hundreds = 0, set()
        for path, ops in app.openapi()["paths"].items():
            get = ops.get("get")
            if not get or "{" in path:
                continue
            if not get.get("responses", {}).get("200", {}).get("content"):
                continue
            params = get.get("parameters", [])
            if any(p.get("required") and p.get("in") != "query" for p in params):
                continue
            query = {
                p["name"]: fill(p)
                for p in params
                if p.get("required") and p.get("in") == "query"
            }
            swept += 1
            if client.get(path, params=query).status_code == 500:
                five_hundreds.add(path)

        assert swept > 200, f"the scan only reached {swept} routes; it is not scanning"
        assert five_hundreds == KNOWN_BROKEN_500, (
            f"the set of GET routes returning 500 changed.\n"
            f"  newly broken: {sorted(five_hundreds - KNOWN_BROKEN_500)}\n"
            f"  no longer broken (re-grade the ledger): "
            f"{sorted(KNOWN_BROKEN_500 - five_hundreds)}"
        )
