import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops/pipeline"))
from assemble_backend_receipt_tests import assemble, require_receipt_report
from stamp_ci_release_artifact import component_content_sha256

class ReceiptCIGate(unittest.TestCase):
    def test_committed_overlay_wins_and_uncommitted_changes_cannot_substitute(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)/"repo"; root.mkdir()
            def git(*args): subprocess.run(["git","-C",str(root),*args],check=True,capture_output=True)
            git("init");git("config","user.name","test");git("config","user.email","test@example.invalid")
            name="app/services/registry_dose_review_export.py"
            base=root/name;base.parent.mkdir(parents=True);base.write_bytes(b"stale")
            overlay=root/"ops/releases/backend-overlay"/name;overlay.parent.mkdir(parents=True);overlay.write_bytes(b"reviewed")
            (root/"ops/releases/prod-release-template.json").write_text(json.dumps({"target_environment":"prod","overlay_dir":"ops/releases/backend-overlay","overlay_manifest_path":"ops/releases/backend-overlay-manifest.json"}))
            manifest=root/"ops/releases/backend-overlay-manifest.json"
            manifest.write_text(json.dumps({"overlay_content_sha256":component_content_sha256({name:b"reviewed"})}))
            git("add",".");git("commit","-m","fixture")
            overlay.write_bytes(b"uncommitted")
            assemble(root,Path(folder)/"assembled")
            self.assertEqual((Path(folder)/"assembled"/name).read_bytes(),b"reviewed")
            git("add",".");git("commit","-m","corrupt fixture")
            with self.assertRaisesRegex(ValueError,"digest mismatch"): assemble(root,Path(folder)/"rejected")
            self.assertFalse((Path(folder)/"rejected").exists())

    def test_missing_skipped_and_failed_receipts_fail_closed(self):
        names=["test_every_backend_envelope_is_accepted_and_every_unreceipted_row_stays_unreceipted","test_backend_and_engine_digest_the_stored_dose_columns_identically","test_the_stored_rows_are_the_captured_rows"]
        with tempfile.TemporaryDirectory() as folder:
            report=Path(folder)/"report.xml"
            for bad in ("skipped","failure","error","missing",None):
                root=ET.Element("testsuite")
                for name in names if bad!="missing" else names[:2]: ET.SubElement(root,"testcase",name=name)
                if bad in ("skipped","failure","error"): ET.SubElement(root[0],bad)
                ET.ElementTree(root).write(report)
                if bad:
                    with self.assertRaises(ValueError):require_receipt_report(report)
                else:require_receipt_report(report)

    def test_workflow_assembles_and_requires_execution_before_full_suite(self):
        import yaml
        steps=yaml.safe_load((ROOT/".github/workflows/ci.yml").read_text())["jobs"]["engine-tests"]["steps"]
        commands=[s.get("run","") for s in steps]
        assembly=next(i for i,s in enumerate(commands) if "--repo-root backend --output" in s)
        receipt=next(i for i,s in enumerate(commands) if "--check-report" in s)
        full=next(i for i,s in enumerate(commands) if "pytest -c /dev/null -q tests/" in s and "test_concurrent" not in s)
        self.assertLess(assembly,receipt);self.assertLess(receipt,full)
        self.assertIn("UZCURE_BACKEND_UNDER_TEST=",commands[assembly])
        self.assertIn("test_concurrent_backend_receipt_contract.py",commands[receipt])
        self.assertNotIn("continue-on-error",steps[receipt])

if __name__=="__main__":unittest.main()
