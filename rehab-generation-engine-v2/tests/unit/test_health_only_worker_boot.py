"""Real Gunicorn boot with only exempt health traffic; synthetic storage only."""
import json
import os
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest


@pytest.mark.parametrize('store_healthy', [True, False])
def test_first_health_request_on_real_worker_reports_configured_authority(tmp_path, store_healthy):
    module=tmp_path/'health_boot_probe.py'
    module.write_text('''
import os
from types import SimpleNamespace
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from app.core import rate_middleware as rm, rate_limit as rl
import limits.storage
rm._rate_limit_disabled = lambda: False
rm._rate_limit_disabled_for_tests = lambda: False
rm._observed_instances = lambda: 1
rl.rate_limit_backend = lambda: "postgres"
rl.rate_limit_enforcement_scope = lambda: "shared"
rl.rate_limit_storage_uri = lambda: "postgresql://synthetic.invalid/test"
healthy = os.environ["TEST_STORE_HEALTHY"] == "true"
limits.storage.storage_from_string = lambda *a, **kw: SimpleNamespace(check=lambda:healthy, condition=lambda:{"degraded":not healthy})
rm._manager = rm.RateLimiterManager()
async def health(request):
    return JSONResponse({"pid":os.getpid(), "condition":rm.rate_limiter_condition()})
app=Starlette(routes=[Route("/health",health)])
app.add_middleware(rm.RateLimitMiddleware)
''', encoding="utf-8")
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));port=listener.getsockname()[1]
    env={**os.environ,'TEST_STORE_HEALTHY':str(store_healthy).lower(),
         'PYTHONPATH':os.pathsep.join((str(tmp_path),os.getcwd(),os.environ.get('PYTHONPATH','')))}
    log=tmp_path/'server.log'
    with log.open('w') as stream:
        process=subprocess.Popen([sys.executable,'-m','gunicorn','health_boot_probe:app','--worker-class',
            'app.asgi_worker.UzCureUvicornWorker','--workers','1','--bind',f'127.0.0.1:{port}'],
            env=env,stdout=stream,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+10
            while True:
                try:
                    with urlopen(f'http://127.0.0.1:{port}/health',timeout=1) as response:
                        body=json.load(response)
                    break
                except OSError:
                    if process.poll() is not None or time.monotonic()>deadline:
                        pytest.fail('Worker did not start: '+log.read_text(encoding="utf-8"))
                    time.sleep(.05)
            assert body['pid'] != process.pid
            condition=body['condition']
            assert condition['middleware']==condition['decorators']=='postgres'
            assert condition['split_brain'] is False
            assert condition['store']['healthy'] is store_healthy
        finally:
            process.terminate();process.wait(timeout=10)
