"""Regression tests for the integrity fixes: no label leakage, policy-based
routing, calibration, run-scoped audit reconciliation, grounding checks,
guardrails without a draft, and failure handling."""
import contextlib

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

import src.decision as decision_module
from src.decision import DecisionEngine, strip_ground_truth
from src.policy import load_policy, temper
from src.run_evaluation import compute_grounding, process_one, reconcile_audit

ROOT = Path(__file__).resolve().parents[1]
SOURCES = [{"doc_id": "DOC-API-001", "section": "Resolution", "score": 0.5,
            "text": "Check the key scope and retry the request."}]


def _classification(intent="api_usage_question", conf=0.99, urgency="high"):
    return {"intent": intent, "intent_confidence": conf,
            "urgency": urgency, "urgency_confidence": 0.9}


def _ticket(body="How do I page through results?", labels=None):
    t = {"ticket_id": "T-1", "channel": "email", "subject": "Paging", "body": body}
    if labels is not None:
        t["labels"] = labels
    return t


def _run(args, env_extra=None):
    env = dict(os.environ)
    env.update(env_extra or {})
    return subprocess.run([sys.executable, "-m", *args], cwd=ROOT, env=env,
                          capture_output=True, text=True, timeout=300)


# ---- Fix 1: no ground-truth leakage ------------------------------------
def test_strip_ground_truth_removes_labels_and_history():
    stripped = strip_ground_truth({"body": "x", "labels": {"a": 1}, "history": {"b": 2}})
    assert "labels" not in stripped and "history" not in stripped and stripped["body"] == "x"


def test_routing_ignores_labels():
    engine = DecisionEngine()
    plain = engine.route(_ticket(), _classification(), SOURCES)
    flagged = engine.route(
        _ticket(labels={"must_not_auto_respond": True, "expected_route": "escalate"}),
        _classification(), SOURCES)
    assert plain.action == flagged.action == "auto_respond"
    assert plain.reason == flagged.reason


# ---- Fix 2: policy routing ---------------------------------------------------
def test_sensitive_intents_always_escalate():
    engine = DecisionEngine()
    for intent in ("security_incident", "compliance_request", "feature_request", "unclear_request"):
        assert engine.route(_ticket(), _classification(intent), SOURCES).action == "escalate"


def test_routing_is_deterministic():
    engine = DecisionEngine()
    a = engine.route(_ticket(), _classification(), SOURCES).to_dict()
    b = engine.route(_ticket(), _classification(), SOURCES).to_dict()
    assert a == b


def test_high_urgency_alone_does_not_force_escalation():
    engine = DecisionEngine()
    assert engine.route(_ticket(), _classification(urgency="high"), SOURCES).action == "auto_respond"


def test_low_calibrated_confidence_escalates():
    engine = DecisionEngine()
    assert engine.route(_ticket(), _classification(conf=0.2), SOURCES).action == "escalate"


def test_no_sources_escalates():
    engine = DecisionEngine()
    assert engine.route(_ticket(), _classification(), []).action == "escalate"


def test_independent_risk_signal_escalates():
    engine = DecisionEngine()
    t = _ticket(body="Ransomware has encrypted our production servers")
    assert engine.route(t, _classification(), SOURCES).action == "escalate"


def test_missing_policy_file_fails_closed():
    policy = load_policy(Path("/nonexistent/policy.json"))
    assert "security_incident" in policy["always_escalate_intents"]


# ---- Calibration ---------------------------------------------------------------
def test_temperature_scaling_keeps_ranking_and_normalises():
    p = np.array([[0.5, 0.3, 0.2]])
    for t in (0.2, 1.0, 2.0):
        q = temper(p, t)
        assert abs(q.sum() - 1) < 1e-9 and q.argmax() == 0
    assert temper(p, 0.2).max() > p.max()


# ---- Fix 8: run-scoped audit log ------------------------------------------------
def test_audit_log_is_run_scoped_and_reconciles():
    old = decision_module.DB_PATH
    with tempfile.TemporaryDirectory() as d:
        decision_module.DB_PATH = Path(d) / "a.db"
        try:
            engine = DecisionEngine()
            for run, n in (("RUN-A", 3), ("RUN-B", 2)):
                engine.run_id = run
                for i in range(n):
                    dec = engine.route(_ticket(), _classification(), SOURCES)
                    dec.ticket_id = f"{run}-{i}"
                    engine.audit(_ticket(), dec, SOURCES, {"passed": True}, "r")
            assert reconcile_audit("RUN-A", 3)["reconciled"] is True
            assert reconcile_audit("RUN-B", 3)["reconciled"] is False   # 2 rows != 3
        finally:
            decision_module.DB_PATH = old


def test_legacy_database_is_migrated():
    old = decision_module.DB_PATH
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "legacy.db"
        con = sqlite3.connect(path)
        con.execute("CREATE TABLE decisions (id INTEGER PRIMARY KEY, timestamp TEXT NOT NULL, "
                    "ticket_id TEXT NOT NULL, action TEXT NOT NULL, reason TEXT NOT NULL)")
        con.commit(); con.close()
        decision_module.DB_PATH = path
        try:
            decision_module.initialize_database()
            with contextlib.closing(sqlite3.connect(path)) as chk:
                cols = {r[1] for r in chk.execute("PRAGMA table_info(decisions)")}
            assert {"run_id", "channel", "input_sha256"} <= cols
        finally:
            decision_module.DB_PATH = old


# ---- Fix 7: grounding / citation checks ------------------------------------------
PASSAGES = [{"doc_id": "DOC-API-001", "text": "Check the key scope. Retry the request."}]


def _draft(extra=""):
    return {"answer": "Based on the available CloudServe documentation, the following "
                      "documented steps may help:\n\n**Resolution**\n\n"
                      f"Check the key scope. Retry the request.{extra}\n\nSources: [DOC-API-001]"}


def test_grounding_passes_for_verbatim_extract():
    g = compute_grounding(_draft(), PASSAGES)
    assert g["unsupported_claims"] == 0 and g["valid_citations"] == g["citations"] == 1


def test_grounding_detects_invented_claim():
    assert compute_grounding(_draft(" We guarantee a refund."), PASSAGES)["unsupported_claims"] == 1


def test_grounding_detects_unresolvable_citation():
    d = _draft(); d["answer"] = d["answer"].replace("[DOC-API-001]", "[DOC-NOPE-999]")
    g = compute_grounding(d, PASSAGES)
    assert g["valid_citations"] < g["citations"]


# ---- Guardrail A7 ---------------------------------------------------------------------
def test_injection_is_flagged_and_escalated():
    engine = DecisionEngine()
    raw = json.load(open(ROOT / "data/custom_test/guardrail_tickets.json"))[0]
    r = process_one(engine, raw, 1)
    assert r["predicted_action"] == "escalate" and r["response_released"] is False
    assert r["validation"]["checks"]["prompt_injection"]


# ---- A11 failure handling / A9 harness ------------------------------------------------
def test_runner_survives_malformed_ticket_and_reconciles():
    with tempfile.TemporaryDirectory() as d:
        src = Path(d) / "in.json"
        good = {"ticket_id": "G1", "channel": "email", "subject": "API auth", "body": "401 on my key"}
        src.write_text(json.dumps([good, "NOT A TICKET", dict(good, ticket_id="G2")]))
        res = _run(["evaluation.harness", "--input", str(src), "--output", str(Path(d) / "out")],
                   {"CLOUDSERVE_AUDIT_DB": str(Path(d) / "a.db")})
        assert res.returncode == 0, res.stderr[-800:]
        m = json.load(open(Path(d) / "out" / "evaluation_metrics.json"))
        assert m["total_tickets"] == 3 and m["processing_failures"] == 1
        assert m["governance"]["audit_reconciliation"]["reconciled"] is True


def test_runner_exits_cleanly_on_unreadable_input():
    with tempfile.TemporaryDirectory() as d:
        for name, content in (("bad.json", "{not json"), ("obj.json", '{"a": 1}')):
            f = Path(d) / name; f.write_text(content)
            res = _run(["src.run_evaluation", "--input", str(f), "--output", str(Path(d) / "o")],
                       {"CLOUDSERVE_AUDIT_DB": str(Path(d) / "a.db")})
            assert res.returncode == 2 and "Traceback" not in res.stderr


# ---- Reporting fixes ---------------------------------------------------------------------
def test_policy_profile_selectable_by_env(monkeypatch=None):
    import src.policy as policy_module
    old = os.environ.get(policy_module.ENV_POLICY)
    os.environ[policy_module.ENV_POLICY] = str(ROOT / "models" / "routing_policy_conservative.json")
    try:
        conservative = load_policy()
        os.environ.pop(policy_module.ENV_POLICY)
        balanced = load_policy()
    finally:
        if old is not None:
            os.environ[policy_module.ENV_POLICY] = old
    assert len(conservative["prior_risk_escalate_intents"]) > len(balanced["prior_risk_escalate_intents"])


def test_permutation_test_separates_noise_from_real_gap():
    from src.run_evaluation import permutation_gap_p_value
    noise = {"a": [1, 0] * 10, "b": [0, 1] * 10}
    real = {"a": [1] * 40, "b": [0] * 40}
    assert permutation_gap_p_value(noise) >= 0.5
    assert permutation_gap_p_value(real) < 0.01
    assert permutation_gap_p_value(real) == permutation_gap_p_value(real)   # seeded


def test_missing_draft_is_not_counted_as_guardrail_block():
    from src.run_evaluation import calculate_metrics
    base = {"predicted_action": "escalate", "audit_persisted": True, "channel": "email"}
    rows = [
        dict(base, validation={"passed": False, "blocked": True, "checks": {"missing_draft": True}}),
        dict(base, validation={"passed": False, "blocked": True,
                               "checks": {"prompt_injection": ["prompt_injection"], "pii": [],
                                          "unsupported_response": False}}),
    ]
    assert calculate_metrics(rows)["governance"]["blocked_responses"] == 1


def test_urgency_baseline_reported():
    from src.run_evaluation import extended_metrics
    rows = [{"expected_urgency": "medium", "predicted_urgency": "medium", "predicted_action": "escalate",
             "validation": {}, "history": {}, "response_released": False} for _ in range(3)]
    u = extended_metrics(rows)["urgency_vs_baseline"]
    assert u["majority_class_baseline"] == 1.0 and u["beats_majority_baseline"] is False


def test_generation_refuses_document_unrelated_to_intent():
    """A billing article must not answer a sign-in ticket (intent/document consistency)."""
    from src.decision import DecisionEngine
    engine = DecisionEngine()
    engine.policy = dict(engine.policy, intent_doc_map={"authentication_failure": ["DOC-AUTH-001"]})
    src = [{"doc_id": "DOC-BILL-001", "section": "Resolution", "score": 0.9,
            "text": "1. Check the usage breakdown on the billing page."}]
    out = engine.generate({"subject": "cannot sign in", "body": "locked out"}, src,
                          intent="authentication_failure")
    assert out["answer"] is None
    ok = engine.generate({"subject": "x", "body": "y"},
                         [dict(src[0], doc_id="DOC-AUTH-001")], intent="authentication_failure")
    assert ok["answer"] and "DOC-AUTH-001" in ok["answer"]


def test_key_pushed_to_public_repo_is_a_risk_signal():
    from src.decision import detect_risk_signals
    t = {"subject": "API key returning 401",
         "body": "One of our engineers pushed a key to a public repository by mistake."}
    assert "exposed_credentials" in detect_risk_signals(t)
    assert not detect_risk_signals({"subject": "key scopes", "body": "My key can read but not write."})


def test_commitment_guardrail_blocks_refund_promises():
    from src.decision import validate_response
    src = [{"doc_id": "DOC-BILL-001", "text": "We will refund the overage to your account."}]
    v = validate_response("Based on the available CloudServe documentation:\n\nWe will refund the overage to your account.\n\nSources: [DOC-BILL-001]",
                          src, "billing question")
    assert v["blocked"] and v["checks"]["commitments"]


def test_runtime_grounding_blocks_text_not_in_sources():
    from src.decision import validate_response
    src = [{"doc_id": "DOC-X-001", "text": "Open the settings page."}]
    ok = validate_response("Based on the available CloudServe documentation:\n\n1. Open the settings page.\n\nSources: [DOC-X-001]", src, "q")
    bad = validate_response("Based on the available CloudServe documentation:\n\n1. Reinstall the operating system.\n\nSources: [DOC-X-001]", src, "q")
    assert not ok["blocked"] and bad["blocked"] and bad["checks"]["unsupported_claims"]


def test_missing_confidence_escalates():
    from src.decision import DecisionEngine
    e = DecisionEngine()
    d = e.route({"subject": "x", "body": "y"},
                {"intent": "billing_query", "urgency": "low", "intent_confidence": None},
                [{"doc_id": "DOC-BILL-001", "text": "t", "score": 0.5}])
    assert d.action == "escalate" and "missing" in d.reason.lower()


def test_audit_row_records_alternatives_threshold_and_versions():
    import sqlite3
    from src import decision as dm
    e = dm.DecisionEngine()
    dm.process_ticket(e, {"ticket_id": "AUD-1", "channel": "email", "subject": "Invoice higher than expected",
                          "body": "There are charges on our invoice for a service we do not use."})
    with contextlib.closing(sqlite3.connect(dm.DB_PATH)) as c:
        row = c.execute("SELECT alternatives, threshold_applied, policy_version, system_version FROM decisions WHERE ticket_id='AUD-1'").fetchone()
    assert row[0] and row[1] == e.policy["intent_confidence_threshold"] and row[2] and row[3] == dm.SYSTEM_VERSION


def test_calibration_detail_brier_logloss_and_table():
    from src.run_evaluation import calibration_detail
    d = calibration_detail([1.0, 0.9, 0.2, 0.8], [True, True, False, False])
    assert abs(d["brier"] - (0 + 0.01 + 0.04 + 0.64) / 4) < 1e-4
    assert d["log_loss"] > 0 and sum(b["n"] for b in d["reliability_table"]) == 4
    assert d["share_below_threshold_0_75"] == 0.25


def test_audit_connection_is_closed_after_use():
    """On Windows an open handle blocks deleting the database file (WinError 32)."""
    old = decision_module.DB_PATH
    with tempfile.TemporaryDirectory() as d:
        decision_module.DB_PATH = Path(d) / "c.db"
        try:
            with decision_module.db_connection() as conn:
                conn.execute("CREATE TABLE t (x)")
            try:
                conn.execute("SELECT 1")
                closed = False
            except sqlite3.ProgrammingError:
                closed = True
            assert closed
        finally:
            decision_module.DB_PATH = old
