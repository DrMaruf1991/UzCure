#!/usr/bin/env python3
"""Live view of the long jobs running on this machine, and how much longer.

Answers the two questions a full gate suite makes you ask -- is it still going,
and when does it land -- without attaching to anything. Nothing here talks to a
process: progress is read from the output file the run is ALREADY writing, so
watching costs nothing and a watched run behaves exactly like an unwatched one.

    python3 ops/watch_runs.py            # refresh every 2s until ctrl-c
    python3 ops/watch_runs.py --once     # print one frame and exit
    python3 ops/watch_runs.py -n 10      # slower refresh
    python3 ops/watch_runs.py DIR ...    # also watch these directories

With no arguments it finds its own files: every Claude session scratchpad for
this project, plus the repository root. A run is "live" if its output file has
been written to in the last 20 seconds -- which is also how a suite that died
without a summary line is told apart from one still going.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]

# pytest's progress line: the dot stream, then the percentage in brackets.
# Counting these characters is the only honest way to read a run in flight, and
# it is also more trustworthy than the summary line at the end -- a run killed
# by SIGPIPE prints no summary at all, and `grep -c FAILED` over a file whose
# warnings section mentions failures has lied here before.
DOT_LINE = re.compile(r"^([.sxXFE]+)\s+\[\s*(\d+)%\]\s*$", re.M)
OUTCOME = {".": "ok", "F": "fail", "E": "error", "s": "skip", "x": "xfail", "X": "XPASS"}
# `-q` prints "FAILED path::test - message"; the message is optional.
FAILED_LINE = re.compile(r"^(?:FAILED|ERROR)\s+(\S+)(?:\s+-\s+(.*))?$", re.M)
BAD = ("fail", "error", "XPASS")

# How long a run may go quiet before this tool calls it stopped.
#
# This was 20 seconds, and 20 seconds is WRONG: a single slow test holds the
# output steady for longer than that, so a healthy suite got reported as
# "STOPPED at 19%". That misreport is not cosmetic -- acting on it, a second
# pytest was started against the same Postgres as the first, and 27 tests failed
# in the overlap window. A tracker that says a live run is dead is worse than no
# tracker, because the obvious response to "it died" is to start another one.
#
# The trade is deliberately lopsided: a false "stopped" corrupts a database, a
# false "running" costs a wait. Three minutes of silence before calling it.
LIVE_AFTER_SECONDS = 180

# Past this, say so on the row: still counted live, but visibly not moving.
QUIET_AFTER_SECONDS = 45
SUFFIXES = (".txt", ".output", ".log")

# Marks sent to the page per run. The ribbon is at most ~1080 CSS pixels wide, so
# more than this cannot reach a column. See compress_stream.
RIBBON_BUCKETS = 1200

C = {
    "dim": "\033[2m", "off": "\033[0m", "bold": "\033[1m",
    "green": "\033[32m", "red": "\033[31m", "yellow": "\033[33m", "cyan": "\033[36m",
}
if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
    C = dict.fromkeys(C, "")


# Shelling out costs more than reading the files does. `lsof` walks every open
# descriptor on the machine and `docker ps` crosses into the VM on macOS, and the
# page polls every 2 seconds: left open beside a running suite, this tool became
# part of the load it was built to measure. Each probe now answers from a cache
# unless it is older than its own tolerance for being wrong.
_CACHE: dict[str, tuple[float, object]] = {}


def cached(key: str, ttl: float, produce):
    """Call `produce` at most once per `ttl` seconds."""
    now = time.time()
    hit = _CACHE.get(key)
    if hit and now - hit[0] < ttl:
        return hit[1]
    value = produce()
    _CACHE[key] = (now, value)
    return value


def hms(seconds: float) -> str:
    seconds = int(max(seconds, 0))
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m{seconds % 60:02d}s"
    return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"


def etime_seconds(etime: str) -> float | None:
    """`ps` elapsed time to seconds. Formats: MM:SS, HH:MM:SS, DD-HH:MM:SS.

    This is the only trustworthy start time a run has -- see read_run.
    """
    days, _, clock = (etime or "").strip().rpartition("-")
    try:
        parts = [int(p) for p in clock.split(":")]
    except ValueError:
        return None
    if len(parts) == 2:
        parts = [0, *parts]
    if len(parts) != 3:
        return None
    hours, minutes, secs = parts
    return (int(days) if days else 0) * 86400 + hours * 3600 + minutes * 60 + secs


def compress_stream(stream: str, buckets: int = RIBBON_BUCKETS) -> str:
    """Downsample to at most `buckets` marks, worst outcome winning each bucket.

    The ribbon can never draw more columns than the page is pixels wide, so
    shipping ten thousand marks to paint a thousand is ten times the payload for
    no pixel: the full state response was 407 KB every two seconds. Worst-wins is
    exactly what the canvas does when it downsamples, so one failure in ten
    thousand survives the trip as well as it already survives the draw.

    Counts and percentages are taken from the FULL stream before this runs, so
    the tally stays exact -- only the picture is approximated, and only past the
    resolution anything can be drawn at.
    """
    if len(stream) <= buckets:
        return stream
    rank = {"F": 4, "E": 4, "X": 3, "x": 2, "s": 1, ".": 0}
    out = []
    for i in range(buckets):
        chunk = stream[len(stream) * i // buckets : len(stream) * (i + 1) // buckets]
        out.append(max(chunk, key=lambda c: rank.get(c, 0)) if chunk else ".")
    return "".join(out)


def watch_dirs(extra: list[str]) -> list[Path]:
    """Scratchpads for this project, plus anything named on the command line."""
    slug = str(PROJECT).replace("/", "-")
    found = [PROJECT]
    for session in sorted(Path("/private/tmp").glob(f"claude-*/{slug}/*")):
        found += [session / "scratchpad", session / "tasks"]
    found += [Path(e).expanduser() for e in extra]
    return [d for d in found if d.is_dir()]


def read_run(path: Path, owner: dict | None = None) -> dict | None:
    """Parse one output file, or None if it is neither a test run nor becoming one."""
    try:
        stat = path.stat()
        text = path.read_text(errors="replace")
    except OSError:
        return None
    marks = DOT_LINE.findall(text)
    if not marks and owner is None:
        return None

    counts = Counter("".join(m[0] for m in marks))
    percent = int(marks[-1][1]) if marks else 0
    now = time.time()
    quiet = now - stat.st_mtime
    # An open write handle settles it. The mtime rule is only the fallback for
    # when lsof cannot answer.
    live = owner is not None or (quiet < LIVE_AFTER_SECONDS and percent < 100)
    # Nothing written yet and a process holding the file: pytest is collecting.
    # Before this, such a run was invisible -- which is part of why a live suite
    # looked stopped.
    collecting = owner is not None and not marks

    # HOW OLD THE RUN IS, WHICH IS NOT HOW OLD THE FILE IS.
    #
    # This used to be `now - st_birthtime`, and that is wrong in the ordinary
    # case: `pytest > suite.txt` truncates an existing file but keeps its
    # birthtime, so a reused output file reports its own age as the run's. A run
    # 112 seconds old displayed as "7h57m in, collecting" -- and the obvious
    # response to a suite that has been collecting for eight hours is to kill it
    # and start another, which is the same collision this tool exists to prevent,
    # reached from the other side.
    #
    # The owning process knows exactly. Nothing on disk does, so when there is no
    # owner this is None and the page says how long since the last write instead
    # of inventing a start time. An unknown number beats a confident wrong one.
    elapsed = etime_seconds(owner["etime"]) if owner else None

    failures = FAILED_LINE.findall(text)

    return {
        "path": path,
        "owner": owner,
        "collecting": collecting,
        "stream": "".join(m[0] for m in marks),
        "failures": [{"test": t, "why": why.strip()[:160]} for t, why in failures[:40]],
        "failure_count": len(failures),
        "percent": percent,
        "counts": counts,
        "total": sum(counts.values()),
        "elapsed": elapsed,
        "quiet": quiet,
        "live": live,
        "quiet_warning": live and not collecting and quiet > QUIET_AFTER_SECONDS,
        # Needs a real start time and something to divide by. Collecting has
        # neither -- there is no percentage yet to extrapolate from.
        "eta": (
            elapsed * (100 - percent) / percent
            if live and percent and elapsed and not collecting
            else None
        ),
    }


def runs(dirs: list[Path]) -> list[dict]:
    owned = pytest_outputs()
    seen, out = set(), []
    candidates: list[Path] = []
    for d in dirs:
        candidates += [p for p in (d.iterdir() if d.is_dir() else []) if not p.is_dir()]
    # A run whose file sits outside every watched directory is still a run.
    candidates += [Path(p) for p in owned]

    for path in candidates:
        if path.suffix not in SUFFIXES:
            continue
        try:
            real = path.resolve()
        except OSError:
            continue
        if real in seen:
            continue
        seen.add(real)
        run = read_run(path, owned.get(str(real)))
        if run:
            out.append(run)
    # Live first, then most recently touched.
    return sorted(out, key=lambda r: (not r["live"], r["quiet"]))


def pytest_outputs() -> dict[str, dict]:
    """Cached: a run does not change which file it writes to mid-run."""
    return cached("outputs", 10.0, _pytest_outputs)


def _pytest_outputs() -> dict[str, dict]:
    """Every output file a running pytest is writing, mapped to its process.

    Liveness from mtime is a guess, and a wrong guess here is expensive: a
    20-second silence was read as "stopped", a second suite was started against
    the same Postgres on the strength of it, and 27 tests failed in the overlap.
    An open write handle is not a guess -- if the process has the file open, the
    run exists, however long it has been quiet.

    fd 1 IS THE WRONG DESCRIPTOR. pytest replaces stdout with its own capture
    file while tests run, so fd 1 points at something in /var/folders; the real
    target survives on saved duplicates (fds 5, 7 and 9 in practice). So take
    every regular file the process holds open for writing and keep the ones that
    look like run output.

    Returns {} rather than raising when lsof is missing or refuses -- the mtime
    path below still works, just less certainly.
    """
    pids = [pid for pid, _, _ in processes()]
    if not pids:
        return {}
    try:
        out = subprocess.run(
            ["lsof", "-p", ",".join(pids), "-F", "pfn"],
            capture_output=True, text=True, timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}

    by_pid = {pid: etime for pid, etime, _ in processes()}
    owned: dict[str, dict] = {}
    pid = None
    for line in out.splitlines():
        tag, value = line[:1], line[1:]
        if tag == "p":
            pid = value
        elif tag == "n" and pid and value.startswith("/"):
            if Path(value).suffix in SUFFIXES:
                owned[str(Path(value).resolve())] = {"pid": pid, "etime": by_pid.get(pid, "")}
    return owned


def processes() -> list[tuple[str, str, str]]:
    """Cached: the process list is cheap to read but not free to read constantly."""
    return cached("procs", 4.0, _processes)


def _processes() -> list[tuple[str, str, str]]:
    try:
        ps = subprocess.run(
            ["ps", "-Ao", "pid=,etime=,command="], capture_output=True, text=True, timeout=5
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return []
    out = []
    for line in ps.splitlines():
        parts = line.split(None, 2)
        if len(parts) < 3:
            continue
        pid, etime, command = parts
        if "pytest" not in command or "watch_runs" in command:
            continue
        # `ps` shows the login shell that wrapped the run as well as the run
        # itself; the wrapper carries the whole snapshot path and tells you
        # nothing. Keep the real invocation and start it at the interesting word.
        if command.startswith(("/bin/zsh", "/bin/bash", "/bin/sh")):
            continue
        cut = command.find("pytest")
        out.append((pid, etime, command[cut:] if cut > 0 else command))
    return out


def containers() -> list[str]:
    """Cached hardest: `docker ps` is the most expensive probe here by far."""
    return cached("containers", 30.0, _containers)


def _containers() -> list[str]:
    try:
        got = subprocess.run(
            ["docker", "ps", "--filter", "name=myrehab", "--format", "{{.Names}}  {{.Status}}"],
            capture_output=True, text=True, timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    return [l for l in got.stdout.splitlines() if l.strip()]


def bar(percent: int, width: int = 22) -> str:
    filled = round(width * percent / 100)
    return "█" * filled + "░" * (width - filled)


def tally(counts: Counter) -> str:
    parts = []
    for ch, name in OUTCOME.items():
        n = counts.get(ch, 0)
        if not n:
            continue
        colour = C["red"] if name in BAD else C["dim"] if name != "ok" else C["green"]
        parts.append(f"{colour}{n:,} {name}{C['off']}")
    return "  ".join(parts) or f"{C['dim']}nothing yet{C['off']}"


def frame(dirs: list[Path], show_all: bool = False) -> str:
    found = runs(dirs)
    live = [r for r in found if r["live"]]
    lines = [
        f"{C['bold']}{PROJECT.name}{C['off']}  {C['dim']}{time.strftime('%H:%M:%S')}"
        f"   {len(live)} running{C['off']}",
        "",
    ]

    if not found:
        lines.append(f"  {C['dim']}no test output found yet{C['off']}")

    shown = found if show_all else [r for r in found if r["live"]][:6] + [
        r for r in found if not r["live"]
    ][:4]
    hidden = len(found) - len(shown)

    for run in shown:
        name = run["path"].name
        if run["live"]:
            eta = f"~{hms(run['eta'])} left" if run["eta"] else "starting"
            if run["quiet_warning"]:
                eta = f"no output for {hms(run['quiet'])}"
            head = (
                f"  {C['cyan']}{bar(run['percent'])}{C['off']} {run['percent']:>3}%  "
                f"{C['bold']}{name}{C['off']}"
            )
            # No owning process means no honest start time, so report the last
            # write rather than inventing an age from the file's birthday.
            age = f"{hms(run['elapsed'])} in" if run["elapsed"] else "running"
            foot = f"        {tally(run['counts'])}   {C['dim']}{age}, {eta}{C['off']}"
        else:
            # A run that stopped short is not a pass, whatever its counts say --
            # it was showing a green tick beside "STOPPED at 19%".
            broken = (
                any(run["counts"].get(c) for c in "FEX") or run["percent"] < 100
            )
            mark = f"{C['red']}!{C['off']}" if broken else f"{C['green']}✓{C['off']}"
            # 100% and quiet means finished; short of 100% and quiet means it
            # stopped, which is worth seeing rather than silently ageing out.
            state = "done" if run["percent"] >= 100 else f"STOPPED at {run['percent']}%"
            head = f"  {mark} {C['dim']}{state:<16}{C['off']}{name}"
            foot = f"        {tally(run['counts'])}   {C['dim']}{hms(run['quiet'])} ago{C['off']}"
        lines += [head, foot, ""]

    if hidden > 0:
        lines.append(f"  {C['dim']}... and {hidden} older, --all to see them{C['off']}")
        lines.append("")

    procs = processes()
    if procs:
        lines.append(f"  {C['dim']}pytest processes{C['off']}")
        for pid, etime, command in procs[:6]:
            lines.append(f"    {C['dim']}{pid:>7}  {etime:>10}  {command[:76]}{C['off']}")
        lines.append("")

    boxes = containers()
    if boxes:
        lines.append(f"  {C['dim']}containers{C['off']}")
        lines += [f"    {C['dim']}{b[:90]}{C['off']}" for b in boxes[:8]]

    return "\n".join(lines)


def selftest() -> int:
    """The parser is the only part that can be quietly wrong, so check it.

    A miscount here does not crash anything -- it just reports a number, which is
    the worst way for a progress tool to fail. These are the three shapes that
    actually turned up in this repository's output files.
    """
    import tempfile

    sample = (
        "........s..x                                                             [ 50%]\n"
        "....F...E...                                                             [100%]\n"
        "=============================== warnings summary ===============================\n"
        "tests/api/test_thing.py: 12 warnings\n"
        "  FAILED is a word that appears in this warning text\n"
    )
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "sample.txt"
        path.write_text(sample)
        run = read_run(path)

    assert run is not None, "a pytest output file was not recognised"
    assert run["percent"] == 100, run["percent"]
    assert run["total"] == 24, run["total"]
    assert run["counts"]["."] == 20, run["counts"]
    assert run["counts"]["F"] == 1 and run["counts"]["E"] == 1, run["counts"]
    assert run["counts"]["s"] == 1 and run["counts"]["x"] == 1, run["counts"]
    # The warnings section says FAILED and is not part of the stream. Counting
    # that word instead of the dots is a mistake made in this repository before.
    assert "FAILED" not in "".join(m[0] for m in DOT_LINE.findall(sample))

    assert read_run.__doc__ and read_run(Path("/nonexistent/nope.txt")) is None
    assert hms(0) == "0s" and hms(90) == "1m30s" and hms(3700) == "1h01m"

    # An owned file with nothing in it yet is pytest COLLECTING, not absent.
    # Before this it was invisible, which is part of why a live suite read as
    # stopped and a second one got started against the same database.
    import os

    owner = {"pid": "1", "etime": "00:10"}
    with tempfile.TemporaryDirectory() as d:
        empty = Path(d) / "collecting.txt"
        empty.write_text("")
        run = read_run(empty, owner)
        assert run is not None, "a collecting run must be visible"
        assert run["collecting"] and run["live"] and run["percent"] == 0
        assert read_run(empty, None) is None, "and invisible without an owner"

        # An open handle beats a stale mtime: silence is not death.
        stale = Path(d) / "stale.txt"
        stale.write_text(".....                                    [ 50%]\n")
        old_time = time.time() - 10 * LIVE_AFTER_SECONDS
        os.utime(stale, (old_time, old_time))
        assert read_run(stale, owner)["live"], "an owned run is live however quiet"
        assert not read_run(stale, None)["live"], "an unowned, long-silent run is not"

        # THE RUN'S AGE IS THE PROCESS'S AGE, NOT THE FILE'S.
        #
        # `stale.txt` above is deliberately made to look ancient. Read through
        # its owner it is ten seconds old, because that is what the owner says.
        # Taking the age from the inode instead is what printed "7h57m in" over
        # a run that had been going for 112 seconds.
        aged = read_run(stale, owner)
        assert aged["elapsed"] == 10, aged["elapsed"]
        assert aged["eta"] == 10, aged["eta"]  # 10s got to 50%, so ~10s left
        # With no owner there is no honest start time, and None says so.
        assert read_run(stale, None)["elapsed"] is None
        assert read_run(stale, None)["eta"] is None
        # Collecting has no percentage to extrapolate from, so it gets no ETA
        # however well we know the start time.
        assert read_run(empty, owner)["eta"] is None

    assert etime_seconds("01:52") == 112
    assert etime_seconds("15:02") == 902
    assert etime_seconds("03:04:05") == 11045
    assert etime_seconds("2-03:04:05") == 2 * 86400 + 11045
    assert etime_seconds("") is None and etime_seconds("garbage") is None

    # Downsampling must not lose a lone failure -- the ribbon draws from this.
    lone = "." * 5000 + "F" + "." * 5000
    small = compress_stream(lone, 100)
    assert len(small) == 100, len(small)
    assert small.count("F") == 1, small.count("F")
    assert compress_stream("...F..", 100) == "...F..", "short streams pass through"
    # Worst outcome wins its bucket, in stream order.
    assert compress_stream("..F...xs..", 2) == "Fx"

    print("selftest ok")
    return 0


def state(dirs: list[Path], show_all: bool = False) -> dict:
    """Everything the page draws, as plain data. The terminal view reads the same."""
    found = runs(dirs)
    live = [r for r in found if r["live"]]
    shown = found if show_all else live[:8] + [r for r in found if not r["live"]][:12]
    return {
        "generated_at": time.time(),
        "project": PROJECT.name,
        "running": len(live),
        "hidden": len(found) - len(shown),
        "runs": [
            {
                "id": run_id(r["path"]),
                "name": r["path"].name,
                "dir": str(r["path"].parent),
                "percent": r["percent"],
                "counts": {OUTCOME[k]: v for k, v in r["counts"].items() if k in OUTCOME},
                "total": r["total"],
                "elapsed": r["elapsed"],
                "quiet": r["quiet"],
                "live": r["live"],
                "quiet_warning": r["quiet_warning"],
                "quiet_seconds": r["quiet"],
                "eta": r["eta"],
                # A rate needs a real duration. A finished run has none we can
                # trust -- its file's mtime is the end but nothing records the
                # start -- and dividing by the file's whole lifetime printed
                # "0.0 tests/s" on 65 of 81 finished cards. Say nothing instead.
                "rate": (
                    r["total"] / r["elapsed"]
                    if r["live"] and r["elapsed"] and r["elapsed"] > 0
                    else None
                ),
                "stream": compress_stream(r["stream"]),
                "failures": r["failures"],
                "failure_count": r["failure_count"],
                "collecting": r["collecting"],
                "state": ("collecting" if r["collecting"] else "running") if r["live"]
                else ("done" if r["percent"] >= 100 else "stopped"),
            }
            for r in shown
        ],
        "processes": [
            {"pid": p, "etime": e, "command": c} for p, e, c in processes()
        ],
        "containers": containers(),
    }


def run_id(path: Path) -> str:
    import hashlib

    return hashlib.sha1(str(path).encode()).hexdigest()[:12]


def serve(dirs_argv: list[str], port: int, open_browser: bool) -> int:
    """A page and a JSON feed on localhost, out of the same reader the terminal uses.

    Bound to 127.0.0.1 and nothing else. The tail endpoint takes an OPAQUE ID, never
    a path, and resolves it against the set of files this process discovered on its
    own -- so no request can name a file the watcher was not already reading.
    """
    import json
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlparse, parse_qs

    page = Path(__file__).with_suffix(".html")
    if not page.exists():
        print(f"missing {page}", file=sys.stderr)
        return 1

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _send(self, body: bytes, kind: str, code: int = 200) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            # Defence in depth behind the page's own escaping. The page needs
            # its inline script and style, so this cannot stop injected script
            # outright -- what it stops is that script REACHING ANYWHERE: no
            # external host, no outbound connection but this origin. The data
            # on this page is filenames, test output and process command lines.
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; img-src data:; connect-src 'self'; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            )
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            url = urlparse(self.path)
            query = parse_qs(url.query)
            dirs = watch_dirs(dirs_argv)

            if url.path in ("/", "/index.html"):
                # Read per request, so editing the page needs no restart.
                self._send(page.read_bytes(), "text/html; charset=utf-8")
            elif url.path == "/api/state":
                payload = state(dirs, show_all=query.get("all", ["0"])[0] == "1")
                self._send(json.dumps(payload).encode(), "application/json")
            elif url.path == "/api/tail":
                wanted = (query.get("id") or [""])[0]
                match = next(
                    (r["path"] for r in runs(dirs) if run_id(r["path"]) == wanted), None
                )
                if match is None:
                    self._send(b'{"error":"unknown run"}', "application/json", 404)
                    return
                lines = match.read_text(errors="replace").splitlines()
                body = {"name": match.name, "lines": lines[-400:]}
                self._send(json.dumps(body).encode(), "application/json")
            else:
                self._send(b"not found", "text/plain", 404)

        def log_message(self, *args) -> None:
            pass  # a watcher that logs every poll is its own noise

    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{httpd.server_port}/"
    print(f"watching {len(watch_dirs(dirs_argv))} directories")
    print(f"  {url}   (ctrl-c to stop)")
    if open_browser:
        subprocess.run(["open", url], check=False)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print()
    finally:
        httpd.server_close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("dirs", nargs="*", help="extra directories to watch")
    ap.add_argument("--once", action="store_true", help="print one frame and exit")
    ap.add_argument("-n", "--interval", type=float, default=2.0, help="seconds between frames")
    ap.add_argument("--all", action="store_true", help="show every finished run, not just recent")
    ap.add_argument("--selftest", action="store_true", help="check the parser and exit")
    ap.add_argument("--serve", action="store_true", help="serve the dashboard on localhost")
    ap.add_argument("--port", type=int, default=8787, help="port for --serve")
    ap.add_argument("--open", action="store_true", help="open the dashboard in a browser")
    args = ap.parse_args()

    if args.serve:
        return serve(args.dirs, args.port, args.open)

    if args.selftest:
        return selftest()

    dirs = watch_dirs(args.dirs)
    if args.once:
        print(frame(dirs, args.all))
        return 0
    try:
        while True:
            # Re-scan every frame: a new session creates a new scratchpad.
            print("\033[H\033[J" + frame(watch_dirs(args.dirs), args.all), flush=True)
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
