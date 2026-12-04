import copy
import unittest
from unittest.mock import patch
from uzcure_v4 import engine
from uzcure_v4.registry import Registry

class QueryCaptured(Exception):
    pass

CONTEXT_QUERY = 'graded walking after ACL reconstruction'
ABSENT = object()

def make_assessment(activity=ABSENT, context=CONTEXT_QUERY):
    need = {"id": "N1", "goal_en": "walking endurance", "search_query_en": context, "requested_by_doctor": True}
    if activity is not ABSENT:
        need["activity_query_en"] = activity
    return {"facts": [], "restrictions": [], "medications": [], "care_needs": [],
        "condition_codes": ["acl_reconstruction"], "comorbidity_codes": [], "unmapped_conditions": [],
        "retrieval_needs": [need],
        "safety_domains": [], "phased_progression": {"needed": False, "reason_en": ""},
        "acute_status": "stable", "red_flags": [], "plan_duration_days": 28,
        "missing_information": [], "input_language": "en", "summary_en": "ACL rehabilitation"}

class ActivityQueryBoundaryTests(unittest.TestCase):
    def retrieve(self, assessment):
        """Run the real engine through RETRIEVE; return what reached the embedding call, BM25 and the trace."""
        reg = Registry([{"exercise_id": "fixture", "canonical_name": "Walking", "specialty": "msk"}])
        reg.vecs = [[1.0]]
        embedded, lexical, job = [], [], {}
        real_bm25 = reg.bm25
        def embed(texts, *args):
            embedded.append(list(texts))
            return [[1.0] for _ in assessment["retrieval_needs"]], {}  # needs only: no server-made typical need
        def bm25(query, *args, **kwargs):
            lexical.append(query)
            return real_bm25(query, *args, **kwargs)
        def llm(*args, **kwargs):
            if llm.calls:
                raise QueryCaptured()  # stop at the first call after RETRIEVE
            llm.calls += 1
            return assessment
        llm.calls = 0
        with patch('uzcure_v4.core.llm_json', side_effect=llm), patch('uzcure_v4.core.embed', side_effect=embed), \
                patch.object(reg, 'bm25', side_effect=bm25):
            with self.assertRaises(QueryCaptured):
                engine.run('Synthetic adult case: walking after ACL reconstruction.', engine.V4_CFG, reg, [], job)
        self.assertEqual(len(embedded), 1, 'one embedding call for the needs')
        return embedded[0], lexical, job['retrieval_trace']['N1']

    def test_real_run_embeds_activity_without_discarding_condition_context(self):
        assessment = make_assessment('graded walking')
        reg = Registry([{"exercise_id": "fixture", "canonical_name": "Walking", "specialty": "msk"}])
        reg.vecs = [[1.0]]
        captured = []
        def embed(texts, *args):
            captured.extend(texts)
            raise QueryCaptured()
        with patch('uzcure_v4.core.llm_json', return_value=assessment), patch('uzcure_v4.core.embed', side_effect=embed):
            with self.assertRaises(QueryCaptured):
                engine.run('Synthetic adult case: walking after ACL reconstruction.', engine.V4_CFG, reg, [], {})
        self.assertEqual(captured[0], 'graded walking')
        self.assertEqual(assessment['condition_codes'], ['acl_reconstruction'])
        self.assertEqual(assessment['retrieval_needs'][0]['search_query_en'], 'graded walking after ACL reconstruction')

    def test_activity_query_reaches_embedding_lexical_search_and_trace(self):
        embedded, lexical, trace = self.retrieve(make_assessment('  graded walking\n'))
        self.assertEqual(embedded[0], 'graded walking')
        self.assertEqual(lexical, ['graded walking'])
        self.assertEqual(trace['query_used'], 'graded walking')
        self.assertEqual(trace['context_query'], CONTEXT_QUERY)
        self.assertEqual(trace['condition_codes'], ['acl_reconstruction'])

    def test_blank_activity_query_falls_back_to_the_context_query(self):
        """A whitespace-only activity query is no query: it must not reach either retrieval channel as ''."""
        for label, activity in (('absent', ABSENT), ('null', None), ('empty', ''), ('spaces', '   '),
                                ('tab_newline', '\t\n'), ('no_break_space', ' '), ('mixed', ' \r\n\t ')):
            with self.subTest(activity=label):
                assessment = make_assessment(activity)
                before = copy.deepcopy(assessment['retrieval_needs'][0])
                embedded, lexical, trace = self.retrieve(assessment)
                self.assertEqual(embedded[0], CONTEXT_QUERY)
                self.assertEqual(lexical, [CONTEXT_QUERY])
                self.assertEqual(trace['query_used'], CONTEXT_QUERY)
                self.assertEqual(trace['context_query'], CONTEXT_QUERY)
                self.assertEqual(assessment['retrieval_needs'][0], before, 'the assessment itself is not rewritten')

    def test_fallback_context_query_is_trimmed(self):
        embedded, lexical, trace = self.retrieve(make_assessment('   ', context='  ' + CONTEXT_QUERY + ' \n'))
        self.assertEqual(embedded[0], CONTEXT_QUERY)
        self.assertEqual(lexical, [CONTEXT_QUERY])
        self.assertEqual(trace['query_used'], CONTEXT_QUERY)
