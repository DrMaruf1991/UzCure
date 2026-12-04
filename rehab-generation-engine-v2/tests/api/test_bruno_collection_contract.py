"""The Bruno collection must describe the same API the service mounts.

A hand-checked API collection rots quietly: the request that still says
``/api/patient/progress`` looks identical to one that is correct, and the mobile
developer only finds out at the 404. So the collection is generated
(``scripts/generate_bruno_collection.py``) and this test is the lock -- add a
mobile route without regenerating and it fails here, in the backend suite, not
in someone else's afternoon.

``Bruno/`` is owned generated source, included in a plain host archive. Missing
collection bytes refuse verification instead of silently disabling this lock.

Deliberately parsed with a regex rather than Bruno's own grammar: that parser is
a Node package, and a pytest run must not depend on ``npm install``. The three
lines this reads (``meta.name``, the method block, ``url``) are the stable part
of the format.
"""

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
COLLECTION = REPO / "Bruno"
CONTRACT = REPO / "contracts" / "mobile-api-contract.json"
GENERATOR = REPO / "scripts" / "generate_bruno_collection.py"

_REQUEST = re.compile(r"^(get|post|put|patch|delete) \{\n  url: (\S+)", re.M)

@pytest.fixture(autouse=True)
def required_owned_collection():
    assert (COLLECTION / "bruno.json").is_file(), "Required owned Bruno artifact is absent from the candidate"


def test_the_owned_collection_matches_the_actual_api_composition():
    """Regenerate from the real mounted OpenAPI, separately from committed bytes."""
    checked = subprocess.run(
        [sys.executable, str(GENERATOR), "--check"], cwd=REPO,
        capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert checked.returncode == 0, checked.stdout + checked.stderr


def _generator():
    spec = importlib.util.spec_from_file_location("bruno_gen", GENERATOR)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# The one folder a human owns. It is deliberately outside every check here: the
# whole point of Sandbox is that you can point a request anywhere while you work.
SANDBOX = "99 Sandbox"


def _request_files() -> list[Path]:
    return [
        path
        for path in sorted(COLLECTION.rglob("*.bru"))
        if path.name not in {"folder.bru", "collection.bru"}
        and "environments" not in path.parts
        and SANDBOX not in path.parts
    ]


def _operations() -> set[tuple[str, str]]:
    """(METHOD, contract path) for every request in the collection."""
    inverse = {value: "{" + name + "}" for name, value in _generator().PATH_VARS.items()}
    found: set[tuple[str, str]] = set()
    for path in _request_files():
        match = _REQUEST.search(path.read_text(encoding="utf-8"))
        assert match, f"{path.name} has no method/url block"
        method, url = match.group(1).upper(), match.group(2)
        url = url.replace("{{baseUrl}}", "").split("?")[0]
        for variable, placeholder in inverse.items():
            url = url.replace(variable, placeholder)
        if url.startswith("/health"):
            continue  # operational probes, deliberately outside the contract
        found.add((method, url))
    return found


def _contract() -> list[dict]:
    return json.loads(CONTRACT.read_text(encoding="utf-8"))["operations"]


def test_the_collection_covers_every_contract_operation_and_nothing_else() -> None:
    """The set equality is the whole point: neither a gap nor an invention."""
    expected = {(o["method"], o["path"]) for o in _contract()}
    actual = _operations()
    assert actual == expected, (
        f"missing from Bruno/: {sorted(expected - actual)}; "
        f"not in the contract: {sorted(actual - expected)}. "
        "Run: python3 scripts/generate_bruno_collection.py"
    )


def test_each_request_carries_the_token_its_role_requires() -> None:
    """A doctor request holding the patient token 401s for an invisible reason."""
    roles = {(o["method"], o["path"]): o["required_role"] for o in _contract()}
    inverse = {value: "{" + name + "}" for name, value in _generator().PATH_VARS.items()}
    for path in _request_files():
        text = path.read_text(encoding="utf-8")
        match = _REQUEST.search(text)
        method, url = match.group(1).upper(), match.group(2)
        url = url.replace("{{baseUrl}}", "").split("?")[0]
        for variable, placeholder in inverse.items():
            url = url.replace(variable, placeholder)
        if url.startswith("/health"):
            continue
        role = roles[(method, url)]
        auth = re.search(r"^  auth: (\w+)$", text, re.M).group(1)
        if role == "public":
            assert auth == "none", f"{path.name}: public endpoint should not send a token"
        elif role == "authenticated":
            # Inherits the collection's {{accessToken}} -- whoever signed in last.
            assert auth == "inherit", f"{path.name}: expected the inherited token"
        else:
            assert auth == "bearer", f"{path.name}: expected an explicit {role} token"
            token = re.search(r"^  token: (\S+)$", text, re.M).group(1)
            assert token == f"{{{{{role}AccessToken}}}}", f"{path.name} sends {token}"


def test_every_folder_is_ordered_so_the_runner_signs_in_first() -> None:
    """Bruno runs folders by `seq`; auth has to come before what it authorises."""
    seqs = {}
    for folder in COLLECTION.rglob("folder.bru"):
        text = folder.read_text(encoding="utf-8")
        assert re.search(r"^  name: (.+)$", text, re.M), f"{folder} has no name"
        seqs[folder.parent.relative_to(COLLECTION).as_posix()] = int(
            re.search(r"^  seq: (\d+)$", text, re.M).group(1)
        )
    assert seqs["01 Auth and Session"] < seqs["02 Patient App"]
    assert seqs["01 Auth and Session"] < seqs["03 Doctor App"]
    assert seqs["01 Auth and Session"] < seqs["04 Caregiver App"]
    top_level = {name: seq for name, seq in seqs.items() if "/" not in name and name != SANDBOX}
    assert len(set(top_level.values())) == len(top_level), f"duplicate seq: {top_level}"


def test_no_credential_was_ever_written_into_the_collection() -> None:
    """Environments are committed; passwords live in the gitignored .env."""
    assert (COLLECTION / ".gitignore").read_text(encoding="utf-8").startswith(".env")
    assert not (COLLECTION / ".env").exists() or ".env" in (COLLECTION / ".gitignore").read_text(
        encoding="utf-8"
    )
    # A password field is fine; a password VALUE is not. Anything that is not a
    # `<Placeholder>` or a `{{template}}` is a secret somebody typed in.
    secret = re.compile(
        r'"(?:password|confirm_password|new_password|token|otp[a-z_]*)":\s*"([^"]*)"'
    )
    for path in list(COLLECTION.rglob("*.bru")):
        text = path.read_text(encoding="utf-8")
        for value in secret.findall(text):
            assert value == "" or value.startswith(("<", "{{")), (
                f"{path.name} has a literal secret: {value!r}"
            )
        assert not re.search(r"\+998\d{9}", text), f"{path.name} has a real phone number"
