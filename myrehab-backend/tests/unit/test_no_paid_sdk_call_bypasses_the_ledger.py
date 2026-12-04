"""D4 ratchet: no paid provider SDK call in the application bypasses a write-ahead ledger,
and no provider client hides retries.

Every physical request must be reserved before it is sent: host calls through
app.services.llm_usage_ledger (`_ledgered`, `_ledgered_embedding`,
`ledger_call`), engine calls through the recording leaf
(features/plan_generation/infrastructure/call_recorder.py, embedding_provider.py,
whose adapters are wrapped by that leaf). A new direct SDK call, or a client built
with the SDK's default retries (2 hidden requests per call), fails here.
"""

from __future__ import annotations

import ast
import pathlib

APP = pathlib.Path(__file__).resolve().parents[2] / "app"

# Calls that put a paid request on the wire.
_SDK_CALLS = (
    ("chat", "completions", "create"),
    ("messages", "create"),
    ("messages", "stream"),
    ("embeddings", "create"),
    ("models", "generate_content"),
    ("responses", "create"),
)
# Wrappers that reserve the ledger row before calling what they are given.
_LEDGER_WRAPPERS = {"_ledgered", "_ledgered_embedding", "ledger_call"}
# Engine adapters: each is the inner leaf of a recording provider that reserves
# the row before delegating (call_recorder.RecordingLLMProvider,
# embedding_provider.RecordingEmbeddingProvider).
_ENGINE_LEAF_ADAPTERS = {
    "features/plan_generation/infrastructure/openai_provider.py",
    "features/plan_generation/infrastructure/embedding_provider.py",
}
_CLIENTS = {"AsyncOpenAI", "OpenAI", "AsyncAnthropic", "Anthropic"}


def _chain(node: ast.AST) -> tuple[str, ...]:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return tuple(reversed(parts))


def _python_files():
    for path in APP.rglob("*.py"):
        rel = path.relative_to(APP).as_posix()
        if "/tests/" in rel or rel.startswith("tests/"):
            continue
        yield rel, ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _parents(tree: ast.AST) -> dict[ast.AST, ast.AST]:
    return {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}


def _inside_ledger_wrapper(node: ast.AST, parents: dict[ast.AST, ast.AST]) -> bool:
    current = node
    while current in parents:
        current = parents[current]
        if isinstance(current, ast.Call):
            func = current.func
            name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
            if name in _LEDGER_WRAPPERS:
                return True
        if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)) and current.name in {
            "_stream_final", "_tool_final",
        }:
            # A local coroutine factory whose only use is as a ledger wrapper argument.
            return any(
                isinstance(use, ast.Call)
                and isinstance(use.func, ast.Name)
                and use.func.id in _LEDGER_WRAPPERS
                and any(isinstance(arg, ast.Name) and arg.id == current.name for arg in use.args)
                for use in ast.walk(parents.get(current, current))
            )
    return False


def test_every_paid_sdk_call_is_inside_a_write_ahead_ledger():
    unledgered = []
    for rel, tree in _python_files():
        if rel in _ENGINE_LEAF_ADAPTERS:
            continue
        parents = _parents(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                chain = _chain(node.func)
                if any(chain[-len(sdk):] == sdk for sdk in _SDK_CALLS) and not _inside_ledger_wrapper(node, parents):
                    unledgered.append(f"{rel}:{node.lineno} {'.'.join(chain)}")
    assert unledgered == [], f"paid SDK calls that reach the wire with no ledger row: {unledgered}"


def test_no_provider_client_hides_retries():
    hidden = []
    for rel, tree in _python_files():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                name = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
                if name in _CLIENTS:
                    retries = next((kw.value for kw in node.keywords if kw.arg == "max_retries"), None)
                    if not (isinstance(retries, ast.Constant) and retries.value == 0):
                        hidden.append(f"{rel}:{node.lineno} {name}")
    assert hidden == [], f"provider clients built with SDK-hidden retries: {hidden}"
