
from src.retrieval import KnowledgeRetriever


def test_document_corpus_loaded():
    engine = KnowledgeRetriever()
    assert len(engine.documents) == 29


def test_passages_indexed():
    engine = KnowledgeRetriever()
    assert len(engine.passages) >= 29


def test_retrieval_returns_ranked_results():
    engine = KnowledgeRetriever(min_score=0.0)

    results = engine.retrieve(
        "deployment dependency resolution failure",
        top_k=5
    )

    assert len(results) > 0
    assert len(results) <= 5

    scores = [r.score for r in results]
    assert scores == sorted(scores, reverse=True)


def test_results_have_real_document_ids():
    engine = KnowledgeRetriever(min_score=0.0)

    valid_ids = {
        d["doc_id"] for d in engine.documents
    }

    results = engine.retrieve(
        "authentication invalid credentials login",
        top_k=5
    )

    assert all(r.doc_id in valid_ids for r in results)


def test_empty_query_returns_no_results():
    engine = KnowledgeRetriever()
    assert engine.retrieve("") == []


def test_irrelevant_query_returns_no_results():
    engine = KnowledgeRetriever(min_score=0.99)

    results = engine.retrieve(
        "xyz123 completely unrelated random text",
        top_k=5
    )

    assert results == []


def test_citations_contain_passage_information():
    engine = KnowledgeRetriever(min_score=0.0)

    results = engine.retrieve(
        "API key authentication error",
        top_k=3
    )

    for result in results:
        assert result.doc_id
        assert result.title
        assert result.section
        assert result.text
        assert 0 <= result.score <= 1
