
import json
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path(__file__).resolve().parents[1]

with open(
    ROOT / "data" / "development_tickets.json",
    encoding="utf-8"
) as f:
    tickets = json.load(f)

fields = [
    "channel",
    "customer_tier",
    "customer_region",
    "language_fluency",
]

print("\nDATASET OVERVIEW")
print("=" * 60)
print("Total tickets:", len(tickets))

for field in fields:
    print(f"\nURGENCY DISTRIBUTION BY {field.upper()}")
    print("-" * 60)

    grouped = defaultdict(Counter)

    for ticket in tickets:
        value = ticket.get(field) or "MISSING"
        urgency = ticket["labels"]["urgency"]
        grouped[str(value)][urgency] += 1

    for value, counts in sorted(grouped.items()):
        total = sum(counts.values())

        print(
            f"{value:25} "
            f"total={total:4} "
            f"low={counts['low']:3} "
            f"medium={counts['medium']:3} "
            f"high={counts['high']:3}"
        )


print("\nNESTED FIELD STRUCTURE")
print("=" * 60)

for field in ["history", "metadata"]:
    print(f"\nFIELD: {field}")

    for i, ticket in enumerate(tickets[:3]):
        value = ticket.get(field)

        print(f"\nTicket {i + 1}:")
        print("Type:", type(value).__name__)

        if isinstance(value, dict):
            print("Keys:", list(value.keys()))

        elif isinstance(value, list):
            print("List length:", len(value))
            if value:
                print("First item:", value[0])

        else:
            print("Value:", str(value)[:500])


print("\nTIMESTAMP EXAMPLES")
print("=" * 60)

for ticket in tickets[:5]:
    print(
        ticket.get("ticket_id"),
        ticket.get("received_at")
    )
