"""Exercise the same release switch and lazy HTTP fetch as an already-open tab."""

import functools
import importlib.util
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import threading
import os
import urllib.error
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[2]
HELPER = ROOT / "deploy/hetzner/deploy/retain-web-static.py"
spec = importlib.util.spec_from_file_location("retain_web_static", HELPER)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def write(release, name, content):
    path = release / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return path


def test_old_tab_lazy_chunk_survives_two_release_switches(tmp_path):
    first, second, third = (tmp_path / name for name in ("first", "second", "third"))
    chunk = "_next/static/chunks/lazy-abcdef12.js"
    write(first, chunk, b"old immutable javascript")
    write(first, "index.html", b"old page")
    write(second, "index.html", b"new page")
    write(third, "index.html", b"third page")
    handler = functools.partial(SimpleHTTPRequestHandler, directory=str(second))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/{chunk}"
    try:
        # Exact failure: HTML from first still names this URL, but second lacks it.
        with pytest.raises(urllib.error.HTTPError) as missing:
            urllib.request.urlopen(url)
        assert missing.value.code == 404
        assert module.retain_static(first, second) == 1
        with urllib.request.urlopen(url) as response:
            assert response.status == 200
            assert response.read() == b"old immutable javascript"
        assert (second / "index.html").read_bytes() == b"new page"
        assert module.retain_static(second, third) == 1
        assert (third / chunk).read_bytes() == b"old immutable javascript"
        assert module.retain_static(second, third) == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def test_same_url_different_bytes_aborts_before_any_copy(tmp_path):
    old, new = tmp_path / "old", tmp_path / "new"
    write(old, "_next/static/a.js", b"not yet copied")
    write(old, "_next/static/z.js", b"original")
    write(new, "_next/static/z.js", b"collision")
    with pytest.raises(ValueError, match="collision"):
        module.retain_static(old, new)
    assert not (new / "_next/static/a.js").exists()
    assert (new / "_next/static/z.js").read_bytes() == b"collision"


def test_fresh_release_without_previous_assets_is_allowed(tmp_path):
    assert module.retain_static(tmp_path / "old", tmp_path / "new") == 0


def test_same_release_is_refused(tmp_path):
    with pytest.raises(ValueError, match="must differ"):
        module.retain_static(tmp_path, tmp_path)


@pytest.mark.skipif(os.name == "nt", reason="POSIX release directory fixture")
@pytest.mark.parametrize("side", ["previous", "candidate"])
@pytest.mark.parametrize("ancestor", [False, True])
def test_release_arguments_refuse_directory_aliases_before_resolution(tmp_path, side, ancestor):
    old, new = tmp_path / "old", tmp_path / "new"
    write(old, "_next/static/chunks/a.js", b"immutable")
    new.mkdir()
    actual = old if side == "previous" else new
    alias = tmp_path / "alias"
    alias.symlink_to(actual.parent if ancestor else actual, target_is_directory=True)
    argument = alias / actual.name if ancestor else alias
    with pytest.raises(ValueError, match="symlink"):
        module.retain_static(argument if side == "previous" else old,
                             argument if side == "candidate" else new)
    assert not (new / "_next/static/chunks/a.js").exists()


@pytest.mark.skipif(os.name == "nt", reason="POSIX symlink fixture; exercised by the Linux release gate")
@pytest.mark.parametrize("link_kind", ["dangling_file", "internal_directory", "source_parent"])
def test_symlinks_are_refused_even_inside_the_static_directory(tmp_path, link_kind):
    old, new = tmp_path / "old", tmp_path / "new"
    write(old, "_next/static/chunks/a.js", b"old immutable javascript")
    (new / "_next/static/chunks").mkdir(parents=True)
    if link_kind == "dangling_file":
        (new / "_next/static/chunks/a.js").symlink_to("other.js")
    elif link_kind == "internal_directory":
        (new / "_next/static/chunks").rmdir()
        (new / "_next/static/other").mkdir()
        (new / "_next/static/chunks").symlink_to("other", target_is_directory=True)
    else:
        (old / "_next").rename(old / "assets")
        (old / "_next").symlink_to("assets", target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        module.retain_static(old, new)
    assert not list(new.rglob("other.js"))
    assert not (new / "_next/static/other/a.js").exists()
