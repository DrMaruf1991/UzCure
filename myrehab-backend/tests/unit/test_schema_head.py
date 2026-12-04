from types import SimpleNamespace

from sqlalchemy import create_engine, text


def test_schema_matches_only_when_nonempty_sets_are_equal() -> None:
    from app.db.schema_head import SchemaHeadStatus

    assert SchemaHeadStatus(frozenset({"v2"}), frozenset({"v2"})).matches is True
    assert SchemaHeadStatus(frozenset({"v2"}), frozenset({"v1"})).matches is False
    assert SchemaHeadStatus(frozenset({"v2"}), frozenset({"v2", "other"})).matches is False
    assert SchemaHeadStatus(frozenset(), frozenset()).matches is False


def test_expected_schema_heads_supports_multiple_heads(monkeypatch) -> None:
    from app.db import schema_head

    monkeypatch.setattr(
        schema_head.ScriptDirectory,
        "from_config",
        lambda _config: SimpleNamespace(get_heads=lambda: ["head_a", "head_b"]),
    )

    assert schema_head.expected_schema_heads() == frozenset({"head_a", "head_b"})


def test_expected_schema_heads_fails_closed_when_alembic_has_no_head(monkeypatch) -> None:
    from app.db import schema_head

    monkeypatch.setattr(
        schema_head.ScriptDirectory,
        "from_config",
        lambda _config: SimpleNamespace(get_heads=lambda: []),
    )

    assert schema_head.expected_schema_heads() == frozenset()


def test_missing_alembic_version_is_reported_as_no_applied_head() -> None:
    from app.db.schema_head import read_applied_schema_heads

    with create_engine("sqlite://").connect() as connection:
        assert read_applied_schema_heads(connection) == frozenset()


def test_all_applied_heads_are_read_without_mutation() -> None:
    from app.db.schema_head import read_applied_schema_heads

    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(255))"))
        connection.execute(
            text("INSERT INTO alembic_version (version_num) VALUES ('head_a'), ('head_b')")
        )

    with engine.connect() as connection:
        assert read_applied_schema_heads(connection) == frozenset({"head_a", "head_b"})


def test_get_schema_head_status_compares_image_and_database(monkeypatch) -> None:
    from app.db import schema_head

    monkeypatch.setattr(
        schema_head,
        "expected_schema_heads",
        lambda _config_path="alembic.ini": frozenset({"image_head"}),
    )
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alembic_version (version_num VARCHAR(255))"))
        connection.execute(text("INSERT INTO alembic_version VALUES ('old_head')"))
        status = schema_head.get_schema_head_status(connection)

    assert status.expected_heads == frozenset({"image_head"})
    assert status.applied_heads == frozenset({"old_head"})
    assert status.matches is False
