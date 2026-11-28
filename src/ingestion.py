"""
CloudServe AI - Ticket Ingestion
Acceptance Criterion: A2

Normalizes all supported support channels into
one common internal ticket representation.
"""

from dataclasses import dataclass, asdict
from typing import Any
from datetime import datetime, timezone
import hashlib
import json


SUPPORTED_CHANNELS = {
    "email",
    "chat",
    "docs_comment",
    "forum",
}


@dataclass
class NormalizedTicket:
    ticket_id: str
    channel: str
    original_channel: str
    subject: str
    body: str
    original_text: str
    received_at: str
    customer_id: str
    customer_name: str
    customer_tier: str
    customer_region: str
    language_fluency: str
    labels: dict
    history: dict
    metadata: dict

    def to_dict(self):
        return asdict(self)


def _safe_string(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _fallback_id(ticket: dict) -> str:
    raw = json.dumps(
        ticket,
        sort_keys=True,
        ensure_ascii=False,
        default=str
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12]
    return f"AUTO-{digest}"


def normalize_ticket(
    raw: dict,
    sequence: int = 0
) -> NormalizedTicket:

    if not isinstance(raw, dict):
        raise ValueError("Ticket must be a JSON object")

    original_channel = _safe_string(
        raw.get("channel")
    ).strip()

    channel = original_channel.lower()

    if channel not in SUPPORTED_CHANNELS:
        channel = "unknown"

    ticket_id = _safe_string(
        raw.get("ticket_id")
    ).strip()

    if not ticket_id:
        ticket_id = _fallback_id(raw)

    body = _safe_string(raw.get("body"))
    subject = _safe_string(raw.get("subject"))

    received_at = _safe_string(
        raw.get("received_at")
    )

    if not received_at:
        received_at = datetime.now(
            timezone.utc
        ).isoformat()

    labels = raw.get("labels") or {}
    history = raw.get("history") or {}

    if not isinstance(labels, dict):
        labels = {}

    if not isinstance(history, dict):
        history = {}

    known_fields = {
        "ticket_id",
        "channel",
        "subject",
        "body",
        "received_at",
        "customer_id",
        "customer_name",
        "customer_tier",
        "customer_region",
        "language_fluency",
        "labels",
        "history",
    }

    metadata = {
        key: value
        for key, value in raw.items()
        if key not in known_fields
    }

    return NormalizedTicket(
        ticket_id=ticket_id,
        channel=channel,
        original_channel=original_channel,
        subject=subject,
        body=body,
        original_text=body,
        received_at=received_at,
        customer_id=_safe_string(
            raw.get("customer_id")
        ),
        customer_name=_safe_string(
            raw.get("customer_name")
        ),
        customer_tier=_safe_string(
            raw.get("customer_tier")
        ),
        customer_region=_safe_string(
            raw.get("customer_region")
        ),
        language_fluency=_safe_string(
            raw.get("language_fluency")
        ),
        labels=dict(labels),
        history=dict(history),
        metadata=metadata,
    )


def normalize_batch(
    tickets: list
) -> list[NormalizedTicket]:

    normalized = []

    for index, ticket in enumerate(tickets):
        normalized.append(
            normalize_ticket(ticket, index)
        )

    return normalized


def load_tickets(path: str) -> list[dict]:
    # utf-8-sig supports both regular UTF-8 and UTF-8 BOM files.
    with open(
        path,
        "r",
        encoding="utf-8-sig"
    ) as file:

        data = json.load(file)

    if not isinstance(data, list):
        raise ValueError(
            "Input file must contain a JSON array"
        )

    return data


if __name__ == "__main__":

    from pathlib import Path

    root = Path(__file__).resolve().parents[1]

    tickets = load_tickets(
        str(root / "data" / "development_tickets.json")
    )

    normalized = normalize_batch(tickets)

    print("CLOUDSERVE INGESTION TEST")
    print("=" * 45)
    print("Total tickets:", len(normalized))

    for channel in sorted(SUPPORTED_CHANNELS):
        count = sum(
            t.channel == channel
            for t in normalized
        )
        print(f"{channel}: {count}")

    print("\nSample normalized ticket:")
    print(
        json.dumps(
            normalized[0].to_dict(),
            indent=2,
            ensure_ascii=False
        )
    )