"""Why is the intent temperature so sharp (0.2048)? Development data only.

Compares raw vs temperature-scaled out-of-fold intent probabilities using
Brier score, log loss, reliability bins and the number of errors the
temperature was actually fitted against. Does not change any policy file.

    python -m scripts.analyze_calibration_dev
"""
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.tune_routing_dev import fit_temperature, oof_probabilities  # noqa: E402
from src.classification import load_development_data  # noqa: E402
from src.policy import temper  # noqa: E402


def summarise(proba, y_idx):
    conf, ok = proba.max(1), proba.argmax(1) == y_idx
    onehot = np.eye(proba.shape[1])[y_idx]
    bins = []
    for lo in np.arange(0, 1, 0.1):
        m = (conf > lo) & (conf <= lo + 0.1)
        if m.any():
            bins.append({"bin": f"({lo:.1f}, {lo + 0.1:.1f}]", "n": int(m.sum()),
                         "mean_confidence": round(float(conf[m].mean()), 4), "accuracy": round(float(ok[m].mean()), 4)})
    return {"brier": round(float(((proba - onehot) ** 2).sum(1).mean()), 5),
            "log_loss": round(float(-np.log(np.clip(proba[np.arange(len(y_idx)), y_idx], 1e-12, 1)).mean()), 5),
            "mean_confidence": round(float(conf.mean()), 4), "accuracy": round(float(ok.mean()), 4),
            "errors": int((~ok).sum()), "reliability": bins}


def main():
    texts, intents, _u, groups = load_development_data()
    classes, proba = oof_probabilities(texts, intents, groups)
    y_idx = np.array([int(np.where(classes == y)[0][0]) for y in intents])
    t = fit_temperature(proba, y_idx)
    out = {"data": "development_tickets.json only", "n": len(texts), "n_classes": len(classes),
           "fitted_temperature": round(t, 4), "raw": summarise(proba, y_idx), "temperature_scaled": summarise(temper(proba, t), y_idx),
           "reading": "The calibrated one-vs-rest probabilities are normalised across many classes, so the top "
                      "probability is diluted (mean ~0.76) even though the top class is almost always right. "
                      "Temperature below 1 sharpens them. The fit rests on a single out-of-fold error in 500 tickets, so the "
                      "exact value is weakly determined, and the templated text makes the task easy. That one error did get "
                      "low confidence (0.39), but one case is not evidence of reliable discrimination; unclear tickets are caught by the unclear_request "
                      "intent and by escalation rules, not by the confidence threshold."}
    path = ROOT / "reports" / "calibration_dev_analysis.json"
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in out.items() if k != "reading"}, indent=1)[:2500])


if __name__ == "__main__":
    main()
