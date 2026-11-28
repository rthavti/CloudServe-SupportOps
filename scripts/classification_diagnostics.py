
import json
import re
from pathlib import Path
from collections import Counter

from sklearn.model_selection import GroupShuffleSplit
from sklearn.pipeline import Pipeline
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
)

ROOT = Path(__file__).resolve().parents[1]

with open(
    ROOT / "data" / "development_tickets.json",
    encoding="utf-8"
) as f:
    tickets = json.load(f)


def normalize_text(ticket):
    text = (
        str(ticket.get("subject") or "") + " " +
        str(ticket.get("body") or "")
    ).lower()

    return re.sub(r"\W+", " ", text).strip()


texts = [
    (t.get("subject") or "") + " " +
    (t.get("body") or "")
    for t in tickets
]

groups = [normalize_text(t) for t in tickets]

intent = [t["labels"]["intent"] for t in tickets]
urgency = [t["labels"]["urgency"] for t in tickets]

print("DATASET DIAGNOSTICS")
print("=" * 55)
print("Total records:", len(tickets))
print("Unique normalized texts:", len(set(groups)))
print("Duplicate text records:", len(tickets) - len(set(groups)))

duplicate_groups = Counter(groups)
print(
    "Repeated text groups:",
    sum(1 for count in duplicate_groups.values() if count > 1)
)

train_idx, test_idx = next(
    GroupShuffleSplit(
        n_splits=1,
        test_size=0.20,
        random_state=42
    ).split(texts, intent, groups)
)

print("\nTrain records:", len(train_idx))
print("Test records:", len(test_idx))

for name, labels in [
    ("INTENT", intent),
    ("URGENCY", urgency),
]:

    model = Pipeline([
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
                max_iter=2000,
                class_weight="balanced",
                random_state=42,
            )
        )
    ])

    x_train = [texts[i] for i in train_idx]
    x_test = [texts[i] for i in test_idx]

    y_train = [labels[i] for i in train_idx]
    y_test = [labels[i] for i in test_idx]

    model.fit(x_train, y_train)
    predictions = model.predict(x_test)

    print("\n" + "=" * 55)
    print(name)
    print("=" * 55)

    print("Accuracy:", round(
        accuracy_score(y_test, predictions), 4
    ))

    print("Macro F1:", round(
        f1_score(
            y_test,
            predictions,
            average="macro",
            zero_division=0
        ), 4
    ))

    print("\nDetailed classification report:")
    print(classification_report(
        y_test,
        predictions,
        zero_division=0
    ))

    print("Confusion matrix:")
    print(confusion_matrix(
        y_test,
        predictions,
        labels=model.classes_
    ))

print("\nGrouped diagnostic completed.")
