
"""
CloudServe AI - Classification Engine
Acceptance Criterion: A3

Two calibrated classifiers:
1. Ticket intent (22 categories)
2. Ticket urgency (low, medium, high)

Development data only.
Group-aware holdout and calibration prevent
identical normalized ticket text leaking across folds.
"""

import json
import re
import joblib
import numpy as np

from pathlib import Path
from dataclasses import dataclass, asdict
from collections import Counter

from src.policy import load_policy, temper
from sklearn.pipeline import Pipeline
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.calibration import CalibratedClassifierCV
from sklearn.model_selection import (
    GroupShuffleSplit,
    StratifiedGroupKFold,
)
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    precision_recall_fscore_support,
    confusion_matrix,
)


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
MODELS = ROOT / "models"
REPORTS = ROOT / "reports"

MODELS.mkdir(exist_ok=True)
REPORTS.mkdir(exist_ok=True)

MIN_CONFIDENCE = 0.35
TOP_K = 3
RANDOM_STATE = 42

URGENCY_LABELS = ["low", "medium", "high"]


@dataclass
class ClassificationResult:
    intent: str
    intent_confidence: float
    intent_alternatives: list

    urgency: str
    urgency_confidence: float
    urgency_alternatives: list

    classification_status: str

    def to_dict(self):
        return asdict(self)


def normalize_text(text):
    """Normalize ticket text for duplicate-group detection."""

    return re.sub(
        r"\W+",
        " ",
        str(text).lower()
    ).strip()


def load_development_data():
    """Load development tickets only."""

    path = DATA / "development_tickets.json"

    with open(path, encoding="utf-8") as f:
        tickets = json.load(f)

    texts = [
        (
            str(t.get("subject") or "") + " " +
            str(t.get("body") or "")
        ).strip()
        for t in tickets
    ]

    intents = [
        t["labels"]["intent"]
        for t in tickets
    ]

    urgencies = [
        t["labels"]["urgency"]
        for t in tickets
    ]

    groups = [
        normalize_text(text)
        for text in texts
    ]

    return texts, intents, urgencies, groups


def make_base_classifier():
    """Create the underlying TF-IDF and Logistic Regression model."""

    return Pipeline([
        (
            "tfidf",
            TfidfVectorizer(
                lowercase=True,
                strip_accents="unicode",
                ngram_range=(1, 2),
                min_df=2,
                max_features=20000,
                sublinear_tf=True,
            )
        ),
        (
            "classifier",
            LogisticRegression(
                max_iter=1500,
                class_weight="balanced",
                random_state=RANDOM_STATE,
                C=2.0,
            )
        )
    ])


def make_group_calibrated_classifier(texts, labels, groups):
    """
    Create a calibrated classifier using group-aware CV.

    Identical normalized ticket texts remain in the same fold.
    """

    labels = np.asarray(labels)
    groups = np.asarray(groups)

    unique_classes = np.unique(labels)

    # Confirm sufficient examples exist for three-fold calibration.
    class_group_counts = {}

    for label in unique_classes:
        class_group_counts[str(label)] = len(
            set(groups[labels == label])
        )

    minimum_groups = min(class_group_counts.values())

    if minimum_groups < 3:
        raise ValueError(
            "Insufficient independent text groups for "
            "three-fold calibration. Group counts: "
            + str(class_group_counts)
        )

    splitter = StratifiedGroupKFold(
        n_splits=3,
        shuffle=True,
        random_state=RANDOM_STATE,
    )

    calibration_splits = list(
        splitter.split(texts, labels, groups)
    )

    model = CalibratedClassifierCV(
        estimator=make_base_classifier(),
        method="sigmoid",
        cv=calibration_splits,
    )

    return model


def evaluate_model(model, x_test, y_test, name, labels=None):
    """Evaluate accuracy, macro metrics and per-class recall."""

    predictions = model.predict(x_test)

    precision, recall, f1, _ = (
        precision_recall_fscore_support(
            y_test,
            predictions,
            labels=labels,
            average="macro",
            zero_division=0,
        )
    )

    report = classification_report(
        y_test,
        predictions,
        labels=labels,
        output_dict=True,
        zero_division=0,
    )

    result = {
        "model": name,
        "accuracy": round(
            float(accuracy_score(y_test, predictions)), 4
        ),
        "macro_precision": round(float(precision), 4),
        "macro_recall": round(float(recall), 4),
        "macro_f1": round(float(f1), 4),
        "classification_report": report,
        "confusion_matrix": confusion_matrix(
            y_test,
            predictions,
            labels=labels,
        ).tolist(),
    }

    if name == "urgency":
        result["high_urgency_recall"] = round(
            float(report.get("high", {}).get("recall", 0)),
            4,
        )

    return result


def train_models():
    """Train, evaluate and save both classifiers."""

    texts, intents, urgencies, groups = load_development_data()

    print("Development records:", len(texts))
    print("Unique normalized text groups:", len(set(groups)))

    # Group-aware holdout.
    splitter = GroupShuffleSplit(
        n_splits=1,
        test_size=0.20,
        random_state=RANDOM_STATE,
    )

    train_indices, test_indices = next(
        splitter.split(texts, urgencies, groups)
    )

    x_train = [texts[i] for i in train_indices]
    x_test = [texts[i] for i in test_indices]

    yi_train = [intents[i] for i in train_indices]
    yi_test = [intents[i] for i in test_indices]

    yu_train = [urgencies[i] for i in train_indices]
    yu_test = [urgencies[i] for i in test_indices]

    groups_train = [groups[i] for i in train_indices]

    train_groups = set(groups_train)
    test_groups = {groups[i] for i in test_indices}

    assert train_groups.isdisjoint(test_groups), (
        "Duplicate text leakage detected."
    )

    print("\nGROUP-AWARE DATA SPLIT")
    print("=" * 50)
    print("Training records:", len(x_train))
    print("Testing records:", len(x_test))
    print("Training groups:", len(train_groups))
    print("Testing groups:", len(test_groups))
    print("Group overlap: 0")

    # Train evaluation models with group-aware calibration.
    print("\nTraining intent evaluation model...")

    intent_model = make_group_calibrated_classifier(
        x_train,
        yi_train,
        groups_train,
    )

    intent_model.fit(x_train, yi_train)

    print("Training urgency evaluation model...")

    urgency_model = make_group_calibrated_classifier(
        x_train,
        yu_train,
        groups_train,
    )

    urgency_model.fit(x_train, yu_train)

    intent_metrics = evaluate_model(
        intent_model,
        x_test,
        yi_test,
        "intent",
        labels=sorted(set(intents)),
    )

    urgency_metrics = evaluate_model(
        urgency_model,
        x_test,
        yu_test,
        "urgency",
        labels=URGENCY_LABELS,
    )

    # Majority-class baseline for urgency.
    majority_label = Counter(yu_train).most_common(1)[0][0]

    baseline_predictions = [
        majority_label for _ in yu_test
    ]

    baseline_accuracy = accuracy_score(
        yu_test,
        baseline_predictions,
    )

    # Train final models on all development data.
    print("\nTraining final models on all development records...")

    final_intent = make_group_calibrated_classifier(
        texts,
        intents,
        groups,
    )

    final_urgency = make_group_calibrated_classifier(
        texts,
        urgencies,
        groups,
    )

    final_intent.fit(texts, intents)
    final_urgency.fit(texts, urgencies)

    joblib.dump(
        final_intent,
        MODELS / "intent_model.joblib",
    )

    joblib.dump(
        final_urgency,
        MODELS / "urgency_model.joblib",
    )

    metrics = {
        "training_records": len(texts),
        "holdout_records": len(x_test),
        "unique_text_groups": len(set(groups)),
        "training_groups": len(train_groups),
        "testing_groups": len(test_groups),
        "group_overlap": 0,
        "holdout_fraction": 0.20,
        "random_state": RANDOM_STATE,
        "calibration": "sigmoid",
        "calibration_cv": "StratifiedGroupKFold",
        "intent": intent_metrics,
        "urgency": urgency_metrics,
        "urgency_majority_baseline": {
            "label": majority_label,
            "accuracy": round(float(baseline_accuracy), 4),
        },
        "note": (
            "Development-only group-aware evaluation. "
            "Identical normalized ticket texts are kept "
            "together during holdout and calibration. "
            "Final validation data was not used."
        ),
    }

    with open(
        REPORTS / "classification_metrics.json",
        "w",
        encoding="utf-8",
    ) as f:
        json.dump(metrics, f, indent=2)

    print("\nCLASSIFICATION EVALUATION")
    print("=" * 50)

    for name, result in [
        ("INTENT", intent_metrics),
        ("URGENCY", urgency_metrics),
    ]:
        print(f"\n{name}")

        for key in [
            "accuracy",
            "macro_precision",
            "macro_recall",
            "macro_f1",
        ]:
            print(f"{key}: {result[key]}")

        if name == "URGENCY":
            print(
                "High urgency recall:",
                result["high_urgency_recall"],
            )

    print("\nUrgency majority baseline:")
    print(metrics["urgency_majority_baseline"])

    print("\nSaved models:")
    print(MODELS / "intent_model.joblib")
    print(MODELS / "urgency_model.joblib")


class ClassificationEngine:

    def __init__(self):
        intent_path = MODELS / "intent_model.joblib"
        urgency_path = MODELS / "urgency_model.joblib"

        if not intent_path.exists() or not urgency_path.exists():
            raise FileNotFoundError(
                "Train the models first: "
                "python -m src.classification"
            )

        self.intent_model = joblib.load(intent_path)
        self.urgency_model = joblib.load(urgency_path)

        # Post-hoc temperature scaling fitted on out-of-fold development data
        # (scripts/tune_routing_dev.py) so stated confidence tracks accuracy.
        policy = load_policy()
        self.intent_temperature = float(policy["intent_temperature"])
        self.urgency_temperature = float(policy["urgency_temperature"])

    @staticmethod
    def alternatives(model, text, temperature=1.0):
        """Return top three labels with calibrated probability scores."""

        probabilities = temper(
            model.predict_proba([text])[0].reshape(1, -1),
            temperature,
        )[0]
        classes = model.classes_

        indices = np.argsort(probabilities)[::-1][:TOP_K]

        return [
            {
                "label": str(classes[i]),
                "confidence": round(float(probabilities[i]), 4),
            }
            for i in indices
        ]

    def predict(self, ticket):
        """Predict intent and urgency independently."""

        text = (
            str(ticket.get("subject") or "") + " " +
            str(ticket.get("body") or "")
        ).strip()

        if not text:
            return ClassificationResult(
                intent="unclear_request",
                intent_confidence=0.0,
                intent_alternatives=[],
                urgency="medium",
                urgency_confidence=0.0,
                urgency_alternatives=[],
                classification_status="fallback_empty_input",
            )

        intent_options = self.alternatives(
            self.intent_model,
            text,
            self.intent_temperature,
        )

        urgency_options = self.alternatives(
            self.urgency_model,
            text,
            self.urgency_temperature,
        )

        intent_conf = intent_options[0]["confidence"]
        urgency_conf = urgency_options[0]["confidence"]

        intent_low_confidence = (
            intent_conf < MIN_CONFIDENCE
        )

        urgency_low_confidence = (
            urgency_conf < MIN_CONFIDENCE
        )

        any_low_confidence = (
            intent_low_confidence or
            urgency_low_confidence
        )

        return ClassificationResult(
            intent=(
                "unclear_request"
                if intent_low_confidence
                else intent_options[0]["label"]
            ),

            intent_confidence=intent_conf,
            intent_alternatives=intent_options,

            urgency=(
                "medium"
                if urgency_low_confidence
                else urgency_options[0]["label"]
            ),

            urgency_confidence=urgency_conf,
            urgency_alternatives=urgency_options,

            classification_status=(
                "fallback_low_confidence"
                if any_low_confidence
                else "classified"
            ),
        )


if __name__ == "__main__":

    train_models()

    engine = ClassificationEngine()

    sample = {
        "subject": "Build failure",
        "body": (
            "Our deployment fails during dependency "
            "resolution after the latest update."
        ),
    }

    print("\nSAMPLE PREDICTION")

    print(
        json.dumps(
            engine.predict(sample).to_dict(),
            indent=2,
        )
    )
