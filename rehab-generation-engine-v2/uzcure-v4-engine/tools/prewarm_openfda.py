"""Fill the openFDA label cache for common rehabilitation medicines (free; openFDA allows 1000/day without a key).

  V4_PUBMED_CACHE_FILE=/data/pubmed-cache.json python tools/prewarm_openfda.py tools/common_rehab_drugs.txt

The engine asks openfda_warnings(drug, max_sentences=2); the same key is filled here. Prints counts only."""
import json
import sys
import time

from uzcure_v4 import core

SENTENCES = 2   # engine.run: P.openfda_warnings(g, max_sentences=2)


def main(path: str) -> None:
    drugs = [l.strip().lower() for l in open(path, encoding="utf-8") if l.strip() and not l.startswith("#")]
    t, status, gaps = time.time(), {}, []
    for d in drugs:
        res = core.openfda_warnings(d, max_sentences=SENTENCES)
        status[res["status"]] = status.get(res["status"], 0) + 1
        if res["status"] != "ok":
            gaps.append(d)
        time.sleep(0.3)        # stay well under openFDA's 240 requests/minute
    print(json.dumps({"drugs": len(drugs), "status": status, "no_label_or_no_exercise_sentence": gaps,
                      "seconds": round(time.time() - t, 1)}))


if __name__ == "__main__":
    main(sys.argv[1])
