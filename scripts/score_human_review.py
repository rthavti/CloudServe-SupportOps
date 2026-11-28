"""Score completed rating sheets from two independent raters.

Reports hallucination rate, citation accuracy, mean helpfulness (a proxy for
satisfaction, not CSAT), raw agreement and Cohen's kappa. Refuses to report
when sheets are incomplete, so a half-filled sheet cannot produce a number.

    python -m scripts.score_human_review --a evaluation/human_review/rating_sheet_rater_a.csv \
        --b evaluation/human_review/rating_sheet_rater_b.csv \
        --rater-a "Name A" --rater-b "Name B" --out evaluation/human_review/human_review_metrics.json
"""
import argparse
import csv
import json
import sys
from datetime import datetime, timezone


def _load(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _col(rows, name, allowed):
    vals = []
    for r in rows:
        v = (r.get(name) or "").strip()
        if v not in allowed:
            raise ValueError(f"{name}: row {r.get('sample_id')} has {v!r}; allowed {sorted(allowed)}")
        vals.append(int(v))
    return vals


def cohen_kappa(x, y):
    n = len(x)
    po = sum(a == b for a, b in zip(x, y)) / n
    cats = set(x) | set(y)
    pe = sum((x.count(c) / n) * (y.count(c) / n) for c in cats)
    return 1.0 if pe == 1 else (po - pe) / (1 - pe)


def score(rows_a, rows_b, rater_a, rater_b, allow_identical=False):
    if len(rows_a) != len(rows_b) or not rows_a:
        raise ValueError("sheets must have the same, non-zero number of rows")
    if [r["ticket_id"] for r in rows_a] != [r["ticket_id"] for r in rows_b]:
        raise ValueError("sheets cover different tickets")
    if rater_a.strip().lower() == rater_b.strip().lower():
        raise ValueError("the two raters must be different people")
    cols = ("hallucination_0_or_1", "citation_supports_claim_0_or_1", "helpfulness_1_to_5")
    if not allow_identical and [[r[c] for c in cols] for r in rows_a] == [[r[c] for c in cols] for r in rows_b]:
        raise ValueError("both sheets have identical ratings on every row; this looks like one sheet copied to "
                         "the other. Independent raters rarely agree on all rows. Re-do the review, or pass "
                         "--allow-identical if you can show the agreement is genuine")
    bin_ok, lik_ok = {"0", "1"}, {"1", "2", "3", "4", "5"}
    ha, hb = _col(rows_a, "hallucination_0_or_1", bin_ok), _col(rows_b, "hallucination_0_or_1", bin_ok)
    ca, cb = _col(rows_a, "citation_supports_claim_0_or_1", bin_ok), _col(rows_b, "citation_supports_claim_0_or_1", bin_ok)
    sa, sb = _col(rows_a, "helpfulness_1_to_5", lik_ok), _col(rows_b, "helpfulness_1_to_5", lik_ok)
    n = len(rows_a)
    # A reply counts as hallucinated / uncited if EITHER rater flags it (conservative).
    halluc = sum(a or b for a, b in zip(ha, hb))
    cite_bad = sum((1 - a) or (1 - b) for a, b in zip(ca, cb))
    return {
        "scored_on_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "raters": [rater_a, rater_b],
        "responses_reviewed": n,
        "hallucination_rate_either_rater": round(halluc / n, 4),
        "hallucination_rate_rater_a": round(sum(ha) / n, 4),
        "hallucination_rate_rater_b": round(sum(hb) / n, 4),
        "hallucination_agreement": round(sum(a == b for a, b in zip(ha, hb)) / n, 4),
        "hallucination_kappa": round(cohen_kappa(ha, hb), 4),
        "citation_accuracy_both_raters": round(1 - cite_bad / n, 4),
        "citation_agreement": round(sum(a == b for a, b in zip(ca, cb)) / n, 4),
        "helpfulness_mean": round((sum(sa) + sum(sb)) / (2 * n), 3),
        "helpfulness_agreement_within_1": round(sum(abs(a - b) <= 1 for a, b in zip(sa, sb)) / n, 4),
        "note": "Helpfulness is a rater proxy for satisfaction, not customer CSAT. "
                "Kappa is unstable when one category is rare; read it with raw agreement.",
        "meets_framework_minimum_sample": n >= 50,
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", required=True)
    ap.add_argument("--b", required=True)
    ap.add_argument("--rater-a", required=True)
    ap.add_argument("--rater-b", required=True)
    ap.add_argument("--allow-identical", action="store_true")
    ap.add_argument("--out", default="evaluation/human_review/human_review_metrics.json")
    a = ap.parse_args(argv)
    try:
        m = score(_load(a.a), _load(a.b), a.rater_a, a.rater_b, a.allow_identical)
    except (ValueError, OSError) as exc:
        print(f"cannot score: {exc}", file=sys.stderr)
        return 2
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(m, f, indent=2)
    print(json.dumps(m, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
