"""No reader shows a stored notification's English copy to a ru/uz/uz-Cyrl reader.

THE ROOT (workstream N, LIVE preview 2026-10-09): the router stores a row's
title/body rendered once in English, beside `template_key`/`template_params`.
Doctor Today, GET /notifications/, the territorial alert queue, the inbox's alert
rows and the /alerts lists each decided for themselves what to show; Today, the
nurse list and the territorial queue returned the stored English to every reader,
while the bell rendered the same rows correctly.
`app.services.notification_reading.reader_text` is now the one rule.

The guard: in app/api and app/services, a function that receives a
`Notification` may read its `.title`/`.body` only as the fallback arguments of
`render(...)` / `reader_text(...)`, or inside the one function that owns the
untemplated-row fallback for Today (`doctor_today._reader_text`). It proves it
bites on the pre-fix Today code on every run, so it cannot pass vacuously.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OWNERS = {
    # Today's fallback for an untemplated row (the canonical `reason` column).
    ("app/services/doctor_today.py", "_reader_text"),
    # Renders a templated row through render(); the stored copy only for an
    # untemplated one - the same rule, kept in place because the engine's
    # w6-3-notice-readers.patch rewrites this function at assembly.
    ("app/api/endpoints/doctor_notifications.py", "_render_item_strings"),
    # Alert rows are untemplated by construction (alert_compat.create_alert
    # stores the reporter's own words and no template_key); the engine's
    # w6-3 patch owns this file's feed at assembly.
    ("app/api/endpoints/inbox.py", "_alert_to_item"),
}

PRE_FIX_TODAY = '''
def _item_from_notification(n: Notification) -> Dict[str, Any]:
    return {"title": n.title, "reason": n.reason or n.body}
'''


def stored_text_reads(source: str, rel: str) -> list[str]:
    tree = ast.parse(source)
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or (rel, fn.name) in OWNERS:
            continue
        params = {
            a.arg for a in fn.args.args + fn.args.kwonlyargs
            if a.annotation is not None and (
                getattr(a.annotation, "id", None) == "Notification"
                or getattr(a.annotation, "attr", None) == "Notification"
                or (isinstance(a.annotation, ast.Constant) and a.annotation.value == "Notification"))
        }
        if not params:
            continue
        parents = {child: node for node in ast.walk(fn) for child in ast.iter_child_nodes(node)}
        for node in ast.walk(fn):
            if not (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                    and node.value.id in params and node.attr in ("title", "body")
                    and isinstance(node.ctx, ast.Load)):
                continue
            up, rendered = parents.get(node), False
            while up is not None and up is not fn:
                if isinstance(up, ast.Call) and (getattr(up.func, "id", None) or getattr(up.func, "attr", None)) in ("render", "reader_text"):
                    rendered = True
                    break
                up = parents.get(up)
            if not rendered:
                found.append(f"{rel}:{node.lineno} {fn.name} reads {node.value.id}.{node.attr}")
    return found


def test_the_guard_flags_the_pre_fix_today_reader():
    assert len(stored_text_reads(PRE_FIX_TODAY, "app/services/doctor_today.py")) == 2


def test_every_notification_reader_renders_for_the_reader():
    offenders = []
    for folder in ("app/api", "app/services"):
        for path in sorted((ROOT / folder).rglob("*.py")):
            rel = path.relative_to(ROOT).as_posix()
            offenders += stored_text_reads(path.read_text(encoding="utf-8"), rel)
    assert offenders == [], "\n".join(offenders)
