"""Patient-authored structure survives compact validation without clinical templates."""
import unittest
from types import SimpleNamespace
from uzcure_v4 import engine as e


def context(duration=None):
    return {'by_need': {}, 'assess': {'facts': [], 'restrictions': [], 'medications': [],
        'phased_progression': {'needed': False}, 'care_needs': [], 'retrieval_needs': []},
        'evidence_ids': [], 'duration': duration, 'platform': True}


def phase():
    return {'name': 'Reassessment', 'goal': 'Exercise is withheld pending the documented clinical reassessment.',
        'from_day': None, 'to_day': None, 'exercise_prescription': 'none', 'exercises': [],
        'progression': {'text': 'Clinical reassessment', 'source_ids': [], 'unsourced': True}}


def plan(n):
    return {'phases': [phase() for _ in range(n)], 'statements': [], 'needs_disposition': []}


class IndividualStructure(unittest.TestCase):
    def test_no_prompt_phase_exercise_or_need_quota(self):
        for text, quota in [(e.AUTHOR_SYS, '2-3 consecutive phases'),
                            (e.AUTHOR_SYS, '1-2 per need'), (e.ASSESS_SYS, 'typically 4-6')]:
            self.assertNotIn(quota, text)

    def test_individual_phase_counts_and_explicit_nonexercise_phases(self):
        for n in (1, 2, 3, 5, 6, 9):
            with self.subTest(phases=n):
                issues, _ = e.check(plan(n), context(), SimpleNamespace(by_id={}))
                self.assertEqual(issues, [])

    def test_unknown_duration_is_representable(self):
        props = e.author_schema(True)['properties']['phases']['items']['properties']
        self.assertIn('null', props['from_day']['type'])
        self.assertIn('null', props['to_day']['type'])
        self.assertIn('exercise_prescription', props)

    def test_nonexercise_intent_requires_reason_and_is_sent_to_verifier(self):
        p = plan(1)
        p['phases'][0]['goal'] = ''
        issues, _ = e.check(p, context(), SimpleNamespace(by_id={}))
        self.assertTrue(any('reason' in i['text'] for i in issues))
        p = plan(1)
        ctx = context()
        ctx['assess'].update(missing_information=[], blocking_missing=[], contradictions=[], platform_disposition_reason='')
        p.update(doctor_questions=[], uncovered_needs=[])
        item = next(x for x in e.items_for_verify(p, ctx, SimpleNamespace(by_id={})) if x['ref'] == 'ph0')
        self.assertEqual(item['exercise_prescription'], 'none')
        self.assertEqual(item['goal'], p['phases'][0]['goal'])

    def test_invalid_phase_interval_is_an_error_not_one_day(self):
        p = plan(1)
        p['phases'][0].update(from_day=5, to_day=2)
        issues, _ = e.check(p, context(2), SimpleNamespace(by_id={}))
        self.assertTrue(any('interval' in i['text'] for i in issues))

class AdapterStructure(unittest.TestCase):
    def test_phase_count_unknown_timing_and_reasons_survive_four_languages(self):
        from uzcure_v4 import platform as pl
        from test_platform import assess
        for n in (1, 2, 3, 5, 6, 9):
            p = plan(n)
            p.update(doctor_questions=[], uncovered_needs=[], medication_schedule=[], diet_plan={})
            texts = {lang: {f'p{i}.{key}': f'{lang} phase {i} {key}'
                           for i in range(n) for key in ('name', 'goal', 'prog')} for lang in e.LANGS}
            job = {'assess': assess(), 'plan': p, 'platform_texts': texts, 'verify': {'items': []}}
            answer, report = pl.author(job, SimpleNamespace(by_id={}), source_id='case', policy_version='p')
            self.assertEqual(len(answer['plan']['phases']), n)
            self.assertNotIn('total_duration_days', answer['plan']['plan_metadata'])
            for i, ph in enumerate(answer['plan']['phases']):
                self.assertIsNone(ph['duration_days'])
                self.assertEqual(ph['exercise_prescription'], 'none')
                self.assertEqual(len(ph['goal']), 4)
                self.assertEqual(report['refs'][f'phases.{i}.exercise_prescription'], f'ph{i}')

    def test_withheld_last_exercise_does_not_create_nonexercise_intent(self):
        from uzcure_v4 import platform as pl
        from test_platform import assess
        p = plan(1)
        p['phases'][0]['exercise_prescription'] = 'prescribed'
        p['phases'][0]['exercises'] = [{'exercise_id': 'unknown'}]
        p.update(doctor_questions=[], uncovered_needs=[], medication_schedule=[], diet_plan={})
        answer, _ = pl.author({'assess': assess(), 'plan': p, 'verify': {'items': []}},
                              SimpleNamespace(by_id={}), source_id='case', policy_version='p')
        self.assertEqual(answer['plan']['phases'][0]['exercises'], [])
        self.assertEqual(answer['plan']['phases'][0]['exercise_prescription'], 'prescribed')

    def test_missing_record_duration_reaches_author_as_unknown(self):
        import json
        import test_engine as t

        class UnknownDuration(t.Fake):
            author_durations = []
            def llm_json(self, step, model, effort, system, user, schema, name, *args, **kwargs):
                out = super().llm_json(step, model, effort, system, user, schema, name, *args, **kwargs)
                if name == 'assess':
                    out['plan_duration_days'] = None
                if name == 'author':
                    self.author_durations.append(json.loads(user)['plan_duration_days'] if isinstance(user, str) else user['plan_duration_days'])
                    for ph in out['phases']:
                        ph.update(from_day=None, to_day=None)
                return out

        fake = UnknownDuration('ok')
        job, _ = t.run('ok', fake)
        self.assertEqual(fake.author_durations, [None])
        self.assertEqual(job['duration_source'], 'unspecified')
        self.assertTrue(any(i['kind'] == 'duration_unspecified' for i in job['review_items']))
        self.assertTrue(all(ph['from_day'] is None and ph['to_day'] is None for ph in job['plan']['phases']))

    def test_missing_frequency_is_held_not_filled_from_registry(self):
        import test_engine as t
        helper = t.CheckRules()
        ctx = helper.ctx()
        p = helper.plan(ctx)
        ex = p['phases'][0]['exercises'][0]
        ex['sessions_per_day'] = ex['days_per_week'] = None
        issues, fixes = e.check(p, ctx, t.REG)
        self.assertIsNone(ex['sessions_per_day'])
        self.assertIsNone(ex['days_per_week'])
        self.assertEqual(fixes['frequency_from_registry'], [])
        self.assertTrue(any('no prescribed frequency' in i['text'] for i in issues))

    def test_missing_frequency_never_sends_the_exercise_to_repair(self):
        import test_engine as t
        helper = t.CheckRules()
        ctx = helper.ctx()
        p = helper.plan(ctx)
        ex = p['phases'][0]['exercises'][0]
        ex['sessions_per_day'] = ex['days_per_week'] = None
        issues, _ = e.check(p, ctx, t.REG)
        self.assertFalse([i for i in issues if i['level'] == 'error' and 'frequency' in i['text']])

    def test_invalid_dose_is_explicit_and_adapter_never_erases_it(self):
        from uzcure_v4 import platform as pl
        from test_platform import assess
        import test_engine as t
        helper = t.CheckRules()
        ctx = helper.ctx()
        p = helper.plan(ctx)
        ex = p['phases'][0]['exercises'][0]
        ex.update(hold_seconds=601, days_per_week=8)
        issues, _ = e.check(p, ctx, t.REG)
        self.assertTrue(any('invalid hold_seconds' in i['text'] for i in issues))
        self.assertTrue(any('invalid days_per_week' in i['text'] for i in issues))
        answer, _ = pl.author({'assess': assess(), 'plan': p, 'verify': {'items': []}},
                             t.REG, source_id='case', policy_version='p')
        actual = answer['plan']['phases'][0]['exercises'][0]
        self.assertEqual(actual['hold_seconds'], 601)
        self.assertEqual(actual['days_per_week'], 8)

    def test_all_registry_matched_exercises_survive_adapter_without_count_quota(self):
        from uzcure_v4 import platform as pl
        from test_platform import assess
        import test_engine as t
        helper = t.CheckRules()
        template = helper.plan(helper.ctx())['phases'][0]['exercises'][0]
        for count in (0, 1, 2, 3, 5, 6, 9):
            p = plan(1)
            p['phases'][0].update(exercise_prescription='prescribed' if count else 'none',
                exercises=[{**template, 'exercise_id': str(i)} for i in range(count)])
            p.update(doctor_questions=[], uncovered_needs=[], medication_schedule=[], diet_plan={})
            # Independent registry identities isolate collection preservation; no approval is manufactured.
            row = next(iter(t.REG.by_id.values()))
            registry = SimpleNamespace(by_id={str(i): row for i in range(count)})
            answer, _ = pl.author({'assess': assess(), 'plan': p, 'verify': {'items': []}},
                                 registry, source_id='case', policy_version='p')
            self.assertEqual(len(answer['plan']['phases'][0]['exercises']), count)

class ExactExerciseDuration(unittest.TestCase):
    def test_seconds_wire_check_verify_adapter_and_four_language_render(self):
        from uzcure_v4 import platform as pl
        from test_platform import assess
        import test_engine as t
        helper = t.CheckRules()
        props = e.author_schema(True)['properties']['phases']['items']['properties']['exercises']['items']['properties']
        self.assertIn('duration_seconds', props)
        for seconds in ('0.5', '30', '90', '3600'):
            ctx = helper.ctx()
            p = helper.plan(ctx)
            ex = p['phases'][0]['exercises'][0]
            ex.update(sets=None, reps=None, hold_seconds=None, duration_minutes=None, duration_seconds=seconds)
            issues, _ = e.check(p, ctx, t.REG)
            self.assertFalse(any(i['ref']=='ex0_0' and i['level']=='error' for i in issues))
            item = next(x for x in e.items_for_verify(p, ctx, t.REG) if x['ref']=='ex0_0')
            self.assertEqual(item['dose']['duration_seconds'], seconds)
            answer, _ = pl.author({'assess': assess(), 'plan': p, 'verify': {'items': []}}, t.REG, source_id='case', policy_version='p')
            actual = answer['plan']['phases'][0]['exercises'][0]
            self.assertEqual(actual['duration_seconds'], seconds)
            self.assertIsNone(actual['duration_minutes'])
            for lang in e.LANGS:
                self.assertTrue(any(seconds in text for text in e._dose(ex, lang, ('set','rep','min','hold','day','week'))))

    def test_invalid_or_conflicting_seconds_are_refused_not_rounded(self):
        import test_engine as t
        helper = t.CheckRules()
        for seconds, minutes in [('NaN',None), ('1e2',None), ('0',None), ('-1',None), (0.5,None), ('9'*65,None), ('30',1)]:
            ctx = helper.ctx()
            p = helper.plan(ctx)
            ex=p['phases'][0]['exercises'][0]
            ex.update(duration_seconds=seconds,duration_minutes=minutes)
            issues,_=e.check(p,ctx,t.REG)
            self.assertTrue(any('duration' in i['text'] and i['level']=='error' for i in issues), (seconds,minutes))
