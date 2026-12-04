"""The settlement-authority trigger exactly as the migration chain installs it (v1149/v1150 load
alembic/frozen/settlement_authority_20261005.py). The engine carries no live copy: nothing on a
running path installs the trigger except those revisions, so tests install the same frozen SQL."""
from __future__ import annotations

import importlib.util
from pathlib import Path

_PATH = Path(__file__).resolve().parents[1] / "alembic" / "frozen" / "settlement_authority_20261005.py"
_spec = importlib.util.spec_from_file_location("alembic_frozen_settlement_authority_20261005", _PATH)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)

install_generation_settlement_authority = _module.install_generation_settlement_authority
remove_generation_settlement_authority = _module.remove_generation_settlement_authority
