
import json
from pathlib import Path
from collections import defaultdict

from src.retrieval import KnowledgeRetriever

ROOT = Path(__file__).resolve().parents[1]

with open(
    ROOT / "data" / "development_tickets.json",
    encoding="utf-8"
) as f:
    tickets = json.load(f)

engine = KnowledgeRetriever(min_score=0.0)

results = {}

for k in [1, 3, 5]:

    hits = 0
    reciprocal_ranks = []
    queries_with_references = 0

    for ticket in tickets:

        expected = set(
            ticket["labels"].get("expected_doc_ids", [])
        )

        if not expected:
            continue

        queries_with_references += 1

        retrieved = engine.retrieve_ticket(
            ticket,
            top_k=k
        )

        retrieved_ids = [
            result.doc_id for result in retrieved
        ]

        matching_ranks = [
            rank
            for rank, doc_id in enumerate(
                retrieved_ids, start=1
            )
            if doc_id in expected
        ]

        if matching_ranks:
            hits += 1
            reciprocal_ranks.append(
                1 / matching_ranks[0]
            )
        else:
            reciprocal_ranks.append(0)

    results[f"top_{k}"] = {
        "queries": queries_with_references,
        "hits": hits,
        "hit_rate": round(
            hits / queries_with_references, 4
        ) if queries_with_references else 0,
        "mean_reciprocal_rank": round(
            sum(reciprocal_ranks) /
            len(reciprocal_ranks), 4
        ) if reciprocal_ranks else 0,
    }

# Relevance threshold coverage analysis
threshold_results = {}

for threshold in [0.03, 0.05, 0.08, 0.10, 0.15, 0.20]:

    retriever = KnowledgeRetriever(
        min_score=threshold
    )

    returned = 0
    matched = 0
    no_result = 0

    for ticket in tickets:

        expected = set(
            ticket["labels"].get("expected_doc_ids", [])
        )

        if not expected:
            continue

        retrieved = retriever.retrieve_ticket(
            ticket,
            top_k=5
        )

        if not retrieved:
            no_result += 1
            continue

        returned += 1

        if any(
            result.doc_id in expected
            for result in retrieved
        ):
            matched += 1

    threshold_results[str(threshold)] = {
        "returned_queries": returned,
        "no_result_queries": no_result,
        "queries_with_expected_document": matched,
    }

report = {
    "corpus_documents": len(engine.documents),
    "indexed_passages": len(engine.passages),
    "ranking_metrics": results,
    "threshold_analysis": threshold_results,
    "note": (
        "Development data only. Results are retrieval diagnostics, "
        "not final validation performance."
    )
}

with open(
    ROOT / "reports" / "retrieval_metrics.json",
    "w",
    encoding="utf-8"
) as f:
    json.dump(report, f, indent=2)

print(json.dumps(report, indent=2))
