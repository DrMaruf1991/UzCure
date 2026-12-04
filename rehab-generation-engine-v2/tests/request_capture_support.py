"""Capture every provider request of one offline bench generation, as the wire would carry it.

Run as a module in a fresh interpreter (`python -m tests.request_capture_support`) so a
test can compare two processes started with different PYTHONHASHSEED values: any set or
dict iteration that leaks into a request shows up as a byte difference. Prints one JSON
document: per call, the LLMRequest fields and the OpenAI Responses keyword arguments the
adapter builds from it (the provider is a capturing fake; nothing leaves the process).
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import sys

# The wall-clock budget of a call is time, not content: excluded from the comparison.
TIME_FIELDS = frozenset({"deadline_s", "timeout", "generation_deadline_monotonic", "job_deadline_monotonic"})


def _plain(value):
    try:
        json.dumps(value)
        return value
    except TypeError:
        return repr(value)


async def _wire_kwargs(request) -> dict:
    from app.features.plan_generation.infrastructure.openai_provider import OpenAILLMProvider
    from tests.features.plan_generation.infrastructure.test_openai_responses_structured import (
        _Client,
        _response,
    )

    client = _Client(_response({}))
    try:
        await OpenAILLMProvider(client=client, api_key="test", rehab_fast_enabled=True).call_with_tool(request)
    except Exception:  # noqa: BLE001 - only the request the adapter built is wanted
        pass
    kwargs = dict(client.responses.kwargs or {})
    return {key: _plain(value) for key, value in sorted(kwargs.items()) if key not in TIME_FIELDS}


def capture() -> list[dict]:
    from tests.bench import candidate_hooks
    from tests.bench.schema_double import SchemaDrivenProvider
    from tests.unit.test_repair_gate_does_not_hold_on_bookkeeping import _run

    candidate_hooks.AUTHORED_STATEMENT_COUNT = 12
    requests = []

    def capturing(hook):
        def wrapped(req, value):
            requests.append(req)
            return hook(req, value)

        return wrapped

    _run(SchemaDrivenProvider(hooks={k: capturing(v) for k, v in candidate_hooks.HOOKS.items()}))
    out = []
    for request in requests:
        fields = {
            f.name: _plain(getattr(request, f.name))
            for f in dataclasses.fields(request)
            if f.name not in TIME_FIELDS
        }
        out.append({"request": fields, "wire": asyncio.run(_wire_kwargs(request))})
    return out


if __name__ == "__main__":
    # UTF-8 bytes whatever the console code page: the parent decodes UTF-8, and a cp1251 console cannot encode
    # every Cyrillic letter the four-language requests carry (U+0400 crashed the child on Windows, 2026-10-05).
    sys.stdout.buffer.write(json.dumps(capture(), ensure_ascii=False, sort_keys=True).encode("utf-8"))
