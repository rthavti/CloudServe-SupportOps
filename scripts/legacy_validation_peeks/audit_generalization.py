
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)

def norm(ticket):
    text = (
        (ticket.get("subject") or "")
        + " "
        + (ticket.get("body") or "")
    )
    return re.sub(r"\s+", " ", text.lower()).strip()

dev = load(ROOT / "data" / "development_tickets.json")
val = load(ROOT / "data" / "validation_tickets.json")
results = load(
    ROOT / "reports" / "evaluation" / "evaluation_results.json"
)["results"]

dev_texts = {norm(t) for t in dev}
val_by_id = {t["ticket_id"]: t for t in val}

groups = {
    "exact_overlap": [],
    "no_exact_overlap": [],
}

for r in results:
    ticket = val_by_id[r["ticket_id"]]
    group = (
        "exact_overlap"
        if norm(ticket) in dev_texts
        else "no_exact_overlap"
    )
    groups[group].append(r)

def score(rows, predicted, expected):
    evaluated = [
        r for r in rows
        if r.get(predicted) is not None
        and r.get(expected) is not None
        and not r.get("processing_error")
    ]
    correct = sum(
        r[predicted] == r[expected]
        for r in evaluated
    )
    return {
        "evaluated": len(evaluated),
        "correct": correct,
        "accuracy": round(correct / len(evaluated), 4)
        if evaluated else None,
    }

report = {}

for name, rows in groups.items():
    report[name] = {
        "tickets": len(rows),
        "intent": score(
            rows, "predicted_intent", "expected_intent"
        ),
        "urgency": score(
            rows, "predicted_urgency", "expected_urgency"
        ),
        "routing": score(
            rows, "predicted_action", "expected_route"
        ),
    }

print(json.dumps(report, indent=2))

path = ROOT / "reports" / "generalization_diagnostics.json"
with open(path, "w", encoding="utf-8") as f:
    json.dump(report, f, indent=2)

print("\nSaved:", path)
