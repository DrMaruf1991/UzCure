"""Deterministic tests for final engine root gates:
1. Verified multi-epoch / per-job legacy registry binding manifest (strict identity/hash/snapshot fail-closed).
2. Registry-guided NCBI verification for non-harm evidence (retraction, missing/no-abstract, generic-title rejection,
   regular PubMed fallback, bounded verified-PMID cache, truthful provenance).
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from uzcure_v4 import core, engine
from uzcure_v4.api import App
from uzcure_v4.config import Settings
from uzcure_v4.registry import Registry, rows_from_file
from uzcure_v4.service import Conflict, Service
from uzcure_v4.store import MemoryStore

import test_concurrent_metadata_and_evidence as TCME
import test_registry_snapshot as TRS


def _xml_article(
    pmid: str,
    title: str,
    abstract: str | None,
    *,
    pub_types: list[str] | None = None,
    comment_reftypes: list[str] | None = None,
    year: str = "2022",
    journal: str = "J Burn Care Res",
) -> bytes:
    types_xml = "".join(f"<PublicationType>{t}</PublicationType>" for t in (pub_types or ["Practice Guideline"]))
    comments_xml = ""
    if comment_reftypes:
        items = "".join(
            f'<CommentsCorrections RefType="{rt}"><RefSource>Notice</RefSource></CommentsCorrections>'
            for rt in comment_reftypes
        )
        comments_xml = f"<CommentsCorrectionsList>{items}</CommentsCorrectionsList>"
    abstract_xml = f"<Abstract><AbstractText>{abstract}</AbstractText></Abstract>" if abstract is not None else ""
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<PubmedArticleSet><PubmedArticle><MedlineCitation>"
        f"<PMID>{pmid}</PMID>"
        "<Article>"
        f"<Journal><Title>{journal}</Title><JournalIssue><PubDate><Year>{year}</Year></PubDate></JournalIssue></Journal>"
        f"<ArticleTitle>{title}</ArticleTitle>"
        f"{abstract_xml}"
        f"<PublicationTypeList>{types_xml}</PublicationTypeList>"
        "</Article>"
        f"{comments_xml}"
        "</MedlineCitation></PubmedArticle></PubmedArticleSet>"
    )
    return xml.encode("utf-8")


def _make_manifest(directory: str, payload: dict, name: str = "legacy-bindings.json") -> Path:
    path = Path(directory) / name
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


class MultiEpochLegacyBindingTests(unittest.TestCase):
    def _two_epoch_setup(self, directory: str):
        old_rows = rows_from_file(TRS.FIXTURE)
        old_reg = Registry(old_rows, directory)
        old_reg.persist_snapshot()

        new_rows = [dict(r) for r in old_rows]
        extra = dict(old_rows[0])
        extra["exercise_id"] = "V1259_NEW_EPOCH_001"
        extra["canonical_name"] = "New Epoch Exercise"
        new_rows.append(extra)
        new_reg = Registry(new_rows, directory)
        new_reg.persist_snapshot()
        return old_reg, new_reg

    def test_manifest_resolves_old_epoch_and_per_job_new_epoch_and_blocks_future_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            old_reg, new_reg = self._two_epoch_setup(directory)
            old_eid = old_reg.raw_rows[0]["exercise_id"]

            old_job = TRS._make_done_platform_job("legacy-old-35", [old_eid])
            old_job["created_at"] = "2026-11-29T10:43:50Z"

            new_job = TRS._make_done_platform_job(
                "394c83ccfd524de9ac9ecad183e13768",
                [old_eid, "V1259_NEW_EPOCH_001"],
            )
            new_job["request_key"] = "ffc4699b4b9e562d44914a510f6a86ff155779086a8d924eb86632e542630dd4"
            new_job["created_at"] = "2026-11-29T18:42:32Z"

            future_job = TRS._make_done_platform_job("future-missing-hash", [old_eid])
            future_job["created_at"] = "2026-12-01T00:00:00Z"

            gap_job = TRS._make_done_platform_job("gap-missing-hash", [old_eid])
            gap_job["created_at"] = "2026-11-29T15:00:00Z"

            explicit_job = TRS._make_done_platform_job(
                "explicit-new-job", [old_eid, "V1259_NEW_EPOCH_001"], registry_hash=new_reg.content_hash
            )
            explicit_job["created_at"] = "2026-12-02T00:00:00Z"

            manifest_path = _make_manifest(directory, {
                "version": 1,
                "jobs": [
                    {
                        "job_id": "394c83ccfd524de9ac9ecad183e13768",
                        "request_key": "ffc4699b4b9e562d44914a510f6a86ff155779086a8d924eb86632e542630dd4",
                        "created_at": "2026-11-29T18:42:32Z",
                        "registry_hash": new_reg.content_hash,
                        "provenance": "live_meta_and_db_capture_verified",
                    }
                ],
                "epochs": [
                    {
                        "name": "pre_v1259_baseline",
                        "created_at_from": "2026-11-23T00:00:00Z",
                        "created_at_to": "2026-11-29T10:43:51Z",
                        "registry_hash": old_reg.content_hash,
                        "provenance": "rollout_asserted_pre_v1259_baseline",
                    }
                ],
            })

            store = MemoryStore()
            for j in (old_job, new_job, future_job, gap_job, explicit_job):
                store.save(j)

            settings = Settings(data_dir=directory, legacy_registry_bindings_file=str(manifest_path))
            svc = Service(settings, new_reg, store)
            try:
                status = svc.legacy_binding_status()
                self.assertEqual(status["mode"], "manifest")
                self.assertIsNone(status["error"])
                self.assertEqual(status["jobs"], 1)
                self.assertEqual(status["epochs"], 1)

                with patch("uzcure_v4.platform.answer", return_value={"ok": True}) as answer:
                    svc.platform_answer("legacy-old-35", {"stage": "VERIFY", "policy_version": "test"})
                    self.assertEqual(answer.call_args.args[1].content_hash, old_reg.content_hash)

                with patch("uzcure_v4.platform.answer", return_value={"ok": True}) as answer:
                    svc.platform_answer("394c83ccfd524de9ac9ecad183e13768", {"stage": "VERIFY", "policy_version": "test"})
                    self.assertEqual(answer.call_args.args[1].content_hash, new_reg.content_hash)

                with patch("uzcure_v4.platform.answer", return_value={"ok": True}) as answer:
                    svc.platform_answer("explicit-new-job", {"stage": "VERIFY", "policy_version": "test"})
                    self.assertEqual(answer.call_args.args[1].content_hash, new_reg.content_hash)

                # Future and gap missing-hash jobs MUST fail closed
                with self.assertRaises(Conflict):
                    svc.platform_answer("future-missing-hash", {"stage": "VERIFY", "policy_version": "test"})
                with self.assertRaises(Conflict):
                    svc.platform_answer("gap-missing-hash", {"stage": "VERIFY", "policy_version": "test"})
            finally:
                svc.pool.shutdown()

    def test_per_job_identity_mismatch_fails_closed_without_falling_through_to_epoch(self):
        with tempfile.TemporaryDirectory() as directory:
            old_reg, new_reg = self._two_epoch_setup(directory)
            old_eid = old_reg.raw_rows[0]["exercise_id"]
            manifest_path = _make_manifest(directory, {
                "version": 1,
                "jobs": [
                    {
                        "job_id": "bound-job-1",
                        "request_key": "a" * 64,
                        "created_at": "2026-11-29T10:00:00Z",
                        "registry_hash": new_reg.content_hash,
                    }
                ],
                "epochs": [
                    {
                        "name": "covering_epoch",
                        "created_at_from": "2026-11-23T00:00:00Z",
                        "created_at_to": "2026-11-29T10:43:51Z",
                        "registry_hash": old_reg.content_hash,
                    }
                ],
            })
            store = MemoryStore()
            # Wrong request_key even though timestamp is inside covering_epoch
            wrong_rk = TRS._make_done_platform_job("bound-job-1", [old_eid])
            wrong_rk["request_key"] = "b" * 64
            wrong_rk["created_at"] = "2026-11-29T10:00:00Z"
            store.save(wrong_rk)

            svc = Service(Settings(data_dir=directory, legacy_registry_bindings_file=str(manifest_path)), new_reg, store)
            try:
                with self.assertRaises(Conflict):
                    svc.platform_answer("bound-job-1", {"stage": "VERIFY", "policy_version": "test"})

                # Wrong created_at (off by 2 seconds) also fails closed
                wrong_ts = dict(wrong_rk)
                wrong_ts["request_key"] = "a" * 64
                wrong_ts["created_at"] = "2026-11-29T10:00:02Z"
                store.save(wrong_ts)
                with self.assertRaises(Conflict):
                    svc.platform_answer("bound-job-1", {"stage": "VERIFY", "policy_version": "test"})
            finally:
                svc.pool.shutdown()

    def test_malformed_missing_overlapping_or_conflicting_manifests_never_crash_boot_and_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            old_reg, new_reg = self._two_epoch_setup(directory)
            old_eid = old_reg.raw_rows[0]["exercise_id"]
            store = MemoryStore()
            legacy_job = TRS._make_done_platform_job("legacy-1", [old_eid])
            legacy_job["created_at"] = "2026-11-29T10:00:00Z"
            explicit_job = TRS._make_done_platform_job("explicit-1", [old_eid], registry_hash=new_reg.content_hash)
            store.save(legacy_job)
            store.save(explicit_job)

            bad_manifests = {
                "missing_file": Path(directory) / "does-not-exist.json",
                "invalid_json": _make_manifest(directory, {}, "bad.json"),
                "wrong_version": _make_manifest(directory, {"version": 2, "jobs": [], "epochs": []}, "v2.json"),
                "unknown_key": _make_manifest(directory, {"version": 1, "extra": True}, "extra.json"),
                "open_ended_epoch": _make_manifest(directory, {
                    "version": 1,
                    "epochs": [{"name": "open", "created_at_from": "2026-11-23T00:00:00Z", "created_at_to": None,
                                "registry_hash": old_reg.content_hash}],
                }, "open.json"),
                "naive_timestamp": _make_manifest(directory, {
                    "version": 1,
                    "epochs": [{"name": "naive", "created_at_from": "2026-11-23T00:00:00", "created_at_to": "2026-11-29T10:43:51Z",
                                "registry_hash": old_reg.content_hash}],
                }, "naive.json"),
                "overlapping_epochs": _make_manifest(directory, {
                    "version": 1,
                    "epochs": [
                        {"name": "e1", "created_at_from": "2026-11-23T00:00:00Z", "created_at_to": "2026-11-29T10:43:51Z",
                         "registry_hash": old_reg.content_hash},
                        {"name": "e2", "created_at_from": "2026-11-29T10:43:51Z", "created_at_to": "2026-11-29T18:00:00Z",
                         "registry_hash": new_reg.content_hash},
                    ],
                }, "overlap.json"),
                "bad_sha256": _make_manifest(directory, {
                    "version": 1,
                    "epochs": [{"name": "badhash", "created_at_from": "2026-11-23T00:00:00Z", "created_at_to": "2026-11-29T10:43:51Z",
                                "registry_hash": "not-a-sha256"}],
                }, "badhash.json"),
                "duplicate_job_id": _make_manifest(directory, {
                    "version": 1,
                    "jobs": [
                        {"job_id": "dup", "request_key": "a" * 64, "created_at": "2026-11-29T10:00:00Z", "registry_hash": old_reg.content_hash},
                        {"job_id": "dup", "request_key": "b" * 64, "created_at": "2026-11-29T10:00:00Z", "registry_hash": new_reg.content_hash},
                    ],
                }, "dupjob.json"),
            }
            bad_manifests["invalid_json"].write_text("{not json", encoding="utf-8")

            for label, mpath in bad_manifests.items():
                with self.subTest(manifest=label):
                    svc = Service(Settings(data_dir=directory, legacy_registry_bindings_file=str(mpath)), new_reg, store)
                    try:
                        self.assertIsNone(svc.legacy_bindings)
                        self.assertIsNotNone(svc.legacy_registry_error)
                        with self.assertRaises(Conflict):
                            svc.platform_answer("legacy-1", {"stage": "VERIFY", "policy_version": "test"})
                        with patch("uzcure_v4.platform.answer", return_value={"ok": True}):
                            self.assertEqual(
                                svc.platform_answer("explicit-1", {"stage": "VERIFY", "policy_version": "test"}),
                                {"ok": True},
                            )
                    finally:
                        svc.pool.shutdown()

            # Mutual exclusion: BOTH V4_LEGACY_REGISTRY_BINDINGS_FILE and V4_LEGACY_REGISTRY_HASH set -> fail closed
            valid_manifest = _make_manifest(directory, {
                "version": 1,
                "epochs": [{"name": "ok", "created_at_from": "2026-11-23T00:00:00Z", "created_at_to": "2026-11-29T10:43:51Z",
                            "registry_hash": old_reg.content_hash}],
            }, "valid.json")
            both_settings = Settings(
                data_dir=directory,
                legacy_registry_bindings_file=str(valid_manifest),
                legacy_registry_hash=old_reg.content_hash,
            )
            svc_both = Service(both_settings, new_reg, store)
            try:
                self.assertIsNone(svc_both.legacy_bindings)
                self.assertIn("both", svc_both.legacy_registry_error or "")
                with self.assertRaises(Conflict):
                    svc_both.platform_answer("legacy-1", {"stage": "VERIFY", "policy_version": "test"})
                app = App(both_settings, service=svc_both)
                meta = app.meta()
                self.assertEqual(meta["registry"]["legacy_bindings"]["mode"], "manifest")
                self.assertIsNotNone(meta["registry"]["legacy_bindings"]["error"])
            finally:
                svc_both.pool.shutdown()

    def test_post_boot_manifest_tamper_or_deletion_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            old_reg, new_reg = self._two_epoch_setup(directory)
            old_eid = old_reg.raw_rows[0]["exercise_id"]
            manifest_path = _make_manifest(directory, {
                "version": 1,
                "epochs": [{"name": "ok", "created_at_from": "2026-11-23T00:00:00Z", "created_at_to": "2026-11-29T10:43:51Z",
                            "registry_hash": old_reg.content_hash}],
            })
            store = MemoryStore()
            legacy_job = TRS._make_done_platform_job("legacy-1", [old_eid])
            legacy_job["created_at"] = "2026-11-29T10:00:00Z"
            store.save(legacy_job)

            svc = Service(Settings(data_dir=directory, legacy_registry_bindings_file=str(manifest_path)), new_reg, store)
            try:
                with patch("uzcure_v4.platform.answer", return_value={"ok": True}):
                    svc.platform_answer("legacy-1", {"stage": "VERIFY", "policy_version": "test"})
                # Corrupt manifest on disk after boot
                manifest_path.write_text("{corrupt", encoding="utf-8")
                with self.assertRaises(Conflict):
                    svc.platform_answer("legacy-1", {"stage": "VERIFY", "policy_version": "test"})
                # Delete manifest on disk after boot
                manifest_path.unlink()
                with self.assertRaises(Conflict):
                    svc.platform_answer("legacy-1", {"stage": "VERIFY", "policy_version": "test"})
            finally:
                svc.pool.shutdown()


class RegistryGuidedNcbiEvidenceTests(unittest.TestCase):
    def setUp(self):
        core.clear_pubmed_pmid_cache()

    def tearDown(self):
        core.clear_pubmed_pmid_cache()

    def _reg_with_burn_citation(self, pmid: str, *, title: str, evidence_type: str = "direct_exercise_guideline") -> Registry:
        rows = rows_from_file(TCME.SAMPLE)
        for r in rows:
            if r["exercise_id"] == TCME.BURN:
                r["evidence_pmids"] = [pmid]
                r["evidence_provenance"] = {
                    "verified_sources": [
                        {
                            "pmid": pmid,
                            "title": title,
                            "journal": "Registry Metadata Journal",
                            "year": "2024",
                            "evidence_type": evidence_type,
                            "summary": "Direct evidence supporting prolonged stretching of hypertrophic burn scar.",
                        }
                    ]
                }
        reg = Registry(rows)
        reg.vecs = [[1.0 if j == i else 0.0 for j in range(len(reg.rows))] for i in range(len(reg.rows))]
        return reg

    def _run_with_ncbi_http(self, reg: Registry, http_responder):
        provider, searched, http_urls = TCME.Provider(), [], []

        def embed(texts, deadline=None):
            return [reg.vecs[(reg.bm25(t) or [(0, 0)])[0][1]] for t in texts], {}

        def fake_http(url, *args, **kwargs):
            http_urls.append(url)
            return http_responder(url)

        def scripted_pubmed(query, harm, k=2):
            searched.append({"query": query, "harm": harm, "k": k})
            return {
                "query": query,
                "status": "ok",
                "reason": "",
                "passages": [
                    {
                        "pmid": "900001" if harm else ("900003" if "stretching" in query.lower() else "900002"),
                        "year": "2023",
                        "journal": "Fallback PubMed Journal",
                        "title": (
                            "Warfarin bleeding risk during stretching exercise of a hypertrophic burn scar"
                            if harm
                            else (
                                "Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar"
                                if "stretching" in query.lower()
                                else "Return to swimming after hypertrophic burn scar treatment"
                            )
                        ),
                        "passage": (
                            "Fallback passage: warfarin bleeding risk during burn scar stretching exercise."
                            if harm
                            else (
                                "Fallback passage: burn care practice guidelines recommend prolonged stretching "
                                "for hypertrophic burn scar contracture."
                                if "stretching" in query.lower()
                                else "Fallback passage: return to swimming after hypertrophic burn scar treatment."
                            )
                        ),
                        "types": ["Practice Guideline"],
                        "retraction_status": "pubmed_current",
                    }
                ],
            }

        label = lambda g, max_sentences=2: {"status": "ok", "sentences": [f"{g} label: bleeding risk; avoid injury."]}  # noqa: E731
        job: dict = {"id": "evid" * 8}
        with patch.object(core, "llm_json", provider.llm_json), \
                patch.object(core, "embed", embed), \
                patch.object(core, "openfda_warnings", label), \
                patch.object(core, "_http", fake_http), \
                patch.object(engine, "pubmed", scripted_pubmed):
            engine.run(TCME.CASE, engine.V4_CFG, reg, [], job)
        return job, searched, http_urls

    def test_missing_pmid_in_ncbi_never_satisfies_evidence_and_falls_back_to_pubmed(self):
        reg = self._reg_with_burn_citation(
            "99999999",
            title="Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
        )
        job, searched, http_urls = self._run_with_ncbi_http(reg, lambda _url: b"<PubmedArticleSet/>")
        self.assertEqual(len(http_urls), 1)
        self.assertIn("efetch.fcgi", http_urls[0])
        self.assertIn("id=99999999", http_urls[0])
        self.assertIn(TCME.ROUTINE_QUESTION, [s["query"] for s in searched])
        prog_ev = [e for e in job["evidence"] if e["domain"] == "progression_limits"]
        self.assertEqual([e["pmid"] for e in prog_ev], ["900003"])
        self.assertEqual(prog_ev[0]["retraction_status"], "pubmed_current")
        self.assertNotIn("source_channel", prog_ev[0])
        self.assertFalse(any(e.get("retraction_status") == "registry_metadata_unverified_pubmed" for e in job["evidence"]))

    def test_retracted_pmid_rejected_for_both_publication_type_and_retraction_comment_and_falls_back(self):
        cases = [
            ("publication_type", {"pub_types": ["Retracted Publication", "Practice Guideline"], "comment_reftypes": None}),
            ("comment_retraction_in", {"pub_types": ["Practice Guideline"], "comment_reftypes": ["RetractionIn"]}),
        ]
        for label, kwargs in cases:
            with self.subTest(retraction_signal=label):
                core.clear_pubmed_pmid_cache()
                reg = self._reg_with_burn_citation(
                    "88888888",
                    title="Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
                )
                xml = _xml_article(
                    "88888888",
                    "Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
                    "Prolonged stretching practice guidelines for hypertrophic burn scar contracture.",
                    **kwargs,
                )
                job, searched, _ = self._run_with_ncbi_http(reg, lambda _url, payload=xml: payload)
                self.assertIn(TCME.ROUTINE_QUESTION, [s["query"] for s in searched])
                prog_ev = [e for e in job["evidence"] if e["domain"] == "progression_limits"]
                self.assertEqual([e["pmid"] for e in prog_ev], ["900003"])
                self.assertNotIn("88888888", [e.get("pmid") for e in job["evidence"]])

    def test_generic_citation_with_relevant_title_rejected_and_falls_back_to_pubmed(self):
        reg = self._reg_with_burn_citation(
            "77777777",
            title="Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
        )
        # NCBI article has a relevant-looking title, but its abstract is generic organizational boilerplate
        xml = _xml_article(
            "77777777",
            "Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
            "An international committee convened in 2022 to discuss hospital administration and staffing models.",
        )
        job, searched, _ = self._run_with_ncbi_http(reg, lambda _url: xml)
        self.assertIn(TCME.ROUTINE_QUESTION, [s["query"] for s in searched])
        prog_ev = [e for e in job["evidence"] if e["domain"] == "progression_limits"]
        self.assertEqual([e["pmid"] for e in prog_ev], ["900003"])

    def test_no_abstract_pmid_rejected_and_falls_back_to_pubmed(self):
        reg = self._reg_with_burn_citation(
            "66666666",
            title="Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
        )
        xml = _xml_article(
            "66666666",
            "Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
            None,
        )
        job, searched, _ = self._run_with_ncbi_http(reg, lambda _url: xml)
        self.assertIn(TCME.ROUTINE_QUESTION, [s["query"] for s in searched])
        prog_ev = [e for e in job["evidence"] if e["domain"] == "progression_limits"]
        self.assertEqual([e["pmid"] for e in prog_ev], ["900003"])

    def test_genuine_retrieved_passage_accepted_and_verified_cache_avoids_duplicate_ncbi_calls(self):
        reg = self._reg_with_burn_citation(
            "55555555",
            title="Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
        )
        xml = _xml_article(
            "55555555",
            "Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
            "Practice guidelines for burn care recommend prolonged stretching of hypertrophic burn scar tissue "
            "to prevent elbow contracture and preserve joint range of motion.",
        )
        # First run: hits NCBI efetch once, accepts retrieved NCBI passage, skips regular PubMed for progression_limits
        job1, searched1, http1 = self._run_with_ncbi_http(reg, lambda _url: xml)
        self.assertEqual(len(http1), 1)
        self.assertNotIn(TCME.ROUTINE_QUESTION, [s["query"] for s in searched1])
        self.assertIn(TCME.HARM_QUESTION, [s["query"] for s in searched1])  # harm stays external
        prog_ev1 = [e for e in job1["evidence"] if e["domain"] == "progression_limits"]
        self.assertEqual(len(prog_ev1), 1)
        self.assertEqual(prog_ev1[0]["pmid"], "55555555")
        self.assertEqual(prog_ev1[0]["retraction_status"], "pubmed_current")
        self.assertEqual(prog_ev1[0]["source_channel"], "registry_guided_pubmed")
        self.assertIn("prevent elbow contracture", prog_ev1[0]["text"])  # from NCBI abstract, not registry summary
        prog_search1 = next(s for s in job1["evidence_searches"] if s.get("domain") == "progression_limits")
        self.assertEqual(prog_search1["channel"], "registry_guided_pubmed")
        self.assertEqual(prog_search1["status"], "ok")

        # Second run: already-verified cache avoids redundant NCBI _http call while returning identical verified passage
        job2, searched2, http2 = self._run_with_ncbi_http(reg, lambda _url: (_ for _ in ()).throw(AssertionError("cache miss")))
        self.assertEqual(len(http2), 0)
        self.assertNotIn(TCME.ROUTINE_QUESTION, [s["query"] for s in searched2])
        prog_ev2 = [e for e in job2["evidence"] if e["domain"] == "progression_limits"]
        self.assertEqual(prog_ev2[0]["pmid"], "55555555")
        self.assertEqual(prog_ev2[0]["retraction_status"], "pubmed_current")

    def test_transient_ncbi_error_falls_back_to_pubmed_and_is_not_cached(self):
        reg = self._reg_with_burn_citation(
            "44444444",
            title="Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
        )
        # First run: NCBI efetch fails transiently -> falls back to regular PubMed, does NOT cache failure
        job1, searched1, http1 = self._run_with_ncbi_http(reg, lambda _url: (_ for _ in ()).throw(OSError("network down")))
        self.assertEqual(len(http1), 1)
        self.assertIn(TCME.ROUTINE_QUESTION, [s["query"] for s in searched1])
        self.assertEqual([e["pmid"] for e in job1["evidence"] if e["domain"] == "progression_limits"], ["900003"])

        # Second run: NCBI recovers -> retries efetch and succeeds
        xml = _xml_article(
            "44444444",
            "Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
            "Practice guidelines for burn care recommend prolonged stretching for hypertrophic burn scar.",
        )
        job2, searched2, http2 = self._run_with_ncbi_http(reg, lambda _url: xml)
        self.assertEqual(len(http2), 1)
        self.assertNotIn(TCME.ROUTINE_QUESTION, [s["query"] for s in searched2])
        self.assertEqual([e["pmid"] for e in job2["evidence"] if e["domain"] == "progression_limits"], ["44444444"])

    def test_indirect_and_very_low_certainty_citations_stay_excluded_from_guidance(self):
        for ev_type in ("indirect_specialty_guideline", "systematic_review_very_low_certainty", "case_report"):
            with self.subTest(evidence_type=ev_type):
                core.clear_pubmed_pmid_cache()
                reg = self._reg_with_burn_citation(
                    "33333333",
                    title="Burn care practice guidelines for prolonged stretching of a hypertrophic burn scar",
                    evidence_type=ev_type,
                )
                # Row provenance remains truthful and untouched
                self.assertEqual(
                    reg.by_id[TCME.BURN]["evidence_provenance"]["verified_sources"][0]["evidence_type"],
                    ev_type,
                )
                self.assertNotIn("33333333", reg._internal_evidence_index)
                job, searched, http_urls = self._run_with_ncbi_http(reg, lambda _url: b"<PubmedArticleSet/>")
                self.assertFalse(any("33333333" in u for u in http_urls))
                self.assertIn(TCME.ROUTINE_QUESTION, [s["query"] for s in searched])
                prog_ev = [e for e in job["evidence"] if e["domain"] == "progression_limits"]
                self.assertEqual([e["pmid"] for e in prog_ev], ["900003"])


if __name__ == "__main__":
    unittest.main()
