"""The minimum environment the bench needs, set before any `app` import.

The bench deliberately does NOT import `tests/conftest.py`. That module owns a
single SQLite file and refuses to start when another process holds it, which is
correct for the test suite and wrong for a measurement that has to be runnable
while the suite is running. The bench touches no database at all, so it declares
its own throwaway URL and never connects.

Every provider key here is a placeholder. The bench must never be able to spend
money, and a real key in the shell is overwritten rather than inherited — the
same rule the test bootstrap applies, for the same reason.
"""

from __future__ import annotations

import os

os.environ["MYREHAB_ENV_FILE"] = ""
os.environ.setdefault("ENVIRONMENT", "test")
os.environ["RATE_LIMIT_ENABLED"] = "false"
os.environ["DISABLE_RATE_LIMIT"] = "1"
os.environ.setdefault("NCBI_MAX_REQUESTS_PER_SECOND", "100000")
os.environ.setdefault("SECRET_KEY", "bench-only-secret-key-not-for-production-use!!")
os.environ.setdefault("ENCRYPTION_KEY_V1", "I1481cUgUuhB3wWew0a8edZ3SfGXNcpZDhcZPj_ir18=")
os.environ.setdefault("BLIND_INDEX_KEY_V1", "sUsCoDPYM7DguGCD4YwuwdxuUH8kryZx2hknOY70XcY=")
os.environ.setdefault("MYREHAB_SIGNING_KEY_V1", "bench-only-signing-key-not-for-production!!!")
os.environ.setdefault("CRON_SECRET", "bench-cron-secret-not-for-production-use")
os.environ.setdefault("PLAN_V2_MODEL", "claude-sonnet-4-6")
# A URL that satisfies validation and is never connected to. `bench_unused` is
# not a file the bench creates: nothing in this path opens a session.
os.environ.setdefault("DATABASE_URL", "sqlite:///bench_unused.db")
os.environ.setdefault("APP_DATABASE_URL", "")
os.environ.setdefault("DB_SSLMODE", "require")

# THE BENCH MUST NOT BE ABLE TO SPEND MONEY. A key that already looks like a
# placeholder is left alone; anything else is replaced, loudly.
for _key in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"):
    _value = os.environ.get(_key)
    if _value and not any(mark in _value.lower() for mark in ("test", "placeholder", "fake", "bench")):
        os.environ[_key] = f"{_key.lower()}-bench-placeholder-not-a-real-key"
        print(f"bench: neutralised a real-looking {_key}; the bench never calls a provider")
os.environ.setdefault("ANTHROPIC_API_KEY", "sk-ant-bench-placeholder-not-used")
