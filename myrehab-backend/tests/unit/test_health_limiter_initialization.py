"""A health-only boot must report actual configured limiter authority."""
import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import rate_middleware as rm


def configured(monkeypatch, healthy=True):
    monkeypatch.setattr(rm, '_rate_limit_disabled', lambda: False)
    monkeypatch.setattr(rm, '_observed_instances', lambda: 1)
    monkeypatch.setattr('app.core.rate_limit.rate_limit_backend', lambda: 'postgres')
    monkeypatch.setattr('app.core.rate_limit.rate_limit_enforcement_scope', lambda: 'shared')
    monkeypatch.setattr('app.core.rate_limit.rate_limit_storage_uri', lambda: 'postgresql://synthetic.invalid/test')
    store = SimpleNamespace(check=lambda: healthy, condition=lambda: {'backend':'postgres','degraded':not healthy})
    monkeypatch.setattr('limits.storage.storage_from_string', lambda *a, **kw: store)
    manager = rm.RateLimiterManager()
    monkeypatch.setattr(rm, '_manager', manager)
    return manager


@pytest.mark.parametrize('healthy', [True, False])
def test_health_before_any_limited_request_initializes_authority_without_hiding_store_state(monkeypatch, healthy):
    manager = configured(monkeypatch, healthy)
    assert manager._mode == 'disabled'  # actual startup preimage, not a manually initialized fixture
    assert rm.get_rate_limiter_mode() == 'postgres'
    condition = rm.rate_limiter_condition()
    assert condition['middleware'] == condition['decorators'] == 'postgres'
    assert condition['split_brain'] is False
    assert condition['store']['healthy'] is healthy


def test_condition_called_first_also_initializes_the_manager(monkeypatch):
    configured(monkeypatch)
    assert rm.rate_limiter_condition()['middleware'] == 'postgres'


def test_explicitly_disabled_limiter_does_not_open_a_storage_adapter(monkeypatch):
    manager = configured(monkeypatch)
    monkeypatch.setattr(rm, '_rate_limit_disabled', lambda: True)
    def forbidden(): pytest.fail('disabled limiter tried to initialize storage')
    monkeypatch.setattr(manager, 'get_limiter', forbidden)
    assert rm.get_rate_limiter_mode() == 'disabled'


def test_existing_real_fallback_is_not_overwritten_by_health(monkeypatch):
    manager = configured(monkeypatch)
    manager._mode = 'memory'
    condition = rm.rate_limiter_condition()
    assert condition['middleware'] == 'memory'
    assert condition['effective'] == 'memory' and condition['split_brain'] is True


def test_initialization_failure_is_named_without_logging_connection_details(monkeypatch, caplog):
    manager = configured(monkeypatch)
    def broken(): raise RuntimeError('NOT_SECRET_CONNECTION_CANARY')
    monkeypatch.setattr(manager, 'get_limiter', broken)
    condition = rm.rate_limiter_condition()
    assert condition['initialization_error_type'] == 'RuntimeError'
    assert condition['split_brain'] is True
    assert 'NOT_SECRET_CONNECTION_CANARY' not in caplog.text


@pytest.mark.parametrize('healthy', [True, False])
def test_actual_main_health_limiter_control_does_not_hide_unavailable_store(healthy):
    # Execute the exact limiter-control tail of main.health independently of
    # unrelated database/provider checks. This is a code-level negative control,
    # not a claim about a live database outage.
    module = ast.parse(Path('app/main.py').read_text(encoding='utf-8'))
    health = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == 'health')
    start = next(i for i,node in enumerate(health.body) if isinstance(node, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == '_rl' for t in node.targets))
    function = ast.parse('def probe():\n result = {"status":"ok"}\n degraded = False\n').body[0]
    function.body += health.body[start:]
    tree = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
    condition = {'split_brain':False,'under_enforced':False,'store':{'healthy':healthy}}
    namespace = {'rate_limiter_condition':lambda:condition}
    exec(compile(tree, 'app/main.py', 'exec'), namespace)
    body = namespace['probe']()
    assert body['status'] == ('ok' if healthy else 'degraded')
    if not healthy: assert body['rate_limiter_store_unavailable'] is True
