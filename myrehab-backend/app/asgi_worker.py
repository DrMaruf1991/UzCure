"""Gunicorn worker that does not announce the server implementation.

Uvicorn writes its own `Server: uvicorn` header at the ASGI server layer, AFTER
application middleware has run — so a middleware assignment cannot replace it,
it only adds a second one. Verified live on 2026-08-31: production returned

    Server: uvicorn
    Server: UzCure

once the header was set in `SecurityHeadersMiddleware`. The banner has to be
suppressed where it is written.

`SecurityHeadersMiddleware` still sets `Server: UzCure`, so a response carries
exactly one header, naming nothing about the stack or its version.

Lives beside the app rather than in `app/workers/`, which is a package for
background workers (sms, education news) and is a different concept.
"""

from __future__ import annotations

from uvicorn.workers import UvicornWorker


class UzCureUvicornWorker(UvicornWorker):
    """UvicornWorker with the server banner off.

    `forwarded_allow_ips` mirrors the gunicorn flag: the backend is reachable
    only through nginx (no host port), so X-Forwarded-For is trusted and rate
    limiting plus audit key on the real client IP.
    """

    CONFIG_KWARGS = {
        "server_header": False,
        "forwarded_allow_ips": "*",
    }
