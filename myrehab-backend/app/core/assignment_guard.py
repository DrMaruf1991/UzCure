"""Make the RUNNING system state whether assignment queries are guarded.

WHY THIS EXISTS
---------------
Every claim about `doctor_patient` authorization in this codebase has so far
rested on STATIC analysis — grep, then an AST census. Both were wrong at least
once: the grep over-reported 82 defective sites when 3 were, and it cleared
`/clinic-patients` incorrectly in the other direction. Static analysis cannot see
a filter composed at runtime, a query built by a helper, or a raw SQL string.

So this observes the SQL that is ACTUALLY EXECUTED. Every statement touching
`doctor_patient` is classified as guarded or unguarded, and the counts are
exposed on `/health`. The condition of the system is then an asserted fact per
deployment rather than a conclusion from reading code.

WHAT COUNTS AS UNGUARDED
    a statement that references `doctor_patient` AND constrains it to a live
    assignment (`status = 'active'`) but does NOT also require
    `episode_ended_at IS NULL`.

A query with no status constraint is NOT flagged: analytics over historical
assignments are legitimate and deliberately unfiltered. Flagging those would
make the signal noise, and a metric nobody trusts is not instrumentation.

DELIBERATELY OBSERVE-ONLY. This never blocks a query. The database CHECK
constraint `ck_doctor_patient_active_episode_open` is the enforcement; this is
the detector that tells you when the assumption behind 90 filters stops holding.
Raising here would turn a reporting gap into an outage.
"""

from __future__ import annotations

import logging
import re
import threading
from typing import Any

logger = logging.getLogger(__name__)

_TABLE = "doctor_patient"
# The placeholder shape depends on the DRIVER, not on our code. A first version
# of this regex accepted only `:name` and `'active'` — it matched NOTHING on a
# real ORM query (sqlite emits `?`, psycopg2 emits `%(status_1)s`) and the
# detector reported a permanent, false all-clear. Caught by its own test.
_STATUS_LITERAL = re.compile(r"status\s*(?:=|IN)\s*\(?\s*'active'", re.I)
_STATUS_PARAM = re.compile(
    r"status\s*(?:=|IN)\s*\(?\s*(?:(?P<pos>\?|%s)|%\((?P<py>\w+)\)s|:(?P<colon>\w+))",
    re.I,
)
_POSITIONAL_PARAM = re.compile(r"\?|(?<!%)%s")
_EPISODE_GUARD = re.compile(r"episode_ended_at\s+IS\s+NULL", re.I)
_WRITE_STATEMENT = re.compile(
    r'\b(?:UPDATE|DELETE)\s+(?:ONLY\s+)?(?:(?:"?\w+"?)\.)?"?doctor_patient"?(?!\w)',
    re.I,
)
_INSERT_STATEMENT = re.compile(r"^\s*(?:WITH\b[\s\S]*?\b)?INSERT\s+INTO\s+doctor_patient\b", re.I)
_WHERE = re.compile(r"\bWHERE\b", re.I)

# Literals are scrubbed from anything published: a WHERE clause can carry
# patient and clinic identifiers, and /health is not a place for them.
_NUM_LITERAL = re.compile(r"\d+")
_STR_LITERAL = re.compile(r"'[^']*'")

_lock = threading.Lock()
_stats: dict[str, Any] = {"observed": 0, "guarded": 0, "unguarded": 0, "samples": []}
_MAX_SAMPLES = 5


def _fingerprint(sql: str) -> str:
    """A short, non-sensitive shape of the statement. Parameters are NEVER
    included — bound values can carry patient and clinic identifiers."""
    compact = " ".join(sql.split())
    where = compact.lower().find(" where ")
    frag = compact[where : where + 220] if where != -1 else compact[:220]
    frag = _STR_LITERAL.sub("'?'", frag)
    return _NUM_LITERAL.sub("?", frag)


def _mask_comments(sql: str) -> str:
    """Replace SQL comments with spaces while preserving offsets and literals."""
    chars = list(sql)
    quote: str | None = None
    index = 0
    while index < len(chars):
        char = chars[index]
        next_char = chars[index + 1] if index + 1 < len(chars) else ""
        if quote:
            if char == quote:
                if next_char == quote:
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            index += 1
            continue
        if char == "-" and next_char == "-":
            while index < len(chars) and chars[index] not in "\r\n":
                chars[index] = " "
                index += 1
            continue
        if char == "/" and next_char == "*":
            chars[index] = chars[index + 1] = " "
            index += 2
            comment_depth = 1
            while index < len(chars) and comment_depth:
                if index + 1 < len(chars) and chars[index] == "/" and chars[index + 1] == "*":
                    chars[index] = chars[index + 1] = " "
                    comment_depth += 1
                    index += 2
                    continue
                if index + 1 < len(chars) and chars[index] == "*" and chars[index + 1] == "/":
                    chars[index] = chars[index + 1] = " "
                    comment_depth -= 1
                    index += 2
                    continue
                if chars[index] not in "\r\n":
                    chars[index] = " "
                index += 1
            continue
        index += 1
    return "".join(chars)


def _mask_single_quoted_literals(sql: str) -> str:
    """Mask SQL string literals but retain double-quoted identifiers and offsets."""
    chars = list(sql)
    index = 0
    while index < len(chars):
        if chars[index] != "'":
            index += 1
            continue
        escape_string = (
            index > 0
            and chars[index - 1] in "Ee"
            and (index < 2 or not (chars[index - 2].isalnum() or chars[index - 2] in "_$"))
        )
        chars[index] = " "
        index += 1
        while index < len(chars):
            if escape_string and chars[index] == "\\":
                chars[index] = " "
                if index + 1 < len(chars) and chars[index + 1] not in "\r\n":
                    chars[index + 1] = " "
                index += 2
                continue
            if chars[index] == "'":
                chars[index] = " "
                if index + 1 < len(chars) and chars[index + 1] == "'":
                    chars[index + 1] = " "
                    index += 2
                    continue
                index += 1
                break
            if chars[index] not in "\r\n":
                chars[index] = " "
            index += 1
    return "".join(chars)


def _nesting_depth(sql: str, end: int) -> int:
    """Return parenthesis depth at an offset, excluding quoted/comment text."""
    depth = 0
    quote: str | None = None
    line_comment = False
    block_comment = False
    index = 0
    while index < end:
        char = sql[index]
        next_char = sql[index + 1] if index + 1 < end else ""
        if line_comment:
            line_comment = char not in "\r\n"
        elif block_comment:
            if char == "*" and next_char == "/":
                block_comment = False
                index += 1
        elif quote:
            if char == quote:
                if next_char == quote:
                    index += 1
                else:
                    quote = None
        elif char == "-" and next_char == "-":
            line_comment = True
            index += 1
        elif char == "/" and next_char == "*":
            block_comment = True
            index += 1
        elif char in ("'", '"'):
            quote = char
        elif char == "(":
            depth += 1
        elif char == ")" and depth:
            depth -= 1
        index += 1
    return depth


def _top_level_where(sql: str, start: int, scope_depth: int) -> re.Match[str] | None:
    """Find the write's WHERE, ignoring comments, strings and nested subqueries."""
    depth = scope_depth
    quote: str | None = None
    line_comment = False
    block_comment = False
    index = start
    while index < len(sql):
        char = sql[index]
        next_char = sql[index + 1] if index + 1 < len(sql) else ""
        if line_comment:
            line_comment = char not in "\r\n"
            index += 1
            continue
        if block_comment:
            if char == "*" and next_char == "/":
                block_comment = False
                index += 2
            else:
                index += 1
            continue
        if quote:
            if char == quote:
                if next_char == quote:
                    index += 2
                    continue
                quote = None
            index += 1
            continue
        if char == "-" and next_char == "-":
            line_comment = True
            index += 2
            continue
        if char == "/" and next_char == "*":
            block_comment = True
            index += 2
            continue
        if char in ("'", '"'):
            quote = char
            index += 1
            continue
        if char == "(":
            depth += 1
        elif char == ")" and depth:
            depth -= 1
            if depth < scope_depth:
                return None
        elif depth == scope_depth and sql[index : index + 5].casefold() == "where":
            before = sql[index - 1] if index else " "
            after = sql[index + 5] if index + 5 < len(sql) else " "
            if not (before.isalnum() or before == "_") and not (after.isalnum() or after == "_"):
                return _WHERE.match(sql, index)
        index += 1
    return None


def _parameter_is_active(
    match: re.Match[str], parameters: Any, sql: str, predicate_offset: int
) -> bool:
    """Resolve the status placeholder without treating every bind as active."""
    if parameters is None:
        return False
    name = match.group("py") or match.group("colon")
    position = None
    if match.group("pos"):
        placeholder_offset = predicate_offset + match.start("pos")
        position = len(_POSITIONAL_PARAM.findall(sql[:placeholder_offset]))
    batches = parameters if isinstance(parameters, list) else [parameters]
    for batch in batches:
        if isinstance(batch, dict):
            values = [batch.get(name)] if name else batch.values()
        elif isinstance(batch, (tuple, list)):
            values = [batch[position]] if position is not None and position < len(batch) else []
        else:
            values = [batch]
        if any(str(value).casefold() == "active" for value in values if value is not None):
            return True
    return False


def _filters_active(predicate: str, parameters: Any, sql: str, predicate_offset: int) -> bool:
    if _STATUS_LITERAL.search(predicate):
        return True
    match = _STATUS_PARAM.search(predicate)
    return bool(match and _parameter_is_active(match, parameters, sql, predicate_offset))


def observe(sql: str, parameters: Any = None) -> None:
    """Classify one executed statement. Cheap: two regexes on a substring match."""
    if not isinstance(sql, str):
        raise TypeError("sql must be a string")
    uncommented = _mask_comments(sql)
    structure = _mask_single_quoted_literals(uncommented)
    if _TABLE not in structure.lower():
        return

    # INSERT/UPSERT statements do not filter an existing live assignment set.
    if _INSERT_STATEMENT.match(structure):
        return

    # UPDATE statements commonly assign ``status = 'active'`` in their SET
    # clause. That is a state transition, not a live-assignment authorization
    # predicate. The original whole-statement regex classified those writes as
    # unguarded reads and permanently poisoned the cluster counter. For writes,
    # inspect only the WHERE predicate; SELECT statements still include JOIN/ON
    # predicates and therefore retain the detector's full read coverage.
    predicate = uncommented
    predicate_offset = 0
    write = _WRITE_STATEMENT.search(structure)
    if write:
        scope_depth = _nesting_depth(structure, write.start())
        where = _top_level_where(structure, write.end(), scope_depth)
        if where is None:
            with _lock:
                _stats["observed"] += 1
                _stats["unguarded"] += 1
                fp = _fingerprint(sql)
                if len(_stats["samples"]) < _MAX_SAMPLES and fp not in _stats["samples"]:
                    _stats["samples"].append(fp)
            return
        predicate = uncommented[where.start() :]
        predicate_offset = where.start()

    if not _filters_active(predicate, parameters, structure, predicate_offset):
        return  # historical / analytics query: legitimately unfiltered
    guarded = bool(_EPISODE_GUARD.search(predicate))
    with _lock:
        _stats["observed"] += 1
        if guarded:
            _stats["guarded"] += 1
        else:
            _stats["unguarded"] += 1
            if len(_stats["samples"]) < _MAX_SAMPLES:
                fp = _fingerprint(sql)
                if fp not in _stats["samples"]:
                    _stats["samples"].append(fp)
                    logger.warning(
                        "unguarded_assignment_query — a live-assignment filter "
                        "omitted the episode guard: %s",
                        fp,
                    )


# NOT `_TABLE`: that name already holds "doctor_patient" and shadowing it made
# `observe()` match nothing, killing the detector silently. Caught by its own
# tests — the second time this exact failure has occurred in this module.
_STATS_TABLE = "assignment_guard_stats"


def drain() -> dict[str, Any]:
    """Take this process's buffered counts and reset them.

    Called by the flusher, never by a request path. Returning-and-clearing in
    one locked step is what stops a concurrent flush double-counting.
    """
    with _lock:
        out = {
            "observed": _stats["observed"],
            "guarded": _stats["guarded"],
            "unguarded": _stats["unguarded"],
            "samples": list(_stats["samples"]),
        }
        _stats.update({"observed": 0, "guarded": 0, "unguarded": 0, "samples": []})
        return out


def flush_and_read(db: Any) -> dict[str, Any]:
    """Merge this process's buffer into the shared row and return the CLUSTER total.

    WHY THIS EXISTS. The counters were per-process, and this app runs four
    instances: a `/health` read landed on whichever instance the balancer chose
    and reported only its traffic. Six consecutive reads of the same traffic gave
    observed = 0, 2, 4, 2, 2, 2. A detector that sees a quarter of the fleet can
    report ok=true while another instance serves an unguarded query — the exact
    failure it exists to catch.

    Called from `/health`, NOT from the cursor event: writing to the database
    inside the listener that observes database writes would be re-entrant.

    Best-effort. If the table is missing (pre-migration) or the write fails, the
    buffer is restored and the per-process view is returned with
    `scope: "instance"`, so a degraded reading is never mistaken for a
    cluster-wide all-clear.
    """
    import json as _json

    from sqlalchemy import text

    mine = drain()
    try:
        row = db.execute(
            text(
                f"""
                INSERT INTO {_STATS_TABLE} (id, observed, guarded, unguarded, samples, updated_at)
                VALUES (1, :o, :g, :u, CAST(:s AS JSONB), now())
                ON CONFLICT (id) DO UPDATE SET
                    observed  = {_STATS_TABLE}.observed  + EXCLUDED.observed,
                    guarded   = {_STATS_TABLE}.guarded   + EXCLUDED.guarded,
                    unguarded = {_STATS_TABLE}.unguarded + EXCLUDED.unguarded,
                    -- de-duplicated and capped, so a persistent defect cannot
                    -- grow this row without bound
                    samples   = (
                        SELECT COALESCE(jsonb_agg(DISTINCT v), '[]'::jsonb)
                        FROM (
                            SELECT jsonb_array_elements_text(
                                {_STATS_TABLE}.samples || EXCLUDED.samples
                            ) AS v
                            LIMIT :cap
                        ) q
                    ),
                    updated_at = now()
                RETURNING observed, guarded, unguarded, samples
                """
            ),
            {
                "o": mine["observed"],
                "g": mine["guarded"],
                "u": mine["unguarded"],
                "s": _json.dumps(mine["samples"]),
                "cap": _MAX_SAMPLES,
            },
        ).first()
        db.commit()
    except Exception:
        # Restore the buffer so nothing is lost, and say plainly that this is
        # only one instance's view.
        with _lock:
            _stats["observed"] += mine["observed"]
            _stats["guarded"] += mine["guarded"]
            _stats["unguarded"] += mine["unguarded"]
            for x in mine["samples"]:
                if x not in _stats["samples"]:
                    _stats["samples"].append(x)
        try:
            db.rollback()
        except Exception:
            pass
        logger.warning("assignment_guard_flush_failed — reporting instance scope only")
        out = snapshot()
        out["scope"] = "instance"
        return out

    observed, guarded, unguarded, samples = row
    return {
        "observed": int(observed),
        "guarded": int(guarded),
        "unguarded": int(unguarded),
        "ok": int(unguarded) == 0,
        "samples": list(samples or []),
        "scope": "cluster",
    }


def snapshot() -> dict[str, Any]:
    """The self-report `/health` publishes.

    `unguarded` MUST be 0. A non-zero value means a query constrained itself to
    an active assignment without excluding ended episodes — the exact shape of
    the two defects found this week.
    """
    with _lock:
        return {
            "observed": _stats["observed"],
            "guarded": _stats["guarded"],
            "unguarded": _stats["unguarded"],
            "ok": _stats["unguarded"] == 0,
            "samples": list(_stats["samples"]),
        }


def reset() -> None:
    with _lock:
        _stats.update({"observed": 0, "guarded": 0, "unguarded": 0, "samples": []})


def install(engine: Any) -> None:
    """Attach to an Engine. Idempotent; never raises."""
    try:
        from sqlalchemy import event

        if getattr(engine, "_assignment_guard_installed", False):
            return

        @event.listens_for(engine, "before_cursor_execute")
        def _before(conn, cursor, statement, parameters, context, executemany):  # noqa: ANN001
            try:
                observe(statement, parameters)
            except Exception:  # pragma: no cover — observation must never break a query
                pass

        engine._assignment_guard_installed = True
    except Exception:  # pragma: no cover
        logger.exception("assignment_guard_install_failed")
