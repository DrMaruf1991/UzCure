"""CI guard: an `async def` route handler must not do blocking DB I/O on the
event loop. FastAPI runs `async def` handlers ON the loop, so a synchronous
SQLAlchemy call (db.query/commit/execute/... over blocking psycopg2) freezes
every concurrent request for its duration.

Rule enforced here (the proven-safe, recurrence-killing invariant):
    if an async route handler contains a blocking `db.*` call, it MUST contain
    at least one `await` (i.e. it is genuinely async). A handler that does
    blocking DB work with ZERO await is mislabeled and must be a plain `def`
    so Starlette runs it in the threadpool.

This catches the exact class fixed in the v1010 hardening (the plan
save/approval/exercises/plans handlers). Newly added mislabeled handlers fail
this test before they can ship.
"""

import ast
import glob
import os
from pathlib import Path

_HTTP = {"get", "post", "put", "patch", "delete"}  # websocket handlers stay async
_DB_BLOCK = {
    "query",
    "commit",
    "execute",
    "add",
    "refresh",
    "flush",
    "delete",
    "scalar",
    "scalars",
    "add_all",
    "merge",
    "bulk_save_objects",
}
_BACKEND = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))


def _is_route(deco: ast.AST) -> bool:
    f = deco.func if isinstance(deco, ast.Call) else deco
    return isinstance(f, ast.Attribute) and f.attr in _HTTP


def _has_await(node: ast.AST) -> bool:
    return any(isinstance(x, ast.Await) for x in ast.walk(node))


def _does_blocking_db(node: ast.AST) -> bool:
    for x in ast.walk(node):
        if (
            isinstance(x, ast.Call)
            and isinstance(x.func, ast.Attribute)
            and x.func.attr in _DB_BLOCK
        ):
            recv = x.func.value
            name = getattr(recv, "id", None) or getattr(recv, "attr", None)
            if name and ("db" in str(name).lower() or "session" in str(name).lower()):
                return True
    return False


def test_no_async_route_handler_blocks_the_event_loop():
    offenders = []
    # Scan the ENTIRE app package (not just app/api + app/features): the prior
    # roots excluded app/main.py, which let an async route handler with blocking
    # DB and no await ship undetected. `app/**/*.py` with recursive=True also
    # matches app/main.py (** matches zero directories), so this closes the class.
    roots = [
        os.path.join(_BACKEND, "app"),
    ]
    files = []
    for r in roots:
        files += glob.glob(os.path.join(r, "**", "*.py"), recursive=True)
    for path in files:
        try:
            tree = ast.parse(open(path, encoding="utf-8").read())
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.AsyncFunctionDef) and any(
                _is_route(d) for d in node.decorator_list
            ):
                if _does_blocking_db(node) and not _has_await(node):
                    rel = Path(os.path.relpath(path, _BACKEND)).as_posix()
                    offenders.append(f"{rel}::{node.name} (line {node.lineno})")
    assert not offenders, (
        "async route handlers do blocking DB I/O with no await (make them `def`, "
        "or offload the DB call via run_in_threadpool):\n  " + "\n  ".join(sorted(offenders))
    )


# ---------------------------------------------------------------------------
# P2-T1: no dependency or route does blocking database work on the event loop.
#
# The test above only catches handlers with ZERO awaits. Every authenticated
# request ran get_current_user on the loop, awaits and all: two SELECTs and a
# COMMIT per two-second poll, which froze the process whenever the pool made a
# checkout wait (durability review F1).
# ---------------------------------------------------------------------------

_SESSION_IO = {
    "query",
    "execute",
    "scalar",
    "scalars",
    "get",
    "commit",
    "flush",
    "refresh",
    "rollback",
    "merge",
    "bulk_save_objects",
}
# Constructors that only store the Session. Their awaited methods do the I/O
# through db_in_thread; test_awaited_database_work_stays_off_the_event_loop.py
# holds the classes added by P2-T15 to that.
_SESSION_FREE_CONSTRUCTORS = {
    "SqlJobRepo",
    "SqlPlanWriter",
    "SqlActivationTransaction",
    "SqlPatientRepo",
    "RetractionWatchdog",
    # route() stages and commits through db_in_thread. Push delivery then claims
    # and records each push on threadpool sessions of its own and sends with no
    # session (P2-T17). Its sync route_sync is flagged by _loop_calls.
    "UnifiedNotificationRouter",
    # send_notification and send_task_reminder do their queries and both
    # commits through db_in_thread (P2-T18); the tier-2 and digest jobs await them.
    "NotificationService",
    # search, its only method, runs the MeSH lookup and the retraction filter
    # through db_in_thread (P2-T18); the journal-feed job awaits it.
    "PubMedService",
    # ingest_for_specialty dedupes and commits through db_in_thread (P2-T18),
    # held by test_scheduled_jobs_stay_off_the_event_loop.py.
    "EBIngestionService",
}
# The exemptions above cover a constructor, not a class. These sync methods of
# the exempt classes do Session I/O, so a call to one is flagged whatever the
# receiver is called (review M5). The P2-T15 repositories' sync methods are
# not listed: they are called only inside db_in_thread callables.
_SESSION_METHODS = {
    "route_sync",  # UnifiedNotificationRouter
    "stage",  # UnifiedNotificationRouter: flush, savepoint and reads
    "prepare_retry",  # NotificationService
    "_resolve_user_timezone",  # NotificationService
    "get_updates_for_doctor",  # EBIngestionService
}
_ROUTE_DECORATORS = _HTTP | {"head", "options", "api_route", "websocket"}

# Routes that still block the loop. A RATCHET, not an allowance: the test fails
# when an entry stops offending (delete it) and when any function not listed
# starts. P2-T15 emptied it; keep it empty.
_LEGACY_ON_LOOP: frozenset[str] = frozenset()


def _names_session(node: ast.AST) -> bool:
    name = (getattr(node, "id", None) or getattr(node, "attr", None) or "").lower()
    return "db" in name or "session" in name


def _decorated_as_route(fn: ast.AsyncFunctionDef) -> bool:
    for deco in fn.decorator_list:
        target = deco.func if isinstance(deco, ast.Call) else deco
        if isinstance(target, ast.Attribute) and target.attr in _ROUTE_DECORATORS:
            return True
    return False


def _dependency_targets(trees: dict) -> tuple[set, set]:
    """Names passed to Depends(...) directly, and factories called inside it."""
    plain, factories = set(), set()
    for tree in trees.values():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id in ("Depends", "Security")
                and node.args
            ):
                target = node.args[0]
                if isinstance(target, ast.Call):
                    factory = target.func
                    factories.add(getattr(factory, "id", None) or getattr(factory, "attr", None))
                else:
                    plain.add(getattr(target, "id", None) or getattr(target, "attr", None))
    return plain, factories


def _loop_calls(fn: ast.AsyncFunctionDef):
    """Blocking Session work in `fn` that is neither awaited nor inside a nested
    `def`/`lambda` (those are what db_in_thread and run_in_threadpool receive).
    Nested `async def` bodies ARE scanned: awaiting them runs them on the loop."""
    awaited = {id(node.value) for node in ast.walk(fn) if isinstance(node, ast.Await)}
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        if isinstance(node, ast.Call) and id(node) not in awaited:
            func = node.func
            if isinstance(func, ast.Attribute) and (
                (func.attr in _SESSION_IO and _names_session(func.value))
                # Session I/O on an exempt class's session, whatever the
                # receiver is named: the constructor exemption must not hide it.
                or func.attr in _SESSION_METHODS
            ):
                yield node.lineno, ast.unparse(func)
            else:
                callee = getattr(func, "id", None) or getattr(func, "attr", None)
                arguments = list(node.args) + [keyword.value for keyword in node.keywords]
                if callee not in _SESSION_FREE_CONSTRUCTORS and any(
                    isinstance(argument, ast.Name) and argument.id in ("db", "session")
                    for argument in arguments
                ):
                    yield node.lineno, f"{callee}(db)"
        stack.extend(ast.iter_child_nodes(node))


def _registered_route_names(trees: dict) -> set[str]:
    """Handler names wired via ``add_api_route`` / ``add_api_websocket_route``
    instead of a decorator, e.g. ``app/main.py:967`` mounts
    ``mdt_chat_websocket`` with no ``@router...`` for the decorator scan to see."""
    names: set[str] = set()
    for tree in trees.values():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("add_api_route", "add_api_websocket_route")
            ):
                for arg in list(node.args) + [keyword.value for keyword in node.keywords]:
                    name = getattr(arg, "id", None) or getattr(arg, "attr", None)
                    if name:
                        names.add(name)
    return names


def _import_aliases(trees: dict) -> dict[str, str]:
    """Local name -> real def name for ``from module import real as local``, so
    a registered or awaited name imported under an alias still resolves."""
    aliases: dict[str, str] = {}
    for tree in trees.values():
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                for alias in node.names:
                    if alias.asname:
                        aliases[alias.asname] = alias.name
    return aliases


def _module_level_async_defs(trees: dict) -> dict[str, list[ast.AsyncFunctionDef]]:
    """Every top-level ``async def`` under app/, by name.

    A name defined in two files keeps both. Keeping only the first let
    admin_vector_search.py::embed_guideline_chunks resolve its awaited
    namesake in vector_evidence_search.py to the route itself, so the
    helper's queries were never scanned.
    """
    by_name: dict[str, list[ast.AsyncFunctionDef]] = {}
    for tree in trees.values():
        for node in tree.body:
            if isinstance(node, ast.AsyncFunctionDef):
                by_name.setdefault(node.name, []).append(node)
    return by_name


def _awaited_helper_names(fn: ast.AsyncFunctionDef) -> set[str]:
    """Names this function calls with ``await NAME(...)`` directly, e.g.
    ``await _send_password_reset_otp(...)`` -> ``{"_send_password_reset_otp"}``.
    """
    names: set[str] = set()
    for node in ast.walk(fn):
        if isinstance(node, ast.Await) and isinstance(node.value, ast.Call):
            callee = node.value.func
            name = getattr(callee, "id", None) or getattr(callee, "attr", None)
            if name:
                names.add(name)
    return names


def _on_loop_offenders() -> dict[str, list]:
    trees = {}
    for path in glob.glob(os.path.join(_BACKEND, "app", "**", "*.py"), recursive=True):
        try:
            trees[path] = ast.parse(open(path, encoding="utf-8").read())
        except SyntaxError:
            continue
    plain, factories = _dependency_targets(trees)
    aliases = _import_aliases(trees)
    registered = {aliases.get(name, name) for name in _registered_route_names(trees)}
    helpers_by_name = _module_level_async_defs(trees)
    found: dict[str, list] = {}
    for path, tree in trees.items():
        parents = {
            id(child): parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)
        }
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.AsyncFunctionDef):
                continue
            parent = parents.get(id(fn))
            in_scope = (
                _decorated_as_route(fn)
                or fn.name in plain
                or fn.name in registered
                or (isinstance(parent, ast.FunctionDef) and parent.name in factories)
            )
            if not in_scope:
                continue
            hits = list(_loop_calls(fn))
            # One level into an awaited module-level helper: a route that only
            # does `await _helper(...)` has moved the blocking work out of
            # sight, not off the loop (e.g. auth.py::forgot_password awaits
            # _send_password_reset_otp, which calls create_sms_job(db, ...)).
            for helper_name in _awaited_helper_names(fn):
                for helper in helpers_by_name.get(aliases.get(helper_name, helper_name), []):
                    if helper is not fn:
                        hits.extend(_loop_calls(helper))
            if hits:
                found[f"{Path(os.path.relpath(path, _BACKEND)).as_posix()}::{fn.name}"] = hits
    return found


def test_a_route_sync_call_on_the_loop_is_flagged_like_session_io():
    """UnifiedNotificationRouter is exempt as a constructor, but route_sync
    stages and commits on the router's session, and stage flushes, opens a
    savepoint and reads on it (re-review O4). Called on the loop they block;
    handed to db_in_thread they do not."""
    handler = ast.parse(
        "async def handler(db, event):\n"
        "    UnifiedNotificationRouter(db).route_sync(event)\n"
        "    router.stage(event, prepare_push=True)\n"
        "    await db_in_thread(lambda: UnifiedNotificationRouter(db).route_sync(event))\n"
        "    await db_in_thread(lambda: router.stage(event))\n"
    ).body[0]
    assert sorted(line for line, _ in _loop_calls(handler)) == [2, 3]


def test_an_exempt_class_s_sync_session_methods_are_still_flagged():
    """Review M5: exempting a constructor must not hide the class's sync
    methods that use its session. Called on the loop they block; handed to a
    thread they do not."""
    handler = ast.parse(
        "async def handler(db, notif, doctor_id):\n"
        "    NotificationService(db).prepare_retry(notif)\n"
        "    NotificationService(db)._resolve_user_timezone(1)\n"
        "    EBIngestionService(db).get_updates_for_doctor(doctor_id)\n"
        "    await db_in_thread(lambda: NotificationService(db).prepare_retry(notif))\n"
    ).body[0]
    assert sorted(line for line, _ in _loop_calls(handler)) == [2, 3, 4]


def test_no_async_dependency_or_route_touches_the_database_on_the_event_loop():
    found = _on_loop_offenders()
    new = {key: hits for key, hits in found.items() if key not in _LEGACY_ON_LOOP}
    cleared = sorted(_LEGACY_ON_LOOP - set(found))
    assert not new, (
        "blocking database work on the event loop (hand it to db_in_thread or "
        "run_in_threadpool, or make the function a plain def):\n  "
        + "\n  ".join(f"{key} {hits[:3]}" for key, hits in sorted(new.items()))
    )
    assert not cleared, (
        "these no longer block the loop; delete them from _LEGACY_ON_LOOP:\n  "
        + "\n  ".join(cleared)
    )


# ---------------------------------------------------------------------------
# P2-T18: no scheduled job does blocking database work on the event loop.
#
# AsyncIOScheduler runs every coroutine job on the application's event loop,
# so a job's synchronous Session work stalls every request the process serves,
# for up to pool_timeout (30 s) when the pool makes a checkout wait. A plain
# `def` job runs in a worker thread instead.
# ---------------------------------------------------------------------------

_SCHEDULER = os.path.join(_BACKEND, "app", "services", "background_scheduler.py")

# Scheduled jobs that still block the loop. A RATCHET, like _LEGACY_ON_LOOP:
# it fails when an entry stops offending and when a job not listed starts.
# P2-T18 froze 41 of the 48 registered jobs here and emptied it; keep it empty.
_LEGACY_SCHEDULED_ON_LOOP: frozenset[str] = frozenset()


def _app_trees() -> dict:
    trees = {}
    for path in glob.glob(os.path.join(_BACKEND, "app", "**", "*.py"), recursive=True):
        try:
            trees[path] = ast.parse(open(path, encoding="utf-8").read())
        except SyntaxError:
            continue
    return trees


def _on_the_loop(fn):
    """Nodes of `fn` that run when it does: not inside a nested def or lambda."""
    stack = list(fn.body)
    while stack:
        node = stack.pop()
        if isinstance(node, (ast.FunctionDef, ast.Lambda, ast.ClassDef)):
            continue
        yield node
        stack.extend(ast.iter_child_nodes(node))


def _is_session_local(node) -> bool:
    return isinstance(node, ast.Call) and getattr(node.func, "id", None) == "SessionLocal"


def _scheduled_loop_calls(fn):
    """_loop_calls, plus the SessionLocal() use it misses: I/O on a session
    SessionLocal() opened, however the variable is named, and close(), which
    hands the connection back (a ROLLBACK when a transaction is open).
    Opening one does no I/O: messages.py::_notify_on_own_session opens it on
    the loop and uses and closes it only in the threadpool."""
    opened = set()
    for node in _on_the_loop(fn):
        pairs = []
        if isinstance(node, ast.Assign):
            pairs = [(node.value, target) for target in node.targets]
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            pairs = [(item.context_expr, item.optional_vars) for item in node.items]
        opened |= {t.id for v, t in pairs if _is_session_local(v) and isinstance(t, ast.Name)}
    awaited = {id(node.value) for node in ast.walk(fn) if isinstance(node, ast.Await)}
    hits = set(_loop_calls(fn))
    for node in _on_the_loop(fn):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        receiver, attr = node.func.value, node.func.attr
        if id(node) in awaited or attr not in _SESSION_IO | {"close"}:
            continue
        if (
            _is_session_local(receiver)
            or getattr(receiver, "id", None) in opened
            or (attr == "close" and _names_session(receiver))
        ):
            hits.add((node.lineno, ast.unparse(node.func)))
    return sorted(hits, reverse=True)


_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _defs_in_scope(path: str, trees: dict) -> dict:
    """Name -> (path, def) for a module's top-level defs and the defs it
    imports by name (``from app.x import f``, at any depth)."""
    tree = trees.get(path)
    if tree is None:
        return {}
    scope = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            source = os.path.join(_BACKEND, *node.module.split(".")) + ".py"
            for d in getattr(trees.get(source), "body", []):
                for alias in node.names:
                    if isinstance(d, _DEFS) and d.name == alias.name:
                        scope[alias.asname or alias.name] = (source, d)
    scope.update({node.name: (path, node) for node in tree.body if isinstance(node, _DEFS)})
    return scope


def _scheduled_jobs(scheduler_path: str, trees: dict) -> tuple[dict, list]:
    """``path::name`` -> (path, def) of every callable the scheduler module
    hands to ``add_job``; and the registered names that resolve to no def."""
    scope = _defs_in_scope(scheduler_path, trees)
    jobs, unresolved = {}, []
    for node in ast.walk(trees[scheduler_path]):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "add_job"
        ):
            continue
        target = node.args[0] if node.args else None
        target = target or next((k.value for k in node.keywords if k.arg == "func"), None)
        if getattr(target, "id", None) in scope:
            path, fn = scope[target.id]
            jobs[f"{Path(os.path.relpath(path, _BACKEND)).as_posix()}::{fn.name}"] = (path, fn)
        else:
            unresolved.append(ast.unparse(target) if target else ast.unparse(node))
    return jobs, unresolved


def _scheduled_on_loop_offenders(scheduler_path: str, trees: dict) -> tuple[dict, list]:
    jobs, unresolved = _scheduled_jobs(scheduler_path, trees)
    aliases = _import_aliases(trees)
    helpers_by_name = _module_level_async_defs(trees)
    found: dict[str, list] = {}
    for key, (path, fn) in jobs.items():
        if not isinstance(fn, ast.AsyncFunctionDef):
            continue  # AsyncIOExecutor runs a plain def in a worker thread
        hits = list(_scheduled_loop_calls(fn))
        # One level into an awaited module-level helper, as for routes: the
        # digest jobs are one-line awaits of _doctor_digest_dispatch.
        for helper_name in _awaited_helper_names(fn):
            for helper in helpers_by_name.get(aliases.get(helper_name, helper_name), []):
                if helper is not fn:
                    hits.extend(_scheduled_loop_calls(helper))
        # And one level into a plain def it calls on the loop: the whole body
        # runs there (missed_task_sweeper_job calls sweep_missed_tasks_sync()).
        scope = _defs_in_scope(path, trees)
        for node in _on_the_loop(fn):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                helper = scope.get(node.func.id, (None, None))[1]
                if isinstance(helper, ast.FunctionDef):
                    hits.extend(_scheduled_loop_calls(helper))
        if hits:
            found[key] = hits
    return found, unresolved


def test_a_new_scheduled_job_with_session_work_on_the_loop_is_caught():
    """Registrations are read from the scheduler module, not listed here, so a
    job added tomorrow is scanned tomorrow. A plain def runs in a thread; the
    same body as a coroutine, or called from one, does not."""
    path = os.path.join(_BACKEND, "app", "services", "synthetic_scheduler.py")
    source = [
        "def start_scheduler():",
        "    scheduler.add_job(new_job, 'interval', minutes=5)",
        "    scheduler.add_job(func=offloaded_job, trigger='interval', minutes=5)",
        "    scheduler.add_job(threaded_job, 'interval', minutes=5)",
        "    scheduler.add_job(wrapper_job, 'interval', minutes=5)",
        "    scheduler.add_job(own_session_job, 'interval', minutes=5)",
        "    scheduler.add_job(renamed_job, 'interval', minutes=5)",
        "    scheduler.add_job(missing_job, 'interval', minutes=5)",
        "async def new_job():",
        "    db = SessionLocal()",
        "    try:",
        "        rows = db.query(Row).all()",
        "        await send(rows)",
        "    finally:",
        "        db.close()",
        "async def offloaded_job():",
        "    rows = await db_in_fresh_session(SessionLocal, lambda db: db.query(Row).all())",
        "    await send(rows)",
        "def threaded_job():",
        "    with SessionLocal() as db:",
        "        db.query(Row).all()",
        "async def wrapper_job():",
        "    threaded_job()",
        "async def own_session_job():",
        "    db = SessionLocal()",
        "    try:",
        "        await notify_async(db, 'event')",
        "    finally:",
        "        await db_in_thread(db.close)",
        "async def renamed_job():",
        "    s = SessionLocal()",
        "    s.execute(text('DELETE FROM rows'))",
    ]
    line = {text.strip(): number for number, text in enumerate(source, 1)}

    found, unresolved = _scheduled_on_loop_offenders(path, {path: ast.parse("\n".join(source))})

    rel = "app/services/synthetic_scheduler.py"
    assert found == {
        f"{rel}::new_job": [
            (line["db.close()"], "db.close"),
            (line["rows = db.query(Row).all()"], "db.query"),
        ],
        f"{rel}::wrapper_job": [(line["db.query(Row).all()"], "db.query")],
        f"{rel}::renamed_job": [(line["s.execute(text('DELETE FROM rows'))"], "s.execute")],
    }
    assert unresolved == ["missing_job"]


def test_no_scheduled_job_touches_the_database_on_the_event_loop():
    found, unresolved = _scheduled_on_loop_offenders(_SCHEDULER, _app_trees())
    assert not unresolved, f"registered jobs the scan cannot find: {unresolved}"
    new = {key: hits for key, hits in found.items() if key not in _LEGACY_SCHEDULED_ON_LOOP}
    cleared = sorted(_LEGACY_SCHEDULED_ON_LOOP - set(found))
    assert not new, (
        "scheduled jobs doing blocking database work on the event loop (make the "
        "job a plain def, or move each database section into db_in_fresh_session):\n  "
        + "\n  ".join(f"{key} {hits[:3]}" for key, hits in sorted(new.items()))
    )
    assert not cleared, (
        "these jobs no longer block the loop; delete them from "
        "_LEGACY_SCHEDULED_ON_LOOP:\n  " + "\n  ".join(cleared)
    )
