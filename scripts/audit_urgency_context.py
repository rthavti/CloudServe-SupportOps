import json
import re
from pathlib import Path
from collections import defaultdict, Counter

ROOT = Path(__file__).resolve().parents[1]

with open(
    ROOT / "data" / "development_tickets.json",
    encoding="utf-8"
) as f:
    tickets = json.load(f)


def normalize(ticket):
    text = (
        str(ticket.get("subject") or "") + " " +
        str(ticket.get("body") or "")
    ).lower()

    return re.sub(r"\W+", " ", text).strip()


groups = defaultdict(list)

for ticket in tickets:
    groups[normalize(ticket)].append(ticket)


fields = [
    "channel",
    "customer_tier",
    "customer_region",
    "language_fluency",
    "received_at",
    "history",
    "metadata",
]

conflicting_groups = []

for text, records in groups.items():

    if len(records) < 2:
        continue

    labels = Counter(
        t["labels"]["urgency"] for t in records
    )

    if len(labels) <= 1:
        continue

    differences = {}

    for field in fields:
        values = [
            json.dumps(
                t.get(field),
                sort_keys=True,
                default=str
            )
            for t in records
        ]

        if len(set(values)) > 1:
            differences[field] = len(set(values))

    conflicting_groups.append({
        "records": len(records),
        "urgency_labels": dict(labels),
        "different_fields": differences,
        "ticket_ids": [
            t.get("ticket_id") for t in records
        ],
    })


field_difference_counts = Counter()

for group in conflicting_groups:
    for field in group["different_fields"]:
        field_difference_counts[field] += 1


summary = {
    "conflicting_groups": len(conflicting_groups),
    "groups_with_different_context": sum(
        bool(g["different_fields"])
        for g in conflicting_groups
    ),
    "groups_with_identical_context": sum(
        not g["different_fields"]
        for g in conflicting_groups
    ),
    "context_field_difference_counts": dict(
        field_difference_counts
    ),
    "examples": conflicting_groups[:15],
}

output = ROOT / "reports" / "urgency_context_audit.json"

with open(output, "w", encoding="utf-8") as f:
    json.dump(summary, f, indent=2)

print(json.dumps(summary, indent=2))
print(f"\nSaved audit: {output}")