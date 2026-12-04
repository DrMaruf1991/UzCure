"""Real clean Git tree/artifact tests plus deterministic external-run scheduling tests."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import yaml
# Normal maintained location: tests/workflows/test_ci_release_artifact.py.
# PIPELINE_REPO_ROOT supports an isolated source fixture without workstation paths.
ROOT = Path(os.environ.get("PIPELINE_REPO_ROOT", Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(ROOT / "ops/pipeline"))
import ci_release_prerequisites as prerequisites
import stamp_ci_release_artifact as stamp
import verify_ci_gate_v2 as gate
REPO = "DrMaruf1991/myrehab-backend"


def run(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True, stderr=subprocess.PIPE).strip()


def workflow(name, sha, *, attempt=1, status="completed", conclusion="success", identity=101):
    return {"name": name, "id": identity, "head_sha": sha, "head_branch": "main", "event": "push",
            "head_repository": {"full_name": REPO}, "status": status, "conclusion": conclusion,
            "run_attempt": attempt, "run_number": 10,
            "path": ".github/workflows/ci.yml" if name == "CI" else ".github/workflows/secret-scan.yml"}


class PrerequisitesTests(unittest.TestCase):
    def test_each_required_result_and_missing_or_extra_job(self):
        good = {key: {"result": "success"} for key in prerequisites.REQUIRED_JOBS}
        prerequisites.require_jobs(good)
        for key in good:
            for state in ("skipped", "cancelled", "failure", "neutral", "", None):
                with self.subTest(job=key, state=state), self.assertRaises(prerequisites.PrerequisiteError):
                    prerequisites.require_jobs({**good, key: {"result": state}})
        for changed in ({}, {**good, "new-check": {"result": "success"}}, {key: value for key, value in good.items() if key != "lint"}):
            with self.assertRaises(prerequisites.PrerequisiteError):
                prerequisites.require_jobs(changed)
        # Actual old YAML condition rejects only failure/cancelled, so skipped passed.
        bad = {**good, "test-postgres": {"result": "skipped"}}
        self.assertFalse(any(value["result"] in ("failure", "cancelled") for value in bad.values()))

    def test_secret_scan_finishes_after_other_ci_jobs_without_manual_retry(self):
        now = [0.0]
        states = iter([[], [workflow("secret-scan", "a" * 40, status="in_progress", conclusion=None)],
                       [workflow("secret-scan", "a" * 40)]])
        prerequisites.wait_for_scan(lambda: next(states), REPO, "a" * 40, timeout=30,
            interval=10, clock=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
        self.assertEqual(now[0], 20)

    def test_scan_stale_fork_wrong_path_or_missing_identity_never_satisfies(self):
        good = workflow("secret-scan", "a" * 40)
        for overrides in ({"head_sha": "b" * 40}, {"head_branch": "feature"}, {"event": "pull_request"},
                          {"head_repository": {}}, {"head_repository": {"full_name": "fork/repo"}},
                          {"path": ".github/workflows/impostor.yml"}):
            self.assertEqual(prerequisites.scan_state([{**good, **overrides}], REPO, "a" * 40), "pending")

    def test_failed_latest_scan_and_timeout_fail_closed(self):
        good = workflow("secret-scan", "a" * 40)
        for state in ("failure", "cancelled", "skipped", "neutral"):
            with self.subTest(state=state), self.assertRaises(prerequisites.PrerequisiteError):
                prerequisites.scan_state([good, workflow("secret-scan", "a" * 40, attempt=2, conclusion=state)], REPO, "a" * 40)
        now = [0.0]
        with self.assertRaisesRegex(prerequisites.PrerequisiteError, "bounded wait"):
            prerequisites.wait_for_scan(lambda: [], REPO, "a" * 40, timeout=21, interval=10,
                clock=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
        self.assertEqual(now[0], 21)


class ActualArtifactTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ci-proof-")
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        run(self.repo, "init", "-b", "main")
        run(self.repo, "config", "user.name", "CI proof fixture")
        run(self.repo, "config", "user.email", "ci-proof@example.invalid")
        self.engine = self.base / "engine"
        self.engine.mkdir()
        run(self.engine, "init", "-b", "main")
        run(self.engine, "config", "user.name", "CI proof fixture")
        run(self.engine, "config", "user.email", "ci-proof@example.invalid")
        engine_package = self.engine / "uzcure-v4-engine/uzcure_v4"
        engine_package.mkdir(parents=True)
        (engine_package / "__init__.py").write_text('VERSION = "synthetic"\n', encoding="utf8")
        run(self.engine, "add", ".")
        run(self.engine, "commit", "-m", "Fixture tested engine")
        engine_sha = run(self.engine, "rev-parse", "HEAD")
        overlay = self.repo / "ops/releases/backend-overlay/app"
        overlay.mkdir(parents=True)
        (overlay / "example.py").write_text("VALUE = 1\n", encoding="utf8")
        files = {"app/example.py": b"VALUE = 1\n"}
        digest = stamp.component_content_sha256(files)
        self.template = {"schema": stamp.TEMPLATE_SCHEMA, "target_environment": "prod", "release_id": "v1261-ci-proof",
            "backend_repo": REPO, "required_ci_workflows": ["CI", "secret-scan"],
            "overlay_dir": "ops/releases/backend-overlay", "overlay_manifest_path": "ops/releases/overlay.json",
            "base_images": {"backend_base_git_revision": "0" * 40, "engine_base_git_revision": "1" * 40},
            "pinned_engine_commit": engine_sha,
            "alembic": {"required_rescue_files": ["app/example.py"], "target_head": "fixture"}}
        (self.repo / "ops/releases/prod-release-template.json").write_text(json.dumps(self.template), encoding="utf8")
        (self.repo / "ops/releases/overlay.json").write_text(json.dumps({"overlay_content_sha256": digest,
            "rescue_content_sha256": digest}), encoding="utf8")
        run(self.repo, "add", ".")
        run(self.repo, "commit", "-m", "Fixture reviewed overlay")
        self.sha = run(self.repo, "rev-parse", "HEAD")
        self.out = self.base / "artifact"
        self.runs_path = self.base / "runs.json"
        self.stamp()

    def tearDown(self):
        self.tmp.cleanup()

    def stamp(self, **overrides):
        return stamp.stamp_artifact(**{**dict(repo_root=self.repo, engine_repo_root=self.engine,
            template_rel_path="ops/releases/prod-release-template.json", actual_ref="refs/heads/main",
            ci_run_id="101", ci_run_attempt="1", out_dir=self.out, expected_sha=self.sha), **overrides})

    def verify(self, runs=None, module=gate, **overrides):
        self.runs_path.write_text(json.dumps({"workflow_runs": runs or [workflow("CI", self.sha),
            workflow("secret-scan", self.sha, identity=102)]}), encoding="utf8")
        return module.verify_ci_artifact_and_checkout(**{**dict(repo_root=self.repo,
            artifact_manifest_path=self.out / "stamped-release-manifest.json",
            artifact_sha256_path=self.out / "stamped-release-manifest.json.sha256", target_env="prod",
            actual_event="push", actual_ref="refs/heads/main", actual_head_repo=REPO,
            expected_ci_run_id="101", runs_fixture=self.runs_path), **overrides})

    def test_clean_real_commit_stamp_and_consumption(self):
        result = self.verify()
        self.assertTrue(result["gate_passed"])
        self.assertEqual(result["target_sha"], self.sha)
        artifact = json.loads((self.out / "stamped-release-manifest.json").read_text())
        self.assertEqual(artifact["ci_attestation"]["ci_run_attempt"], "1")
        self.assertEqual(run(self.repo, "status", "--porcelain"), "")

    def test_stale_attempt_refused_and_fresh_attempt_accepted(self):
        runs = [workflow("CI", self.sha, attempt=2), workflow("secret-scan", self.sha, identity=102)]
        with self.assertRaisesRegex(gate.GateError, "attempt"):
            self.verify(runs)
        self.stamp(ci_run_attempt="2")
        self.assertTrue(self.verify(runs)["gate_passed"])

    def test_stamp_refuses_wrong_sha_ref_attempt_and_dirty_tree(self):
        for overrides in ({"expected_sha": "f" * 40}, {"actual_ref": "refs/heads/feature"},
                          {"ci_run_attempt": "0"}, {"ci_run_id": ""}):
            with self.subTest(overrides=overrides), self.assertRaises(stamp.StampError):
                self.stamp(**overrides)
        (self.repo / "ops/releases/backend-overlay/app/example.py").write_text("VALUE = 2\n")
        with self.assertRaisesRegex(stamp.StampError, "dirty"):
            self.stamp()
        with self.assertRaisesRegex(gate.GateError, "dirty"):
            self.verify()

    def test_artifact_corruption_and_nonproduction_refused(self):
        for overrides in ({"target_env": "staging"}, {"target_env": "preview"},
                          {"actual_event": "pull_request"}, {"actual_head_repo": "fork/repo"}):
            with self.subTest(overrides=overrides), self.assertRaises(gate.GateError):
                self.verify(**overrides)
        path = self.out / "stamped-release-manifest.json"
        path.write_bytes(path.read_bytes() + b" ")
        with self.assertRaisesRegex(gate.GateError, "SHA-256 mismatch"):
            self.verify()

    def test_latest_failure_wrong_workflow_and_missing_repo_fail(self):
        for change in ({"conclusion": "failure"}, {"status": "in_progress"}, {"path": "impostor.yml"},
                       {"head_repository": {}}):
            runs = [{**workflow("CI", self.sha), **change}, workflow("secret-scan", self.sha, identity=102)]
            with self.subTest(change=change), self.assertRaises(gate.GateError):
                self.verify(runs)


class WorkflowTests(unittest.TestCase):
    def test_original_checks_preserved_and_artifact_attempt_bound(self):
        new = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text(encoding="utf8"))
        self.assertEqual(set(new["jobs"]) - {"ci-success"}, set(prerequisites.REQUIRED_JOBS))
        for job in prerequisites.REQUIRED_JOBS:
            self.assertFalse(new["jobs"][job].get("continue-on-error", False))
            self.assertNotIn("if", new["jobs"][job], "Required job cannot be conditionally skipped")
        matrix = new["jobs"]["test-postgres"]["strategy"]["matrix"]["suite"]
        self.assertEqual({item["name"] for item in matrix}, {
            "api", "migrations", "rls-audit", "security", "performance", "samd", "api-health",
            "plan-generation", "rate-limit", "nurse-visits", "services", "purge-scripts"})
        self.assertFalse(new["jobs"]["test-postgres"]["strategy"]["fail-fast"])
        for item in matrix:
            self.assertIn("pytest", item["cmd"])
        unit_commands = "\n".join(step.get("run", "") for step in new["jobs"]["test"]["steps"])
        self.assertIn('pytest -m "not integration"', unit_commands)
        decision_commands = "\n".join(step.get("run", "") for step in new["jobs"]["deploy-decision"]["steps"])
        self.assertIn("test_backend_deploy_decision.sh", decision_commands)
        ci = new["jobs"]["ci-success"]
        self.assertEqual(set(ci["needs"]), set(prerequisites.REQUIRED_JOBS))
        steps = ci["steps"]
        self.assertEqual(steps[0]["with"]["ref"], "${{ github.sha }}")
        self.assertFalse(steps[0]["with"]["persist-credentials"])
        self.assertIn("--wait-secret-scan", steps[3]["run"])
        stamping = next(step for step in steps if "stamp_ci_release_artifact.py" in step.get("run", ""))
        upload = next(step for step in steps if "actions/upload-artifact@" in step.get("uses", ""))
        engine_checkout = next(step for step in steps if step.get("with", {}).get("repository") == "DrMaruf1991/rehab-generation-engine-v2")
        self.assertIn("--expected-sha", stamping["run"])
        self.assertIn("--engine-repo-root", stamping["run"])
        self.assertIn("github.run_attempt", upload["with"]["name"])
        self.assertNotIn("overwrite", upload["with"])
        self.assertEqual(upload["with"]["if-no-files-found"], "error")
        for step in (steps[3], engine_checkout, stamping, upload):
            self.assertEqual(step["if"], "github.event_name == 'push' && github.ref == 'refs/heads/main'")
        deploy = yaml.safe_load((ROOT / ".github/workflows/deploy-hetzner.yml").read_text(encoding="utf8"))
        downloads = [step for job in deploy["jobs"].values() for step in job["steps"]
                     if "actions/download-artifact@" in step.get("uses", "")]
        self.assertEqual(len(downloads), 2)
        for step in downloads:
            self.assertIn("ci_run_attempt", step["with"]["name"])
        # PyYAML 1.1 reads on as True; neither form changes the event semantics.
        events = deploy.get("on", deploy.get(True))
        self.assertEqual(set(events), {"workflow_run", "workflow_dispatch"})
        self.assertEqual(events["workflow_dispatch"]["inputs"]["environment"]["options"], ["prod"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
