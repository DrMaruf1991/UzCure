"""Building the reduced app must not mutate the existing full application."""


def _operations(app) -> set[tuple[str, str]]:
    from fastapi.routing import APIRoute

    operations: set[tuple[str, str]] = set()

    def walk(routes, prefix: str = "") -> None:
        for route in routes:
            if isinstance(route, APIRoute):
                for method in route.methods or ():
                    if method in {"GET", "POST", "PUT", "PATCH", "DELETE"}:
                        operations.add((method, prefix + route.path))
                continue
            original = getattr(route, "original_router", None)
            if original is not None and hasattr(original, "routes"):
                walk(original.routes, prefix + getattr(original, "prefix", ""))

    walk(app.routes)
    return operations


def test_mobile_construction_does_not_shrink_or_mutate_full_routes() -> None:
    """Sharing router objects must not remove or rewrite routes on the legacy app."""
    from app.main import app as full_app

    before = _operations(full_app)

    from app.bootstrap.mobile_app import create_mobile_app

    mobile_app = create_mobile_app()
    after = _operations(full_app)

    assert after == before
    assert len(after) >= 500
    # The full app's lazy included-router wrapper exposes source-router paths
    # during introspection; the existing auth-coverage gate uses the same shape.
    assert ("GET", "/users") in after
    assert ("POST", "/jobs") in after
    assert ("GET", "/plan-workspace") in after
    assert len(_operations(mobile_app)) < len(after)
