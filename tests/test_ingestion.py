
import pytest

from src.ingestion import (
    normalize_ticket,
    normalize_batch,
    SUPPORTED_CHANNELS,
)


@pytest.mark.parametrize(
    "channel",
    ["email", "chat", "docs_comment", "forum"]
)
def test_all_channels_are_normalized(channel):

    ticket = {
        "ticket_id": "TEST-001",
        "channel": channel,
        "body": "Test customer issue",
    }

    result = normalize_ticket(ticket)

    assert result.channel == channel
    assert result.body == "Test customer issue"
    assert result.original_text == result.body


def test_missing_fields_are_handled():

    result = normalize_ticket({
        "channel": "email"
    })

    assert result.ticket_id
    assert result.body == ""
    assert result.subject == ""


def test_empty_body_is_preserved():

    result = normalize_ticket({
        "ticket_id": "TEST-002",
        "channel": "chat",
        "body": ""
    })

    assert result.body == ""
    assert result.original_text == ""


def test_unicode_is_preserved():

    message = "Olá! 客户登录失败 🚀"

    result = normalize_ticket({
        "ticket_id": "TEST-003",
        "channel": "forum",
        "body": message
    })

    assert result.original_text == message


def test_unknown_channel_does_not_crash():

    result = normalize_ticket({
        "ticket_id": "TEST-004",
        "channel": "unknown_source",
        "body": "Test"
    })

    assert result.channel == "unknown"
    assert result.original_channel == "unknown_source"


def test_batch_preserves_ticket_count():

    tickets = [
        {"ticket_id": "1", "channel": "email"},
        {"ticket_id": "2", "channel": "chat"},
        {"ticket_id": "3", "channel": "forum"},
    ]

    result = normalize_batch(tickets)

    assert len(result) == len(tickets)


def test_original_labels_and_history_preserved():

    ticket = {
        "ticket_id": "TEST-005",
        "channel": "email",
        "body": "Test",
        "labels": {"intent": "billing_query"},
        "history": {"escalated": True}
    }

    result = normalize_ticket(ticket)

    assert result.labels["intent"] == "billing_query"
    assert result.history["escalated"] is True
