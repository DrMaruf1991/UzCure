import json
import logging
import uuid

from app.core import telemetry
from app.core.request_context import get_request_id, get_generation_context
from app.core.request_logging import JSONFormatter


def test_worker_restores_existing_transport_ids_without_exporter_and_resets(monkeypatch):
    monkeypatch.setattr(telemetry, '_configured', False)
    rid=str(uuid.uuid4());job=str(uuid.uuid4());tid=uuid.uuid4().hex
    carrier={'request_id':rid,'traceparent':f'00-{tid}-1111111111111111-00'}
    before=(get_request_id(),get_generation_context())
    with telemetry.generation_span(job,'en',carrier=carrier):
        entry=json.loads(JSONFormatter().format(logging.LogRecord('fixture',20,'test',1,'stage complete',(),None)))
        assert entry['request_id']==rid and entry['generation_id']==job and entry['trace_id']==tid
    assert (get_request_id(),get_generation_context())==before


def test_worker_drops_untrusted_carrier_text_and_resets_after_error(monkeypatch):
    monkeypatch.setattr(telemetry, '_configured', False)
    before=(get_request_id(),get_generation_context())
    try:
        with telemetry.generation_span(str(uuid.uuid4()),'en',carrier={'request_id':'UNSAFE PATIENT HEADER','traceparent':'UNSAFE TEXT'}):
            entry=JSONFormatter().format(logging.LogRecord('fixture',20,'test',1,'stage complete',(),None))
            assert 'UNSAFE' not in entry
            raise RuntimeError('synthetic failure')
    except RuntimeError:
        pass
    assert (get_request_id(),get_generation_context())==before
