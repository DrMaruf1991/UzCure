"""Every writer of a message's read state clears its notification (NOTIF-001).

The defect this guards was not one missing line, it was a rule that lived in
one of three places. `messages.py` marks messages read in three scopes — the
doctor's conversation GET, the patient's conversation GET, and the WebSocket
`mark_read` frame — and only the WebSocket one also cleared the matching
`Notification` rows. The badge and the conversation therefore disagreed
everywhere except over the socket.

A behavioural test cannot catch the FOURTH such scope somebody adds next year,
so this one reads the source. The first version of this guard only asked
whether the helper's NAME appeared somewhere in the same scope, in one file.
The external review supplied concrete ways to satisfy that without the
behaviour; every one of them is executed below and must now fail:

  * the call placed under `if False:`                  — unreachable
  * the call placed after an unconditional `return`    — unreachable
  * the call made with a literal id list               — not the ids just read
  * a direct `msg.read_at = ...` in another module     — never parsed before
  * a bulk `query(Message).update({"read_at": ...})`   — no `mark_read` call
  * raw `UPDATE messages SET read_at`                  — not Python at all

What is checked, over EVERY module in `app/` that imports the `Message` model:
a scope that writes message read state must contain a REACHABLE call to
`mark_message_notifications_read` whose `message_ids` argument is derived from
names bound in that scope rather than written out literally.

The scan is bounded to modules that import `Message` because no other module
can write `Message.read_at` through the ORM. Raw SQL is caught separately, by
text, across all of `app/`.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[2] / "app"

CLEARS_NOTIFICATIONS = "mark_message_notifications_read"
IDS_KEYWORD = "message_ids"

# The model method is the definition of the write, not a caller of the rule.
MODEL_FILE = APP / "models" / "message.py"

# Raw SQL that writes the column, anywhere in app/. There is none today; the
# assertion exists so that adding one is a deliberate act with this rule in
# front of the author.
_RAW_SQL_WRITE = re.compile(r"UPDATE\s+messages\b[^;]*?\bread_at\s*=", re.IGNORECASE | re.DOTALL)


def _app_modules() -> list[Path]:
    return sorted(p for p in APP.rglob("*.py") if p.is_file())


def _imports_message_model(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("models.message"):
            if any(alias.name == "Message" for alias in node.names):
                return True
    return False


def _reachable(body: list[ast.stmt]):
    """Statements that can actually run, at this statement-list level.

    Stops at the first unconditional terminator and skips a branch guarded by a
    constant-false test. This is what turns "the call appears in the scope"
    into "the call runs".
    """
    for stmt in body:
        if isinstance(stmt, ast.If) and isinstance(stmt.test, ast.Constant):
            yield from _reachable(stmt.body if stmt.test.value else stmt.orelse)
            continue
        yield stmt
        if isinstance(stmt, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
            return


def _own_scope(node: ast.AST):
    """Nodes of `node`'s own scope, excluding nested function bodies.

    A nested helper is judged on its own body rather than credited with its
    parent's calls — which is how the WebSocket frame is judged.
    """
    body = getattr(node, "body", None)
    if isinstance(body, list):
        children = list(_reachable(body))
    else:
        children = [c for c in ast.iter_child_nodes(node)]
    for field in ("orelse", "finalbody", "handlers"):
        extra = getattr(node, field, None)
        if isinstance(extra, list):
            children.extend(extra)
    for child in children:
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        yield child
        yield from _own_scope(child)


def _writes_message_read_state(nodes: list[ast.AST]) -> bool:
    for node in nodes:
        # msg.mark_read()
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "mark_read"
        ):
            return True
        # msg.read_at = ...
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Attribute) and t.attr == "read_at" for t in targets):
                return True
        # db.query(Message)....update({"read_at": ...})
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "update"
            and any(
                isinstance(arg, ast.Dict)
                and any(isinstance(k, ast.Constant) and k.value == "read_at" for k in arg.keys)
                for arg in node.args
            )
            and "Message" in ast.dump(node.func)
        ):
            return True
    return False


def _clears_with_derived_ids(nodes: list[ast.AST]) -> bool:
    for node in nodes:
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        if name != CLEARS_NOTIFICATIONS:
            continue
        ids = next((kw.value for kw in node.keywords if kw.arg == IDS_KEYWORD), None)
        if ids is None:
            continue
        # The ids must come from the code that did the reading. A list written
        # out by hand is by construction not the messages this scope just read.
        if any(isinstance(n, ast.Name) for n in ast.walk(ids)):
            return True
    return False


def _offending_scopes(source: str) -> list[str]:
    """Scopes in `source` that write message read state without the cascade."""
    tree = ast.parse(source)
    if not _imports_message_model(tree):
        return []
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        nodes = list(_own_scope(node))
        if _writes_message_read_state(nodes) and not _clears_with_derived_ids(nodes):
            offenders.append(f"{node.name} (line {node.lineno})")
    return offenders


def _writer_scopes(source: str) -> list[str]:
    tree = ast.parse(source)
    if not _imports_message_model(tree):
        return []
    return [
        node.name
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and _writes_message_read_state(list(_own_scope(node)))
    ]


def test_every_scope_that_marks_messages_read_clears_the_notifications():
    offenders: list[str] = []
    writers: list[str] = []
    for path in _app_modules():
        if path == MODEL_FILE:
            continue  # the model method is the write, not a caller of the rule
        source = path.read_text(encoding="utf-8")
        writers += [f"{path.name}::{scope}" for scope in _writer_scopes(source)]
        offenders += [f"{path.name}::{scope}" for scope in _offending_scopes(source)]

    assert len(writers) >= 3, (
        "expected at least the three known message-read scopes (doctor "
        f"conversation GET, patient conversation GET, WebSocket mark_read); found {writers}. "
        "If a read path was renamed or removed, update this guard deliberately."
    )
    assert not offenders, (
        "these scopes write a message's read state but leave the matching "
        f"notifications unread — the badge and the conversation will disagree: {offenders}"
    )


def test_no_raw_sql_writes_the_message_read_column():
    """A raw UPDATE bypasses the ORM and every scope check above it."""
    culprits = [
        path.name
        for path in _app_modules()
        if _RAW_SQL_WRITE.search(path.read_text(encoding="utf-8"))
    ]
    assert not culprits, (
        "raw SQL writes messages.read_at, which no ORM-level guard can see; "
        f"route it through the read paths so the notification cascade runs: {culprits}"
    )


# ---------------------------------------------------------------------------
# The guard's own guard. Each way of satisfying the previous name-presence
# check without the behaviour is executed here and must be caught.
# ---------------------------------------------------------------------------

_PREAMBLE = "from app.models.message import Message\n\n"

_REFERENCE = (
    _PREAMBLE
    + """
def read_conversation(db, user, messages):
    incoming = [m.id for m in messages]
    for msg in messages:
        msg.mark_read()
    mark_message_notifications_read(db, user_id=user.id, message_ids=incoming)
    db.commit()
"""
)

_COUNTEREXAMPLES = {
    "no call at all": """
def read_conversation(db, user, messages):
    for msg in messages:
        msg.mark_read()
    db.commit()
""",
    "call unreachable under if False": """
def read_conversation(db, user, messages):
    incoming = [m.id for m in messages]
    for msg in messages:
        msg.mark_read()
    if False:
        mark_message_notifications_read(db, user_id=user.id, message_ids=incoming)
    db.commit()
""",
    "call after an unconditional return": """
def read_conversation(db, user, messages):
    incoming = [m.id for m in messages]
    for msg in messages:
        msg.mark_read()
    return messages
    mark_message_notifications_read(db, user_id=user.id, message_ids=incoming)
""",
    "call with a hand-written id list": """
def read_conversation(db, user, messages):
    for msg in messages:
        msg.mark_read()
    mark_message_notifications_read(db, user_id=user.id, message_ids=[999])
    db.commit()
""",
    "direct read_at assignment with no cascade": """
def some_background_job(db, user, messages):
    for msg in messages:
        msg.read_at = utcnow()
    db.commit()
""",
    "bulk update of read_at with no cascade": """
def bulk_mark(db, ids):
    db.query(Message).filter(Message.id.in_(ids)).update(
        {"read_at": utcnow()}, synchronize_session=False
    )
    db.commit()
""",
}


def test_the_reference_implementation_passes_the_guard():
    assert _offending_scopes(_REFERENCE) == []
    assert _writer_scopes(_REFERENCE) == ["read_conversation"]


@pytest.mark.parametrize("label", sorted(_COUNTEREXAMPLES))
def test_each_way_of_faking_the_cascade_is_caught(label):
    source = _PREAMBLE + _COUNTEREXAMPLES[label]
    assert _writer_scopes(source), f"the guard did not even see the writer: {label}"
    assert _offending_scopes(source), (
        f"the guard accepted a scope that never clears notifications: {label}"
    )


def test_the_raw_sql_check_catches_a_raw_update(tmp_path):
    sample = tmp_path / "rogue.py"
    sample.write_text(
        'db.execute(text("UPDATE messages SET read_at = now() WHERE id = :i"))',
        encoding="utf-8",
    )
    assert _RAW_SQL_WRITE.search(sample.read_text(encoding="utf-8"))
