"""PubMed/openFDA answers are kept (memory + optional disk) only when definitive (2026-12-04)."""
import json
import os
import tempfile
import time
import unittest
from unittest.mock import patch

from uzcure_v4 import core

XML = (b"<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>111</PMID><Article><ArticleTitle>T</ArticleTitle>"
       b"<Abstract><AbstractText>Exercise helped.</AbstractText></Abstract><PublicationTypeList>"
       b"<PublicationType>Journal Article</PublicationType></PublicationTypeList></Article></MedlineCitation>"
       b"</PubmedArticle></PubmedArticleSet>")


class Settings:
    def __init__(self, path):
        self.pubmed_cache_file, self.ncbi_api_key = path, ""


class EvidenceCache(unittest.TestCase):
    def setUp(self):
        core.clear_pubmed_pmid_cache()
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "cache.json")

    def tearDown(self):
        core.clear_pubmed_pmid_cache()

    def fetch(self, http):
        with patch.object(core, "settings", lambda: Settings(self.path)), patch.object(core, "_http", http):
            return core.pubmed_fetch_pmids(["111"])

    def test_article_is_fetched_once_and_survives_a_restart(self):
        calls = []
        http = lambda url, **k: calls.append(url) or XML  # noqa: E731
        self.assertEqual(self.fetch(http)["111"]["status"], "ok")
        self.assertEqual(self.fetch(http)["111"]["status"], "ok")
        self.assertEqual(len(calls), 1)
        core.clear_pubmed_pmid_cache()                      # a restart: memory gone, the disk file stays
        self.assertEqual(self.fetch(http)["111"]["status"], "ok")
        self.assertEqual(len(calls), 1)

    def test_a_network_failure_is_never_kept(self):
        def down(url, **k):
            raise OSError("down")
        self.assertEqual(self.fetch(down), {})
        self.assertFalse(os.path.exists(self.path) and json.load(open(self.path))["pmids"])
        self.assertEqual(self.fetch(lambda url, **k: XML)["111"]["status"], "ok")

    def test_an_entry_older_than_a_day_is_refetched(self):
        json.dump({"format": 1, "pmids": {"111": [time.time() - 2 * 86400, {"pmid": "111", "status": "ok"}]},
                   "queries": {}}, open(self.path, "w"))
        calls = []
        self.fetch(lambda url, **k: calls.append(url) or XML)
        self.assertEqual(len(calls), 1)

    def test_query_cache_keeps_only_definitive_answers(self):
        with patch.object(core, "settings", lambda: Settings(self.path)):
            n = []
            fail = lambda: n.append(1) or {"status": "gap", "reason": "PubMed unavailable (OSError)"}  # noqa: E731
            core.cached_query("q1", fail, core._definitive_search)
            core.cached_query("q1", fail, core._definitive_search)
            self.assertEqual(len(n), 2)
            ok = lambda: n.append(1) or {"status": "ok", "passages": [1]}  # noqa: E731
            core.cached_query("q2", ok, core._definitive_search)
            core.cached_query("q2", ok, core._definitive_search)
            self.assertEqual(len(n), 3)

    def test_bounded(self):
        with patch.object(core, "_QUERY_CACHE_MAX", 3), patch.object(core, "settings", lambda: Settings("")):
            for i in range(10):
                core.cached_query(f"k{i}", lambda: {"status": "ok"}, lambda r: True)
            self.assertEqual(len(core._query_cache), 3)


if __name__ == "__main__":
    unittest.main()


class PrewarmReachesRunningService(unittest.TestCase):
    """A prewarm in another process writes the file; the running service uses it without a restart, and the
    service's own next save does not drop what the prewarm wrote."""

    def setUp(self):
        core.clear_pubmed_pmid_cache()
        self.path = os.path.join(tempfile.mkdtemp(), "cache.json")

    def tearDown(self):
        core.clear_pubmed_pmid_cache()

    def test_file_written_by_other_process_is_merged_and_kept(self):
        with patch.object(core, "settings", lambda: Settings(self.path)):
            core.cached_query("q:a", lambda: {"ok": True, "v": "a"}, lambda r: True)   # service writes its file
            data = json.load(open(self.path))
            data["queries"]["q:b"] = [time.time(), {"ok": True, "v": "b"}]            # prewarm adds an entry
            with open(self.path + ".x", "w") as f:
                json.dump(data, f)
            os.replace(self.path + ".x", self.path)
            os.utime(self.path, ns=(time.time_ns() + 10**9, time.time_ns() + 10**9))
            fetched = []
            got = core.cached_query("q:b", lambda: fetched.append(1) or {"ok": True, "v": "net"}, lambda r: True)
            self.assertEqual(got["v"], "b")
            self.assertEqual(fetched, [])
            core.cached_query("q:c", lambda: {"ok": True, "v": "c"}, lambda r: True)     # service saves again
            self.assertEqual(set(json.load(open(self.path))["queries"]), {"q:a", "q:b", "q:c"})
