# CloudServe Support Ticket Automation: detailed results and design notes

Python 3.12 · scikit-learn · SQLite · no external model provider, no API key.
Evidence snapshot: 28 November 2026, run `20261128T164859Z-f9e60e` (`reports/evaluation/`, copied to `submission/evidence/`). This is the single official snapshot; every figure below comes from it.

The system ingests tickets from four channels, classifies intent and urgency, retrieves knowledge-base
passages, decides **auto-respond vs escalate**, validates the draft, and writes every decision to a
run-scoped SQLite audit log. It fails closed: any error or doubt escalates and nothing is dropped.

## 1. Quick start (Windows PowerShell, macOS or Linux)

```text
python -m venv .venv
# Windows:   .\.venv\Scripts\Activate.ps1        macOS/Linux:  source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest -q                                   # 72 tests
python -m evaluation.harness --input data/validation_tickets.json --output reports/evaluation
```

`--input` accepts any JSON array of tickets in the supplied schema (hidden/unseen files included);
`--output` is a directory. Each run gets a `run_id`; the metrics file reconciles that run's audit rows
against tickets processed. `python -m src.run_evaluation` is the same entry point.
Set `CLOUDSERVE_AUDIT_DB` (see `.env.example`) to write the audit log somewhere else.
Step-by-step Windows instructions with demo tickets: `PROFESSOR_RUN_INSTRUCTIONS.txt`.


### Run the API (single ticket, any channel)

```text
python -m src.api                         # http://127.0.0.1:8000  (CLOUDSERVE_HOST / CLOUDSERVE_PORT to change)
curl -X POST http://127.0.0.1:8000/tickets/email -H "Content-Type: application/json" \
     -d '{"ticket_id":"T-1","subject":"Build fails","body":"Dependency resolution fails after update"}'
curl http://127.0.0.1:8000/decisions/T-1  # audit-log row
curl http://127.0.0.1:8000/health
```

Channels: `email`, `chat`, `docs_comment`, `forum`. Escalations return the drafted summary, retrieved sources and a
plain-language reason. Malformed input returns HTTP 400; a processing error escalates rather than crashing.

## 2. Pipeline

| Stage | Implementation |
|---|---|
| Ingest (`src/ingestion.py`) | One normalised object for email / chat / docs_comment / forum; original text and channel kept; missing fields, odd characters, empty bodies handled |
| Classify (`src/classification.py`) | TF-IDF + logistic regression, group-aware CV, sigmoid calibration, then **temperature scaling** fitted out-of-fold on development data; top-3 alternatives recorded; low-confidence fallback |
| Retrieve (`src/retrieval.py`) | TF-IDF/cosine over section-level passages, relevance floor, returns nothing rather than something irrelevant; IDs resolve to the corpus |
| Route (`src/decision.py`, `src/policy.py`) | Deterministic policy from `models/routing_policy.json` + independent regex risk signals + calibrated-confidence threshold; reason text for every decision |
| Generate | **Extractive**: verbatim passages from the best-matching document with `[DOC-ID]` citations. No LLM (see section 6) |
| Validate | Prompt-injection patterns (10), PII patterns (email/phone/API key), citation resolution; blocks release; injection is checked even when no draft exists |
| Audit | `decisions` table: `run_id`, channel, input hash, action, reason, intent/urgency + confidence, sources, guardrail result, draft |

## 3. What was fixed after review (see `docs/CHANGELOG.md`)

1. **Label leakage removed.** Routing used to read `labels.must_not_auto_respond`. Ground truth (`labels`, `history`) is now
   stripped before any engine call and used only for scoring. Regression test: `test_routing_ignores_labels`.
2. **Routing policy derived from development data only** (`python -m scripts.tune_routing_dev`, validation never read).
3. **Confidence calibrated.** Out-of-fold intent ECE 0.239 -> 0.003 (temperature 0.205). Intent confidence is now near 1.0 for almost
   every ticket, so the 0.75 confidence threshold rarely fires; unclear tickets are caught by the `unclear_request` intent instead.
4. **Urgency removed from routing.** It does not beat a majority-class baseline (section 4).
5. **Audit log reconciles per run** (`run_id`, in-place migration of old databases).
6. **Validation-peeking scripts quarantined** in `scripts/legacy_validation_peeks/` and flagged.
7. **Metrics corrected and extended:** accuracy on unseen text, calibration, grounding/citation accuracy, urgency vs baseline, wrong-auto rate,
   always-auto/always-escalate baselines, fairness with a permutation test. The old "blocked responses" figure counted tickets with no draft;
   it now counts only guardrail blocks.
8. **Two selectable operating points** (balanced default, conservative) via `CLOUDSERVE_POLICY`.
9. **Packaging:** `.env.example`, `.github/workflows/ci.yml`, `evaluation/harness.py`, `prompts/`, caches and backup copies removed, 72 tests.

## 4. Results: single default-profile run on `validation_tickets.json` (80 tickets), 28 Nov 2026

Validation was used for reporting only; policy values come from development data. Earlier in the project the validation file was read by
diagnostic scripts (now quarantined), so it is not a fully untouched hold-out. The grade-deciding hidden set is.

| Measure | Result |
|---|---|
| Processed / failures / audit rows for the run | 80 / 0 / 80 (reconciled) |
| Intent accuracy, all 80 / on the 35 tickets with unseen text | 100% / 100% |
| Intent calibration (ECE, n=80) | 0.000, uninformative: every ticket has confidence above 0.99 (see section 4b) |
| Urgency accuracy vs majority-class baseline | 43.75% vs 43.75%: **does not beat baseline**; low-urgency recall 0% |
| Retrieval expected-document hit | 98.1% (52/53) |
| Auto-responded / escalated | 51 / 29 (escalation rate 36.25%; human baseline 58%, target 30%) |
| **Routing agreement with expected route** | **66.25%** (always-auto-respond baseline 60.0%) |
| **Wrong auto-responses (should have escalated)** | **15 of 51 (29.4%)** |
| Escalation recall | 53.1% (17 of 32) |
| Guardrail blocks of existing drafts | 0 (15 tickets had no draft and were escalated) |
| Unsupported claims / citation accuracy | 0% / 100% (extractive, by construction) |
| Private data in released responses | 0 |
| Processing latency, median / p95 | 15 ms / 23 ms (local; not customer response time). Concurrent smoke test, 8 clients x 240 requests (`scripts/load_test.py`, `reports/load_test.json`): 0 errors, 59 requests/s, median 131 ms, p95 about 170 ms. Not an availability or capacity test. |

**Conservative profile** (`CLOUDSERVE_POLICY=models/routing_policy_conservative.json`, cost ratio 3, also derived from development data only),
same file: 35 auto / 45 escalated (56.25% escalation), agreement 61.25%, wrong auto-responses 9 of 35 (25.7%), escalation recall 71.9% (23 of 32).
Reported for transparency; the default was chosen before looking at it and was not switched on validation results.

### 4b. Confidence calibration: what the numbers do and do not show

On the 80 validation tickets every intent confidence is above 0.99 and every intent is correct, so ECE, Brier score and log loss are all 0.
That is a ceiling, not evidence of good uncertainty handling: a confidence that never varies cannot separate right from wrong. The same holds on
the 35 tickets with unseen text. The per-bin tables are in `calibration.detail_all` and `calibration.detail_unseen_text` of `reports/evaluation/evaluation_metrics.json`.

Why the temperature is 0.2048 (`python -m scripts.analyze_calibration_dev`, development data only, `reports/calibration_dev_analysis.json`):
the one-vs-rest sigmoid probabilities are normalised over 25 classes, so the top probability is diluted (mean 0.76) although the top class is almost
always correct. Out-of-fold, raw Brier 0.0738 and log loss 0.292 become 0.0040 and 0.0082 after scaling. But 499 of 500 out-of-fold predictions
are correct, so the temperature is fitted against a single error. It is weakly determined and the templated text makes the task easy. That one error
did receive low confidence (0.39), which is encouraging but is one case. The 0.75 confidence threshold therefore almost never fires;
unclear tickets are caught by the `unclear_request` intent and the risk-signal rules instead. Re-test calibration on the hidden set.

The commitment and PII checks are regular expressions. They are a defence-in-depth layer (the replies are extractive documentation excerpts), not a semantic promise detector.

### Fairness (condition: under 5 points between groups)

| Attribute | Validation gap (n per group) | Permutation p | Development out-of-fold gap |
|---|---|---|---|
| customer tier | 21.7 pts (8 to 42) | 0.38 | 2.9 pts (83 to 253) |
| language fluency | 31.7 pts (19 / 61) | 0.017 | 0.3 pts (120 / 380) |
| region | 26.5 pts (7 to 27) | 0.47 | 7.4 pts (60 to 170) |
| channel | 11.4 pts (11 to 31) | 0.89 | 6.3 pts (55 to 212) |

The 5-point condition is **not shown to hold** for any attribute. Only fluency is statistically flagged on validation (p = 0.017), but four attributes
were tested (correction threshold 0.0125), it does not reproduce on the 120 non-fluent development tickets, and it is driven by label mix:
58% of the 19 non-fluent validation tickets are labelled "escalate" against 34% of fluent ones. Treat it as a flag to re-test on the hidden set, not a confirmed finding.
The system does not use customer tier, region or fluency as inputs.

### Interpretation (read this)

- **Real gain:** escalation fell from 65% to 36.25% and agreement rose from 57.5% to 66.25% once the answer key was removed and a policy was derived honestly.
- **Real weakness, and why it is not fixed here:** 30% of auto-answers are wrong. All 15 are tickets labelled "not answerable from documentation" with no must-not-respond flag.
  Development data cannot tell these apart from answerable ones: intent plus channel plus text reaches AUC 0.65 out-of-fold (0.5 = chance), and
  36 groups of identical text and metadata are labelled both answerable and not. Escalating more only shrinks the wrong share slowly
  (development out-of-fold: 19% at 31% escalation, 15% at 50%, 10% at 68%). The trade-off is a business decision, not a bug.
- **Urgency:** no variant tested (text, keywords, metadata, balanced or not) exceeded 50% out-of-fold against a 45% majority baseline; labels are
  contradictory for identical text (about 68% ceiling). Urgency is reported, not used.
- **Not measured:** first-contact resolution, CSAT, repeat contacts and customer response time need live outcomes; historical values in the data are not automation results.

## 5. Failure handling (A11)

Covered by tests and the evidence runs: empty retrieval returns `[]`; malformed ticket inside a batch is escalated and the batch continues
(`reports/a11_failure_test`); unreadable/invalid input file exits with code 2 and a one-line error; UTF-8 BOM accepted; missing policy file falls back to
conservative defaults; audit failure withholds the response. Because there is no model provider, provider timeout/rate-limit/outage cases do not apply to this build.

## 6. Design decision: no LLM

The brief suggests LangChain/Chroma/OpenRouter. This build is fully local and deterministic: no cost, no outage risk, no hallucination risk, reproducible runs.
The price is that answers are verbatim documentation excerpts, not tailored replies, and the citation and unsupported-claim metrics are trivially satisfied.
Prompts would live in `prompts/` if a generator is added; the grounding check in `src/run_evaluation.py` already applies unchanged.

## 7. Known limitations

- Answerability labels are partly self-contradictory in the development data, which caps routing quality (section 4).
- Urgency model equals the majority-class baseline; low-urgency class is never predicted correctly.
- Retrieval score is a ranking signal, not proof a passage supports every statement.
- Regex guardrails (injection, PII) are not comprehensive.
- Validation set was seen by diagnostic scripts earlier in the project.
- Fairness within 5 points is not demonstrated for any attribute; validation groups are too small to conclude, and fluency is flagged for re-test.
- Human hallucination and satisfaction scores have not been measured (see `evaluation/human_review/README.md`). The report, risk register and `docs/PRD_v2.md` are in `docs/`; there is no video.

## 8. Layout

```text
src/            ingestion, classification, retrieval, policy, decision (route/generate/validate/audit), run_evaluation
evaluation/     harness.py (entry point)
scripts/        tune_routing_dev.py (policy + calibration, dev data only), analysis scripts, legacy_validation_peeks/
models/         intent_model.joblib, urgency_model.joblib, routing_policy.json (default), routing_policy_conservative.json
data/           supplied datasets, custom_test/ (demo, A11 failure and guardrail tickets)
reports/        evaluation/, evaluation_conservative/, custom_test/, a11_failure_test/, guardrail_test/, routing_tuning_dev.json, cloudserve_audit.db
submission/     evidence/ (copy of the final validation run)
tests/          72 tests (conftest routes test runs to a temp audit DB)
.github/        ci.yml
```

Retrain (optional): `python -m src.classification` then `python -m scripts.tune_routing_dev`.

## Documentation

* `docs/IMPLEMENTATION_GUIDE.md`: step-by-step implementation, results, governance register, limitations.
* `docs/CloudServe_Project_Report.docx`: full editable project report with figures and appendices.
* `docs/ARCHITECTURE.md`: diagram, design decisions and rejected alternatives, failure conditions.
* `docs/PRD_v1.md`: original requirements.
* `docs/PRD_v2.md`: revised requirements after implementation and evaluation (acceptance status, changes, reasons).
* Third-party libraries: numpy, scipy, scikit-learn, joblib (BSD-3-Clause), pytest (MIT). No third-party code is copied into this repository.

## Human review (hallucination and satisfaction)

These need two independent human raters; no scores are included until real raters supply them.
See `docs/IMPLEMENTATION_GUIDE.md` section 14 for the three-command procedure
(`scripts/make_rating_sheet.py`, `scripts/score_human_review.py`).
