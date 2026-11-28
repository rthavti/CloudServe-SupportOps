"""Modest concurrent load test against the local API (in-process server).

Sends tickets from validation_tickets.json (labels stripped by the API) with N
concurrent clients and reports throughput, latency percentiles and errors.
This is a single-machine smoke test, not a capacity or availability test.

    python -m scripts.load_test --clients 8 --requests 200
"""
import argparse
import json
import statistics
import threading
import time
import urllib.request
from pathlib import Path

import tempfile

from src import decision as _decision
from src.api.server import create_server

ROOT = Path(__file__).resolve().parents[1]


def run(clients=8, requests=200, port=0):
    _decision.DB_PATH = str(Path(tempfile.mkdtemp()) / "load_audit.db")  # never write load rows into real evidence
    tickets = json.load(open(ROOT / "data" / "validation_tickets.json", encoding="utf-8-sig"))
    srv = create_server(port=port)
    p = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    lat, errors, lock = [], [], threading.Lock()
    counter = iter(range(requests))

    def worker():
        while True:
            with lock:
                i = next(counter, None)
            if i is None:
                return
            t = dict(tickets[i % len(tickets)])
            t["ticket_id"] = f"LOAD-{i}"
            ch = t.get("channel") or "email"
            req = urllib.request.Request(f"http://127.0.0.1:{p}/tickets/{ch}", data=json.dumps(t).encode(),
                                         headers={"Content-Type": "application/json"}, method="POST")
            s = time.perf_counter()
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    ok = r.status == 200 and json.loads(r.read()).get("status") in {"auto_responded", "escalated"}
                if not ok:
                    errors.append(i)
            except Exception as exc:
                errors.append(f"{i}:{type(exc).__name__}")
            with lock:
                lat.append((time.perf_counter() - s) * 1000)

    start = time.perf_counter()
    threads = [threading.Thread(target=worker) for _ in range(clients)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    wall = time.perf_counter() - start
    srv.shutdown(); srv.server_close()
    lat.sort()
    q = lambda f: round(lat[min(len(lat) - 1, int(f * len(lat)))], 1)
    return {"clients": clients, "requests": requests, "completed": len(lat), "errors": len(errors),
            "wall_seconds": round(wall, 2), "requests_per_second": round(len(lat) / wall, 1),
            "latency_ms": {"median": q(0.5), "p95": q(0.95), "max": round(lat[-1], 1),
                           "mean": round(statistics.mean(lat), 1)},
            "note": "Local single-machine smoke test; requests are serialised by an engine lock, so throughput "
                    "does not scale with clients. Not an availability or capacity test."}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--clients", type=int, default=8)
    ap.add_argument("--requests", type=int, default=200)
    a = ap.parse_args()
    out = run(a.clients, a.requests)
    (ROOT / "reports" / "load_test.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
