"""Actual Uvicorn path serialization: query privacy and bounded path limits."""
import logging

import pytest
from uvicorn.protocols.utils import get_path_with_query_string
from uvicorn.logging import AccessFormatter

from app.core.secure_logging import PHIMaskingFilter


@pytest.mark.parametrize('decoded_path, expected', [
    ('/health\nFORGED', '/health%0AFORGED'),
    ('/health\r\nFORGED', '/health%0D%0AFORGED'),
    ('/health\tFORGED', '/health%09FORGED'),
    ('/health?literal', '/health%3Fliteral'),
    ('/health#literal', '/health%23literal'),
    ('/health%3Fliteral', '/health%253Fliteral'),
])
def test_uvicorn_escapes_path_controls_and_filter_removes_only_real_query(decoded_path, expected):
    target = get_path_with_query_string({'path': decoded_path, 'query_string': b'arbitrary=NOT_SECRET_QUERY_CANARY'})
    record = logging.LogRecord('uvicorn.access', logging.INFO, __file__, 1,
        '%s - "%s %s HTTP/%s" %d', ('127.0.0.1:1', 'GET', target, '1.1', 200), None)
    assert PHIMaskingFilter().filter(record)
    text = AccessFormatter('%(request_line)s %(status_code)s', use_colors=False).format(record)
    assert 'NOT_SECRET_QUERY_CANARY' not in text
    assert record.args[2] == expected
    assert '\n' not in text and '\r' not in text and '\t' not in text


def test_retained_path_is_not_claimed_to_be_deidentified():
    # Route-template minimization is a separate boundary: this filter removes
    # all query values but deliberately retains the existing path metadata.
    target = get_path_with_query_string({'path': '/record/NOT_SECRET_PATH_CANARY', 'query_string': b''})
    record = logging.LogRecord('uvicorn.access', logging.INFO, __file__, 1,
        '%s - "%s %s HTTP/%s" %d', ('127.0.0.1:1', 'GET', target, '1.1', 200), None)
    assert PHIMaskingFilter().filter(record)
    assert 'NOT_SECRET_PATH_CANARY' in record.getMessage()
