"""Every text read or write in the engine and its tests names its encoding.

A bare `Path.read_text()` / `open(path)` uses the platform's default encoding: UTF-8 on the Linux servers,
cp1251 on this Windows workstation. A UTF-8 fixture with any character outside cp1251 then crashes only on
Windows (measured: test_rejected_citation_keeps_review_requirements, UnicodeDecodeError at byte 0x98), and
the reverse can corrupt data written on one platform and read on another. This guard fails on any text-mode
read_text / write_text / open without an explicit encoding.
"""
import ast
from pathlib import Path
from tests._engine_scope import engine_python_files

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("app", "tests", "scripts", "preview")


def _text_io_without_encoding() -> list[str]:
    found = []
    for top in SCANNED:
        for path in engine_python_files(top):
            if "node_modules" in path.parts:
                continue
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                func = node.func
                name = getattr(func, "attr", None) or getattr(func, "id", None)
                keywords = {k.arg for k in node.keywords}
                if "encoding" in keywords:
                    continue
                where = f"{path.relative_to(ROOT).as_posix()}:{node.lineno}"
                if name == "read_text" and not node.args:
                    found.append(f"{where} read_text()")
                elif name == "write_text" and len(node.args) < 2:
                    found.append(f"{where} write_text()")
                elif name == "open" and isinstance(func, ast.Name):
                    mode = "r"
                    if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                        mode = str(node.args[1].value)
                    for k in node.keywords:
                        if k.arg == "mode" and isinstance(k.value, ast.Constant):
                            mode = str(k.value.value)
                    if "b" not in mode:
                        found.append(f"{where} open(..., {mode!r})")
    return sorted(found)


def test_every_text_io_names_its_encoding():
    found = _text_io_without_encoding()
    assert found == [], f"{len(found)} text I/O call(s) rely on the platform encoding:\n" + "\n".join(found)
