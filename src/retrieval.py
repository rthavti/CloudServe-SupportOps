
"""
CloudServe AI - Knowledge Retrieval Engine
Acceptance Criterion: A4

TF-IDF retrieval over the supplied documentation corpus.

Features:
- Ranked, traceable passages
- Similarity scores retained
- Metadata-only passage filtering
- Content-quality-aware ranking
- Document diversity in top results
"""

import json
import re

from pathlib import Path
from dataclasses import dataclass, asdict

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
REPORTS = ROOT / "reports"

REPORTS.mkdir(exist_ok=True)

DEFAULT_MIN_SCORE = 0.03

# Avoid allowing one document to occupy every result
# when other relevant documents are available.
MAX_PASSAGES_PER_DOCUMENT = 5

# Metadata-only content is useful for indexing but not
# suitable as a standalone customer-facing answer.
METADATA_PATTERNS = [
    r"^\s*\*\*?applies to:?\*\*?\s*[^.\n]+\.?\s*$",
    r"^\s*(owner|category|audience|last updated|document type):\s*[^.\n]+\s*$",
]

# Sections likely to contain useful customer guidance.
GUIDANCE_SECTION_TERMS = {
    "troubleshooting",
    "common causes",
    "resolution",
    "solutions",
    "recommended steps",
    "steps",
    "recovery",
    "workaround",
    "diagnosis",
    "symptoms",
    "verification",
    "prevention",
}


@dataclass
class RetrievedPassage:
    doc_id: str
    title: str
    category: str
    section: str
    text: str
    score: float

    def to_dict(self):
        return asdict(self)


def load_documents():
    path = DATA / "documentation.json"

    with open(path, encoding="utf-8") as f:
        documents = json.load(f)

    if not isinstance(documents, list):
        raise ValueError("Documentation must be a JSON array")

    return documents


def split_into_sections(document, max_chars=1200):

    content = document.get("content") or ""
    heading = document.get("title") or "General"

    sections = re.split(
        r"(?=^#{1,3}\s+)",
        content,
        flags=re.MULTILINE
    )

    chunks = []

    for section in sections:

        lines = section.strip().splitlines()

        if not lines:
            continue

        section_heading = heading

        if lines[0].startswith("#"):
            section_heading = re.sub(
                r"^#{1,3}\s*", "", lines[0]
            ).strip()

            body = "\n".join(lines[1:]).strip()

        else:
            body = "\n".join(lines).strip()

        if not body:
            continue

        paragraphs = [
            p.strip()
            for p in re.split(r"\n\s*\n", body)
            if p.strip()
        ]

        current = ""

        for paragraph in paragraphs:

            if len(paragraph) > max_chars:

                if current.strip():
                    chunks.append({
                        "section": section_heading,
                        "text": current.strip()
                    })
                    current = ""

                for start in range(0, len(paragraph), max_chars):
                    part = paragraph[start:start + max_chars]

                    chunks.append({
                        "section": section_heading,
                        "text": part
                    })

                continue

            if len(current) + len(paragraph) > max_chars and current:

                chunks.append({
                    "section": section_heading,
                    "text": current.strip()
                })

                current = ""

            current += "\n\n" + paragraph

        if current.strip():
            chunks.append({
                "section": section_heading,
                "text": current.strip()
            })

    return chunks


def is_metadata_only(text):
    """Identify passages that contain metadata but no guidance."""

    cleaned = str(text or "").strip()

    if not cleaned:
        return True

    for pattern in METADATA_PATTERNS:
        if re.fullmatch(
            pattern,
            cleaned,
            flags=re.IGNORECASE
        ):
            return True

    return False


def passage_quality(section, text):
    """
    Calculate an internal ranking multiplier.

    This is a heuristic for passage selection, not a
    probability or semantic relevance score.
    """

    text = str(text or "").strip()
    section = str(section or "").lower()

    if is_metadata_only(text):
        return 0.20

    quality = 1.0

    # Very short passages are less likely to provide
    # complete standalone troubleshooting guidance.
    if len(text) < 60:
        quality *= 0.65
    elif len(text) >= 180:
        quality *= 1.05

    # Prefer sections containing actual support guidance.
    if any(term in section for term in GUIDANCE_SECTION_TERMS):
        quality *= 1.12

    # Prefer passages containing actionable instructions.
    if re.search(
        r"\b(step|run|check|verify|configure|restart|"
        r"update|install|remove|replace|contact|retry)\b",
        text,
        re.IGNORECASE,
    ):
        quality *= 1.08

    return min(quality, 1.20)


class KnowledgeRetriever:

    def __init__(self, min_score=DEFAULT_MIN_SCORE):

        self.min_score = min_score
        self.documents = load_documents()
        self.passages = []

        for document in self.documents:

            chunks = split_into_sections(document)

            for chunk in chunks:

                searchable_text = " ".join([
                    document.get("title", ""),
                    document.get("category", ""),
                    document.get("applies_to", ""),
                    chunk["section"],
                    chunk["text"],
                ])

                self.passages.append({
                    "doc_id": document["doc_id"],
                    "title": document["title"],
                    "category": document["category"],
                    "section": chunk["section"],
                    "text": chunk["text"],
                    "searchable_text": searchable_text,
                    "metadata_only": is_metadata_only(
                        chunk["text"]
                    ),
                })

        if not self.passages:
            raise ValueError("No searchable passages found")

        self.vectorizer = TfidfVectorizer(
            lowercase=True,
            strip_accents="unicode",
            ngram_range=(1, 2),
            sublinear_tf=True,
            max_features=30000,
        )

        self.document_matrix = self.vectorizer.fit_transform(
            [p["searchable_text"] for p in self.passages]
        )

    def retrieve(self, query, top_k=5):

        query = str(query or "").strip()

        if not query:
            return []

        if top_k <= 0:
            return []

        query_vector = self.vectorizer.transform([query])

        scores = cosine_similarity(
            query_vector,
            self.document_matrix
        ).flatten()

        candidates = []

        for index, raw_score in enumerate(scores):

            score = float(raw_score)

            if score < self.min_score:
                continue

            passage = self.passages[index]

            quality = passage_quality(
                passage["section"],
                passage["text"],
            )

            # Keep original similarity visible to consumers.
            # Use a separate internal score for ranking.
            ranking_score = score * quality

            candidates.append({
                "index": index,
                "score": score,
                "ranking_score": ranking_score,
                "doc_id": passage["doc_id"],
                "metadata_only": passage["metadata_only"],
            })

        # Sort using content-aware ranking.
        candidates.sort(
            key=lambda item: (
                item["ranking_score"],
                item["score"],
            ),
            reverse=True,
        )

        results = []
        document_counts = {}

        for candidate in candidates:

            # Do not use metadata-only passages as answer candidates.
            if candidate["metadata_only"]:
                continue

            doc_id = candidate["doc_id"]

            count = document_counts.get(doc_id, 0)

            if count >= MAX_PASSAGES_PER_DOCUMENT:
                continue

            passage = self.passages[candidate["index"]]

            results.append(
                RetrievedPassage(
                    doc_id=passage["doc_id"],
                    title=passage["title"],
                    category=passage["category"],
                    section=passage["section"],
                    text=passage["text"],
                    score=round(candidate["score"], 4),
                )
            )

            document_counts[doc_id] = count + 1

            if len(results) >= top_k:
                break

        return results

    def retrieve_ticket(self, ticket, top_k=5):

        query = " ".join([
            str(ticket.get("subject") or ""),
            str(ticket.get("body") or ""),
        ]).strip()

        return self.retrieve(query, top_k=top_k)


if __name__ == "__main__":

    engine = KnowledgeRetriever()

    print("CLOUDSERVE KNOWLEDGE RETRIEVAL")
    print("=" * 50)

    print("Documents:", len(engine.documents))
    print("Indexed passages:", len(engine.passages))

    query = (
        "Our deployment is failing during "
        "dependency resolution after an update."
    )

    print("\nQuery:", query)

    results = engine.retrieve(query)

    for rank, result in enumerate(results, 1):

        print(f"\nRank {rank}")
        print("Document:", result.doc_id)
        print("Title:", result.title)
        print("Section:", result.section)
        print("Similarity score:", result.score)
        print("Passage:", result.text[:350])

    print("\nNo. of retrieved passages:", len(results))
