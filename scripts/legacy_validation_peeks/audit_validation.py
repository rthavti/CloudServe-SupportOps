
import json
import re
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path(__file__).resolve().parent.parent

def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)

def normalize(text):
    return re.sub(r"\s+", " ", (text or "").lower()).strip()

dev = load(ROOT / "data" / "development_tickets.json")
val = load(ROOT / "data" / "validation_tickets.json")

report = load(
    ROOT / "reports" / "evaluation" / "evaluation_results.json"
)

results = report["results"]

# 1. Exact text overlap across development and validation.
dev_texts = {
    normalize(t.get("subject", "") + " " + t.get("body", ""))
    for t in dev
}

val_texts = [
    normalize(t.get("subject", "") + " " + t.get("body", ""))
    for t in val
]

overlap = [
    t for t in val_texts
    if t and t in dev_texts
]

# 2. Confusion matrices.
intent_matrix = defaultdict(Counter)
urgency_matrix = defaultdict(Counter)
route_matrix = defaultdict(Counter)

for r in results:
    if r.get("processing_error"):
        continue

    intent_matrix[r["expected_intent"]][
        r["predicted_intent"]
    ] += 1

    urgency_matrix[r["expected_urgency"]][
        r["predicted_urgency"]
    ] += 1

    route_matrix[r["expected_route"]][
        r["predicted_action"]
    ] += 1

# 3. Escalation reason analysis.
reason_counts = Counter()

for r in results:
    if r["predicted_action"] == "escalate":
        for reason in r.get("decision_reason", "").split(". "):
            reason = reason.strip()
            if reason:
                reason_counts[reason] += 1

# 4. Group outcomes by expected route.
expected_route_counts = Counter(
    r["expected_route"] for r in results
)

predicted_route_counts = Counter(
    r["predicted_action"] for r in results
)

output = {
    "dataset_overlap": {
        "development_tickets": len(dev),
        "validation_tickets": len(val),
        "exact_text_overlap_count": len(overlap),
        "exact_text_overlap_rate": round(
            len(overlap) / len(val), 4
        ) if val else 0,
    },
    "intent_confusion_matrix": {
        k: dict(v) for k, v in intent_matrix.items()
    },
    "urgency_confusion_matrix": {
        k: dict(v) for k, v in urgency_matrix.items()
    },
    "routing_confusion_matrix": {
        k: dict(v) for k, v in route_matrix.items()
    },
    "expected_route_counts": dict(expected_route_counts),
    "predicted_route_counts": dict(predicted_route_counts),
    "escalation_reason_counts": dict(reason_counts),
}

path = ROOT / "reports" / "validation_diagnostics.json"

with open(path, "w", encoding="utf-8") as f:
    json.dump(output, f, indent=2)

print(json.dumps(output, indent=2))
print("\nSaved:", path)
