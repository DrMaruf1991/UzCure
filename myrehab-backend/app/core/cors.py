from __future__ import annotations

import logging
import re
from urllib.parse import urlsplit

# Durable progress uses the responding server's Date to avoid client clock
# skew. Listing a readable response header does not widen allowed origins.
CLINICAL_EXPOSED_HEADERS = ["X-Request-ID", "Date", "Retry-After", "ETag"]


logger = logging.getLogger(__name__)


# Environments in which a browser page on the developer's own machine may make
# credentialed calls. Anything else -- production, staging, an unset or unknown
# ENVIRONMENT -- is treated as a deployed API.

# The project's own domain. Allowed with credentials in every environment.
PROJECT_CORS_ORIGIN_REGEX = r"^https://([a-z0-9-]+\.)?uzcure\.com$"

# Loopback origins (any port): localhost, *.localhost, 127.0.0.0/8, [::1].
LOOPBACK_ORIGIN_REGEX = (
    r"^https?://(localhost|[a-z0-9.-]+\.localhost|127(\.\d{1,3}){3}|\[::1\])(:\d+)?$"
)

# Development default: the project domain plus loopback on any port, so the
# local web preview (127.0.0.1:3102) and agent previews (127.0.0.1:3201-3206)
# work without listing every port.
DEVELOPMENT_CORS_ORIGIN_REGEX = f"{LOOPBACK_ORIGIN_REGEX}|{PROJECT_CORS_ORIGIN_REGEX}"

# Kept for callers that import the old name: the deployed (non-development)
# built-in set. It used to contain loopback on any port plus every
# *.azurestaticapps.net and myrehab-frontend*.onrender.com host, which granted
# credentialed CORS in production to any page on a user's own machine and to
# hosts on shared hosting that anyone can register. Hosts outside uzcure.com
# must now be listed exactly in CORS_ORIGINS.
DEFAULT_CORS_ORIGIN_REGEX = PROJECT_CORS_ORIGIN_REGEX

# Development-only CORS_ORIGINS fallback when the variable is unset.
DEVELOPMENT_DEFAULT_CORS_ORIGINS = (
    "http://localhost:3000,http://localhost:8080,http://localhost:5173,http://127.0.0.1:3000"
)


def allows_loopback_origins(environment: str | None = None) -> bool:
    """Only a declared local/test process may grant loopback origins (S1).

    `environment` is accepted for call-site compatibility and decides nothing: the
    declared DEPLOYMENT_CLASS does (app.core.deployment_class.real_deployment)."""
    from app.core.deployment_class import real_deployment

    return not real_deployment()


def is_loopback_origin(origin: str) -> bool:
    return re.fullmatch(LOOPBACK_ORIGIN_REGEX, origin.strip().lower()) is not None


def build_allow_origin_regex(env_regex: str | None, environment: str | None = "production") -> str:
    """Combine an operator-supplied origin regex with the environment's built-in set.

    The operator regex only ADDS origins (a stale narrow override once replaced
    the built-in set and broke the live SPA login). Outside development/test the
    combined regex is prefixed with a negative lookahead, so no operator regex can
    grant a loopback origin to a deployed API.
    """
    development = allows_loopback_origins(environment)
    default = DEVELOPMENT_CORS_ORIGIN_REGEX if development else PROJECT_CORS_ORIGIN_REGEX
    env = (env_regex or "").strip()
    combined = f"(?:{env})|(?:{default})" if env and env != default else default
    if development:
        return combined
    return f"(?!{LOOPBACK_ORIGIN_REGEX})(?:{combined})"


def cors_policy(
    environment: str | None, origins_csv: str | None, env_regex: str | None
) -> tuple[list[str], str]:
    """The exact origins and origin regex a CORSMiddleware may use in ``environment``.

    Used by both composition roots (app.main and app.bootstrap.mobile_app) so the
    web and mobile APIs cannot drift apart.
    """
    development = allows_loopback_origins(environment)
    if origins_csv is None:
        origins_csv = DEVELOPMENT_DEFAULT_CORS_ORIGINS if development else ""
    origins = parse_cors_origins(origins_csv)
    if "*" in origins:
        logger.error("CORS_ORIGINS contains '*' with allow_credentials=True - removing wildcard")
        origins = [origin for origin in origins if origin != "*"]
    if not development:
        dropped = [origin for origin in origins if is_loopback_origin(origin)]
        if dropped:
            logger.error(
                "CORS_ORIGINS lists loopback origins outside development/test - ignoring %s",
                dropped,
            )
            origins = [origin for origin in origins if origin not in dropped]
    return origins, build_allow_origin_regex(env_regex, environment)


def parse_cors_origins(origins_csv: str) -> list[str]:
    """
    Parse comma-separated CORS origins and normalize into exact origin format.

    Normalization rules:
    - trims whitespace and surrounding quotes
    - strips trailing slash
    - drops path/query/fragment and keeps only scheme://netloc
    - lowercases scheme and host
    - de-duplicates while preserving order
    """
    normalized: list[str] = []
    seen: set[str] = set()

    for raw in origins_csv.split(","):
        candidate = raw.strip().strip("\"'").rstrip("/")
        if not candidate:
            continue

        parsed = urlsplit(candidate)
        if not parsed.scheme or not parsed.netloc:
            logger.warning("Skipping invalid CORS origin: %s", raw)
            continue

        origin = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
        if origin in seen:
            continue

        seen.add(origin)
        normalized.append(origin)

    return normalized
