"""A medicine name still unverified in the patient's Cyrillic language falls back to the case's own word, verified.

Final PMC set 2 (2026-11-22): f07 'потассиум', 'нормал салин' (transliterations that are no Russian names) and f09/f17
classes ('beta blocker, unspecified') stayed unverified, the platform refused the English fallback in a Cyrillic view and
the doctor saw nameless medicine rows. The owner's transliteration rule (5b91e43) stays the first path.
"""
import unittest

from uzcure_v4 import engine as E

CFG = {}


def plan(*written):
    return {"medication_schedule": [{"medication": w} for w in written]}


class CaseNameFallback(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.verdict = True

        def judge(texts, tr, cfg, steps, deadline=None, degraded=None, langs=E.TRANSLATED):
            self.calls.append(dict(texts))
            return {k: {"ru": self.verdict, "uz": True, "uz_cyrl": self.verdict, "issue": None} for k in texts}
        self.saved, E.judge_translations = E.judge_translations, judge

    def tearDown(self):
        E.judge_translations = self.saved

    def run_fb(self, a, p, texts, tr, fid):
        return E.case_name_fallback(texts, tr, fid, p, a, CFG, [], None, [], E.TRANSLATED)

    def test_unverified_transliteration_replaced_by_the_case_word(self):  # f07
        texts = {"m0.name": "potassium"}
        tr = {"ru": {"m0.name": "потассиум"}, "uz-Latn": {}, "uz-Cyrl": {}}
        fid = {"m0.name": {"ru": False, "uz": True, "uz_cyrl": True, "issue": "not a Russian name"}}
        fid2, used = self.run_fb({"input_language": "ru"}, plan("калий"), texts, tr, fid)
        self.assertEqual(used, {"m0.name": "калий"})
        self.assertEqual(tr["ru"]["m0.name"], "калий")
        self.assertIs(fid2["m0.name"]["ru"], True)
        self.assertIsNone(fid2["m0.name"]["issue"])

    def test_a_verified_name_is_never_touched(self):  # the owner's path wins whenever it works
        texts = {"m0.name": "apixaban"}
        tr = {"ru": {"m0.name": "апиксабан"}, "uz-Latn": {}, "uz-Cyrl": {}}
        fid = {"m0.name": {"ru": True, "uz": True, "uz_cyrl": True, "issue": None}}
        _, used = self.run_fb({"input_language": "ru"}, plan("Эликвис"), texts, tr, fid)
        self.assertEqual(used, {})
        self.assertEqual(self.calls, [])
        self.assertEqual(tr["ru"]["m0.name"], "апиксабан")

    def test_judged_not_equivalent_is_not_used(self):
        self.verdict = False
        texts = {"m0.name": "potassium"}
        tr = {"ru": {"m0.name": "потассиум"}, "uz-Latn": {}, "uz-Cyrl": {}}
        fid = {"m0.name": {"ru": False, "uz": True, "uz_cyrl": True, "issue": "x"}}
        fid2, used = self.run_fb({"input_language": "ru"}, plan("калий"), texts, tr, fid)
        self.assertEqual(used, {})
        self.assertEqual(tr["ru"]["m0.name"], "потассиум")
        self.assertIs(fid2["m0.name"]["ru"], False)

    def test_latin_or_number_drift_or_english_case_not_used(self):
        texts = {"m0.name": "levothyroxine", "m1.name": "aspirin"}
        tr = {"ru": {"m0.name": "x", "m1.name": "y"}, "uz-Latn": {}, "uz-Cyrl": {}}
        fid = {k: {"ru": False, "uz": True, "uz_cyrl": True, "issue": "x"} for k in texts}
        _, used = self.run_fb({"input_language": "ru"}, plan("левотироксин (Т4)", "Aspirin Cardio"), texts, tr, fid)
        self.assertEqual(used, {})
        _, used = self.run_fb({"input_language": "en"}, plan("калий", "аспирин"), texts, tr, fid)
        self.assertEqual(used, {})
        _, used = self.run_fb({"input_language": "uz-Latn"}, plan("kaliy", "aspirin"), texts, tr, fid)
        self.assertEqual(used, {})

    def test_uzbek_cyrillic_case(self):  # f17
        texts = {"m0.name": "tranexamic acid"}
        tr = {"ru": {}, "uz-Latn": {}, "uz-Cyrl": {"m0.name": "tranexamic acid"}}
        fid = {"m0.name": {"ru": True, "uz": True, "uz_cyrl": False, "issue": "Latin in Cyrillic"}}
        _, used = self.run_fb({"input_language": "uz-Cyrl"}, plan("транексам кислота"), texts, tr, fid)
        self.assertEqual(used, {"m0.name": "транексам кислота"})


if __name__ == "__main__":
    unittest.main()


try:
    import sys as _s
    from pathlib import Path as _P
    _s.path.insert(0, str(_P(__file__).resolve().parent))
    import test_platform_contract as C  # noqa: E402
except Exception:  # noqa: BLE001
    C = None


@unittest.skipIf(C is None or C.Draft202012Validator is None, "jsonschema not installed")
class AdapterKeepsTheVerifiedCaseWord(unittest.TestCase):
    def test_the_adapter_does_not_replace_it_with_the_english_name(self):
        job = C.run_platform(C.EdgeFake())
        word = "варфарин натрия"  # not a letter-by-letter transliteration of 'warfarin': the adapter's own rule refuses it
        job["platform_texts"]["ru"]["m0.name"] = word
        ans = C.single_request(job)
        row = ans["author"]["plan"]["medication_schedule"][0]["medication"]
        self.assertNotEqual(row["ru"], word)  # without the fallback record the owner's rule still applies
        job["case_name_fallback"] = {"m0.name": word}
        ans = C.single_request(job)
        self.assertEqual(C.schema_errors(ans), [])
        self.assertEqual(ans["author"]["plan"]["medication_schedule"][0]["medication"]["ru"], word)


class CompleteRows(unittest.TestCase):
    """Staging v5s15 2026-11-22: a name with no earlier fidelity row got {'ru': True} only and the platform answer
    crashed (KeyError 'ru' -> GENERATION_DRAFT_SERVICE_FAULT)."""
    def setUp(self):
        def judge(texts, tr, cfg, steps, deadline=None, degraded=None, langs=E.TRANSLATED):
            return {k: {"ru": True, "uz": False, "uz_cyrl": False, "issue": None} for k in texts}
        self.saved, E.judge_translations = E.judge_translations, judge

    def tearDown(self):
        E.judge_translations = self.saved

    def test_a_name_never_judged_before_gets_every_language(self):
        texts = {"m0.name": "beta blocker, unspecified"}
        tr = {"ru": {}, "uz-Latn": {}, "uz-Cyrl": {}}
        fid, used = E.case_name_fallback(texts, tr, {}, plan("бета-блокатор"), {"input_language": "ru"}, CFG, [], None,
                                         [], ("ru", "uz-Latn"))
        self.assertEqual(used, {"m0.name": "бета-блокатор"})
        self.assertEqual(set(fid["m0.name"]) >= {"ru", "uz", "uz_cyrl"}, True)
        self.assertIs(fid["m0.name"]["ru"], True)
        self.assertIs(fid["m0.name"]["uz"], False)

    @unittest.skipIf(C is None or C.Draft202012Validator is None, "jsonschema not installed")
    def test_the_platform_answer_never_crashes_on_an_incomplete_row(self):
        job = C.run_platform(C.EdgeFake())
        some = next(iter(job["platform_fidelity"]))
        job["platform_fidelity"][some] = {"ru": True, "issue": None}  # a row naming one language only
        C.single_request(job)
        from uzcure_v4 import platform as PL
        payload = {"source_ids": ["case_history"], "shared_context": {"presentation_texts": [
            {"id": "t1", "en": job["platform_texts"]["en"][some], "ru": "x", "uz": "y", "uz_cyrl": "z"}]}}
        try:
            PL.verify_answer(job, payload, refs={}, source_id="case_history", policy_version="p")
        except KeyError as e:  # the crash this guards
            self.fail(f"KeyError {e}")
        except Exception:  # noqa: BLE001 - other shape requirements of this hand-made request are not under test
            pass


@unittest.skipIf(C is None or C.Draft202012Validator is None, "jsonschema not installed")
class RefutedConcernKeepsItsWords(unittest.TestCase):
    """Dev n30 2026-11-22: VERIFY refuted a red flag, the platform still showed the acute concern (it is always sent)
    but got no translation for it and held the plan (PRESENTATION_NOT_READY)."""
    def test_a_refuted_concern_still_gets_its_translation_row(self):
        from uzcure_v4 import platform as PL
        job = C.run_platform(C.EdgeFake(emergency=True))
        rows = [r for r in PL.review_presentations(job) if "/acute_findings/" in r["source_path"]]
        self.assertTrue(rows)
        for it in job["verify"]["items"]:
            if it["ref"].startswith("rf"):
                it["verdict"] = "UNSUPPORTED"
        job["verify"]["items"].append({"ref": "rf0", "verdict": "UNSUPPORTED", "code": "FACT_FIDELITY", "reason": "x"})
        self.assertIn("rf0", PL.refused_refs(job))
        rows2 = [r for r in PL.review_presentations(job) if "/acute_findings/" in r["source_path"]]
        self.assertEqual(len(rows2), len(rows))


@unittest.skipIf(C is None or C.Draft202012Validator is None, "jsonschema not installed")
class DispositionReasonPunctuation(unittest.TestCase):
    """Dev n30 2026-11-22: a red flag ending in '.' gave the disposition reason '...left knee..' in four languages."""
    def test_no_double_period(self):
        class Fake(C.EdgeFake):
            def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
                out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
                if name == "assess":
                    out.update(acute_status="needs_clinician_check",
                               red_flag_details=[{"text_en": "Walking pain is reported in the left knee.",
                                                  "source_quote": "avoid deep squats"}],
                               red_flags=["Walking pain is reported in the left knee."])
                return out
        job = C.run_platform(Fake())
        reason = job["assess"]["platform_disposition_reason"]
        self.assertTrue(reason.endswith("knee."), reason)
        self.assertNotIn("..", reason)


class MedicineClassNames(unittest.TestCase):
    """Final PMC set 2 f09/f17, set 1 f09: classes ('beta blocker, unspecified') could not be transliterated and stayed
    nameless in Russian and Uzbek. A class is translated and judged; a molecule keeps the owner's rule (5b91e43)."""
    def test_a_class_name_may_be_translated(self):
        self.assertIsNone(E.check_translation("beta blocker, unspecified", "бета-адреноблокатор", "ru", key="m0.name"))
        self.assertIsNone(E.check_translation("statin, unspecified", "statin", "uz-Latn", key="m3.name"))
        self.assertIsNone(E.check_translation("unspecified analgesic", "анальгетик", "ru", key="m0.name"))

    def test_a_molecule_keeps_the_owners_rule(self):
        self.assertIsNotNone(E.check_translation("acetaminophen", "парацетамол", "ru", key="m0.name"))
        self.assertIsNone(E.check_translation("acetaminophen", "ацетаминофен", "ru", key="m0.name"))

    def test_other_guards_still_apply_to_a_class(self):
        self.assertIsNotNone(E.check_translation("insulin, unspecified 20 units", "инсулин 20 МЕ", "ru", key="m0.name"))
        self.assertIsNotNone(E.check_translation("statin, unspecified", "", "ru", key="m0.name"))
