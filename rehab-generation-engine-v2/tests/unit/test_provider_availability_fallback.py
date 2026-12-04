import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
import httpx
from app.features.plan_generation.infrastructure.provider_availability import select_available, models_available


class AvailabilitySelectionTests(unittest.TestCase):
    def test_health_reports_actual_vendor_and_configured_primary(self):
        from app.features.plan_generation.infrastructure import llm_factory
        leaf = SimpleNamespace(_selection_reason='primary_unavailable_or_schema_ineligible', provider_contract=lambda: {'provider':'openai'})
        with patch.object(llm_factory, 'build_llm_provider', return_value=leaf), patch.object(llm_factory, 'selected_generation_provider', return_value='anthropic'), patch.object(llm_factory, 'get_settings', return_value=SimpleNamespace(PLAN_LLM_FALLBACK_PROVIDER='openai')):
            contract = llm_factory.active_provider_contract()
        self.assertEqual(contract['provider'], 'openai')
        self.assertEqual(contract['configured_primary'], 'anthropic')
        self.assertEqual(contract['fallback_provider'], 'openai')
        self.assertEqual(contract['selection_reason'], 'primary_unavailable_or_schema_ineligible')

    def test_healthy_primary_never_constructs_fallback(self):
        primary = object()
        fallback = Mock()
        self.assertIs(select_available(primary, fallback, lambda p: True), primary)
        fallback.assert_not_called()

    def test_unavailable_primary_selects_verified_backup(self):
        primary, backup = object(), object()
        self.assertIs(select_available(primary, lambda: backup, lambda p: p is backup), backup)

    def test_both_unavailable_fail_closed(self):
        with self.assertRaises(RuntimeError):
            select_available(object(), object, lambda p: False)

    def test_workspace_header_and_every_model_are_checked(self):
        seen = []
        def serve(request):
            self.assertEqual(request.headers['anthropic-workspace-id'], 'workspace-test')
            self.assertEqual(request.headers['x-api-key'], 'fake-key')
            self.assertEqual(request.method, 'GET')
            seen.append(request.url.path)
            return httpx.Response(200, json={'id': request.url.path.split('/')[-1]})
        provider = SimpleNamespace(_configured_provider_name='anthropic', routed_models=lambda: ['one', 'two'])
        with httpx.Client(transport=httpx.MockTransport(serve)) as client:
            self.assertTrue(models_available(provider, api_key='fake-key', workspace_id='workspace-test', client=client))
        self.assertEqual(seen, ['/v1/models/one', '/v1/models/two'])

    def test_http_failure_and_network_failure_make_primary_unavailable(self):
        provider = SimpleNamespace(_configured_provider_name='openai', routed_models=lambda: ['one'])
        with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(503))) as client:
            self.assertFalse(models_available(provider, api_key='fake-key', client=client))
        def unavailable(request):
            raise httpx.ConnectError('offline', request=request)
        with httpx.Client(transport=httpx.MockTransport(unavailable)) as client:
            self.assertFalse(models_available(provider, api_key='fake-key', client=client))

    def test_primary_is_preferred_again_after_recovery(self):
        primary, backup = object(), object()
        self.assertIs(select_available(primary, lambda: backup, lambda p: p is backup), backup)
        self.assertIs(select_available(primary, lambda: backup, lambda p: True), primary)


if __name__ == '__main__':
    unittest.main()
