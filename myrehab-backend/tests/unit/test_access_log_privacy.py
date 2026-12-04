"""Access logs retain protocol metadata, never arbitrary query values."""
import logging

import pytest
from uvicorn.logging import AccessFormatter

from app.core.secure_logging import PHIMaskingFilter

CANARY = 'NOT_SECRET_ARBITRARY_QUERY_CANARY'


@pytest.mark.parametrize('target', [
    f'/health?audit_canary={CANARY}',
    f'/health?unrecognized_name={CANARY}&unrecognized_name=second',
    f'/health?encoded=%22{CANARY}%22#fragment',
    f'/health#{CANARY}',
])
def test_uvicorn_access_target_excludes_query_and_fragment_without_breaking_formatter(target):
    record = logging.LogRecord('uvicorn.access', logging.INFO, __file__, 1,
        '%s - "%s %s HTTP/%s" %d', ('127.0.0.1:1', 'GET', target, '1.1', 200), None)
    record.request_id = 'synthetic-existing-trace'
    PHIMaskingFilter().filter(record)
    rendered = AccessFormatter('%(client_addr)s - "%(request_line)s" %(status_code)s', use_colors=False).format(record)
    assert CANARY not in rendered
    assert record.args == ('127.0.0.1:1', 'GET', '/health', '1.1', 200)
    assert 'GET /health HTTP/1.1' in rendered and '200 OK' in rendered
    assert record.request_id == 'synthetic-existing-trace'


def test_gunicorn_request_line_and_separate_query_atoms_are_safe_before_formatting():
    atoms = {'r': f'GET /health?anything={CANARY} HTTP/1.1', 'q': f'?anything={CANARY}',
             'U': f'/health?anything={CANARY}', 's': '200', 'm': 'GET', 'trace': 'existing-trace'}
    record = logging.LogRecord('gunicorn.access', logging.INFO, __file__, 1,
        '%(r)s %(U)s %(q)s %(s)s %(m)s %(trace)s', (atoms,), None)
    PHIMaskingFilter().filter(record)
    text = record.getMessage()
    assert CANARY not in text
    assert 'GET /health HTTP/1.1' in text
    assert '200 GET existing-trace' in text
    assert atoms['q'] == f'?anything={CANARY}'  # no mutation of request metadata


def test_encoded_question_mark_in_path_is_not_confused_with_a_query():
    record = logging.LogRecord('uvicorn.access', logging.INFO, __file__, 1,
        '%s - "%s %s HTTP/%s" %d', ('127.0.0.1:1', 'GET', '/path%3Fsegment?arbitrary='+CANARY, '1.1', 404), None)
    PHIMaskingFilter().filter(record)
    assert record.args[2] == '/path%3Fsegment'
    assert record.args[-1] == 404


def test_unexpected_access_record_shape_does_not_fall_back_to_raw_request_text():
    record = logging.LogRecord('uvicorn.access', logging.INFO, __file__, 1, CANARY, (), None)
    assert PHIMaskingFilter().filter(record) is False
