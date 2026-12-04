"""The v2 engine runs only its own code: no import, path or symlink reaches the old backend."""
import importlib
import os
import pkgutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OLD_MARKERS = ("myrehab-backend", "rehab-engine" + os.sep)


def test_no_symlinks_or_junctions_inside_the_engine():
    found = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        if ".git" in Path(dirpath).parts:
            continue
        for name in dirnames + filenames:
            path = Path(dirpath, name)
            if path.is_symlink() or (path.is_dir() and os.path.isjunction(path)):
                found.append(str(path))
    assert found == []


def test_import_path_holds_no_old_backend_location():
    assert [p for p in sys.path if any(m in p for m in OLD_MARKERS)] == []


def test_every_engine_module_loads_from_this_folder():
    import app.features.plan_generation as engine

    outside = []
    for info in pkgutil.walk_packages(engine.__path__, engine.__name__ + "."):
        module = importlib.import_module(info.name)
        origin = Path(getattr(module, "__file__", "") or "").resolve()
        if ROOT not in origin.parents:
            outside.append((info.name, str(origin)))
    # Every app.* module the engine pulled in is inside this folder too.
    for name, module in list(sys.modules.items()):
        if name == "app" or name.startswith("app."):
            origin = getattr(module, "__file__", None)
            if origin and ROOT not in Path(origin).resolve().parents:
                outside.append((name, origin))
    assert outside == []
