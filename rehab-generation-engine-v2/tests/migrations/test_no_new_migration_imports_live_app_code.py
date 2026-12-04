"""DD-9: no migration imports live application code; the frozen helpers never change.

A migration that imports `app.*` runs whatever that module says TODAY, not what it said
when the revision was written: a fresh database built from the chain got today's RLS
policies at v999, today's admission function at v1146 (E4-1), and so on, and a later edit
to the module silently changed an applied revision. The 28 revisions that did so now load
copies frozen on 2026-10-05 from alembic/frozen/ by path (RLS policy SQL, the API context
guard, the settlement authority, the ledger erasure, field encryption, the v1151 notice
render). The frozen copies are pinned here by content: a revision that needs different SQL
freezes a new file instead of editing one an applied revision used.

Equivalence was measured on PostgreSQL 16 (2026-10-05): the catalog of `upgrade head`
(columns, defaults, constraints, indexes, policies, RLS flags, functions, triggers, grants)
was identical before and after the rewrite, with FEATURE_FLAG_RLS_STRICT off and on.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "alembic" / "versions"
FROZEN = ROOT / "alembic" / "frozen"
_IMPORT = re.compile(r"^\s*(from\s+app[.\s]|import\s+app[.\s])", re.MULTILINE)

PINNED = {
    "generation_outcome_20261011.py": "57f568801f391585d204aeb0ba0f886f5212609e342f2a5dcdd3d02317b85f80",
    "owner_sources_20261009.py": "3fac628ad778389efc56ab967feb7e22d581f7d20029c703086ea0290962c9ed",
    "history_preservation_20261009.py": "ce5ca9ebe367da38bd8415a2965ec91711af7fd760ae80ff3978aa8b5a1f337f",
    "native_media_access_20261008.py": "c4922ce391ddcb6f2fc22c4b9223cec135c43f891b11f4565af396d5bd29303d",
    "native_catalogue_registration_20261008.py": "8822d7bac28a31545f4e14f9c207484f26567c442af6e3d57115a778a94d604f",
    "media_registration_20261008.py": "983dd707991d01379326a9d0dea489b3b4dda83a3fa91f36ab39712c234661ba",
    "encryption_20261005.py": "5bb469039e3d9102f5aae04a5021d5c6f78fdbc686ebc3b43a4e0ce3fbef0f84",
    "ledger_erasure_20261005.py": "5273946350130aba8f74b102f6655d6527a19396be30d2d4ac3eb1394a4cfeda",
    "notification_render_20261005.py": "ad7c375528f96d2294f66f7d0f45552ee2666ecc5261f28e3b556c7c79bf85ab",
    "rls_20261005.py": "6f030c19d92ece6d1291196632ea4a745a1b899fc860eed4cfd61c23c6f5228d",
    "rls_context_guard_20261005.py": "c7c0e6ebb2c87de82a38f56b5e458fafd863126cd694cd892e6c84f08da85408",
    "settlement_authority_20261005.py": "6d5f60d985a0f4a8fb6a9ce9f1452e11818c8bb8eb559d95aee2b3ce6973f68c",
    "source_permission_20261008.py": "904bd57b4dbfba65a45f502b0f65403d1f326b5b2ce61190ce1de052537ff0fa",
    "permission_erasure_20261008.py": "b2f887748eafd2e23bf9e47a9fc02b448ef851df4077c126474d0fd27dfc77b0",
    "permission_media_read_20261008.py": "567f5e2abeef619afe792b5dcf2b502a5be67226a8897d8955504b4d5d3529d5",
    "permission_case_use_20261008.py": "0f365eba260c116039e6de3c0eb9885d80f76bee27a8d6f73883177de28c4b8a",
    "permission_catalogue_read_20261008.py": "efa9e3741fe2fce75cc575c84152c3c41ed8289ddd62c2e05e45a9ec04e378a1",
}


def _importing(directory: Path) -> set[str]:
    return {
        path.name
        for path in directory.glob("*.py")
        if _IMPORT.search(path.read_text(encoding="utf-8"))
    }


def test_no_migration_imports_live_app_code():
    assert _importing(VERSIONS) == set()


def test_no_frozen_helper_imports_live_app_code():
    assert _importing(FROZEN) == set()


def test_the_frozen_helpers_are_unchanged():
    present = {path.name for path in FROZEN.glob("*.py")}
    assert present == set(PINNED), "a frozen helper was added or removed: pin it here"
    for name, digest in PINNED.items():
        content = (FROZEN / name).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(content).hexdigest() == digest, f"{name} was edited"
