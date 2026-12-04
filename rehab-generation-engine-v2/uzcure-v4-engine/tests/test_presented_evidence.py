"""DrMaruf's audit 2026-11-22: the doctor was shown retrieved papers the plan never used (a growth-hormone trial for a
cardiac-surgery patient, a newborn-encephalopathy cohort for a child with cerebral palsy, a rituximab review for
ocrelizumab) as applicable evidence. Only a cited literature passage is presented; FDA label rows of the patient's own
medicines (warnings and drug-interaction sections) are presented and carry a label evidence id."""
import unittest

from uzcure_v4 import platform as PL


def job():
    return {
        "plan": {"statements": [{"text_en": "x", "source_ids": ["F1", "E2"]}], "phases": []},
        "evidence": [
            {"id": "E1", "domain": "programme_dose", "pmid": "40047762", "title": "Growth hormone in HFrEF", "text": "t"},
            {"id": "E2", "domain": "monitoring", "pmid": "111", "title": "Hip surveillance", "text": "t"},
            {"id": "E3", "domain": "drug_label", "drug": "apixaban", "set_id": "s1", "version": "7",
             "section": "warnings_and_cautions", "text": "t"},
            {"id": "E4", "domain": "drug_interactions", "drug": "clobazam", "set_id": "s2", "version": "8",
             "section": "drug_interactions", "text": "omeprazole ...", "pair": ["M1", "M2"]},
        ],
        "evidence_searches": [
            {"source": "PubMed", "domain": "programme_dose", "returned": 1, "applicable": 1},
            {"source": "PubMed", "domain": "monitoring", "returned": 1, "applicable": 1},
            {"source": "openFDA", "drug": "apixaban", "returned": 1, "applicable": 1},
        ],
    }


class PresentedEvidence(unittest.TestCase):
    def test_uncited_paper_is_not_presented(self):
        ids = [e["id"] for e in PL.presented_evidence(job())]
        self.assertEqual(ids, ["E2", "E3", "E4"])

    def test_uncited_domain_becomes_an_evidence_gap(self):
        found = {x["domain"]: x["applicable"] for x in PL.presented_searches(job()) if x["source"] == "PubMed"}
        self.assertEqual(found, {"programme_dose": 0, "monitoring": 1})

    def test_offer_carries_only_presented_rows(self):
        pmids = [r["pmid"] for r in PL.evidence_pack(PL.presented_evidence(job()))]
        self.assertNotIn("40047762", pmids)
        self.assertIn("111", pmids)

    def test_interaction_row_has_a_label_evidence_id(self):
        ref = PL.evidence_ref(job()["evidence"][3])
        self.assertEqual(ref["evidence_id"], "fdalabel:s2:v8:drug_interactions")
        row = PL.evidence_pack([job()["evidence"][3]])[0]
        self.assertEqual(row["source"], "openfda_drug_label")

    def test_cited_ids_found_anywhere_in_the_plan(self):
        plan = {"phases": [{"exercises": [{"source_ids": ["E7"]}]}], "diet_plan": {"supplements": [{"source_ids": ["E9"]}]}}
        self.assertEqual(PL.cited_evidence_ids(plan), {"E7", "E9"})


if __name__ == "__main__":
    unittest.main()
