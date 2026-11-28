"""Send validation tickets to a RUNNING CloudServe API so /metrics and Grafana fill up.

    python -m scripts.send_tickets                 # all 80 tickets once
    python -m scripts.send_tickets --repeat 5      # 400 requests
    python -m scripts.send_tickets --url http://127.0.0.1:8000 --token <token>

Labels in the file are stripped by the API before any decision is made.
"""
import argparse
import json
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--repeat", type=int, default=1)
    ap.add_argument("--pause", type=float, default=0.2, help="seconds between tickets")
    ap.add_argument("--token", default=None)
    a = ap.parse_args()
    tickets = json.load(open(ROOT / "data" / "validation_tickets.json", encoding="utf-8-sig"))
    outcomes, errors = Counter(), 0
    for r in range(a.repeat):
        for t in tickets:
            t = dict(t)
            t["ticket_id"] = f"{t['ticket_id']}-demo{r}"
            headers = {"Content-Type": "application/json"}
            if a.token:
                headers["Authorization"] = f"Bearer {a.token}"
            req = urllib.request.Request(f"{a.url}/tickets/{t.get('channel') or 'email'}", data=json.dumps(t).encode(),
                                         headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    outcomes[json.loads(resp.read()).get("status")] += 1
            except (urllib.error.URLError, OSError) as exc:
                errors += 1
                print("error:", exc)
                if errors >= 3:
                    raise SystemExit("API not reachable; is `python -m src.api` running?")
            time.sleep(a.pause)
    print("sent:", dict(outcomes), "errors:", errors)


if __name__ == "__main__":
    main()
