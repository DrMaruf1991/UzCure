"""The migration chain is one line, and its tip is named in one tracked file.

Measured 2026-10-08: three branches each added a revision on top of
v1204_native_media_access (v1205_daily_log_reviews, v1205_rows_name_their_build,
v1206_native_catalogue_registration). Each branch, alone, had exactly one head, so
the single-head check (tests/migrations/test_v1181_plan_job_plain_projections.py)
passed on every branch; git merged the three revision files without a conflict
because they are different files; the integrated tree had three heads. Boot ran
`upgrade heads` (applied all three in an order alembic chooses), while
`alembic upgrade head` (gates, deploys) refused.

The divergence was invisible until after the merge because nothing two parallel
revisions both had to change. `alembic/HEAD` is that thing: every new revision
rewrites its single line, so two branches that each add a revision conflict in git
at merge time, before any tree with two heads exists. These tests hold the file to
the chain and the chain to one line from the cutoff on.
"""
from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

ROOT = Path(__file__).resolve().parents[2]
HEAD_FILE = ROOT / "alembic" / "HEAD"
# Historical merge revisions (v837, v1001) predate this rule; from here on the
# chain may neither branch nor merge.
LINEAR_FROM = "v1204_native_media_access"


def _script() -> ScriptDirectory:
    config = Config(str(ROOT / "alembic.ini"))
    config.set_main_option("script_location", str(ROOT / "alembic"))
    return ScriptDirectory.from_config(config)


def _linear_section(script: ScriptDirectory):
    """Every revision at or after LINEAR_FROM, keyed by id."""
    revisions = {rev.revision: rev for rev in script.walk_revisions()}
    section, frontier = {}, [LINEAR_FROM]
    while frontier:
        rid = frontier.pop()
        if rid in section:
            continue
        section[rid] = revisions[rid]
        frontier.extend(revisions[rid].nextrev)
    return section


def test_the_chain_has_exactly_one_head():
    heads = _script().get_heads()
    assert len(heads) == 1, f"the migration chain has {len(heads)} heads: {sorted(heads)}"


def test_the_head_file_names_the_only_head():
    named = HEAD_FILE.read_text(encoding="utf-8").strip()
    assert _script().get_heads() == [named], (
        f"alembic/HEAD names {named!r}; a new revision must rewrite alembic/HEAD to its own id"
    )


def test_no_revision_after_the_cutoff_branches_or_merges():
    offenders = []
    for rid, rev in sorted(_linear_section(_script()).items()):
        if len(rev.nextrev) > 1:
            offenders.append(f"{rid} has {len(rev.nextrev)} children: {sorted(rev.nextrev)}")
        if rid != LINEAR_FROM and not isinstance(rev.down_revision, str):
            offenders.append(f"{rid} revises {rev.down_revision!r}: renumber onto the tip, do not merge")
    assert offenders == []


def test_revision_numbers_increase_along_the_line():
    """The numeric prefix tells a reader the order: v1205 < v1206 < v1207 along down_revision."""
    script = _script()
    section = _linear_section(script)
    rid, seen = LINEAR_FROM, []
    while True:
        seen.append(int(rid[1:].split("_", 1)[0]))
        children = section[rid].nextrev
        if not children:
            break
        (rid,) = children
    assert seen == sorted(set(seen)), f"revision numbers along the chain: {seen}"
