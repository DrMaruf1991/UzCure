"""Execute actual rescue functions in Bash; no Docker, DB, network or deployment."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import pytest

SCRIPT=Path(__file__).resolve().parents[1]/'release-prod-orchestrate.sh'

def shell_probe(tmp_path, *, attempted, verified, restored, clinical_ok=True):
    raw=SCRIPT.read_text(encoding='utf8')
    names=('verify_registry_against','verify_compatible_rescue_pair','backend_rescue_recover_now')
    functions='\n'.join(re.search(r'^'+name+r'\(\) \{\n.*?^\}',raw,re.M|re.S).group() for name in names)
    state=tmp_path/'state';state.mkdir()
    keys={'TOTAL_ROWS':'16591','OFFERABLE_ROWS':'13966','NULL_APPROVAL':'0','VERSION_SUM':'40891','VIDEO_COUNT':'957','IDENTITY_SHA256':'identity','ROWJSON_SHA256':'before','FINGERPRINT_SHA256':'fingerprint'}
    (state/'metadata-baseline.env').write_text(''.join(k+'='+v+'\n' for k,v in keys.items()))
    if attempted:(state/'data-mutation-attempted.marker').write_text('attempted')
    if verified:(state/'clinical-rollback-verified.done').write_text('verified')
    (state/'preimage-clinical.sha256').write_text('a'*64)
    code=r'''
set -euo pipefail
STATE=state; LOG=state/log; ENVD=env; API=api; V4=engine; V4_OLD_KEEP=kept
RESCUE_API_TAG=rescue; RESCUE_API_IMAGE_ID=rescue_id; BASE_ENGINE_ID=engine_id
EXPECT_RESCUE_REVISION=revision; LIVE_HEAD=v1259; TARGET_HEAD=v1260
BEFORE_EXPECT_TOTAL_ROWS=16591; BEFORE_EXPECT_OFFERABLE_ROWS=13966; BEFORE_EXPECT_VIDEO_COUNT=957
TX_MODULE_FILE=tx; TX_MODULE_SHA256=tx_sha; DOCKER=fake_docker
say() { echo "$*"; }; die() { echo "REFUSED $*"; exit 22; }
env_set() { :; }; env_get() { echo recovery; }; recreate_api() { :; }; api_mode() { echo recovery; }
revision() { echo v1260; }; probe_live() { echo 200; }
fake_docker() {
 if [[ $1 == inspect ]]; then [[ ${@: -1} == api ]] && echo rescue_id || echo engine_id
 elif [[ $1 == exec ]]; then echo rescue_orm_read_ok
 elif [[ $1 == ps ]]; then echo engine
 else return 1; fi
}
query_registry_digest() {
 sed -e "s/VERSION_SUM=40891/VERSION_SUM=$CURRENT_VERSION_SUM/" -e "s/ROWJSON_SHA256=before/ROWJSON_SHA256=$CURRENT_ROWJSON/" state/metadata-baseline.env
}
run_corrections_cli_in_api() {
 [[ "$*" == *'verify-preimage --tx-module __TX__ --expected-tx-sha256 tx_sha --expected-preimage-sha256 '* ]] || return 70
 [[ "$CLINICAL_OK" == 1 ]] || return 71
 echo clinical_preimage_verified
}
engine_meta() { echo metadata; }
jget() { case $2 in rows) echo 13966;; vectors_ready) echo True;; sync_source) echo postgres;; in_progress) echo 0;; *) return 1;; esac; }
done_() { touch "state/$1.done"; }
'''
    code+=functions+'\nbackend_rescue_recover_now\necho RECOVERY_OK\n'
    env=os.environ.copy();env.update(CURRENT_VERSION_SUM='74073' if restored else '40891',CURRENT_ROWJSON='after_inverse' if restored else 'before',CLINICAL_OK='1' if clinical_ok else '0')
    bash=os.environ.get('TEST_BASH') or shutil.which('bash')
    if not bash:pytest.fail('Bash is required for the real shell recovery regression')
    return subprocess.run([bash,'--noprofile','--norc','-s'],input=code,text=True,cwd=tmp_path,env=env,capture_output=True,timeout=30)

def test_verified_inverse_with_forward_revision_bumps_recovers(tmp_path):
    r=shell_probe(tmp_path,attempted=True,verified=True,restored=True)
    assert r.returncode==0,r.stdout+r.stderr
    assert 'RECOVERY_OK' in r.stdout

@pytest.mark.parametrize('verified,clinical_ok',[(False,True),(True,False)])
def test_unverified_or_clinically_drifted_inverse_refuses(tmp_path,verified,clinical_ok):
    r=shell_probe(tmp_path,attempted=True,verified=verified,restored=True,clinical_ok=clinical_ok)
    assert r.returncode!=0 and 'RECOVERY_OK' not in r.stdout

@pytest.mark.parametrize('drift',[False,True])
def test_untouched_registry_still_requires_exact_metadata(tmp_path,drift):
    r=shell_probe(tmp_path,attempted=False,verified=False,restored=drift)
    assert (r.returncode==0)==(not drift),r.stdout+r.stderr
