"""Real HTTP requests through the two supported servers; no external network."""
import json
import os
import socket
import subprocess
import sys
import time
from urllib.request import urlopen

import pytest


@pytest.mark.parametrize('server', ['uvicorn', 'gunicorn'])
def test_actual_server_preserves_request_query_but_excludes_it_from_access_log(tmp_path, server):
    canary = 'NOT_SECRET_SERVER_QUERY_CANARY'
    module = tmp_path / 'logging_probe_app.py'
    module.write_text('''
from contextlib import asynccontextmanager
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from app.core.secure_logging import setup_secure_logging
@asynccontextmanager
async def lifespan(app):
    setup_secure_logging()
    yield
async def health(request):
    return JSONResponse({"received": request.query_params.get("arbitrary")})
app = Starlette(routes=[Route("/health", health)], lifespan=lifespan)
''', encoding="utf-8")
    with socket.socket() as bound:
        bound.bind(('127.0.0.1', 0))
        port = bound.getsockname()[1]
    if server == 'uvicorn':
        command = [sys.executable, '-m', 'uvicorn', 'logging_probe_app:app', '--host', '127.0.0.1', '--port', str(port)]
    else:
        command = [sys.executable, '-m', 'gunicorn', 'logging_probe_app:app', '--worker-class',
                   'app.asgi_worker.UzCureUvicornWorker', '--workers', '1', '--bind', f'127.0.0.1:{port}', '--access-logfile', '-']
    env = {**os.environ, 'PYTHONPATH': os.pathsep.join((str(tmp_path), os.getcwd(), os.environ.get('PYTHONPATH', '')))}
    logfile = tmp_path / 'server.log'
    with logfile.open('w') as output:
        process = subprocess.Popen(command, env=env, stdout=output, stderr=subprocess.STDOUT)
        try:
            deadline = time.monotonic() + 10
            while True:
                try:
                    with urlopen(f'http://127.0.0.1:{port}/health?arbitrary={canary}', timeout=1) as response:
                        assert response.status == 200
                        assert json.load(response) == {'received': canary}
                    break
                except OSError:
                    if process.poll() is not None or time.monotonic() > deadline:
                        pytest.fail('Local test server did not start: ' + logfile.read_text(encoding="utf-8"))
                    time.sleep(0.05)
        finally:
            process.terminate()
            process.wait(timeout=10)
    text = logfile.read_text(encoding="utf-8")
    assert canary not in text
    assert 'GET /health HTTP/1.1' in text
    assert '200' in text
