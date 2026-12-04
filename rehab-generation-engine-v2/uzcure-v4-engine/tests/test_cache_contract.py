"""Completed jobs stay readable, but a changed implementation must generate anew."""
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from uzcure_v4 import service
from uzcure_v4.store import MemoryStore
from uzcure_v4.cache_contract import code_contract_hash


class CacheContractTests(unittest.TestCase):
    def test_source_changes_and_new_modules_change_contract_not_cache_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("engine.py", "platform.py", "exact_duration.py"):
                (root / name).write_text("original", encoding="utf-8")
            original = code_contract_hash(root)
            self.assertEqual(original, code_contract_hash(root))
            (root / "secret.env").write_text("not-a-source", encoding="utf-8")
            (root / "jobs.json").write_text("history", encoding="utf-8")
            self.assertEqual(original, code_contract_hash(root))
            for name in ("engine.py", "platform.py", "exact_duration.py"):
                (root / name).write_text("changed", encoding="utf-8")
                self.assertNotEqual(original, code_contract_hash(root), name)
                (root / name).write_text("original", encoding="utf-8")
            (root / "new_validator.py").write_text("new", encoding="utf-8")
            self.assertNotEqual(original, code_contract_hash(root))

    def test_missing_source_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                code_contract_hash(Path(directory))

    def test_changed_code_contract_cannot_reuse_completed_job(self):
        store = MemoryStore()
        settings = SimpleNamespace(workers=1, instance_id="test", engine={})
        registry = SimpleNamespace(content_hash="registry")
        with patch.object(service, "code_contract_hash", return_value="before", create=True):
            old = service.Service(settings, registry, store)
        with patch.object(service, "code_contract_hash", return_value="after", create=True):
            new = service.Service(settings, registry, store)
        try:
            old_key = old.request_key("Synthetic case", None, "platform", ["en"])
            new_key = new.request_key("Synthetic case", None, "platform", ["en"])
            store.save({"id": "old", "request_key": old_key, "status": "done"})
            self.assertNotEqual(old_key, new_key)
            self.assertIsNone(store.find_done(new_key))
            self.assertEqual(store.get("old")["request_key"], old_key)
        finally:
            old.pool.shutdown()
            new.pool.shutdown()
