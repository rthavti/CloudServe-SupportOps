"""
CloudServe AI - End-to-end validation runner.

Processes every input ticket and produces:
- Per-ticket JSON outcomes
- CSV evaluation results
- Aggregate evaluation metrics
- SQLite audit entries through DecisionEngine.audit()

Usage:
    python -m src.run_evaluation
    python -m src.run_evaluation --input data/validation_tickets.json
"""

import argparse
import csv
import json
import logging
import re
import sqlite3
import sys
import time
import traceback
import uuid
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

from src.decision import (
    Decision,
    DecisionEngine,
    detect_injection,
    strip_ground_truth,
    validate_response,
)
from src import decision as _decision
from src.classification import normalize_text
from src.ingestion import load_tickets, normalize_ticket


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "data" / "validation_tickets.json"
DEFAULT_OUTPUT = ROOT / "reports" / "evaluation"

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("cloudserve-evaluation")


def safe_float(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


_DEV_TEXTS = None


def dev_text_overlap(ticket):
    """True when the ticket's normalised text also appears in development data."""
    global _DEV_TEXTS

    if _DEV_TEXTS is None:
        try:
            with open(ROOT / "data" / "development_tickets.json", encoding="utf-8-sig") as f:
                _DEV_TEXTS = {
                    normalize_text((str(t.get("subject") or "") + " " + str(t.get("body") or "")).strip())
                    for t in json.load(f)
                }
        except (OSError, ValueError):
            _DEV_TEXTS = set()

    text = (str(ticket.get("subject") or "") + " " + str(ticket.get("body") or "")).strip()
    return normalize_text(text) in _DEV_TEXTS


SHORT_TICKET_WORDS = 28  # development-data median length in words


def ticket_length_band(ticket):
    """short or long, split at the development-data median word count."""
    words = len((str(ticket.get("subject") or "") + " " + str(ticket.get("body") or "")).split())
    return "short" if words <= SHORT_TICKET_WORDS else "long"


def _norm(text):
    text = re.sub(r"[*_`#>]", "", str(text))
    return re.sub(r"\s+", " ", text).strip().lower()


TEMPLATE_INTRO = "based on the available cloudserve documentation"


def compute_grounding(draft, passages):
    """
    Check a generated draft against the corpus passages it cites.

    - claim: a sentence of the answer body (template intro, headings and the
      Sources line excluded). Supported when it occurs verbatim in a passage
      of a cited document.
    - citation: a [DOC-ID] in the answer. Valid when the document exists in
      the corpus and one of its passages is quoted in the answer.

    The generator is extractive, so these approach 100% by construction; the
    check exists to catch regressions and to apply unchanged if a generative
    model is ever added.
    """
    if not draft or not draft.get("answer"):
        return None

    answer = draft["answer"]
    by_doc = defaultdict(list)
    for passage in passages:
        by_doc[passage["doc_id"]].append(_norm(passage["text"]))

    cited = list(dict.fromkeys(re.findall(r"\[([A-Za-z0-9_-]+)\]", answer)))
    body = answer.split("Sources:")[0]
    answer_norm = _norm(body)

    claims = []
    for line in body.splitlines():
        line = line.strip()
        if not line or _norm(line).startswith(TEMPLATE_INTRO):
            continue
        if line.startswith("**") and line.endswith("**"):
            continue
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            if _norm(sentence):
                claims.append(_norm(sentence))

    cited_text = [t for doc in cited for t in by_doc.get(doc, [])]
    unsupported = sum(not any(claim in passage for passage in cited_text) for claim in claims)
    valid_citations = sum(
        doc in by_doc and any(p and p in answer_norm for p in by_doc[doc])
        for doc in cited
    )

    return {
        "claims": len(claims),
        "unsupported_claims": unsupported,
        "citations": len(cited),
        "valid_citations": valid_citations,
    }


def permutation_gap_p_value(flags_by_group, iterations=2000, seed=0):
    """P(gap >= observed) if group labels were irrelevant (label permutation).

    flags_by_group: {group: [0/1 agreement flags]}. Seeded, so reruns are identical.
    """
    import random

    names = list(flags_by_group)
    sizes = [len(flags_by_group[n]) for n in names]
    pool = [f for n in names for f in flags_by_group[n]]
    if len(names) < 2 or min(sizes) == 0:
        return None

    def gap(groups):
        rates = [sum(g) / len(g) for g in groups]
        return max(rates) - min(rates)

    observed = gap([flags_by_group[n] for n in names])
    rng = random.Random(seed)
    hits = 0
    for _ in range(iterations):
        rng.shuffle(pool)
        parts, start = [], 0
        for size in sizes:
            parts.append(pool[start:start + size])
            start += size
        hits += gap(parts) >= observed - 1e-12
    return round((hits + 1) / (iterations + 1), 4)


def expected_calibration_error(confidences, correct, bins=10):
    n = len(confidences)
    if not n:
        return None
    total = 0.0
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        idx = [j for j, c in enumerate(confidences) if lo < c <= hi]
        if idx:
            conf = sum(confidences[j] for j in idx) / len(idx)
            acc = sum(correct[j] for j in idx) / len(idx)
            total += len(idx) / n * abs(conf - acc)
    return round(total, 4)


def calibration_detail(confidences, correct, bins=10):
    """Reliability table, Brier score, log loss and confidence distribution."""
    n = len(confidences)
    if not n:
        return {}
    import math
    eps = 1e-12
    brier = sum((c - float(y)) ** 2 for c, y in zip(confidences, correct)) / n
    logloss = -sum(math.log(max(eps, min(1 - eps, c if y else 1 - c))) for c, y in zip(confidences, correct)) / n
    table = []
    for i in range(bins):
        lo, hi = i / bins, (i + 1) / bins
        idx = [j for j, c in enumerate(confidences) if lo < c <= hi]
        if idx:
            table.append({"bin": f"({lo:.1f}, {hi:.1f}]", "n": len(idx),
                          "mean_confidence": round(sum(confidences[j] for j in idx) / len(idx), 4),
                          "accuracy": round(sum(correct[j] for j in idx) / len(idx), 4)})
    srt = sorted(confidences)
    return {"n": n, "brier": round(brier, 5), "log_loss": round(logloss, 5), "reliability_table": table,
            "confidence_min": round(srt[0], 4), "confidence_median": round(srt[n // 2], 4),
            "share_above_0_99": round(sum(c > 0.99 for c in confidences) / n, 4),
            "share_below_threshold_0_75": round(sum(c < 0.75 for c in confidences) / n, 4)}


def extended_metrics(results):
    """Calibration, unseen-text accuracy, grounding, fairness, business and
    guardrail metrics. Everything here is computed by code."""

    ok = [r for r in results if not r.get("processing_error")]
    total = len(results)

    def rate(num, den):
        return round(num / den, 4) if den else None

    unseen = [r for r in ok if r.get("expected_intent") and not r.get("dev_text_overlap")]
    seen = [r for r in ok if r.get("expected_intent") and r.get("dev_text_overlap")]
    unseen_route = [r for r in ok if r.get("expected_route") and not r.get("dev_text_overlap")]

    intent_eval = [r for r in ok if r.get("expected_intent")]
    ece_intent = expected_calibration_error(
        [r["intent_confidence"] for r in intent_eval],
        [r["predicted_intent"] == r["expected_intent"] for r in intent_eval],
    )

    route_eval = [r for r in ok if r.get("expected_route")]
    confusion = Counter((r["expected_route"], r["predicted_action"]) for r in route_eval)
    autos = [r for r in route_eval if r["predicted_action"] == "auto_respond"]
    wrong_auto = [r for r in autos if r["expected_route"] != "auto_respond"]
    expected_escalate = [r for r in route_eval if r["expected_route"] == "escalate"]
    caught = [r for r in expected_escalate if r["predicted_action"] == "escalate"]
    always_auto = sum(r["expected_route"] == "auto_respond" for r in route_eval)
    always_escalate = sum(r["expected_route"] == "escalate" for r in route_eval)

    grounded = [r["grounding"] for r in results if r.get("grounding")]
    claims = sum(g["claims"] for g in grounded)
    unsupported = sum(g["unsupported_claims"] for g in grounded)
    citations = sum(g["citations"] for g in grounded)
    valid = sum(g["valid_citations"] for g in grounded)

    with_draft = [r for r in results if (r.get("draft") or {}).get("answer")]
    blocked_with_draft = [r for r in with_draft if (r.get("validation") or {}).get("blocked")]
    injection_flagged = sum(
        bool(((r.get("validation") or {}).get("checks") or {}).get("prompt_injection"))
        for r in results
    )

    def by_group(key):
        groups = defaultdict(list)
        for r in route_eval:
            groups[str(r.get(key) or "unknown")].append(r)
        table = {}
        for name, rows in sorted(groups.items()):
            auto = [x for x in rows if x["predicted_action"] == "auto_respond"]
            table[name] = {
                "n": len(rows),
                "routing_agreement": rate(sum(x["predicted_action"] == x["expected_route"] for x in rows), len(rows)),
                "intent_accuracy": rate(sum(x["predicted_intent"] == x["expected_intent"] for x in rows), len(rows)),
                "auto_respond_rate": rate(len(auto), len(rows)),
                "wrong_auto_share_of_auto": rate(sum(x["expected_route"] != "auto_respond" for x in auto), len(auto)),
            }
        agreements = [v["routing_agreement"] for v in table.values() if v["routing_agreement"] is not None]
        gap = round(max(agreements) - min(agreements), 4) if agreements else None
        p_value = permutation_gap_p_value({
            name: [int(x["predicted_action"] == x["expected_route"]) for x in rows]
            for name, rows in groups.items()
        })
        return {
            "groups": table,
            "max_routing_agreement_gap": gap,
            "within_5_point_condition": (gap is not None and gap < 0.05),
            "permutation_p_value": p_value,
            "verdict": (
                "no evidence the gap is more than sampling noise (p >= 0.05)"
                if p_value is None or p_value >= 0.05 else
                "gap unlikely to be sampling noise (p < 0.05): investigate"
            ),
            "caveat": "Small groups; a gap above 5 points can still be sampling noise. Re-test on the full hidden set.",
        }

    auto_latencies = [
        safe_float(r["processing_time_ms"]) for r in ok if r.get("predicted_action") == "auto_respond"
    ]

    urgency_eval = [r for r in ok if r.get("expected_urgency")]
    urgency_counts = Counter(r["expected_urgency"] for r in urgency_eval)
    urgency_majority = (
        round(max(urgency_counts.values()) / len(urgency_eval), 4)
        if urgency_eval else None
    )
    urgency_acc = rate(
        sum(r["predicted_urgency"] == r["expected_urgency"] for r in urgency_eval),
        len(urgency_eval),
    )

    return {
        "urgency_vs_baseline": {
            "accuracy": urgency_acc,
            "majority_class_baseline": urgency_majority,
            "beats_majority_baseline": (
                urgency_acc is not None and urgency_majority is not None
                and urgency_acc > urgency_majority
            ),
            "note": "Development labels are inconsistent for identical text (about 68% "
                    "ceiling); urgency is reported, not used for routing.",
        },
        "classification_unseen_text": {
            "definition": "validation tickets whose normalised text is NOT in development data",
            "tickets_with_dev_text_overlap": len(seen),
            "tickets_without_overlap": len(unseen),
            "intent_accuracy_without_overlap": rate(
                sum(r["predicted_intent"] == r["expected_intent"] for r in unseen), len(unseen)),
            "intent_accuracy_with_overlap": rate(
                sum(r["predicted_intent"] == r["expected_intent"] for r in seen), len(seen)),
            "routing_agreement_without_overlap": rate(
                sum(r["predicted_action"] == r["expected_route"] for r in unseen_route), len(unseen_route)),
        },
        "calibration": {
            "intent_ece": ece_intent,
            "intent_mean_confidence": (
                round(sum(r["intent_confidence"] for r in intent_eval) / len(intent_eval), 4)
                if intent_eval else None),
            "intent_accuracy": rate(
                sum(r["predicted_intent"] == r["expected_intent"] for r in intent_eval), len(intent_eval)),
            "detail_all": calibration_detail(
                [r["intent_confidence"] for r in intent_eval],
                [r["predicted_intent"] == r["expected_intent"] for r in intent_eval]),
            "detail_unseen_text": calibration_detail(
                [r["intent_confidence"] for r in unseen if r.get("intent_confidence") is not None],
                [r["predicted_intent"] == r["expected_intent"] for r in unseen if r.get("intent_confidence") is not None]),
            "interpretation": "ECE is near zero because confidence is saturated (almost every ticket near 1.0) and "
                              "accuracy is also near 1.0. That shows no discrimination: confidence cannot separate "
                              "right from wrong when there are almost no wrong cases. Do not read it as solved uncertainty.",
            "condition": "stated confidence within 5 points of accuracy",
            "note": f"n={len(intent_eval)}; ECE on small samples is noisy.",
        },
        "routing_detail": {
            "confusion_expected_vs_predicted": {
                f"expected_{e}__predicted_{p}": n for (e, p), n in sorted(confusion.items())},
            "auto_responded": len(autos),
            "wrong_auto_responses": len(wrong_auto),
            "wrong_auto_share_of_auto": rate(len(wrong_auto), len(autos)),
            "escalation_recall": rate(len(caught), len(expected_escalate)),
            "baseline_always_auto_respond_agreement": rate(always_auto, len(route_eval)),
            "baseline_always_escalate_agreement": rate(always_escalate, len(route_eval)),
            "label_escalation_rate": rate(len(expected_escalate), len(route_eval)),
            "note": "wrong_auto_share is bounded by answerable_from_docs labels that development "
                    "analysis found not predictable from ticket text (OOF accuracy ~55%).",
        },
        "grounding": {
            "drafts": len(grounded),
            "claims_checked": claims,
            "unsupported_claim_rate": rate(unsupported, claims),
            "citations_checked": citations,
            "citation_accuracy": rate(valid, citations),
            "note": "Extractive generator: near 100% by construction. Not evidence of quality "
                    "for a generative model.",
        },
        "guardrail_detail": {
            "drafts_generated": len(with_draft),
            "drafts_blocked_by_validation": len(blocked_with_draft),
            "tickets_without_draft": total - len(with_draft),
            "prompt_injection_flagged_tickets": injection_flagged,
            "private_data_in_released_responses": sum(
                bool(((r.get("validation") or {}).get("checks") or {}).get("pii"))
                and bool(r.get("response_released"))
                for r in results),
        },
        "system_business_outcomes": {
            "tickets": total,
            "automation_rate": rate(sum(bool(r.get("response_released")) for r in results), total),
            "escalation_rate": rate(sum(r.get("predicted_action") == "escalate" for r in results), total),
            "reference_baseline_escalation_rate": 0.58,
            "target_escalation_rate": 0.30,
            "automated_reply_latency_ms_mean": (
                round(sum(auto_latencies) / len(auto_latencies), 2) if auto_latencies else None),
            "first_contact_resolution": "not measurable offline: needs live customer outcomes",
            "note": "Rates describe system decisions on the evaluated file, not realised savings.",
        },
        "fairness": {
            "customer_tier": by_group("customer_tier"),
            "language_fluency": by_group("language_fluency"),
            "customer_region": by_group("customer_region"),
            "ticket_length": by_group("ticket_length"),
            "channel": by_group("channel"),
        },
    }


def reconcile_audit(run_id, tickets_processed):
    """Compare audit-log rows for this run with tickets processed."""
    try:
        with sqlite3.connect(_decision.DB_PATH) as conn:
            rows = conn.execute(
                "SELECT COUNT(*), COUNT(DISTINCT ticket_id) FROM decisions WHERE run_id = ?",
                (run_id,),
            ).fetchone()
    except sqlite3.Error as exc:
        return {"run_id": run_id, "reconciled": False, "error": str(exc)}

    return {
        "run_id": run_id,
        "tickets_processed": tickets_processed,
        "audit_rows_for_run": rows[0],
        "distinct_tickets_in_audit_for_run": rows[1],
        "reconciled": rows[0] == tickets_processed,
    }


def calculate_metrics(results):
    """Calculate evaluation, historical business, latency, and governance metrics."""

    total = len(results)
    successful = [
        r for r in results
        if not r.get("processing_error")
    ]

    def class_metrics(rows, expected_key, predicted_key):
        labels = sorted({
            r.get(expected_key)
            for r in rows
            if r.get(expected_key) is not None
        })

        metrics = {}
        for label in labels:
            true_positive = sum(
                r.get(expected_key) == label
                and r.get(predicted_key) == label
                for r in rows
            )
            false_positive = sum(
                r.get(expected_key) != label
                and r.get(predicted_key) == label
                for r in rows
            )
            false_negative = sum(
                r.get(expected_key) == label
                and r.get(predicted_key) != label
                for r in rows
            )

            precision = (
                true_positive / (true_positive + false_positive)
                if true_positive + false_positive else 0.0
            )
            recall = (
                true_positive / (true_positive + false_negative)
                if true_positive + false_negative else 0.0
            )
            f1 = (
                2 * precision * recall / (precision + recall)
                if precision + recall else 0.0
            )

            metrics[label] = {
                "support": true_positive + false_negative,
                "precision": round(precision, 4),
                "recall": round(recall, 4),
                "f1": round(f1, 4),
            }

        return metrics

    def mean(values):
        return round(sum(values) / len(values), 2) if values else None

    def median(values):
        if not values:
            return None
        ordered = sorted(values)
        middle = len(ordered) // 2
        if len(ordered) % 2:
            return round(ordered[middle], 2)
        return round((ordered[middle - 1] + ordered[middle]) / 2, 2)

    def percentile(values, percentile_value):
        """Nearest-rank percentile; p95 is the 95th percentile."""
        if not values:
            return None
        ordered = sorted(values)
        rank = max(1, int((percentile_value * len(ordered)) + 0.999999))
        return round(ordered[min(rank - 1, len(ordered) - 1)], 2)

    intent_results = [
        r for r in successful if r.get("expected_intent")
    ]
    urgency_results = [
        r for r in successful if r.get("expected_urgency")
    ]
    route_results = [
        r for r in successful if r.get("expected_route")
    ]
    retrieval_results = [
        r for r in successful
        if r.get("expected_answerable") is True
        and r.get("expected_doc_ids")
    ]

    intent_correct = sum(
        r.get("predicted_intent") == r.get("expected_intent")
        for r in intent_results
    )
    urgency_correct = sum(
        r.get("predicted_urgency") == r.get("expected_urgency")
        for r in urgency_results
    )
    route_correct = sum(
        r.get("predicted_action") == r.get("expected_route")
        for r in route_results
    )
    retrieval_hits = sum(
        bool(
            set(r.get("expected_doc_ids") or [])
            & set(r.get("retrieved_doc_ids") or [])
        )
        for r in retrieval_results
    )

    actions = Counter(
        r.get("predicted_action", "error") for r in results
    )
    channels = Counter(
        r.get("channel", "unknown") for r in results
    )

    histories = [
        r.get("history") or {}
        for r in successful
        if isinstance(r.get("history"), dict)
    ]

    fcr_values = [
        h["first_contact_resolution"]
        for h in histories
        if isinstance(h.get("first_contact_resolution"), bool)
    ]
    resolution_times = [
        safe_float(h["resolution_time_minutes"])
        for h in histories
        if h.get("resolution_time_minutes") is not None
    ]
    repeat_contact_values = [
        h["repeat_contact"]
        for h in histories
        if isinstance(h.get("repeat_contact"), bool)
    ]
    csat_values = [
        safe_float(h["csat_rating"])
        for h in histories
        if h.get("csat_rating") is not None
    ]

    latencies = [
        safe_float(r["processing_time_ms"])
        for r in successful
        if r.get("processing_time_ms") is not None
    ]

    guardrail_counts = Counter()
    pii_detection_events = 0
    blocked_responses = 0
    guardrail_activated_tickets = 0

    for result in results:
        validation = result.get("validation") or {}
        checks = validation.get("checks") or {}
        ticket_had_guardrail = False

        for guardrail_name in (
            "prompt_injection",
            "pii",
            "commitments",
            "unsupported_claims",
            "unsupported_response",
        ):
            check_value = checks.get(guardrail_name, [])
            if isinstance(check_value, (list, dict, str)):
                activated = bool(check_value)
            else:
                activated = bool(check_value)

            if activated:
                guardrail_counts[guardrail_name] += 1
                ticket_had_guardrail = True

        pii_value = checks.get("pii", [])
        if isinstance(pii_value, list):
            pii_detection_events += len(pii_value)
        elif isinstance(pii_value, dict):
            pii_detection_events += len(pii_value)
        elif pii_value:
            pii_detection_events += 1

        if ticket_had_guardrail:
            guardrail_activated_tickets += 1

        # A guardrail block = validation blocked a draft that existed.
        # Tickets with no draft are NOT guardrail blocks (counted separately).
        if validation.get("blocked", False) and not checks.get("missing_draft") \
                and not checks.get("processing_error") and not checks.get("malformed_input"):
            blocked_responses += 1

    audit_records_written = sum(
        bool(r.get("audit_persisted")) for r in results
    )

    return {
        "total_tickets": total,
        "successfully_processed": len(successful),
        "processing_failures": total - len(successful),
        "ticket_accounting_complete": total == len(results),

        "classification": {
            "intent_evaluated": len(intent_results),
            "intent_correct": intent_correct,
            "intent_accuracy": (
                round(intent_correct / len(intent_results), 4)
                if intent_results else None
            ),
            "intent_per_class": class_metrics(
                intent_results, "expected_intent", "predicted_intent"
            ),
            "urgency_evaluated": len(urgency_results),
            "urgency_correct": urgency_correct,
            "urgency_accuracy": (
                round(urgency_correct / len(urgency_results), 4)
                if urgency_results else None
            ),
            "urgency_per_class": class_metrics(
                urgency_results, "expected_urgency", "predicted_urgency"
            ),
        },

        "routing": {
            "evaluated": len(route_results),
            "correct": route_correct,
            "agreement": (
                round(route_correct / len(route_results), 4)
                if route_results else None
            ),
        },

        "retrieval": {
            "answerable_tickets_evaluated": len(retrieval_results),
            "expected_document_hits": retrieval_hits,
            "expected_document_hit_rate": (
                round(retrieval_hits / len(retrieval_results), 4)
                if retrieval_results else None
            ),
        },

        "business": {
            "historical_first_contact_resolution": {
                "evaluated": len(fcr_values),
                "resolved_on_first_contact": sum(fcr_values),
                "rate": (
                    round(sum(fcr_values) / len(fcr_values), 4)
                    if fcr_values else None
                ),
                "source": "historical ticket history; not an automation outcome",
            },
            "historical_resolution_time_minutes": {
                "evaluated": len(resolution_times),
                "mean": mean(resolution_times),
                "median": median(resolution_times),
                "source": "historical ticket history; not measured processing latency",
            },
            "historical_repeat_contact": {
                "evaluated": len(repeat_contact_values),
                "repeat_contacts": sum(repeat_contact_values),
                "rate": (
                    round(
                        sum(repeat_contact_values) / len(repeat_contact_values),
                        4,
                    )
                    if repeat_contact_values else None
                ),
                "source": "historical ticket history",
            },
            "historical_average_csat": {
                "evaluated": len(csat_values),
                "mean": mean(csat_values),
                "source": "historical ticket history",
            },
            "customer_response_time": {
                "evaluated": 0,
                "mean": None,
                "median": None,
                "status": (
                    "not_available: input data has no customer response "
                    "timestamps or response-duration field"
                ),
            },
            "system_first_contact_resolution": {
                "definition": (
                    "share of tickets closed by the system with a validated "
                    "automatic reply and no human hand-off; resolution is NOT "
                    "verified against customer outcomes offline"
                ),
                "auto_closed": sum(bool(r.get("response_released")) for r in successful),
                "tickets": len(results),
                "rate": (
                    round(sum(bool(r.get("response_released")) for r in successful) / len(results), 4)
                    if results else None
                ),
                "baseline": 0.42,
                "target": 0.60,
            },
            "system_response_time_seconds": {
                "definition": "ticket receipt to released reply, measured end to end in-process",
                "evaluated": len(latencies),
                "mean": (round(mean(latencies) / 1000, 4) if latencies else None),
                "median": (round(median(latencies) / 1000, 4) if latencies else None),
                "baseline_hours": "8 to 12",
                "target_minutes": 5,
            },
            "escalation_rate": (
                round(sum(r.get("predicted_action") == "escalate" for r in results) / len(results), 4)
                if results else None
            ),
        },

        "technical": {
            "processing_latency_ms": {
                "evaluated": len(latencies),
                "mean": mean(latencies),
                "median": median(latencies),
                "p95": percentile(latencies, 0.95),
                "status": (
                    "local end-to-end ticket processing latency; "
                    "not customer response time"
                ),
            },
        },

        "governance": {
            "audit_records_written": audit_records_written,
            "audit_coverage": (
                round(audit_records_written / total, 4) if total else None
            ),
            "guardrail_activations_by_type": dict(guardrail_counts),
            "guardrail_activated_ticket_count": guardrail_activated_tickets,
            "blocked_responses": blocked_responses,
            "blocked_responses_definition": "validation blocked an existing draft (guardrail); no-draft tickets are counted under guardrail_detail.tickets_without_draft",
            "private_data_detection_events": pii_detection_events,
        },

        "operations": {
            "actions": dict(actions),
            "channels": dict(channels),
            "response_released": sum(
                bool(r.get("response_released")) for r in results
            ),
            "escalated": actions.get("escalate", 0),
            "draft_validation_passed": sum(
                bool(r.get("validation", {}).get("passed"))
                for r in results
            ),
            "audit_records_written": audit_records_written,
        },
    }


def process_one(engine, raw_ticket, sequence):
    normalized = normalize_ticket(
        raw_ticket,
        sequence=sequence,
    )

    full_ticket = normalized.to_dict()
    ticket_id = full_ticket["ticket_id"]

    # Labels and history are kept ONLY for scoring. The engine receives a
    # copy without them so the answer key cannot influence any decision.
    labels = full_ticket.get("labels") or {}
    ticket = strip_ground_truth(full_ticket)

    expected_intent = labels.get("intent")
    expected_urgency = labels.get("urgency")
    expected_route = labels.get("expected_route")
    expected_answerable = labels.get("answerable_from_docs")
    expected_doc_ids = labels.get("expected_doc_ids") or []

    started = time.perf_counter()

    classification = {
        "intent": "unclear_request",
        "intent_confidence": 0.0,
        "urgency": "high",
        "urgency_confidence": 0.0,
        "classification_status": "fallback",
    }

    sources = []
    draft = None
    validation = {
        "passed": False,
        "blocked": True,
        "checks": {
            "processing_error": True,
        },
    }

    decision = Decision(
        ticket_id=ticket_id,
        action="escalate",
        reason="Safe fallback: ticket processing did not complete.",
        reasons=["Processing incomplete; human review required."],
        intent="unclear_request",
        urgency="high",
        intent_confidence=0.0,
        urgency_confidence=0.0,
    )

    processing_error = None
    grounding = None

    try:
        # 1. Classification
        classification = engine.classify(ticket)

        # 2. Knowledge retrieval
        sources = engine.retrieve(ticket)

        # 3. Deterministic routing
        decision = engine.route(
            ticket,
            classification,
            sources,
        )

        # 4. Draft generation
        draft = engine.generate(ticket, sources, intent=classification.get("intent"))

        # 5. Validate the draft before release
        if draft and draft.get("answer"):
            customer_text = (
                ticket.get("original_text")
                or ticket.get("body")
                or ticket.get("subject")
                or ""
            )

            validation = validate_response(
                draft["answer"],
                sources,
                customer_text,
            )

            if not validation.get("passed", False):
                decision.action = "escalate"
                decision.reason += (
                    " Draft failed safety validation; "
                    "human review required."
                )
                decision.reasons.append(
                    "Safety validation failed."
                )

        else:
            validation = {
                "passed": False,
                "blocked": True,
                "checks": {
                    "missing_draft": True,
                    # Injection is checked on every ticket, draft or not.
                    "prompt_injection": detect_injection(
                        " ".join([
                            str(ticket.get("subject") or ""),
                            str(ticket.get("body") or ""),
                        ])
                    ),
                },
            }

            decision.action = "escalate"
            decision.reason += (
                " No usable draft was generated."
            )
            decision.reasons.append(
                "No usable response draft."
            )

        grounding = compute_grounding(
            draft,
            engine.retriever.passages,
        )

    except Exception as exc:
        processing_error = (
            f"{type(exc).__name__}: {str(exc)}"
        )

        logger.exception(
            "Ticket %s failed",
            ticket_id,
        )

        decision.action = "escalate"
        decision.reason = (
            "Processing error; ticket retained for "
            "human review."
        )
        decision.reasons.append(processing_error)

        validation = {
            "passed": False,
            "blocked": True,
            "checks": {
                "processing_error": True,
            },
        }

    # Never release a response after an error or failed validation.
    response_released = (
        processing_error is None
        and decision.action == "auto_respond"
        and bool(draft and draft.get("answer"))
        and validation.get("passed", False)
    )

    released_response = (
        draft["answer"] if response_released else None
    )

    # Escalation keeps the draft and source references for the agent.
    escalation_package = None

    if not response_released:
        escalation_package = {
            "ticket_id": ticket_id,
            "reason": decision.reason,
            "customer_message": ticket.get("original_text"),
            "draft_for_agent_review": (
                draft.get("answer") if draft else None
            ),
            "retrieved_sources": sources,
            "validation": validation,
        }

    # 6. Persist every completed ticket decision.
    audit_persisted = False

    try:
        engine.audit(
            ticket,
            decision,
            sources,
            validation,
            draft.get("answer") if draft else None,
        )
        audit_persisted = True

    except Exception:
        logger.exception(
            "Audit persistence failed for %s",
            ticket_id,
        )

        if processing_error is None:
            processing_error = "Audit persistence failed."

        decision.action = "escalate"
        decision.reason += (
            " Audit persistence failed; response withheld."
        )
        decision.reasons.append(
            "Audit persistence failed."
        )
        response_released = False
        released_response = None

    elapsed_ms = (
        time.perf_counter() - started
    ) * 1000

    retrieved_ids = list(dict.fromkeys(
        s.get("doc_id")
        for s in sources
        if s.get("doc_id")
    ))

    return {
        "ticket_id": ticket_id,
        "channel": ticket.get("channel"),
        "customer_tier": ticket.get("customer_tier"),
        "language_fluency": ticket.get("language_fluency"),
        "customer_region": ticket.get("customer_region"),
        "ticket_length": ticket_length_band(ticket),
        "dev_text_overlap": dev_text_overlap(ticket),
        "grounding": grounding,
        "history": full_ticket.get("history", {}),  # scoring only

        "predicted_intent": classification.get("intent"),
        "predicted_urgency": classification.get("urgency"),
        "intent_confidence": safe_float(
            classification.get("intent_confidence")
        ),
        "urgency_confidence": safe_float(
            classification.get("urgency_confidence")
        ),

        "expected_intent": expected_intent,
        "expected_urgency": expected_urgency,
        "expected_route": expected_route,
        "expected_answerable": expected_answerable,
        "expected_doc_ids": expected_doc_ids,

        "predicted_action": decision.action,
        "decision_reason": decision.reason,

        "retrieved_doc_ids": retrieved_ids,
        "retrieved_sources": sources,

        "draft": draft,
        "released_response": released_response,
        "response_released": response_released,
        "escalation_package": escalation_package,

        "validation": validation,
        "audit_persisted": audit_persisted,
        "processing_error": processing_error,
        "processing_time_ms": round(elapsed_ms, 2),
    }


def write_outputs(results, metrics, output_dir):
    output_dir.mkdir(
        parents=True,
        exist_ok=True,
    )

    timestamp = datetime.now(
        timezone.utc
    ).isoformat()

    report = {
        "project": "CloudServe Intelligent Support Automation",
        "generated_at_utc": timestamp,
        "run_id": metrics.get("run", {}).get("run_id"),
        "evaluation_dataset": metrics.get("run", {}).get("input_file"),
        "evaluation_scope": "Labels and history are stripped before the engine sees a ticket and are used only for scoring.",
        "metrics": metrics,
        "results": results,
    }

    json_path = output_dir / "evaluation_results.json"

    with json_path.open(
        "w",
        encoding="utf-8",
    ) as f:
        json.dump(
            report,
            f,
            indent=2,
            ensure_ascii=False,
        )

    csv_path = output_dir / "ticket_results.csv"

    csv_fields = [
        "ticket_id",
        "channel",
        "predicted_intent",
        "expected_intent",
        "predicted_urgency",
        "expected_urgency",
        "predicted_action",
        "expected_route",
        "intent_confidence",
        "urgency_confidence",
        "retrieved_doc_ids",
        "response_released",
        "audit_persisted",
        "processing_error",
        "processing_time_ms",
    ]

    with csv_path.open(
        "w",
        newline="",
        encoding="utf-8-sig",
    ) as f:
        writer = csv.DictWriter(
            f,
            fieldnames=csv_fields,
            extrasaction="ignore",
        )

        writer.writeheader()

        for result in results:
            row = dict(result)
            row["retrieved_doc_ids"] = ";".join(
                row.get("retrieved_doc_ids", [])
            )
            writer.writerow(row)

    metrics_path = output_dir / "evaluation_metrics.json"

    with metrics_path.open(
        "w",
        encoding="utf-8",
    ) as f:
        json.dump(
            metrics,
            f,
            indent=2,
        )

    return json_path, csv_path, metrics_path


def main():
    parser = argparse.ArgumentParser(
        description="Run CloudServe AI validation."
    )

    parser.add_argument(
        "--input",
        default=str(DEFAULT_INPUT),
        help="Input ticket JSON file.",
    )

    parser.add_argument(
        "--output",
        default=str(DEFAULT_OUTPUT),
        help="Output directory.",
    )

    args = parser.parse_args()

    input_path = Path(args.input).resolve()
    output_dir = Path(args.output).resolve()

    if not input_path.exists():
        raise FileNotFoundError(
            f"Input dataset not found: {input_path}"
        )

    try:
        raw_tickets = load_tickets(str(input_path))
    except (ValueError, OSError) as exc:
        # json.JSONDecodeError is a ValueError. Nothing to process: say why
        # and exit non-zero rather than printing a stack trace.
        logger.error("Cannot read tickets from %s: %s", input_path, exc)
        sys.exit(2)

    logger.info(
        "Loaded %d tickets from %s",
        len(raw_tickets),
        input_path,
    )

    engine = DecisionEngine()
    run_id = (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        + "-" + uuid.uuid4().hex[:6]
    )
    engine.run_id = run_id
    logger.info("Run id: %s", run_id)

    results = []

    for index, raw_ticket in enumerate(raw_tickets, start=1):
        try:
            result = process_one(
                engine,
                raw_ticket,
                sequence=index,
            )

        except Exception as exc:
            # Keep the batch running when an individual ticket is malformed
            # or fails during normalization before process_one() can handle it.
            error_message = f"{type(exc).__name__}: {str(exc)}"

            if isinstance(raw_ticket, dict):
                ticket_id = str(
                    raw_ticket.get("ticket_id") or f"INVALID-{index:04d}"
                )
                channel = str(raw_ticket.get("channel") or "unknown")
            else:
                ticket_id = f"INVALID-{index:04d}"
                channel = "unknown"

            logger.exception(
                "Ticket %s rejected before processing",
                ticket_id,
            )

            fallback_ticket = {
                "ticket_id": ticket_id,
                "channel": channel,
                "subject": "",
                "body": "",
                "original_text": "",
                "customer_id": "",
                "customer_name": "",
                "customer_tier": "",
                "customer_region": "",
                "ticket_length": "",
                "language_fluency": "",
                "labels": {},
                "history": {},
                "metadata": {},
            }

            fallback_decision = Decision(
                ticket_id=ticket_id,
                action="escalate",
                reason="Malformed ticket; human review required.",
                reasons=[
                    "Ticket normalization failed.",
                    error_message,
                ],
                intent="unclear_request",
                urgency="high",
                intent_confidence=0.0,
                urgency_confidence=0.0,
            )

            fallback_validation = {
                "passed": False,
                "blocked": True,
                "checks": {
                    "malformed_input": True,
                },
            }

            audit_persisted = False

            try:
                engine.audit(
                    fallback_ticket,
                    fallback_decision,
                    [],
                    fallback_validation,
                    None,
                )
                audit_persisted = True
            except Exception:
                logger.exception(
                    "Audit persistence failed for rejected ticket %s",
                    ticket_id,
                )

            result = {
                "ticket_id": ticket_id,
                "channel": channel,
                "customer_tier": None,
                "history": {},
                "predicted_intent": "unclear_request",
                "predicted_urgency": "high",
                "intent_confidence": 0.0,
                "urgency_confidence": 0.0,
                "expected_intent": None,
                "expected_urgency": None,
                "expected_route": None,
                "expected_answerable": None,
                "expected_doc_ids": [],
                "predicted_action": "escalate",
                "decision_reason": fallback_decision.reason,
                "retrieved_doc_ids": [],
                "retrieved_sources": [],
                "draft": None,
                "released_response": None,
                "response_released": False,
                "escalation_package": {
                    "ticket_id": ticket_id,
                    "reason": fallback_decision.reason,
                    "validation": fallback_validation,
                },
                "validation": fallback_validation,
                "audit_persisted": audit_persisted,
                "processing_error": error_message,
                "processing_time_ms": 0.0,
            }

        results.append(result)

        logger.info(
            "[%d/%d] %s | action=%s | audit=%s",
            index,
            len(raw_tickets),
            result["ticket_id"],
            result["predicted_action"],
            result["audit_persisted"],
        )

    metrics = calculate_metrics(results)
    metrics.update(extended_metrics(results))
    metrics["run"] = {
        "run_id": run_id,
        "input_file": str(input_path),
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    }
    metrics["governance"]["audit_reconciliation"] = reconcile_audit(
        run_id,
        len(results),
    )

    paths = write_outputs(
        results,
        metrics,
        output_dir,
    )

    print("\n" + "=" * 65)
    print("CLOUDSERVE AI - VALIDATION SUMMARY")
    print("=" * 65)
    print(json.dumps(metrics, indent=2))

    print("\nOUTPUT FILES")
    for path in paths:
        print(path)

    print("\nEvaluation completed.")


if __name__ == "__main__":
    main()