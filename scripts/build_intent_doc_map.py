"""Learn which documentation documents answer which intent, from DEVELOPMENT data only.

A reply whose source document is not linked to the predicted intent in development
data is a likely mismatch (e.g. a billing article sent for a sign-in problem), so
generation escalates instead. Writes `intent_doc_map` into the policy files and a
report to reports/intent_doc_map_dev.json. Never reads validation data.

    python -m scripts.build_intent_doc_map
"""
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIN_COUNT = 2  # a document must answer an intent at least twice in development


def main():
    dev = json.load(open(ROOT / "data" / "development_tickets.json", encoding="utf-8"))
    counts = defaultdict(Counter)
    for t in dev:
        lab = t.get("labels") or {}
        for doc in lab.get("expected_doc_ids") or []:
            counts[lab.get("intent")][doc] += 1
    mapping = {i: sorted(d for d, c in cnt.items() if c >= MIN_COUNT) for i, cnt in counts.items()}
    mapping = {i: d for i, d in mapping.items() if d}
    for name in ("routing_policy.json", "routing_policy_conservative.json"):
        p = ROOT / "models" / name
        pol = json.load(open(p, encoding="utf-8"))
        pol["intent_doc_map"] = mapping
        json.dump(pol, open(p, "w", encoding="utf-8"), indent=2)
    json.dump({"min_count": MIN_COUNT, "source": "data/development_tickets.json only",
               "intent_doc_map": mapping,
               "raw_counts": {i: dict(c) for i, c in counts.items()}},
              open(ROOT / "reports" / "intent_doc_map_dev.json", "w"), indent=2)
    print(json.dumps(mapping, indent=1))


if __name__ == "__main__":
    main()
