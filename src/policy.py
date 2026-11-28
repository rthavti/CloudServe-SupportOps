"""
Routing policy and calibration parameters.

Values are derived from DEVELOPMENT data only by `python -m scripts.tune_routing_dev`
and stored in models/routing_policy.json. If the file is missing the system falls
back to conservative defaults (fail closed: more escalation, never less).
"""
import json
import os
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / "models" / "routing_policy.json"
# Operating point. Default = balanced profile. Set CLOUDSERVE_POLICY to another
# profile file, e.g. models/routing_policy_conservative.json (more escalation,
# fewer wrong auto-answers).
ENV_POLICY = "CLOUDSERVE_POLICY"

DEFAULT_POLICY = {
    "always_escalate_intents": [
        "compliance_request",
        "feature_request",
        "security_incident",
        "unclear_request",
    ],
    "prior_risk_escalate_intents": [],
    "intent_confidence_threshold": 0.75,
    "intent_temperature": 1.0,
    "urgency_temperature": 1.0,
    "urgency_used_for_routing": False,
}


def load_policy(path=None):
    path = path or os.environ.get(ENV_POLICY) or POLICY_PATH
    policy = dict(DEFAULT_POLICY)
    try:
        with open(path, encoding="utf-8") as f:
            policy.update(json.load(f))
    except (OSError, ValueError):
        policy["_source"] = "defaults (routing_policy.json missing or unreadable)"
    return policy


def temper(proba, temperature):
    """Temperature scaling of a probability vector/matrix (rows renormalised)."""
    p = np.clip(np.asarray(proba, float), 1e-12, 1.0) ** (1.0 / float(temperature))
    return p / p.sum(axis=-1, keepdims=True)
