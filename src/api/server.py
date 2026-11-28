"""Minimal JSON API over the decision engine.

Endpoints
  GET  /health                       liveness + engine readiness
  GET  /metrics                      Prometheus text format
  POST /tickets                      body: ticket JSON (channel inside body)
  POST /tickets/<channel>            channel in email|chat|docs_comment|forum
  GET  /decisions/<ticket_id>        latest audit-log row for a ticket

Access control: set CLOUDSERVE_API_TOKEN (or pass token=) and every endpoint
except /health requires "Authorization: Bearer <token>". The server refuses to
start on a non-loopback host without a token. There is no TLS here; put it
behind a TLS-terminating proxy before any network exposure. /decisions returns
audit metadata only (no reply text, no retrieved passages).

Every response is JSON. Malformed input returns 400, never a stack trace.
Escalations include the draft reply, retrieved sources and the plain-language
reason so a human agent can pick the ticket up. Ground-truth fields
(labels, history) are stripped before the engine sees the ticket.
"""
from __future__ import annotations

import hmac
import json
import os
import sqlite3
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src import decision as _decision
from src.decision import DecisionEngine, process_ticket, strip_ground_truth
from src.ingestion import normalize_ticket

CHANNELS = {"email", "chat", "docs_comment", "forum"}
MAX_BODY_BYTES = 1_000_000

LOOPBACK = {"127.0.0.1", "::1", "localhost"}
# Audit columns safe to return over the API. Reply text and passages stay in the DB.
DECISION_FIELDS = ("run_id", "timestamp", "ticket_id", "channel", "action", "reason", "intent", "urgency",
                   "intent_confidence", "urgency_confidence", "guardrail_result", "threshold_applied",
                   "policy_version", "system_version")

_lock = threading.Lock()  # sqlite + sklearn objects are shared across requests


def handle_ticket(engine, raw, channel=None):
    """Process one ticket dict and return (http_status, payload)."""
    if not isinstance(raw, dict):
        return 400, {"error": "ticket must be a JSON object"}
    raw = dict(raw)
    if channel:
        raw["channel"] = channel
    norm = normalize_ticket(raw).to_dict()
    ticket = strip_ground_truth({**raw, **{k: v for k, v in norm.items() if v not in (None, "")}})
    with _lock:
        result = process_ticket(engine, ticket)
    payload = {
        "ticket_id": result["ticket_id"],
        "status": result["status"],
        "intent": result["decision"]["intent"],
        "urgency": result["decision"]["urgency"],
        "confidence": result["decision"]["intent_confidence"],
        "reason": result["decision"]["reason"],
        "citations": [s["doc_id"] for s in result["sources"]],
        "validation": result["validation"],
    }
    if result["status"] == "auto_responded":
        payload["response"] = result["response"]
    else:
        payload["escalation"] = {
            "draft_summary": result["draft_response"],
            "sources": result["sources"],
            "reason": result["decision"]["reason"],
        }
    return 200, payload


def make_handler(engine, token=None):
    class Handler(BaseHTTPRequestHandler):
        def _authorized(self):
            if not token:
                return True
            given = self.headers.get("Authorization", "")
            return given.startswith("Bearer ") and hmac.compare_digest(given[7:].encode(), token.encode())

        def _deny(self):
            body = b'{"error": "authentication required"}'
            self.send_response(401)
            self.send_header("WWW-Authenticate", "Bearer")
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _send(self, code, obj):
            body = json.dumps(obj, default=str).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):  # keep stdout quiet
            pass

        def do_GET(self):
            path = self.path.split("?")[0].rstrip("/")
            if path != "/health" and not self._authorized():
                return self._deny()
            if path == "/metrics":
                from src import monitoring
                body = monitoring.render().encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; version=0.0.4")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            if path == "/health":
                return self._send(200, {"status": "ok", "run_id": engine.run_id})
            if path.startswith("/decisions/"):
                tid = path.split("/", 2)[2]
                try:
                    with sqlite3.connect(_decision.DB_PATH) as conn:
                        conn.row_factory = sqlite3.Row
                        row = conn.execute(
                            "SELECT * FROM decisions WHERE ticket_id=? ORDER BY rowid DESC LIMIT 1",
                            (tid,)).fetchone()
                except sqlite3.Error as exc:
                    return self._send(503, {"error": f"audit log unavailable: {exc}"})
                if row is None:
                    return self._send(404, {"error": "no decision for that ticket"})
                return self._send(200, {k: row[k] for k in DECISION_FIELDS if k in row.keys()})
            self._send(404, {"error": "not found"})

        def do_POST(self):
            path = self.path.split("?")[0].rstrip("/")
            if not self._authorized():
                return self._deny()
            parts = [p for p in path.split("/") if p]
            if not parts or parts[0] != "tickets" or len(parts) > 2:
                return self._send(404, {"error": "not found"})
            channel = parts[1] if len(parts) == 2 else None
            if channel and channel not in CHANNELS:
                return self._send(400, {"error": f"unknown channel; use one of {sorted(CHANNELS)}"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                return self._send(400, {"error": "bad Content-Length"})
            if length <= 0 or length > MAX_BODY_BYTES:
                return self._send(400, {"error": "body missing or too large"})
            try:
                raw = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return self._send(400, {"error": "body is not valid JSON"})
            try:
                code, payload = handle_ticket(engine, raw, channel)
            except Exception as exc:  # fail closed: escalate, never crash
                return self._send(200, {
                    "status": "escalated",
                    "reason": f"Processing error; routed to a human ({type(exc).__name__}).",
                })
            self._send(code, payload)

    return Handler


def create_server(host="127.0.0.1", port=8000, engine=None, token=None):
    token = token if token is not None else os.environ.get("CLOUDSERVE_API_TOKEN") or None
    if host not in LOOPBACK and not token:
        raise ValueError("refusing to listen on a non-loopback address without CLOUDSERVE_API_TOKEN")
    engine = engine or DecisionEngine()
    return ThreadingHTTPServer((host, port), make_handler(engine, token))


def main():
    host = os.environ.get("CLOUDSERVE_HOST", "127.0.0.1")
    port = int(os.environ.get("CLOUDSERVE_PORT", "8000"))
    try:
        srv = create_server(host, port)
    except ValueError as exc:
        raise SystemExit(f"error: {exc}")
    print(f"CloudServe API listening on http://{host}:{port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
