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


conflicts = []

for text, records in groups.items():

    if len(records) < 2:
        continue

    urgency_counts = Counter(
        t["labels"]["urgency"] for t in records
    )

    if len(urgency_counts) > 1:
        conflicts.append({
            "text": text[:250],
            "records": len(records),
            "urgency_labels": dict(urgency_counts),
            "ticket_ids": [
                t.get("ticket_id") for t in records
            ],
        })


summary = {
    "total_tickets": len(tickets),
    "unique_text_groups": len(groups),
    "repeated_text_groups": sum(
        len(v) > 1 for v in groups.values()
    ),
    "conflicting_urgency_groups": len(conflicts),
    "conflicting_records": sum(
        c["records"] for c in conflicts
    ),
    "examples": conflicts[:15],
}

output = ROOT / "reports" / "urgency_label_audit.json"

with open(output, "w", encoding="utf-8") as f:
    json.dump(summary, f, indent=2)

print(json.dumps(summary, indent=2))
print(f"\nSaved audit: {output}")