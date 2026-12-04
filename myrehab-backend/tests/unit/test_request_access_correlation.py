"""Actual server emission, concurrency and privacy; no external requests."""
import concurrent.futures
import json
import os
import socket
import subprocess
import sys
import time
import uuid
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import pytest


@pytest.mark.parametrize('server', ['uvicorn', 'gunicorn'])
@pytest.mark.parametrize('environment', ['development', 'staging'])
@pytest.mark.parametrize('invalid', [False, True])
def test_actual_response_access_and_job_carrier_share_bounded_identity(tmp_path, server, environment, invalid):
    module = tmp_path / 'correlation_probe.py'
    module.write_text('''
import asyncio, inspect, logging
from contextlib import asynccontextmanager
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.middleware.cors import CORSMiddleware
from app.core.secure_logging import setup_secure_logging
from app.middleware.request_id import RequestIDMiddleware
from app.core.request_context import get_request_id
from app.core.telemetry import inject_trace_context
try:
    from app.core.request_logging import configure_request_logging
except ImportError:
    configure_request_logging = lambda: None
@asynccontextmanager
async def lifespan(app):
    configure_request_logging()
    setup_secure_logging()
    yield
async def fail(request):
    raise RuntimeError('SYNTHETIC_SERVER_FAILURE')
async def probe(request):
    await asyncio.sleep(.005)
    carrier = inject_trace_context({})['__trace_context']
    return JSONResponse({'request_id':get_request_id(), 'carrier':carrier})
try:
    from app.core.website_application import CorrelatedFastAPI as ProbeApp
except ImportError:
    ProbeApp=Starlette
app=ProbeApp(routes=[Route('/probe',probe),Route('/fail',fail)],lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=['https://staging.uzcure.com'])
options={'correlate_access':True} if 'correlate_access' in inspect.signature(RequestIDMiddleware).parameters else {}
if ProbeApp is Starlette: app.add_middleware(RequestIDMiddleware, **options)
''')
    with socket.socket() as bound:
        bound.bind(('127.0.0.1', 0)); port=bound.getsockname()[1]
    command=[sys.executable,'-m',server,'correlation_probe:app']
    if server=='uvicorn': command+=['--host','127.0.0.1','--port',str(port)]
    else: command+=['--worker-class','app.asgi_worker.UzCureUvicornWorker','--workers','1','--bind',f'127.0.0.1:{port}','--access-logfile','-']
    env={**os.environ,'ENVIRONMENT':environment,'DB_SSLMODE':'require','PYTHONPATH':os.pathsep.join((str(tmp_path),os.getcwd(),os.environ.get('PYTHONPATH','')))}
    log=tmp_path/'server.log'
    def request(rid=None):
        headers={'X-Request-ID':rid} if rid else {}
        with urlopen(Request(f'http://127.0.0.1:{port}/probe?clinical=NOT_SECRET_QUERY',headers=headers),timeout=3) as response:
            body=json.load(response)
            assert response.headers['X-Request-ID']==body['request_id']==body['carrier']['request_id']
            return body['request_id']
    with log.open('w') as output:
        process=subprocess.Popen(command,env=env,stdout=output,stderr=subprocess.STDOUT)
        try:
            deadline=time.monotonic()+15
            while True:
                try:
                    request();break
                except OSError:
                    if process.poll() is not None or time.monotonic()>deadline: pytest.fail(log.read_text())
                    time.sleep(.05)
            ids=[str(uuid.uuid4()) for _ in range(8)]
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                assert list(pool.map(request,ids))==ids
            failure_id=str(uuid.uuid4())
            with pytest.raises(HTTPError) as failure:
                urlopen(Request(f'http://127.0.0.1:{port}/fail?clinical=NOT_SECRET_QUERY',headers={'X-Request-ID':failure_id}),timeout=3)
            assert failure.value.code==500
            assert failure.value.headers.get('X-Request-ID')==failure_id
            replaced=request('UNSAFE_HEADER_NOT_SECRET '+('x'*200)) if invalid else request()
            uuid.UUID(replaced)
            assert replaced not in ids
            with urlopen(Request(f'http://127.0.0.1:{port}/probe',method='OPTIONS',headers={
                'Origin':'https://staging.uzcure.com','Access-Control-Request-Method':'GET'}),timeout=3) as response:
                uuid.UUID(response.headers['X-Request-ID'])
                assert response.headers['Access-Control-Allow-Origin']=='https://staging.uzcure.com'
        finally:
            process.terminate();process.wait(timeout=10)
    output=log.read_text()
    assert 'NOT_SECRET_QUERY' not in output and 'UNSAFE_HEADER_NOT_SECRET' not in output
    events=[]
    for line in output.splitlines():
        try: event=json.loads(line)
        except ValueError: continue
        if event.get('logger')=='uvicorn.access':events.append(event)
    assert set(ids+[replaced,failure_id]).issubset({event.get('request_id') for event in events})
    assert all((event['path'],event['status']) in {('/probe',200),('/fail',500)} for event in events)


@pytest.mark.asyncio
@pytest.mark.parametrize('headers', [
    [(b'x-request-id',b'bad\nheader')], [(b'x-request-id',b'x'*2000)],
    [(b'x-request-id',str(uuid.uuid4()).encode()),(b'x-request-id',str(uuid.uuid4()).encode())],
])
async def test_unsafe_or_duplicate_ids_are_replaced_and_context_resets(headers):
    from app.middleware.request_id import RequestIDMiddleware
    from app.core.request_context import get_request_id
    seen=[]
    async def app(scope,receive,send):
        assert scope['state']['request_id']==get_request_id()
        await send({'type':'http.response.start','status':204,'headers':[]})
        await send({'type':'http.response.body','body':b''})
    async def send(message): seen.append((get_request_id(),message))
    before=get_request_id()
    await RequestIDMiddleware(app,correlate_access=True)({'type':'http','headers':headers},None,send)
    rid=seen[0][0];uuid.UUID(rid)
    assert seen[1][0]==rid
    assert dict(seen[0][1]['headers'])[b'x-request-id'].decode()==rid
    assert get_request_id()==before
