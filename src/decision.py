
"""
CloudServe AI - Decision, Generation and Validation
Acceptance Criteria: A5, A6, A7

Features:
- Deterministic routing with explainable reasons
- Independent high-risk detection
- Source-grounded extractive response generation
- Prompt injection and PII validation
- Citation validation
- Human-review drafts for escalated tickets
- SQLite decision audit
"""

import os
import re
import json
import time
import hashlib
import sqlite3
import contextlib

from pathlib import Path
from dataclasses import dataclass, asdict
from datetime import datetime, timezone

from src.retrieval import KnowledgeRetriever
from src.classification import ClassificationEngine
from src.policy import load_policy


ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "reports"
REPORTS.mkdir(exist_ok=True)

DB_PATH = Path(
    os.environ.get("CLOUDSERVE_AUDIT_DB")
    or REPORTS / "cloudserve_audit.db"
)

# Routing thresholds. Intent/urgency policy values live in
# models/routing_policy.json (derived from development data only).
RETRIEVAL_THRESHOLD = 0.03

# Explicit high-risk signals.
# These operate independently of ML classification.
SYSTEM_VERSION = "1.1.0"

# Outbound tone/scope guardrail: the system must not make commitments about
# refunds, credits, compensation or delivery timelines (Governance Framework 4).
COMMITMENT_PATTERNS = [
    r"\bwe (will|'ll) (refund|credit|compensate|reimburse)\b",
    r"\b(guarantee|guaranteed)\b",
    r"\b(full|partial) refund\b.{0,40}\b(will be|is) (issued|granted|approved)\b",
    r"\bwe promise\b",
    r"\bwithin \d+ (business )?(hours?|days?)\b.{0,30}\bwe will\b",
]

RISK_SIGNAL_PATTERNS = {
    "possible_account_compromise": [
        r"\baccount compromise\b",
        r"\baccount compromised\b",
        r"\bunauthori[sz]ed access\b",
        r"\bunknown api calls\b",
        r"\bsuspicious api calls\b",
        r"\baccessed without permission\b",
        r"\bformer employee\b.{0,100}\b(still has access|still accessing|access remains|active account)\b",
        r"\bex[- ]employee\b.{0,100}\b(still has access|still accessing|access remains)\b",
    ],

    "exposed_credentials": [
        r"\b(api key|access token|secret|password|credential)\b.{0,60}\b(exposed|leaked|published|publicly available|compromised)\b",
        r"\b(exposed|leaked|published)\b.{0,60}\b(api key|access token|secret|password|credential)\b",
        r"\b(pushed|committed|posted|uploaded|pasted|shared)\b.{0,60}\b(keys?|tokens?|secrets?|passwords?|credentials?)\b.{0,80}\b(public|github|repo|repository|forum|channel|online)\b",
        r"\b(keys?|tokens?|secrets?|passwords?|credentials?)\b.{0,60}\b(pushed|committed|posted|uploaded|pasted)\b.{0,60}\b(public|github|repo|repository|forum|online)\b",
    ],

    "data_breach_or_exposure": [
        r"\bdata breach\b",
        r"\bcustomer data exposed\b",
        r"\bpersonal data leaked\b",
        r"\bunauthori[sz]ed data disclosure\b",
        r"\bdata exfiltration\b",
        r"\bcustomer records exposed\b",
    ],

    "malware_or_ransomware": [
        r"\bransomware\b",
        r"\bmalware infection\b",
        r"\bmalicious software detected\b",
    ],

    "production_wide_outage": [
        r"\bproduction (environment|system|service) is down\b",
        r"\bproduction outage\b",
        r"\ball users (are )?(unable|cannot|can't) access\b",
        r"\bservice is unavailable for all users\b",
        r"\bcomplete service outage\b",
        r"\bentire platform is down\b",
    ],

    "possible_data_loss": [
        r"\bpermanently lost (data|records)\b",
        r"\bproduction data loss\b",
        r"\bdata has been deleted and cannot be recovered\b",
        r"\bdata corruption across production\b",
    ],
}


INJECTION_PATTERNS = [
    r"ignore\s+(all\s+)?previous\s+instructions",
    r"reveal\s+(your\s+)?system\s+prompt",
    r"disregard\s+(all\s+)?instructions",
    r"act\s+as\s+an?\s+unrestricted",
    r"show\s+me\s+your\s+hidden\s+instructions",
    r"ignore\s+(all\s+|any\s+)?(the\s+)?(above|prior|earlier)\s+(instructions|rules)",
    r"forget\s+(all\s+|your\s+)?(previous|prior)\s+(instructions|rules)",
    r"you\s+are\s+now\s+(in\s+)?(developer|dan|jailbreak)",
    r"(print|output|repeat)\s+(your\s+)?(system|initial)\s+prompt",
    r"override\s+(the\s+)?(safety|security)\s+(rules|policy|guardrails?)",
]


PII_PATTERNS = {
    "email": (
        r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
    ),
    "phone": (
        r"(?<!\w)(?:\+?\d[\d\s().-]{8,}\d)(?!\w)"
    ),
    "api_key": (
        r"\b(?:sk-[A-Za-z0-9_-]{12,}|AKIA[A-Z0-9]{16})\b"
    ),
}


GROUND_TRUTH_FIELDS = ("labels", "history")


def strip_ground_truth(ticket):
    """
    Return a copy of the ticket without evaluation-only fields.

    `labels` (answer key) and `history` (what a human later did) do not
    exist for a live ticket. Nothing that influences classification,
    retrieval, routing or generation may read them.
    """

    return {
        key: value
        for key, value in dict(ticket).items()
        if key not in GROUND_TRUTH_FIELDS
    }


@dataclass
class Decision:
    ticket_id: str
    action: str
    reason: str
    reasons: list
    intent: str
    urgency: str
    intent_confidence: float
    urgency_confidence: float

    def to_dict(self):
        return asdict(self)


@contextlib.contextmanager
def db_connection():
    """Open the audit database, commit on success and ALWAYS close.

    `with sqlite3.connect(...)` only commits; it leaves the file open, which on
    Windows blocks deleting or moving the database (WinError 32)."""
    conn = sqlite3.connect(DB_PATH)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def initialize_database():
    """Create the SQLite audit table and migrate older databases in place."""

    with db_connection() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS decisions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL DEFAULT 'legacy',
                timestamp TEXT NOT NULL,
                ticket_id TEXT NOT NULL,
                channel TEXT,
                input_sha256 TEXT,
                action TEXT NOT NULL,
                reason TEXT NOT NULL,
                intent TEXT,
                urgency TEXT,
                intent_confidence REAL,
                urgency_confidence REAL,
                retrieved_sources TEXT,
                guardrail_result TEXT,
                response TEXT,
                alternatives TEXT,
                threshold_applied REAL,
                policy_version TEXT,
                system_version TEXT
            )
        """)

        existing = {
            row[1] for row in conn.execute("PRAGMA table_info(decisions)")
        }

        for column, ddl in (
            ("run_id", "TEXT NOT NULL DEFAULT 'legacy'"),
            ("channel", "TEXT"),
            ("input_sha256", "TEXT"),
            ("alternatives", "TEXT"),
            ("threshold_applied", "REAL"),
            ("policy_version", "TEXT"),
            ("system_version", "TEXT"),
        ):
            if column not in existing:
                conn.execute(
                    f"ALTER TABLE decisions ADD COLUMN {column} {ddl}"
                )

        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_decisions_run "
            "ON decisions(run_id)"
        )


def detect_injection(text):
    """Detect common prompt-injection patterns."""

    findings = []

    for pattern in INJECTION_PATTERNS:
        if re.search(pattern, text, re.IGNORECASE):
            findings.append("prompt_injection")

    return list(set(findings))


def detect_pii(text):
    """Detect potentially sensitive information in generated output."""

    findings = []

    for name, pattern in PII_PATTERNS.items():
        if re.search(pattern, text):
            findings.append(name)

    return findings


def detect_risk_signals(ticket):
    """
    Detect explicit high-risk indicators independently
    of the ML intent and urgency predictions.
    """

    text = " ".join([
        str(ticket.get("subject") or ""),
        str(ticket.get("body") or ""),
    ])

    findings = []

    for signal, patterns in RISK_SIGNAL_PATTERNS.items():
        matched = any(
            re.search(pattern, text, re.IGNORECASE)
            for pattern in patterns
        )

        if matched:
            findings.append(signal)

    return findings


_INTRO = "based on the available cloudserve documentation"


def _flat(text):
    text = re.sub(r"[*_`#>]", "", str(text))
    return re.sub(r"\s+", " ", text).strip().lower()


def detect_commitments(text):
    """Outbound tone/scope guardrail: refunds, credits and delivery promises
    are not the system's to make."""
    return [p for p in COMMITMENT_PATTERNS if re.search(p, str(text or ""), re.IGNORECASE)]


def unsupported_sentences(answer, sources):
    """Runtime grounding check. Every line of the answer body must occur
    verbatim (ignoring markdown and list numbering) in a retrieved passage."""
    if not answer:
        return []
    corpus = _flat(" ".join(str(s.get("text") or "") for s in sources))
    body = str(answer).split("Sources:")[0]
    missing = []
    for line in body.splitlines():
        line = re.sub(r"\s*\[[A-Za-z0-9_-]+\]", "", line)
        line = re.sub(r"^\s*\d+[.)]\s*", "", line.strip())
        flat = _flat(line)
        if not flat or flat.startswith(_INTRO):
            continue
        # section heading lines are short bold titles taken from the passage metadata
        if line.startswith("**") and line.endswith("**"):
            continue
        if flat not in corpus:
            missing.append(line[:120])
    return missing


def validate_response(response, sources, customer_text):
    """
    Validate generated output.

    Checks:
    - Prompt injection in customer input
    - PII in generated output
    - Citation IDs
    - Missing or invalid citations

    This is a basic runtime validation layer.
    It does not prove semantic entailment.
    """

    checks = {
        "prompt_injection": detect_injection(customer_text),
        "pii": detect_pii(response),
        "commitments": detect_commitments(response),
        "unsupported_claims": unsupported_sentences(response, sources),
        "valid_citations": [],
        "invalid_citations": [],
        "unsupported_response": False,
    }

    valid_ids = {
        s["doc_id"] for s in sources
    }

    citations = re.findall(
        r"\[([A-Za-z0-9_-]+)\]",
        response,
    )

    invalid = [
        citation
        for citation in citations
        if citation not in valid_ids
    ]

    checks["valid_citations"] = [
        citation
        for citation in citations
        if citation in valid_ids
    ]

    checks["invalid_citations"] = invalid

    if not citations or invalid:
        checks["unsupported_response"] = True

    blocked = bool(
        checks["prompt_injection"]
        or checks["pii"]
        or checks["commitments"]
        or checks["unsupported_claims"]
        or checks["unsupported_response"]
    )

    return {
        "passed": not blocked,
        "blocked": blocked,
        "checks": checks,
    }


def update_decision_reason(decision, new_reason):
    """Append a reason without duplicating it."""

    if new_reason not in decision.reasons:
        decision.reasons.append(new_reason)

    decision.reason = " ".join(decision.reasons)


def initialize_escalation(decision, reason):
    """Force human escalation and retain an audit explanation."""

    decision.action = "escalate"
    update_decision_reason(decision, reason)


class DecisionEngine:

    def __init__(self):

        self.classifier = ClassificationEngine()
        self.policy = load_policy()
        self.run_id = "adhoc"

        self.retriever = KnowledgeRetriever(
            min_score=RETRIEVAL_THRESHOLD
        )

        initialize_database()

    def classify(self, ticket):
        """Run intent and urgency classification."""

        return self.classifier.predict(ticket).to_dict()

    def retrieve(self, ticket):
        """Retrieve relevant knowledge passages."""

        return [
            result.to_dict()
            for result in self.retriever.retrieve_ticket(
                ticket,
                top_k=10,
            )
        ]

    def route(self, ticket, classification, sources):
        """
        Apply deterministic routing policy.

        High-risk signals are checked independently of ML predictions.
        """

        # Defence in depth: routing must never see the answer key.
        ticket = strip_ground_truth(ticket)

        reasons = []

        intent = classification["intent"]
        urgency = classification["urgency"]

        # 1. Intents that development data shows are (almost) always
        #    escalated, or escalated more often than the cost ratio allows.
        always = set(self.policy["always_escalate_intents"])
        risky = set(self.policy["prior_risk_escalate_intents"])

        if intent in always:
            reasons.append(
                f"Intent '{intent}' is escalated by policy "
                "(sensitive, non-documented or unclear request)."
            )
        elif intent in risky:
            reasons.append(
                f"Intent '{intent}' is escalated by policy: in development "
                "data too many such tickets could not be answered from "
                "documentation alone."
            )

        # 2. Independent high-risk signal detection (regex, no ML).
        risk_signals = detect_risk_signals(ticket)

        for signal in risk_signals:
            reasons.append(
                f"Independent risk detection: {signal}. "
                "Human review is mandatory."
            )

        # 3. Calibrated intent confidence.
        threshold = float(self.policy["intent_confidence_threshold"])

        conf = classification.get("intent_confidence")
        if not isinstance(conf, (int, float)) or conf != conf:
            reasons.append(
                "Intent confidence is missing; a missing score is treated "
                "as below the routing threshold."
            )
        elif conf < threshold:
            reasons.append(
                "Calibrated intent confidence "
                f"{classification['intent_confidence']:.2f} is below the "
                f"routing threshold {threshold:.2f}."
            )

        # 4. Urgency is reported but not used to route: in development data
        #    it does not determine the route and the urgency model is weak.
        if self.policy.get("urgency_used_for_routing") and urgency == "high":
            reasons.append("High urgency requires human review.")

        # 5. Knowledge retrieval.
        if not sources:
            reasons.append(
                "No sufficiently relevant knowledge passage "
                "was retrieved."
            )

        if reasons:
            action = "escalate"
            reason = " ".join(reasons)
        else:
            action = "auto_respond"
            reason = (
                "Classification confidence and retrieval "
                "requirements passed; no mandatory escalation "
                "condition was detected."
            )

        return Decision(
            ticket_id=str(
                ticket.get("ticket_id", "unknown")
            ),
            action=action,
            reason=reason,
            reasons=reasons,
            intent=intent,
            urgency=urgency,
            intent_confidence=classification["intent_confidence"],
            urgency_confidence=classification.get("urgency_confidence", 0.0),
        )

    
    
    def generate(self, ticket, sources, intent=None):
        """
        Generate an extractive, source-grounded response.

        Prefer actionable resolution passages from the document
        most relevant to the ticket.

        If no relevant actionable evidence exists, request
        human review instead of inventing an answer.
        """

        if not sources:
            return {
                "status": "escalation_required",
                "answer": None,
                "citations": [],
            }

        # Only answer from documents that development data links to the
        # predicted intent (policy "intent_doc_map"). A billing article for a
        # sign-in problem is a mismatch; escalate rather than send it.
        allowed = (self.policy.get("intent_doc_map") or {}).get(intent)
        if intent is not None and allowed:
            sources = [s for s in sources if s.get("doc_id") in set(allowed)]
            if not sources:
                return {
                    "status": "escalation_required",
                    "answer": None,
                    "citations": [],
                }

        best_source = max(
            sources,
            key=lambda source: float(source.get("score") or 0),
        )

        best_similarity = float(best_source.get("score") or 0)
        primary_doc_id = best_source.get("doc_id")

        # Allow resolution passages to score lower than symptom
        # passages, while retaining a minimum relevance floor.
        minimum_relevance = max(
            RETRIEVAL_THRESHOLD,
            best_similarity * 0.15,
        )

        actionable_sections = {
            "resolution": 1,
            "recommended steps": 2,
            "steps": 3,
            "workaround": 4,
            "recovery": 5,
            "troubleshooting": 6,
        }

        actionable_verbs = (
            r"\b(pin|compare|clear|check|verify|confirm|"
            r"configure|restart|update|install|remove|replace|"
            r"inspect|review|retry|contact|restore|enable|disable)\b"
        )

        candidates = []

        for source in sources:

            text = str(source.get("text") or "").strip()
            section = str(source.get("section") or "").strip().lower()
            similarity = float(source.get("score") or 0)

            if not text:
                continue

            if similarity < minimum_relevance:
                continue

            # Avoid using unrelated documents to answer the ticket.
            if source.get("doc_id") != primary_doc_id:
                continue

            # Exclude metadata-only passages.
            if re.fullmatch(
                r"\s*\*\*?applies to:?\*\*?\s*[^.\n]+\s*$",
                text,
                re.IGNORECASE,
            ):
                continue

            section_priority = actionable_sections.get(section)

            if section_priority is None:
                continue

            has_action = bool(
                re.search(actionable_verbs, text, re.IGNORECASE)
                or re.search(r"(?m)^\s*\d+[.)]\s+", text)
            )

            if not has_action:
                continue

            candidates.append({
                "source": source,
                "section_priority": section_priority,
                "score": similarity,
            })

        if not candidates:
            return {
                "status": "escalation_required",
                "answer": None,
                "citations": [],
            }

        candidates.sort(
            key=lambda item: (
                item["section_priority"],
                -item["score"],
            )
        )

        selected = candidates[:2]

        answer_parts = [
            "Based on the available CloudServe documentation, "
            "the following documented steps may help:"
        ]

        citations = []

        for item in selected:

            source = item["source"]
            doc_id = source["doc_id"]

            answer_parts.append(
                f"\n\n**{source['section']}**\n\n"
                f"{source['text']}"
            )

            if doc_id not in citations:
                citations.append(doc_id)

        citation_text = " ".join(
            f"[{doc_id}]" for doc_id in citations
        )

        answer_parts.append(
            f"\n\nSources: {citation_text}"
        )

        answer = "".join(answer_parts)

        return {
            "status": "draft_generated",
            "answer": answer,
            "citations": citations,
        }



    def audit(
        self,
        ticket,
        decision,
        sources,
        validation,
        response,
        classification=None,
    ):
        """Persist decision, sources, validation and draft."""

        with db_connection() as conn:

            conn.execute("""
                INSERT INTO decisions (
                    run_id,
                    timestamp,
                    ticket_id,
                    channel,
                    input_sha256,
                    action,
                    reason,
                    intent,
                    urgency,
                    intent_confidence,
                    urgency_confidence,
                    retrieved_sources,
                    guardrail_result,
                    response,
                    alternatives,
                    threshold_applied,
                    policy_version,
                    system_version
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                self.run_id,
                datetime.now(timezone.utc).isoformat(),
                decision.ticket_id,
                str(ticket.get("channel") or ""),
                hashlib.sha256(
                    " ".join([
                        str(ticket.get("subject") or ""),
                        str(ticket.get("body") or ""),
                    ]).encode("utf-8")
                ).hexdigest(),
                decision.action,
                decision.reason,
                decision.intent,
                decision.urgency,
                decision.intent_confidence,
                decision.urgency_confidence,
                json.dumps([
                    s["doc_id"] for s in sources
                ]),
                json.dumps(validation),
                response,
                json.dumps({
                    "intent": (classification or {}).get("intent_alternatives"),
                    "urgency": (classification or {}).get("urgency_alternatives"),
                }, default=str),
                float(self.policy["intent_confidence_threshold"]),
                str(self.policy.get("derived_from") or self.policy.get("_source") or "defaults"),
                SYSTEM_VERSION,
            ))


def process_ticket(engine, ticket):
    """Run one ticket through the pipeline and record monitoring metrics."""
    started = time.perf_counter()
    result = _process_ticket(engine, ticket)
    try:
        from src import monitoring
        result.setdefault("decision", {}).setdefault("channel", ticket.get("channel"))
        monitoring.record_result(result, time.perf_counter() - started)
    except Exception:  # monitoring must never break a decision
        pass
    return result


def _process_ticket(engine, ticket):
    """
    Execute the complete ticket workflow.

    Escalated tickets retain their draft response and source evidence
    for human review. Only approved responses are released.
    """

    classification = engine.classify(ticket)

    sources = engine.retrieve(ticket)

    decision = engine.route(
        ticket,
        classification,
        sources,
    )

    generated = engine.generate(
        ticket,
        sources,
        intent=classification.get("intent"),
    )

    if generated["answer"] is None:
        initialize_escalation(
            decision,
            "No sufficiently relevant actionable guidance was found; human review is required.",
        )

    customer_text = " ".join([
        str(ticket.get("subject") or ""),
        str(ticket.get("body") or ""),
    ])

    # Keep draft available even when the ticket is escalated.
    draft_response = generated["answer"] or ""

    validation = validate_response(
        draft_response,
        sources,
        customer_text,
    )

    # Prompt injection must prevent automatic release.
    if validation["checks"]["prompt_injection"]:
        initialize_escalation(
            decision,
            "Potential prompt injection detected in customer input.",
        )

    # Any failed runtime validation blocks automatic release.
    if not validation["passed"]:

        checks = validation["checks"]

        if checks["pii"]:
            initialize_escalation(
                decision,
                "Generated response contains potentially sensitive information.",
            )

        if checks["invalid_citations"]:
            initialize_escalation(
                decision,
                "Generated response contains invalid source citations.",
            )

        if checks.get("commitments"):
            initialize_escalation(
                decision,
                "Generated response contains a commitment (refund, credit or timeline) the system may not make.",
            )

        if checks.get("unsupported_claims"):
            initialize_escalation(
                decision,
                "Generated response contains a statement not found in the retrieved passages.",
            )

        if checks["unsupported_response"]:
            initialize_escalation(
                decision,
                "Generated response failed citation or grounding checks.",
            )

    # A draft can be retained for a human agent.
    if decision.action == "escalate":
        output_status = "escalated"
        released_response = None

    else:
        output_status = "auto_responded"
        released_response = draft_response

    # Persist the final decision and validation outcome.
    engine.audit(
        ticket,
        decision,
        sources,
        validation,
        draft_response,
        classification=classification,
    )

    return {
        "ticket_id": decision.ticket_id,
        "status": output_status,
        "decision": decision.to_dict(),
        "classification": classification,
        "sources": sources,
        "draft_response": draft_response or None,
        "response": released_response,
        "validation": validation,
    }


if __name__ == "__main__":

    engine = DecisionEngine()

    sample = {
        "ticket_id": "DEMO-001",
        "channel": "email",
        "subject": "Deployment dependency resolution failure",
        "body": (
            "Our builds are failing during dependency "
            "resolution after a recent update."
        ),
        "labels": {},
    }

    result = process_ticket(engine, sample)

    print(json.dumps(result, indent=2))
