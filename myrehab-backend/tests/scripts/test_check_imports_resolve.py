"""deploy/hetzner/deploy/check-imports-resolve.py reports app.* imports that name no module."""
import runpy
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
_check = runpy.run_path(str(REPO / "deploy/hetzner/deploy/check-imports-resolve.py"))
unresolved_imports, main = _check["unresolved_imports"], _check["main"]


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_a_lazy_import_of_a_missing_module_is_reported(tmp_path):
    write(tmp_path / "app/__init__.py", "")
    write(tmp_path / "app/a.py", "def f():\n    from app.gone import x\n")
    assert unresolved_imports(tmp_path) == [("app.gone", "app/a.py:2")]


def test_relative_aliased_and_package_imports_resolve(tmp_path):
    write(tmp_path / "app/__init__.py", "")
    write(tmp_path / "app/pkg/__init__.py", "from .mod import y\n")
    write(tmp_path / "app/pkg/mod.py", "y = 1\n")
    write(tmp_path / "app/b.py", "import os\nimport app.pkg.mod as m\nfrom app import pkg\nfrom app.pkg.mod import y\n")
    assert unresolved_imports(tmp_path) == []


def test_an_import_guarded_by_except_importerror_is_still_reported(tmp_path):
    write(tmp_path / "app/__init__.py", "")
    write(tmp_path / "app/c.py", "try:\n    from app.optional import z\nexcept ImportError:\n    z = None\n")
    assert unresolved_imports(tmp_path) == [("app.optional", "app/c.py:2")]


def test_migrations_are_scanned_too(tmp_path):
    write(tmp_path / "app/__init__.py", "")
    write(tmp_path / "alembic/versions/v1.py", "from app.models.gone import T\n")
    assert unresolved_imports(tmp_path) == [("app.models.gone", "alembic/versions/v1.py:1")]


def test_main_names_each_module_and_exits_1(tmp_path, capsys):
    write(tmp_path / "app/__init__.py", "")
    write(tmp_path / "app/a.py", "import app.gone\n")
    assert main([str(tmp_path)]) == 1
    assert "app.gone  app/a.py:1" in capsys.readouterr().out


def test_an_unparseable_file_is_reported_not_crashed(tmp_path):
    write(tmp_path / "app/__init__.py", "")
    write(tmp_path / "app/bad.py", "def (:\n")
    assert unresolved_imports(tmp_path) == [("<unparseable>", "app/bad.py:1")]


def test_a_bom_file_is_parsed(tmp_path):
    write(tmp_path / "app/__init__.py", "")
    (tmp_path / "app/bom.py").write_bytes(b"\xef\xbb\xbfimport app.gone\n")
    assert unresolved_imports(tmp_path) == [("app.gone", "app/bom.py:1")]


def test_main_without_arguments_returns_2():
    assert main([]) == 2
