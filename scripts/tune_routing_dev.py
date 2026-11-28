"""
Derive the routing policy and calibration from DEVELOPMENT data only.

Method
  1. Out-of-fold (OOF) intent/urgency probabilities on development tickets using
     group-aware CV (identical normalised texts never straddle train/test).
  2. Temperature scaling fitted on those OOF probabilities (calibration).
  3. Observed escalation rate per intent in development labels; intents whose
     escalation rate exceeds 1/(1+cost_ratio) are escalated by policy.
  4. Intent-confidence threshold = highest value costing <=1 point of OOF agreement.
  5. Writes models/routing_policy.json (loaded at start-up) and
     reports/routing_tuning_dev.json (the evidence, incl. fairness on dev OOF).

The validation file is NEVER read here.
Usage:  python -m scripts.tune_routing_dev [--cost-ratio 2] [--policy-out FILE] [--report-out FILE]
        (higher ratio = more cautious: more escalation, fewer wrong auto-answers)
"""
import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from scipy.optimize import minimize_scalar
from sklearn.model_selection import StratifiedGroupKFold

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.classification import (  # noqa: E402
    load_development_data,
    make_group_calibrated_classifier,
)
from src.policy import temper  # noqa: E402

DEFAULT_COST_RATIO = 2.0
ALWAYS_ESCALATE_RATE = 0.90
MIN_INTENT_SUPPORT = 10


def ece(conf, correct, bins=10):
    conf, correct = np.asarray(conf), np.asarray(correct, float)
    edges = np.linspace(0, 1, bins + 1)
    total, n = 0.0, len(conf)
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (conf > lo) & (conf <= hi)
        if m.any():
            total += m.sum() / n * abs(conf[m].mean() - correct[m].mean())
    return float(total)


def fit_temperature(proba, y_idx):
    def nll(t):
        q = temper(proba, t)
        return -np.log(q[np.arange(len(y_idx)), y_idx]).mean()
    return float(minimize_scalar(nll, bounds=(0.05, 5.0), method="bounded").x)


def oof_probabilities(texts, labels, groups):
    labels = np.asarray(labels)
    classes = np.array(sorted(set(labels)))
    out = np.zeros((len(texts), len(classes)))
    splitter = StratifiedGroupKFold(n_splits=4, shuffle=True, random_state=42)
    for tr, te in splitter.split(texts, labels, groups):
        xtr = [texts[i] for i in tr]
        model = make_group_calibrated_classifier(xtr, labels[tr], [groups[i] for i in tr])
        model.fit(xtr, labels[tr])
        proba = model.predict_proba([texts[i] for i in te])
        for j, c in enumerate(model.classes_):
            out[te, int(np.where(classes == c)[0][0])] = proba[:, j]
    return classes, out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cost-ratio", type=float, default=DEFAULT_COST_RATIO)
    parser.add_argument("--policy-out", default=str(ROOT / "models" / "routing_policy.json"))
    parser.add_argument("--report-out", default=str(ROOT / "reports" / "routing_tuning_dev.json"))
    args = parser.parse_args()
    COST_RATIO = args.cost_ratio

    tickets = json.load(open(ROOT / "data" / "development_tickets.json", encoding="utf-8-sig"))
    texts, intents, urgencies, groups = load_development_data()
    intents, urgencies = np.array(intents), np.array(urgencies)
    route = np.array([t["labels"]["expected_route"] for t in tickets])

    calib, probs = {}, {}
    for name, labels in (("intent", intents), ("urgency", urgencies)):
        classes, proba = oof_probabilities(texts, labels, groups)
        y_idx = np.array([int(np.where(classes == y)[0][0]) for y in labels])
        temperature = fit_temperature(proba, y_idx)
        raw_conf, raw_ok = proba.max(1), proba.argmax(1) == y_idx
        tp = temper(proba, temperature)
        calib[name] = {
            "temperature": round(temperature, 4),
            "oof_accuracy": round(float(raw_ok.mean()), 4),
            "mean_confidence_before": round(float(raw_conf.mean()), 4),
            "ece_before": round(ece(raw_conf, raw_ok), 4),
            "mean_confidence_after": round(float(tp.max(1).mean()), 4),
            "ece_after": round(ece(tp.max(1), tp.argmax(1) == y_idx), 4),
        }
        probs[name] = (classes, tp)

    classes_i, tp_i = probs["intent"]
    oof_intent = classes_i[tp_i.argmax(1)]
    oof_conf = tp_i.max(1)
    out = {
        "data": "development_tickets.json only (validation never read)",
        "calibration_oof": calib,
        "oof_intent_accuracy": round(float((oof_intent == intents).mean()), 4),
    }

    by = defaultdict(Counter)
    for i in range(len(tickets)):
        by[intents[i]][route[i]] += 1
    prior = {k: {"n": sum(v.values()), "escalate_rate": round(v["escalate"] / sum(v.values()), 3)}
             for k, v in by.items()}
    out["per_intent_escalation_rate"] = prior

    always = sorted(k for k, v in prior.items() if v["escalate_rate"] >= ALWAYS_ESCALATE_RATE)

    def policy_sets(cost_ratio):
        c = 1.0 / (1.0 + cost_ratio)
        risk = sorted(k for k, v in prior.items()
                      if k not in always and v["n"] >= MIN_INTENT_SUPPORT and v["escalate_rate"] > c)
        return always, risk

    def score(esc_intents, intent_thr):
        pred = np.where(np.isin(oof_intent, list(esc_intents)) | (oof_conf < intent_thr),
                        "escalate", "auto_respond")
        auto = pred == "auto_respond"
        return {"agreement": round(float((pred == route).mean()), 4),
                "escalation_rate": round(float((~auto).mean()), 4),
                "wrong_auto_share_of_auto": round(
                    float(((route != "auto_respond") & auto).sum() / max(auto.sum(), 1)), 4)}

    out["cost_ratio_sweep_oof"] = {
        f"cost_ratio_{cr}": {"prior_risk_intents": policy_sets(cr)[1],
                             **score(set(policy_sets(cr)[0]) | set(policy_sets(cr)[1]), 0.0)}
        for cr in (1, 2, 3, 5)
    }
    out["baselines_oof"] = {
        "always_auto_respond": round(float((route == "auto_respond").mean()), 4),
        "always_escalate": round(float((route == "escalate").mean()), 4),
    }

    a, r = policy_sets(COST_RATIO)
    esc = set(a) | set(r)
    thr_sweep = {str(t): score(esc, t) for t in (0.0, 0.35, 0.45, 0.55, 0.65, 0.75)}
    out["intent_threshold_sweep_oof"] = thr_sweep
    best_agree = max(v["agreement"] for v in thr_sweep.values())
    chosen_thr = max(float(k) for k, v in thr_sweep.items() if v["agreement"] >= best_agree - 0.01)

    policy = {
        "derived_from": "development_tickets.json only; see reports/routing_tuning_dev.json",
        "cost_ratio_wrong_auto_to_needless_escalation": COST_RATIO,
        "always_escalate_intents": a,
        "prior_risk_escalate_intents": r,
        "intent_confidence_threshold": chosen_thr,
        "intent_temperature": calib["intent"]["temperature"],
        "urgency_temperature": calib["urgency"]["temperature"],
        "urgency_used_for_routing": False,
        "urgency_note": "In development data urgency does not determine route (high-urgency tickets: "
                        "76 auto vs 70 escalate) and the urgency model is weak; urgency is reported, not used.",
    }
    out["chosen_policy"] = policy
    out["chosen_policy_oof_score"] = score(esc, chosen_thr)

    pred = np.where(np.isin(oof_intent, list(esc)) | (oof_conf < chosen_thr), "escalate", "auto_respond")
    fair = {}
    for key in ("customer_tier", "language_fluency", "customer_region", "channel"):
        table = {}
        for g in sorted({t[key] for t in tickets}):
            idx = np.array([i for i, t in enumerate(tickets) if t[key] == g])
            auto = pred[idx] == "auto_respond"
            table[g] = {
                "n": int(len(idx)),
                "routing_agreement": round(float((pred[idx] == route[idx]).mean()), 4),
                "auto_respond_rate": round(float(auto.mean()), 4),
                "wrong_auto_share_of_auto": round(
                    float(((route[idx] != "auto_respond") & auto).sum() / max(auto.sum(), 1)), 4),
            }
        vals = [v["routing_agreement"] for v in table.values()]
        fair[key] = {"groups": table, "max_gap": round(max(vals) - min(vals), 4)}
    out["fairness_oof_dev"] = fair

    (ROOT / "models").mkdir(exist_ok=True)
    (ROOT / "reports").mkdir(exist_ok=True)
    json.dump(policy, open(args.policy_out, "w"), indent=2)
    json.dump(out, open(args.report_out, "w"), indent=2)
    print(json.dumps({k: out[k] for k in ("calibration_oof", "baselines_oof", "chosen_policy",
                                            "chosen_policy_oof_score")}, indent=1))


if __name__ == "__main__":
    main()
