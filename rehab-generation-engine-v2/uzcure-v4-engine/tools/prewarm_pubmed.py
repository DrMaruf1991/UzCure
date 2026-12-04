"""Fill the PubMed cache with every PMID the registry cites (free: NCBI only, no OpenAI).

  V4_PUBMED_CACHE_FILE=/data/pubmed-cache.json V4_NCBI_API_KEY=... python tools/prewarm_pubmed.py registry.jsonl [--refresh]

Run daily (--refresh) so a retraction reaches the engine within a day. Prints counts only."""
import json
import sys
import time

from uzcure_v4 import core


def main(path: str, refresh: bool) -> None:
    pmids = []
    for line in open(path, encoding="utf-8"):
        for p in json.loads(line).get("evidence_pmids") or []:
            p = str(p).strip()
            if p.isdigit() and p not in pmids:
                pmids.append(p)
    t, got = time.time(), {}
    for i in range(0, len(pmids), 150):
        got.update(core.pubmed_fetch_pmids(pmids[i:i + 150], refresh=refresh))
    status = {}
    for rec in got.values():
        status[rec["status"]] = status.get(rec["status"], 0) + 1
    print(json.dumps({"registry_pmids": len(pmids), "cached": len(got), "missing_after_run": len(pmids) - len(got),
                      "status": status, "seconds": round(time.time() - t, 1)}))


if __name__ == "__main__":
    main(sys.argv[1], "--refresh" in sys.argv)
