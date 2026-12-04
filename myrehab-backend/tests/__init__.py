"""Marks ``backend/tests`` as a real package.

This file is load-bearing, not boilerplate — do not delete it.

Nine test modules do ``from tests.conftest_sqlite_helper import ...``. Without an
``__init__.py`` here, ``backend/tests`` is only an implicit *namespace* portion, and
Python's import machinery lets a regular package found later on ``sys.path`` win over
a namespace portion found earlier. ``django-vite`` ships a top-level ``tests`` package
into site-packages, so ``import tests`` resolved there instead of here and every one of
those modules died at collection with::

    ModuleNotFoundError: No module named 'tests.conftest_sqlite_helper'

Making this directory a regular package resolves ``tests`` to the first ``sys.path``
entry (the backend/ working directory) and the shadowing stops.

Deliberately left without ``__init__.py``: the ``unit/``, ``api/`` and other
subdirectories. pytest uses the nearest ancestor lacking ``__init__.py`` as each test
module's import basedir, so leaving them out keeps collection behaviour unchanged.
"""
