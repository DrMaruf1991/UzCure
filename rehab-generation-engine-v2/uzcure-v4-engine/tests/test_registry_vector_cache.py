import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uzcure_v4 import core
from uzcure_v4.api import App
from uzcure_v4.config import Settings
from uzcure_v4.registry import Registry, rows_from_file

FIXTURE = Path(__file__).parent / 'fixtures' / 'registry_sample.jsonl'
UNIT = [1.0] + [0.0] * (core.EMBEDDING_DIMENSIONS - 1)


def malformed_vector_sets(count):
    """Provider answers that are well-formed HTTP but not usable embeddings for `count` documents."""
    return {
        'wrong_dimension': [[1.0] * 8 for _ in range(count)],
        'not_unit_norm': [[0.5] * core.EMBEDDING_DIMENSIONS for _ in range(count)],
        'short_batch': [list(UNIT) for _ in range(count - 1)],
        'long_batch': [list(UNIT) for _ in range(count + 1)],
        'nan_value': [[float('nan')] + [0.0] * (core.EMBEDDING_DIMENSIONS - 1)] + [list(UNIT) for _ in range(count - 1)],
        'non_numeric_value': [['1.0'] + [0.0] * (core.EMBEDDING_DIMENSIONS - 1)] + [list(UNIT) for _ in range(count - 1)],
        'vector_not_a_list': [None] + [list(UNIT) for _ in range(count - 1)],
    }


class VectorCacheTests(unittest.TestCase):
    def test_document_change_changes_cache_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            rows = rows_from_file(FIXTURE)
            original = Registry(rows, directory)
            with patch.object(Registry, '_doc', return_value='changed embedding input'):
                changed = Registry(rows, directory)
            self.assertEqual(original.content_hash, changed.content_hash)
            self.assertNotEqual(original._vec_path(), changed._vec_path())

    def test_corrupt_cache_does_not_crash_registry_loading(self):
        with tempfile.TemporaryDirectory() as directory:
            rows = rows_from_file(FIXTURE)
            registry = Registry(rows, directory)
            registry._vec_path().write_text('{', encoding='utf-8')
            self.assertTrue(Registry(rows, directory).vecs is None, 'invalid cache accepted')

    def test_provider_dimension_mismatch_cannot_mark_vectors_ready(self):
        with tempfile.TemporaryDirectory() as directory:
            registry = Registry(rows_from_file(FIXTURE), directory)
            with patch('uzcure_v4.core.embed', return_value=([[1.0]] * len(registry.rows), {})):
                with self.assertRaises(core.ProviderError) as raised:
                    registry.ensure_vectors()
            self.assertEqual(raised.exception.code, 'PROVIDER_BAD_OUTPUT')
            self.assertIsNone(registry.vecs)
            self.assertFalse(registry._vec_path().exists())

    def test_valid_cache_reused_but_nonfinite_cache_rebuilt(self):
        with tempfile.TemporaryDirectory() as directory:
            rows = rows_from_file(FIXTURE)
            registry = Registry(rows, directory)
            vectors = [list(UNIT) for _ in rows]
            with patch('uzcure_v4.core.embed', return_value=(vectors, {})):
                registry.ensure_vectors()
            cached = Registry(rows, directory)
            self.assertEqual(cached.vecs, vectors)
            path = registry._vec_path()
            data = json.loads(path.read_text(encoding='utf-8'))
            data['vectors'][0][0] = float('nan')
            path.write_text(json.dumps(data), encoding='utf-8')
            self.assertTrue(Registry(rows, directory).vecs is None, 'invalid cache accepted')


class MalformedProviderVectorTests(unittest.TestCase):
    """Malformed embeddings are a provider failure with a stable code, never a bare crash of boot or of a job."""

    def test_every_malformed_vector_shape_is_a_stable_provider_error(self):
        rows = rows_from_file(FIXTURE)
        for name, vectors in malformed_vector_sets(len(rows)).items():
            with self.subTest(shape=name), tempfile.TemporaryDirectory() as directory:
                registry = Registry(rows, directory)
                with patch('uzcure_v4.core.embed', return_value=(vectors, {})):
                    with self.assertRaises(core.ProviderError) as raised:
                        registry.ensure_vectors()
                self.assertEqual(raised.exception.code, 'PROVIDER_BAD_OUTPUT')
                self.assertTrue(raised.exception.retryable)
                self.assertIsNone(registry.vecs)
                self.assertEqual(list(Path(directory).glob('*vectors*')), [], 'nothing published or left behind')

    def test_malformed_embedding_response_body_is_a_stable_provider_error(self):
        """The real core.embed runs; only the HTTP layer is replaced by a 200 answer of the wrong shape."""
        rows = rows_from_file(FIXTURE)
        bodies = {'no_data_key': {'object': 'list', 'usage': {'total_tokens': 1}},
                  'data_not_a_list': {'data': None}, 'item_without_embedding': {'data': [{'index': 0}] * len(rows)},
                  'item_not_an_object': {'data': ['x'] * len(rows)}}
        for name, body in bodies.items():
            with self.subTest(body=name), tempfile.TemporaryDirectory() as directory:
                core.configure(Settings(openai_api_key='sk-test-not-real', data_dir=directory))
                registry = Registry(rows, directory)
                with patch('uzcure_v4.core._openai', return_value=body):
                    with self.assertRaises(core.ProviderError) as raised:
                        registry.ensure_vectors()
                self.assertEqual(raised.exception.code, 'PROVIDER_BAD_OUTPUT')
                self.assertIsNone(registry.vecs)

    def test_cache_write_failure_is_not_reported_as_a_provider_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            rows = rows_from_file(FIXTURE)
            registry = Registry(rows, directory)
            with patch('uzcure_v4.core.embed', return_value=([list(UNIT) for _ in rows], {})), \
                    patch('uzcure_v4.registry.os.replace', side_effect=OSError('disk full')):
                with self.assertRaises(OSError):
                    registry.ensure_vectors()
            self.assertIsNone(registry.vecs)
            self.assertEqual(list(Path(directory).glob('*vectors*')), [])

    def test_boot_serves_not_ready_and_the_next_valid_answer_recovers(self):
        rows = rows_from_file(FIXTURE)
        for name, vectors in malformed_vector_sets(len(rows)).items():
            with self.subTest(shape=name), tempfile.TemporaryDirectory() as directory:
                settings = Settings(openai_api_key='sk-test-not-real', registry_source='file',
                                    registry_file=str(FIXTURE), data_dir=directory, job_store='memory')
                with patch('uzcure_v4.core.embed', return_value=(vectors, {})):
                    with self.assertLogs('uzcure_v4', level='WARNING') as logs:
                        app = App(settings)  # must not raise: the container would crash-loop
                try:
                    self.assertIn('PROVIDER_BAD_OUTPUT', '\n'.join(logs.output))
                    self.assertFalse(app.health()['ready'])
                    self.assertFalse(app.svc.reg.status()['vectors_ready'])
                    self.assertEqual(list(Path(directory).glob('*vectors*')), [])
                    good = [list(UNIT) for _ in rows]
                    with patch('uzcure_v4.core.embed', return_value=(good, {})):
                        app.svc.reg.ensure_vectors()  # what the next job does
                    self.assertTrue(app.health()['ready'])
                    self.assertEqual(Registry(rows, directory).vecs, good)
                finally:
                    app.svc.pool.shutdown(wait=False)
