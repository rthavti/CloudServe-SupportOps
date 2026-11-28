"""Prometheus-format metrics without an extra dependency.

Counters and histograms live in process memory and are rendered in the
Prometheus text exposition format by `render()`. The API serves them at
GET /metrics; `python -m src.monitoring` serves only metrics (default port
8001, as in the setup guide's prometheus.yml).
"""
from __future__ import annotations

import threading
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

_lock = threading.Lock()
_counters = defaultdict(float)       # (name, labels tuple) -> value
_hist = {}                           # name -> {"buckets": [...], "counts": {labels: [..]}, "sum": {...}, "n": {...}}

LATENCY_BUCKETS = [0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 3.0, 10.0]
CONF_BUCKETS = [0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99, 1.0]
HELP = {
    "tickets_processed_total": "Tickets processed, by channel and outcome",
    "guardrail_blocks_total": "Guardrail activations, by guardrail",
    "response_seconds": "End to end ticket processing time",
    "intent_confidence": "Calibrated intent confidence of processed tickets",
}


def inc(name, **labels):
    with _lock:
        _counters[(name, tuple(sorted(labels.items())))] += 1


def observe(name, value, buckets, **labels):
    key = tuple(sorted(labels.items()))
    with _lock:
        h = _hist.setdefault(name, {"buckets": buckets, "counts": {}, "sum": defaultdict(float), "n": defaultdict(int)})
        counts = h["counts"].setdefault(key, [0] * len(buckets))
        for i, b in enumerate(buckets):
            if value <= b:
                counts[i] += 1
        h["sum"][key] += value
        h["n"][key] += 1


def record_result(result, seconds):
    """Update all metrics from one `process_ticket` result."""
    channel = str((result.get("decision") or {}).get("channel") or result.get("channel") or "unknown")
    inc("tickets_processed_total", channel=channel, outcome=result.get("status", "unknown"))
    observe("response_seconds", seconds, LATENCY_BUCKETS)
    conf = (result.get("decision") or {}).get("intent_confidence")
    if isinstance(conf, (int, float)):
        observe("intent_confidence", float(conf), CONF_BUCKETS)
    checks = (result.get("validation") or {}).get("checks") or {}
    for name in ("prompt_injection", "pii", "commitments", "unsupported_claims", "unsupported_response"):
        if checks.get(name):
            inc("guardrail_blocks_total", guardrail=name)


def _fmt(labels):
    return "{" + ",".join(f'{k}="{v}"' for k, v in labels) + "}" if labels else ""


def render():
    out = []
    with _lock:
        by_name = defaultdict(list)
        for (name, labels), v in _counters.items():
            by_name[name].append((labels, v))
        for name, rows in sorted(by_name.items()):
            out += [f"# HELP {name} {HELP.get(name, name)}", f"# TYPE {name} counter"]
            out += [f"{name}{_fmt(l)} {v:g}" for l, v in sorted(rows)]
        for name, h in sorted(_hist.items()):
            out += [f"# HELP {name} {HELP.get(name, name)}", f"# TYPE {name} histogram"]
            for key, counts in h["counts"].items():
                for b, c in zip(h["buckets"], counts):
                    out.append(f'{name}_bucket{_fmt(key + (("le", b),))} {c}')
                out.append(f'{name}_bucket{_fmt(key + (("le", "+Inf"),))} {h["n"][key]}')
                out.append(f"{name}_sum{_fmt(key)} {h['sum'][key]:g}")
                out.append(f"{name}_count{_fmt(key)} {h['n'][key]}")
    return "\n".join(out) + "\n"


def reset():
    with _lock:
        _counters.clear()
        _hist.clear()


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.split("?")[0] != "/metrics":
            self.send_response(404); self.end_headers(); return
        body = render().encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; version=0.0.4")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers(); self.wfile.write(body)

    def log_message(self, *a):
        pass


def main(port=8001):
    srv = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    print(f"metrics on http://127.0.0.1:{port}/metrics")
    srv.serve_forever()


if __name__ == "__main__":
    main()
