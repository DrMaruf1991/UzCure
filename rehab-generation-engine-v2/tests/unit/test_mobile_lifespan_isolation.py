"""The mobile lifecycle owns security/read caches, never singleton workers."""

from fastapi.testclient import TestClient


def test_mobile_lifespan_runs_only_mobile_initialization_and_cleanup(monkeypatch) -> None:
    """Adding a scheduler/plan-worker call to mobile startup would duplicate production work."""
    from app.bootstrap import mobile_lifespan
    from app.bootstrap.mobile_app import create_mobile_app

    events: list[str] = []

    monkeypatch.setattr(
        mobile_lifespan,
        "validate_mobile_security",
        lambda: events.append("security"),
    )
    monkeypatch.setattr(
        mobile_lifespan,
        "setup_secure_logging",
        lambda: events.append("logging"),
    )
    monkeypatch.setattr(
        mobile_lifespan,
        "preload_mobile_read_cache",
        lambda: events.append("read_cache") or {"status": "ok"},
    )
    monkeypatch.setattr(
        mobile_lifespan,
        "close_mobile_resources",
        lambda: events.append("cleanup"),
    )

    def forbidden_owner() -> None:
        raise AssertionError("the mobile lifecycle started a full-service owner")

    monkeypatch.setattr("app.services.background_scheduler.start_scheduler", forbidden_owner)
    monkeypatch.setattr(
        "app.features.plan_generation.jobs.worker.start_job_dispatcher",
        forbidden_owner,
    )
    monkeypatch.setattr(
        "app.features.plan_generation.jobs.recovery.recover_orphaned_jobs",
        forbidden_owner,
    )
    monkeypatch.setattr(
        "app.features.plan_generation.infrastructure.llm_factory.run_llm_preflight",
        forbidden_owner,
    )
    monkeypatch.setattr("app.seeds.seed_eb_content.seed_eb_content", forbidden_owner)
    monkeypatch.setattr("app.workers.sms_worker.run_worker_forever", forbidden_owner)
    monkeypatch.setattr("app.scripts.create_missing_tables.main", forbidden_owner)
    monkeypatch.setattr("alembic.command.upgrade", forbidden_owner)

    app = create_mobile_app()
    with TestClient(app) as client:
        assert client.get("/health/live").status_code == 200

    assert events == ["security", "logging", "read_cache", "cleanup"]
    assert app.state.service_role == "mobile_api"
    assert app.state.mobile_read_cache == {"status": "ok"}
