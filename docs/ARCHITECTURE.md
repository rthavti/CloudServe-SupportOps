# Architecture

```mermaid
flowchart LR
  A[Email / Chat / Docs comment / Forum] --> B[Ingest<br/>normalise + keep original text]
  B --> C[strip ground truth<br/>labels, history]
  C --> D[Classify<br/>intent + urgency, calibrated confidence, top-3 alternatives]
  C --> E[Retrieve<br/>TF-IDF/cosine over section passages, relevance floor]
  D --> F[Route<br/>policy + risk signals + confidence threshold]
  E --> F
  F --> G[Generate<br/>extractive, DOC-ID citations]
  G --> H[Validate<br/>injection, PII, citations]
  H -->|passed + auto_respond| I[Release reply]
  H -->|blocked or escalate| J[Escalate with draft + sources + reason]
  I --> K[(SQLite audit log, run-scoped)]
  J --> K
  K --> L[Metrics report<br/>volume, business, technical, governance]
```

## Design decisions and rejected alternatives

| Decision | Chosen | Rejected | Why |
|---|---|---|---|
| Model provider | None (local scikit-learn, extractive answers) | Hosted LLM via OpenRouter/Groq | The spec permits local models; no key, no outage mode (A11), zero cost, deterministic output, hallucination rate is structurally near zero because every sentence is a verbatim passage. Cost: answers are less fluent and cannot synthesise across documents. |
| Classifier | TF-IDF + logistic regression, sigmoid calibration, temperature scaling | Fine-tuned transformer | Small corpus (500 dev tickets); calibration matters more than raw accuracy because routing depends on confidence. |
| Retrieval | TF-IDF/cosine over section-level passages | Dense embeddings + Chroma | Corpus is small and vocabulary-specific; sparse retrieval hit rate is 98.1%. No download of embedding weights at install time. |
| Routing | Deterministic policy file derived from development data only | LLM judgement; labels from the ticket | Determinism (same input, same decision), auditability, no answer-key leakage. |
| Audit | SQLite, one row per decision, `run_id` scoped | Flat log files | Exact reconciliation of decisions against tickets processed. |
| API | Standard-library `http.server` | FastAPI | No extra dependency; installs cleanly offline. A FastAPI wrapper is a drop-in replacement over `handle_ticket`. |

## Fail-closed behaviour

Any exception during classification, retrieval, generation or validation produces an escalation, never an exception to the caller and never a dropped ticket. Missing/corrupt policy file falls back to the conservative defaults. An unreadable input file exits with code 2 and a one-line message.

## Failure conditions (A11)

| Condition | Behaviour |
|---|---|
| No retrieval hit | Escalate with reason "no sufficiently relevant guidance" |
| Provider timeout / outage / rate limit | Not applicable: no external provider. Documented as an intentional design choice. |
| Malformed ticket | Normalised with defaults; empty body escalates |
| Prompt injection in ticket text | Detected by 10 patterns; ticket escalated; activation recorded by type |
| Corrupt audit DB / policy | Fail closed (escalate / defaults) |
