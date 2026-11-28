# CloudServe Support Ticket Automation

Capstone project for the Forward Deployed AI Engineering programme, by Raj Kumar Thavti.

CloudServe's support team gets 500+ tickets a week across email, chat, documentation comments and a forum.
This project reads each ticket, works out what it is about, looks up the answer in CloudServe's own
documentation, and then either sends a cited reply or hands the ticket to a person with a draft and the
sources attached. Every decision is written to a log.

It runs locally with scikit-learn and SQLite. There is no API key and no external model.

## Run it

Requires **Python 3.11 or newer** (tested on 3.12 and 3.13). The pinned numpy, scipy and scikit-learn versions do not install on Python 3.10 or older.
The trained models were saved with these exact versions, so keep the pins.

```text
python -m venv .venv
# Windows: .\.venv\Scripts\Activate.ps1      macOS/Linux: source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest tests/ -v
python -m evaluation.harness --input data/validation_tickets.json --output evaluation/results
python -m src.api
```

The harness takes any ticket file as `--input` and writes a metrics report to the `--output` folder.
`python -m src.api` serves `POST /tickets/<channel>` and `GET /metrics` on http://127.0.0.1:8000. Set `CLOUDSERVE_API_TOKEN` to require a bearer token (mandatory for any non-loopback host); there is no TLS.

## How it works

ingest, classify, retrieve, route, generate, validate, audit. Any error or doubt sends the ticket to a human.
Answers are quoted from the documentation with `[DOC-ID]` citations. Details: `docs/ARCHITECTURE.md`.

## Results on the 80 validation tickets

| Measure | Result |
|---|---|
| Answered automatically / escalated | 51 / 29 |
| Intent classification | 100% (80 of 80) |
| Retrieval hit rate | 98.1% |
| Latency p95 (single request) | 23 ms; 8 concurrent clients: about 170 ms, 0 errors |
| Private data in replies | 0 |
| Decisions logged | 80 of 80 |

Known limits: 15 of the 51 automatic replies disagree with the reference route (the answerability labels are
inconsistent), urgency is no better than the majority guess, and fairness across language groups is not
demonstrated. Intent confidence is saturated (every ticket above 0.99), so the 100% and ECE 0 say little about uncertainty handling. Hallucination and satisfaction have not been scored by human raters yet.
Full numbers and caveats: `docs/DETAILED_RESULTS.md`.

## Documentation

- `docs/CloudServe_Project_Report.docx`: full project report
- `docs/IMPLEMENTATION_GUIDE.md`: step-by-step implementation
- `monitoring/`: Prometheus config, Grafana dashboard, metrics notes
- `docs/PRD_v1.md` / `docs/PRD_v2.md`: original and revised requirements, acceptance status
- `docs/ARCHITECTURE.md`: design decisions
- `docs/CHANGELOG.md`: changes made after review
- `docs/RUN_INSTRUCTIONS_WINDOWS.txt`: Windows walkthrough

## Attribution

Libraries: numpy, scipy, scikit-learn, joblib (BSD-3-Clause), pytest (MIT). Course data and specification come
from the programme pack. I used AI assistance (Claude) for the code and the documentation, and reviewed and ran
the results myself.
