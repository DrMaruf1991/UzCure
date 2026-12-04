"""Execute the release builder and inspect its Docker/manifest identity boundary.

The Docker stub records commands; the real candidate image is separately built
and inspected by the server release gate. Linux is the release build platform.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
ENGINE = '1234567890abcdef1234567890abcdef12345678'
HOST = 'abcdef1234567890abcdef1234567890abcdef12'
pytestmark = pytest.mark.skipif(sys.platform == 'win32', reason='Release image construction runs on Linux')


def run_builder(tmp_path, engine=ENGINE, host=HOST):
    assembly = tmp_path / 'assembly'
    tools = tmp_path / 'tools'
    assembly.mkdir()
    tools.mkdir()
    integration = assembly / 'host-integration'
    integration.mkdir()
    shutil.copy(ROOT / 'host-integration/final_manifest.py', integration)
    (assembly / 'ASSEMBLY.txt').write_text(f'v2_commit={engine}\nhost_repo_commit={host}\n', encoding='utf-8')
    (assembly / 'Dockerfile').write_text('ARG SOURCE_DATE_EPOCH=123\n', encoding='utf-8')
    (integration / 'release_manifest.py').write_text(
        'import json, os, sys\nfrom pathlib import Path\n'
        'Path(os.environ["MANIFEST_CAPTURE"]).write_text(json.dumps(sys.argv[1:]), encoding="utf-8")\n', encoding='utf-8')
    import runpy
    runpy.run_path(str(integration / 'final_manifest.py'))['write'](assembly)
    docker = tools / 'docker'
    docker.write_text('''#!/usr/bin/env python3
import io, json, os, sys, tarfile
from pathlib import Path
args=sys.argv[1:]
with open(os.environ['DOCKER_CAPTURE'],'a',encoding='utf-8') as out: out.write(json.dumps(args)+'\\n')
if args[:2]==['buildx','build']:
    output=args[args.index('--output')+1]
    dest=next(x.split('=',1)[1] for x in output.split(',') if x.startswith('dest='))
    body=json.dumps({'manifests':[{'digest':'sha256:'+'f'*64}]}).encode()
    with tarfile.open(dest,'w') as archive:
        entry=tarfile.TarInfo('index.json');entry.size=len(body)
        archive.addfile(entry,io.BytesIO(body))
elif args and args[0]=='load': print('Loaded image ID: sha256:'+'e'*64)
''', encoding='utf-8')
    docker.chmod(0o755)
    env = {**os.environ, 'PATH':str(tools)+os.pathsep+os.environ['PATH'],
           'DOCKER_CAPTURE':str(tmp_path/'docker.jsonl'), 'MANIFEST_CAPTURE':str(tmp_path/'manifest-args.json')}
    result = subprocess.run(['bash',str(ROOT/'host-integration/build_release.sh'),str(assembly),'test:identity',str(tmp_path/'release')],
                            env=env,capture_output=True,text=True)
    calls = [json.loads(x) for x in (tmp_path/'docker.jsonl').read_text(encoding='utf-8').splitlines()] if (tmp_path/'docker.jsonl').exists() else []
    manifest = json.loads((tmp_path/'manifest-args.json').read_text(encoding='utf-8')) if (tmp_path/'manifest-args.json').exists() else None
    return result, calls, manifest


def test_runtime_build_and_release_record_keep_the_full_component_identity(tmp_path):
    result,calls,manifest = run_builder(tmp_path)
    assert result.returncode == 0, result.stderr
    build = next(args for args in calls if args[:2]==['buildx','build'])
    args = [build[i+1] for i,x in enumerate(build[:-1]) if x=='--build-arg']
    labels = [build[i+1] for i,x in enumerate(build[:-1]) if x=='--label']
    assert f'GIT_COMMIT_SHA={ENGINE}' in args
    assert f'uzcure.engine.revision={ENGINE}' in labels
    assert f'uzcure.host.revision={HOST}' in labels
    assert f'GIT_COMMIT_SHA={ENGINE}' in manifest


@pytest.mark.parametrize('field,value', [('engine',ENGINE[:7]),('host',HOST[:7]),('engine','unknown'),('host','invalid')])
def test_an_unresolved_component_identity_is_refused_before_building(tmp_path, field, value):
    result,calls,manifest = run_builder(tmp_path,**{field:value})
    assert result.returncode != 0
    assert 'REFUSED: assembly component identities must be full 40-hex commits' in result.stderr
    assert calls == []
    assert manifest is None
