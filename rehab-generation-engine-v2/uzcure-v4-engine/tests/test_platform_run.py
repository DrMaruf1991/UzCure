"""compact_v4: the whole v4 run in PLATFORM mode on scripted fakes (no network, no paid call), then the adapters.
Catches a platform-mode crash before a paid run (CLAUDE.md rule 4: replay first)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_engine as T  # noqa: E402
from uzcure_v4 import core as P  # noqa: E402
from uzcure_v4 import engine as v4  # noqa: E402
from uzcure_v4 import platform as PL  # noqa: E402


class PlatformFake(T.Fake):
    """Answers the platform contract's extra fields; the model's own fact ids are "a".."e" (renumbered by the server)."""

    def llm_json(self, step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
        u = json.loads(user) if isinstance(user, str) and user.startswith("{") else user
        if name == "fidelity":
            self.calls.append(name)
            step.update({"model": model, "effort": effort, "seconds": 0.0, "input_tokens": 1, "cached_tokens": 0,
                         "output_tokens": 1, "reasoning_tokens": 0, "cost_usd": 0.0})
            return {"items": [{"key": x["key"], "ru": True, "uz": True, "uz_cyrl": True, "issue": None}
                              for x in u["items"]]}
        out = super().llm_json(step, model, effort, system, user, schema, name, max_out, deadline, timeout_s, after)
        if name == "assess":
            for i, f in enumerate(out["facts"]):
                f.update(id="abcde"[i], category="index_condition", temporality="current", laterality="right",
                         field="diagnosis")
            out["medications"][0].update(name_generic_en="warfarin")
            out["facts"].append({"id": "m", "text_en": "Takes warfarin", "kind": "medication", "status": "present",
                                 "source_quote": "Takes warfarin 5 mg once daily at 18:00", "category": "medication",
                                 "temporality": "current", "laterality": "unknown", "field": "medication"})
            for r in out["restrictions"]:
                r["kind"] = "movement"
            out["retrieval_needs"][0]["fact_ids"] = ["a", "b", "zz"]
            out["retrieval_needs"][1]["fact_ids"] = []
            out["safety_domains"] = [{"domain": d, "relevant": d == "interactions",
                                      "question_en": "warfarin exercise bleeding" if d == "interactions" else None,
                                      "drugs": ["warfarin"] if d == "interactions" else [],
                                      "condition_en": "knee osteoarthritis" if d == "interactions" else "",
                                      "intervention_en": "exercise on warfarin" if d == "interactions" else "",
                                      "population_en": "", "phase_en": ""} for d in v4.PLATFORM_DOMAINS]
            out.update(field_classifications=[{"field": "diagnosis", "classification": "CLINICAL_REQUIRED"}],
                       blocking_missing=[], contradictions=[], red_flag_details=[], missing_information=["INR"],
                       diagnosis_short_en="Right knee osteoarthritis")
        if name == "author":
            for st in out["statements"]:
                st["title"] = "Safety point"
            for p in out["phases"]:
                for e in p["exercises"]:
                    e["change"] = None
        return out


class UnitForms(unittest.TestCase):
    def test_iu_is_written_as_the_platform_requires(self):
        self.assertIsNotNone(v4.check_translation("2000 IU once daily", "kuniga bir marta 2000 IU", "uz-Latn"))
        self.assertIsNone(v4.check_translation("2000 IU once daily", "kuniga bir marta 2000 XB", "uz-Latn"))
        self.assertIsNone(v4.check_translation("2000 IU once daily", "кунига бир марта 2000 ХБ", "uz-Cyrl"))
        self.assertIsNone(v4.check_translation("2000 IU once daily", "2000 МЕ один раз в день", "ru"))


class PartialJudge(unittest.TestCase):
    def test_a_missing_language_is_false_and_the_others_are_judged(self):
        seen = []

        def fake(step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
            seen.extend(user["items"])
            step.update(model=model, cost_usd=0, input_tokens=0, output_tokens=0, cached_tokens=0, reasoning_tokens=0)
            return {"items": [{"key": x["key"], "ru": True, "uz": True, "uz_cyrl": True, "issue": None}
                              for x in user["items"]]}
        saved, P.llm_json = P.llm_json, fake
        try:
            fid = v4.judge_translations({"k": "Two 10-minute sessions."},
                                        {"ru": {"k": "Два занятия по 10 минут."}, "uz-Latn": {"k": "Ikki 10 daqiqalik."},
                                         "uz-Cyrl": {"k": None}}, v4.V4_CFG, [])
        finally:
            P.llm_json = saved
        self.assertEqual(len(seen), 1)  # judged, not dropped
        self.assertEqual((fid["k"]["ru"], fid["k"]["uz"], fid["k"]["uz_cyrl"]), (True, True, False))
        self.assertIn("uz_cyrl", fid["k"]["issue"])


class PlatformRun(unittest.TestCase):
    def test_platform_mode_end_to_end(self):
        f = PlatformFake("ok")
        saved = (P.llm_json, P.embed, P.openfda_warnings, v4.pubmed)
        P.llm_json, P.embed, v4.pubmed = f.llm_json, T.fake_embed, T.fake_pubmed
        P.openfda_warnings = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label."]}
        try:
            job: dict = {"id": "p" * 32}
            v4.run(T.CASE, v4.V4_CFG, T.REG, [], job, contract="platform")
        finally:
            P.llm_json, P.embed, P.openfda_warnings, v4.pubmed = saved
        a = job["assess"]
        # need fact ids re-bound from the model's ids; an unknown id dropped
        self.assertEqual(a["retrieval_needs"][0]["fact_ids"], ["F1", "F2"])
        texts = job["platform_texts"]["en"]
        self.assertEqual(texts.get("m0.name"), "warfarin")
        self.assertEqual(texts.get("dx"), "Right knee osteoarthritis")
        self.assertEqual(texts.get("qi.interactions"), "exercise on warfarin")
        self.assertIn("dx", {i["ref"] for i in v4.items_for_verify(job["plan"], {"assess": a, "platform": True}, T.REG)})
        self.assertIn("fidelity", f.calls)
        self.assertEqual(job["fidelity_summary"]["failed_final"], 0)
        self.assertEqual(job["localization_reuse"]["new"], 0)
        # the adapters accept the result
        sents = PL.parse_sentences(" ".join(f"[s{i + 1}] {x}" for i, x in enumerate(
            __import__("re").split(r"(?<=[.!?;])\s+", T.CASE))))
        ans, dropped = PL.assessment(a, source_id="case", sentences=sents, policy_version="p",
                                     searches=job["evidence_searches"])
        ids = {x["fact_id"] for x in ans["facts"]}
        med_fact = next(x["id"] for x in a["facts"] if x["kind"] == "medication")
        self.assertNotIn(med_fact, ids)  # "Takes warfarin" is M1, passed on once
        self.assertIn("M1", ids)
        self.assertEqual(ans["retrieval_needs"][0]["fact_ids"], ["F1", "F2"])


class LazyLanguages(unittest.TestCase):
    """Owner decision 2026-11-20: translate, judge and fix only the languages the platform names."""

    def test_judge_sends_and_claims_only_the_named_languages(self):
        seen, schemas = [], []

        def fake(step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
            seen.extend(user["items"])
            schemas.append(schema)
            step.update(model=model, cost_usd=0, input_tokens=0, output_tokens=0, cached_tokens=0, reasoning_tokens=0)
            return {"items": [{"key": x["key"], "ru": True, "issue": None} for x in user["items"]]}
        saved, P.llm_json = P.llm_json, fake
        try:
            fid = v4.judge_translations({"k": "Two 10-minute sessions."}, {"ru": {"k": "Два занятия по 10 минут."}},
                                        v4.V4_CFG, [], langs=("ru",))
        finally:
            P.llm_json = saved
        self.assertEqual(set(seen[0]), {"key", "en", "ru"})  # nothing of a deferred language is sent
        item = schemas[0]["properties"]["items"]["items"]["properties"]
        self.assertNotIn("uz", item)
        self.assertNotIn("uz_cyrl", item)
        # a deferred language is never claimed equivalent
        self.assertEqual((fid["k"]["ru"], fid["k"]["uz"], fid["k"]["uz_cyrl"]), (True, False, False))
        self.assertTrue(v4.equivalent_in(fid["k"], ("ru",)))
        self.assertFalse(v4.equivalent_in(fid["k"]))

    def test_the_correction_round_fixes_only_the_named_languages(self):
        steps, sent = [], []

        def fake(step, model, effort, system, user, schema, name, max_out=16000, deadline=None, timeout_s=None, after=None):
            sent.append((name, user))
            step.update(model=model, cost_usd=0, input_tokens=0, output_tokens=0, cached_tokens=0, reasoning_tokens=0)
            if name == "localize":
                return {"items": [{"key": x["key"], "text": "Два занятия по 10 минут в день."} for x in user["items"]]}
            return {"items": [{"key": x["key"], "ru": True, "issue": None} for x in user["items"]]}
        texts = {"k": "Two 10-minute sessions a day."}
        tr = {"ru": {"k": "Два занятия."}}
        fid = {"k": {"ru": False, "uz": False, "uz_cyrl": False, "issue": "ru: drops the duration"}}
        history: dict = {}
        saved, P.llm_json = P.llm_json, fake
        try:
            out = v4.retranslate_failed(texts, tr, fid, v4.V4_CFG, steps, None, [], history, ("ru",))
        finally:
            P.llm_json = saved
        self.assertEqual([s["name"] for s in steps if s["name"].startswith("6c.")], ["6c. LOCALIZE-FIX ru (1)"])
        self.assertEqual(out["k"]["ru"], True)
        self.assertIsNone(out["k"]["issue"])          # equivalent in every language the job presents
        self.assertFalse(out["k"]["uz"] or out["k"]["uz_cyrl"])  # a deferred language is never claimed
        self.assertEqual(tr["ru"]["k"], "Два занятия по 10 минут в день.")
        self.assertEqual(history[("ru", "k")][0]["reason"], "ru: drops the duration")  # the deployed history kept

    def _run(self, languages):
        f = PlatformFake("ok")
        saved = (P.llm_json, P.embed, P.openfda_warnings, v4.pubmed)
        P.llm_json, P.embed, v4.pubmed = f.llm_json, T.fake_embed, T.fake_pubmed
        P.openfda_warnings = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label."]}
        steps: list = []
        try:
            job: dict = {"id": "q" * 32}
            v4.run(T.CASE, v4.V4_CFG, T.REG, steps, job, contract="platform", target_language="en",
                   **({"languages": languages} if languages is not None else {}))
        finally:
            P.llm_json, P.embed, P.openfda_warnings, v4.pubmed = saved
        return job, steps

    def test_only_the_named_language_is_translated_judged_and_offered(self):
        job, steps = self._run(["uz-Latn"])
        self.assertEqual(job["languages"], ["uz-Latn"])
        localized = [s["name"] for s in steps if s["name"].startswith("6. LOCALIZE")]
        self.assertTrue(localized)
        self.assertTrue(all("uz-Latn" in n for n in localized), localized)
        self.assertEqual(set(job["platform_texts"]) - {"en"}, {"uz-Latn"})
        self.assertEqual(job["fidelity_summary"]["failed_final"], 0)  # judged complete in the named language
        self.assertFalse([s for s in steps if s["name"].startswith("6c. LOCALIZE-FIX")])
        pairs, fidelity = PL.gap_presentations(job)
        topic = pairs.get("exercise on warfarin")
        self.assertEqual(topic and set(topic), {"uz"})
        self.assertEqual(fidelity["exercise on warfarin"], {"uz": True})

    def test_the_language_the_case_is_written_in_is_always_translated(self):
        class RussianCase(PlatformFake):
            def llm_json(self, step, model, effort, system, user, schema, name, *a, **k):
                out = super().llm_json(step, model, effort, system, user, schema, name, *a, **k)
                if name == "assess":
                    out["input_language"] = "ru"
                return out
        f = RussianCase("ok")
        saved = (P.llm_json, P.embed, P.openfda_warnings, v4.pubmed)
        P.llm_json, P.embed, v4.pubmed = f.llm_json, T.fake_embed, T.fake_pubmed
        P.openfda_warnings = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label."]}
        try:
            job: dict = {"id": "s" * 32}
            v4.run(T.CASE, v4.V4_CFG, T.REG, [], job, contract="platform", target_language="uz-Latn",
                   languages=["uz-Cyrl"])
        finally:
            P.llm_json, P.embed, P.openfda_warnings, v4.pubmed = saved
        self.assertEqual(job["languages"], ["ru", "uz-Latn", "uz-Cyrl"])
        self.assertEqual(PL.offer(job)["presented_languages"], ["ru", "uz-Latn", "uz-Cyrl"])

    def test_default_is_all_three(self):
        job, steps = self._run(None)
        self.assertEqual(job["languages"], ["ru", "uz-Latn", "uz-Cyrl"])
        langs = {lang for s in steps if s["name"].startswith("6. LOCALIZE") for lang in ("ru", "uz-Latn", "uz-Cyrl")
                 if f" {lang} " in s["name"]}
        self.assertEqual(langs, {"ru", "uz-Latn", "uz-Cyrl"})

    def test_the_patients_language_is_always_translated(self):
        job, _ = self._run([])
        self.assertEqual(job["languages"], [])  # target en: nothing but the master
        f = PlatformFake("ok")
        saved = (P.llm_json, P.embed, P.openfda_warnings, v4.pubmed)
        P.llm_json, P.embed, v4.pubmed = f.llm_json, T.fake_embed, T.fake_pubmed
        P.openfda_warnings = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label."]}
        try:
            job2: dict = {"id": "r" * 32}
            v4.run(T.CASE, v4.V4_CFG, T.REG, [], job2, contract="platform", target_language="ru", languages=[])
        finally:
            P.llm_json, P.embed, P.openfda_warnings, v4.pubmed = saved
        self.assertEqual(job2["languages"], ["ru"])


if __name__ == "__main__":
    unittest.main()
