"""Run the exact backend-barrier entry through grants, before any service mutation."""
import os,re,shutil,subprocess
from pathlib import Path
import pytest
SCRIPT=Path(__file__).resolve().parents[1]/'release-prod-orchestrate.sh'

def probe(tmp_path,revision='v1259',backup=True,done=False,drift=False,grants=True):
    s=SCRIPT.read_text();entry=s[s.index('backend_barrier() {'):];entry=entry[:entry.index('  # Wait for natural zero')]+"  echo ENTRY_VALIDATED\n}\n"
    state=tmp_path/'state';state.mkdir()
    if backup:(state/'backup.done').touch()
    if done:(state/'backend-barrier.done').touch()
    (state/'privileged-grants.done').touch()
    code='''set -euo pipefail
STATE=state; LIVE_HEAD=v1259; TARGET_HEAD=v1260
need() { [[ -f state/$1.done ]] || exit 21; }
not() { [[ ! -f state/$1.done ]] || exit 22; }
die() { echo "REFUSED $*"; exit 23; }
revision() { echo "$CURRENT_REVISION"; }
verify_registry_against() { [[ "$REGISTRY_OK" == 1 ]]; }
verify_v1259_runtime_grants() { [[ "$GRANTS_OK" == 1 ]]; }
privileged_grants() { exit 24; }
'''+entry+'backend_barrier\n'
    env=dict(os.environ,CURRENT_REVISION=revision,REGISTRY_OK='0' if drift else '1',GRANTS_OK='1' if grants else '0')
    return subprocess.run([os.environ.get('TEST_BASH') or shutil.which('bash'),'--noprofile','--norc','-s'],input=code,text=True,cwd=tmp_path,env=env,capture_output=True,timeout=15)

@pytest.mark.parametrize('revision',['v1259','v1260'])
def test_original_or_own_committed_target_can_enter(tmp_path,revision):
    r=probe(tmp_path,revision=revision);assert r.returncode==0,r.stdout+r.stderr

@pytest.mark.parametrize('change',[{'revision':'v1261'},{'backup':False},{'done':True},{'drift':True},{'grants':False}])
def test_resume_does_not_relax_other_entry_guards(tmp_path,change):
    r=probe(tmp_path,**dict({'revision':'v1260'},**change));assert r.returncode!=0 and 'ENTRY_VALIDATED' not in r.stdout
