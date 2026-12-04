"""Offline release integration guards; no credentials, production or network."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]


def load(name):
    spec=importlib.util.spec_from_file_location(name,ROOT/'ops/pipeline'/f'{name}.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module


class ReleaseIntegration(unittest.TestCase):
    def test_engine_failure_skip_or_absence_blocks_release(self):
        gate=load('ci_release_prerequisites')
        needs={name:{'result':'success'} for name in gate.REQUIRED_JOBS}
        self.assertIn('engine-tests',needs);gate.require_jobs(needs)
        for state in ('skipped','failure','cancelled',None):
            with self.subTest(state=state):
                needs['engine-tests']={'result':state}
                with self.assertRaises(gate.PrerequisiteError):gate.require_jobs(needs)
        del needs['engine-tests']
        with self.assertRaises(gate.PrerequisiteError):gate.require_jobs(needs)

    def test_engine_pin_comes_from_committed_template_not_worktree(self):
        resolver=load('resolve_engine_revision')
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            def git(*args):
                return subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
            git('init');git('config','user.name','isolated test');git('config','user.email','test@example.invalid')
            template=root/'ops/releases/prod-release-template.json';template.parent.mkdir(parents=True)
            template.write_text(json.dumps({'target_environment':'prod','pinned_engine_commit':'a'*40}))
            git('add','.');git('commit','-m','fixture')
            template.write_text(json.dumps({'target_environment':'prod','pinned_engine_commit':'b'*40}))
            self.assertEqual(resolver.resolve(root),'a'*40)
            template.write_text(json.dumps({'target_environment':'prod','pinned_engine_commit':'main'}))
            git('add','.');git('commit','-m','invalid fixture')
            with self.assertRaises(ValueError):resolver.resolve(root)

    def test_launcher_keeps_token_out_of_child_argv_and_environment(self):
        launcher=load('launch_prod_release_root')
        captured={}
        def execute(command,**kwargs):
            captured.update(command=command,**kwargs)
            return subprocess.CompletedProcess(command,0)
        with patch.dict(os.environ,{'GITHUB_TOKEN':'synthetic-token','GH_TOKEN':'other-token'}),patch.object(launcher.subprocess,'run',execute):
            rc=launcher.launch_root_prod_release(manifest='manifest',build_plan='plan',release_id='release',
                target_sha='a'*40,artifacts_dir='artifacts',ci_run_id='123')
        self.assertEqual(rc,0)
        self.assertEqual(captured['command'][:4],['sudo','-n','/srv/myrehab/infra/deploy/myrehab-deploy','prod-release'])
        self.assertEqual(captured['command'][-1],'123')
        self.assertNotIn('synthetic-token',str(captured['command']))
        self.assertNotIn('GITHUB_TOKEN',captured['env']);self.assertNotIn('GH_TOKEN',captured['env'])
        self.assertEqual(captured['input'],b'synthetic-token\n')

    def test_workflows_require_tested_pin_and_stdin_launcher(self):
        import yaml
        ci=yaml.safe_load((ROOT/'.github/workflows/ci.yml').read_text())['jobs']
        self.assertIn('engine-tests',ci['ci-success']['needs'])
        engine=ci['engine-tests'];self.assertIn('postgres',engine['services'])
        commands='\n'.join(step.get('run','') for step in engine['steps'])
        self.assertIn('pytest -c /dev/null -q tests/',commands)
        self.assertNotIn('continue-on-error',engine)
        success=ci['ci-success']['steps']
        engine_checkout=next(s for s in success if s.get('with',{}).get('repository')=='DrMaruf1991/rehab-generation-engine-v2')
        self.assertEqual(engine_checkout['with']['ref'],'${{ needs.engine-tests.outputs.engine_commit }}')
        stamp=next(s['run'] for s in success if 'stamp_ci_release_artifact.py' in s.get('run',''))
        self.assertIn('--engine-repo-root "$GITHUB_WORKSPACE/engine"',stamp)
        deploy=yaml.safe_load((ROOT/'.github/workflows/deploy-hetzner.yml').read_text())['jobs']['deploy-prod']
        step=next(s for s in deploy['steps'] if 'launch_prod_release_root.py' in s.get('run',''))
        self.assertIn('--ci-run-id "$CI_RUN_ID"',step['run'])
        self.assertEqual(step['env']['GITHUB_TOKEN'],'${{ secrets.GITHUB_TOKEN }}')
        self.assertNotIn('sudo -E',step['run'])


if __name__=='__main__':unittest.main()
