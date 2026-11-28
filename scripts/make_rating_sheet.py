"""Draw a seeded random sample of released replies for human review.

Writes one CSV per rater with blank score columns. The two raters must score
independently (separate files, no discussion until both are finished).

    python -m scripts.make_rating_sheet --results reports/evaluation/evaluation_results.json \
        --tickets data/validation_tickets.json --n 60 --out evaluation/human_review
"""
import argparse
import csv
import json
import random
from pathlib import Path

FIELDS = ["sample_id", "ticket_id", "customer_message", "system_reply", "cited_passages",
          "hallucination_0_or_1", "citation_supports_claim_0_or_1", "helpfulness_1_to_5", "notes"]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", required=True)
    ap.add_argument("--tickets", required=True)
    ap.add_argument("--n", type=int, default=60)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="evaluation/human_review")
    a = ap.parse_args(argv)

    res = json.load(open(a.results, encoding="utf-8"))["results"]
    tickets = {t.get("ticket_id"): t for t in json.load(open(a.tickets, encoding="utf-8"))}
    pool = [r for r in res if r.get("response_released") and r.get("released_response")]
    random.Random(a.seed).shuffle(pool)
    sample = pool[: a.n]
    if len(sample) < a.n:
        print(f"warning: only {len(sample)} released replies available (wanted {a.n}); "
              "run the harness on the 500 development tickets for a larger pool")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for rater in ("rater_a", "rater_b"):
        with open(out / f"rating_sheet_{rater}.csv", "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, FIELDS)
            w.writeheader()
            for i, r in enumerate(sample, 1):
                t = tickets.get(r["ticket_id"], {})
                w.writerow({
                    "sample_id": i, "ticket_id": r["ticket_id"],
                    "customer_message": f"{t.get('subject', '')}\n{t.get('body', '')}".strip(),
                    "system_reply": r["released_response"],
                    "cited_passages": "\n".join(f"[{s['doc_id']}] {s.get('content', s.get('text', ''))[:600]}"
                                                for s in r.get("retrieved_sources", [])[:3]),
                })
    print(f"wrote {len(sample)} rows to each of 2 sheets in {out}")


if __name__ == "__main__":
    main()
