
import json
import re

from pathlib import Path

import numpy as np

from scipy.sparse import hstack

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.feature_extraction import DictVectorizer
from sklearn.linear_model import LogisticRegression

from sklearn.model_selection import GroupShuffleSplit

from sklearn.metrics import (
    accuracy_score,
    precision_recall_fscore_support,
    classification_report,
    confusion_matrix,
)


ROOT = Path(__file__).resolve().parents[1]

DATA_PATH = ROOT / "data" / "development_tickets.json"
REPORT_PATH = ROOT / "reports" / "urgency_model_comparison.json"

CATEGORICAL_FIELDS = [
    "channel",
    "customer_tier",
    "customer_region",
    "language_fluency",
]


def normalize_text(ticket):
    text = (
        str(ticket.get("subject") or "") + " " +
        str(ticket.get("body") or "")
    ).lower()

    return re.sub(r"\W+", " ", text).strip()


def load_data():
    with open(DATA_PATH, encoding="utf-8") as f:
        tickets = json.load(f)

    texts = [
        (
            str(t.get("subject") or "") + " " +
            str(t.get("body") or "")
        ).strip()
        for t in tickets
    ]

    labels = [
        t["labels"]["urgency"]
        for t in tickets
    ]

    groups = [
        normalize_text(t)
        for t in tickets
    ]

    contexts = [
        {
            field: str(t.get(field) or "missing")
            for field in CATEGORICAL_FIELDS
        }
        for t in tickets
    ]

    return tickets, texts, labels, groups, contexts


def evaluate(name, model, x_train, x_test, y_train, y_test):
    model.fit(x_train, y_train)

    predictions = model.predict(x_test)

    precision, recall, f1, _ = (
        precision_recall_fscore_support(
            y_test,
            predictions,
            labels=["low", "medium", "high"],
            average="macro",
            zero_division=0,
        )
    )

    result = {
        "model": name,
        "accuracy": round(
            accuracy_score(y_test, predictions), 4
        ),
        "macro_precision": round(float(precision), 4),
        "macro_recall": round(float(recall), 4),
        "macro_f1": round(float(f1), 4),
        "classification_report": classification_report(
            y_test,
            predictions,
            labels=["low", "medium", "high"],
            output_dict=True,
            zero_division=0,
        ),
        "confusion_matrix": confusion_matrix(
            y_test,
            predictions,
            labels=["low", "medium", "high"],
        ).tolist(),
    }

    return result


def main():
    tickets, texts, labels, groups, contexts = load_data()

    # Identical normalized text stays in one partition.
    splitter = GroupShuffleSplit(
        n_splits=1,
        test_size=0.20,
        random_state=42,
    )

    train_indices, test_indices = next(
        splitter.split(texts, labels, groups)
    )

    x_train_text = [texts[i] for i in train_indices]
    x_test_text = [texts[i] for i in test_indices]

    y_train = [labels[i] for i in train_indices]
    y_test = [labels[i] for i in test_indices]

    train_context = [contexts[i] for i in train_indices]
    test_context = [contexts[i] for i in test_indices]

    print("\nDATA SPLIT")
    print("=" * 60)
    print("Training records:", len(train_indices))
    print("Testing records:", len(test_indices))
    print("Training text groups:", len(set(
        groups[i] for i in train_indices
    )))
    print("Testing text groups:", len(set(
        groups[i] for i in test_indices
    )))

    # Text features.
    text_vectorizer = TfidfVectorizer(
        lowercase=True,
        strip_accents="unicode",
        ngram_range=(1, 2),
        min_df=2,
        max_features=20000,
        sublinear_tf=True,
    )

    x_train_text_matrix = text_vectorizer.fit_transform(
        x_train_text
    )

    x_test_text_matrix = text_vectorizer.transform(
        x_test_text
    )

    # Structured categorical features.
    context_vectorizer = DictVectorizer()

    x_train_context_matrix = context_vectorizer.fit_transform(
        train_context
    )

    x_test_context_matrix = context_vectorizer.transform(
        test_context
    )

    # Combined features.
    x_train_combined = hstack([
        x_train_text_matrix,
        x_train_context_matrix,
    ]).tocsr()

    x_test_combined = hstack([
        x_test_text_matrix,
        x_test_context_matrix,
    ]).tocsr()

    model_parameters = {
        "max_iter": 1500,
        "class_weight": "balanced",
        "random_state": 42,
        "C": 2.0,
    }

    results = []

    # Model 1: Text only.
    text_model = LogisticRegression(**model_parameters)

    results.append(
        evaluate(
            "text_only",
            text_model,
            x_train_text_matrix,
            x_test_text_matrix,
            y_train,
            y_test,
        )
    )

    # Model 2: Structured context only.
    context_model = LogisticRegression(**model_parameters)

    results.append(
        evaluate(
            "context_only",
            context_model,
            x_train_context_matrix,
            x_test_context_matrix,
            y_train,
            y_test,
        )
    )

    # Model 3: Text + structured context.
    combined_model = LogisticRegression(**model_parameters)

    results.append(
        evaluate(
            "text_plus_context",
            combined_model,
            x_train_combined,
            x_test_combined,
            y_train,
            y_test,
        )
    )

    # Majority-class baseline.
    majority_label = max(
        set(y_train),
        key=y_train.count,
    )

    baseline_predictions = [
        majority_label for _ in y_test
    ]

    baseline_accuracy = accuracy_score(
        y_test,
        baseline_predictions,
    )

    report = {
        "experiment": "Group-aware urgency model comparison",
        "training_records": len(train_indices),
        "testing_records": len(test_indices),
        "unique_training_groups": len(set(
            groups[i] for i in train_indices
        )),
        "unique_testing_groups": len(set(
            groups[i] for i in test_indices
        )),
        "majority_class_baseline": {
            "label": majority_label,
            "accuracy": round(
                float(baseline_accuracy), 4
            ),
        },
        "models": results,
        "features": {
            "text": "Ticket subject and body",
            "structured": CATEGORICAL_FIELDS,
            "excluded": [
                "history",
                "metadata",
                "received_at",
            ],
        },
        "note": (
            "Development-only diagnostic experiment. "
            "The final validation dataset was not used. "
            "No post-resolution history fields were used."
        ),
    }

    REPORT_PATH.parent.mkdir(
        parents=True,
        exist_ok=True,
    )

    with open(
        REPORT_PATH,
        "w",
        encoding="utf-8",
    ) as f:
        json.dump(report, f, indent=2)

    print("\nURGENCY MODEL COMPARISON")
    print("=" * 60)

    print(
        "Majority baseline accuracy:",
        round(float(baseline_accuracy), 4),
    )

    for result in results:
        print("\n", result["model"].upper())

        for metric in [
            "accuracy",
            "macro_precision",
            "macro_recall",
            "macro_f1",
        ]:
            print(metric, ":", result[metric])

    print("\nSaved report:")
    print(REPORT_PATH)


if __name__ == "__main__":
    main()
