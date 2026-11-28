
import json
import csv
import statistics
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
REPORTS = ROOT / "reports"
REPORTS.mkdir(exist_ok=True)

with open(DATA / "development_tickets.json", encoding="utf-8") as f:
    tickets = json.load(f)

def percentage(value, total):
    return round(value * 100 / total, 2) if total else 0

def distribution(values):
    counts = Counter(values)
    return {
        key: {
            "count": count,
            "percentage": percentage(count, len(values))
        }
        for key, count in sorted(counts.items())
    }

n = len(tickets)
labels = [t["labels"] for t in tickets]
history = [t["history"] for t in tickets]

metrics = {
    "total_tickets": n,
    "channels": distribution([t["channel"] for t in tickets]),
    "intents": distribution([x["intent"] for x in labels]),
    "urgencies": distribution([x["urgency"] for x in labels]),
    "expected_routes": distribution([x["expected_route"] for x in labels]),
    "answerable_from_docs": distribution(
        [str(x["answerable_from_docs"]) for x in labels]
    ),
    "must_not_auto_respond": distribution(
        [str(x["must_not_auto_respond"]) for x in labels]
    ),
    "first_contact_resolution_pct": percentage(
        sum(x["first_contact_resolution"] for x in history), n
    ),
    "escalation_pct": percentage(
        sum(x["escalated"] for x in history), n
    ),
    "repeat_contact_pct": percentage(
        sum(x["repeat_contact"] for x in history), n
    ),
    "average_resolution_minutes": round(
        statistics.mean(x["resolution_time_minutes"] for x in history), 2
    ),
    "median_resolution_minutes": statistics.median(
        x["resolution_time_minutes"] for x in history
    ),
    "average_csat": round(
        statistics.mean(x["csat_rating"] for x in history), 2
    )
}

# Customer segment analysis
segments = {}

for field in ["customer_tier", "customer_region", "language_fluency"]:
    groups = defaultdict(list)

    for ticket in tickets:
        groups[ticket[field]].append(ticket)

    segments[field] = {}

    for name, group in sorted(groups.items()):
        h = [t["history"] for t in group]
        count = len(group)

        segments[field][name] = {
            "tickets": count,
            "fcr_pct": percentage(
                sum(x["first_contact_resolution"] for x in h), count
            ),
            "escalation_pct": percentage(
                sum(x["escalated"] for x in h), count
            ),
            "repeat_contact_pct": percentage(
                sum(x["repeat_contact"] for x in h), count
            ),
            "average_csat": round(
                statistics.mean(x["csat_rating"] for x in h), 2
            )
        }

metrics["customer_segments"] = segments

# Write machine-readable report
with open(REPORTS / "discovery_metrics.json", "w", encoding="utf-8") as f:
    json.dump(metrics, f, indent=2)

# Write ticket-level audit CSV
with open(REPORTS / "ticket_audit.csv", "w", newline="", encoding="utf-8") as f:
    fields = [
        "ticket_id", "channel", "intent", "urgency",
        "expected_route", "answerable_from_docs",
        "must_not_auto_respond", "customer_tier",
        "customer_region", "language_fluency",
        "first_contact_resolution", "escalated",
        "repeat_contact", "csat_rating"
    ]

    writer = csv.DictWriter(f, fieldnames=fields)
    writer.writeheader()

    for t in tickets:
        writer.writerow({
            "ticket_id": t["ticket_id"],
            "channel": t["channel"],
            "intent": t["labels"]["intent"],
            "urgency": t["labels"]["urgency"],
            "expected_route": t["labels"]["expected_route"],
            "answerable_from_docs": t["labels"]["answerable_from_docs"],
            "must_not_auto_respond": t["labels"]["must_not_auto_respond"],
            "customer_tier": t["customer_tier"],
            "customer_region": t["customer_region"],
            "language_fluency": t["language_fluency"],
            "first_contact_resolution": t["history"]["first_contact_resolution"],
            "escalated": t["history"]["escalated"],
            "repeat_contact": t["history"]["repeat_contact"],
            "csat_rating": t["history"]["csat_rating"]
        })

# Console summary
print("\n" + "=" * 55)
print("CLOUDSERVE - DEVELOPMENT DATA DISCOVERY")
print("=" * 55)

for key in [
    "total_tickets", "first_contact_resolution_pct",
    "escalation_pct", "repeat_contact_pct",
    "average_resolution_minutes", "median_resolution_minutes",
    "average_csat"
]:
    print(f"{key}: {metrics[key]}")

for key in ["channels", "intents", "urgencies", "expected_routes"]:
    print(f"\n{key.upper()}")
    for name, values in metrics[key].items():
        print(f"{name:30} {values['count']:4} ({values['percentage']}%)")

print("\nCUSTOMER SEGMENTS")
for field, groups in segments.items():
    print(f"\n{field.upper()}")
    for name, values in groups.items():
        print(name, values)

print("\nReports generated:")
print(REPORTS / "discovery_metrics.json")
print(REPORTS / "ticket_audit.csv")
