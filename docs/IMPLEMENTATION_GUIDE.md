# CloudServe Support Ticket Automation: step-by-step implementation guide

Version evidence date: 28 November 2026. Everything below is reproducible from this repository.

## 0. Problem and success definition

CloudServe's support queue handles four channels (email, chat, documentation comments, forum). Baseline: 42% first contact resolution (FCR), 58% escalation, 8 to 12 hours to first reply. Targets: FCR 60%+, escalation 30% or less, reply under 5 minutes, zero private data in outbound text, decision logging with complete coverage, calibrated confidence, under 5 points variation across customer groups.

Acceptance criteria A1 to A12 (build specification) drive the work; the traceability and acceptance status are in `docs/PRD_v2.md`.

## 1. Environment setup

1. Install Python 3.12 or newer.
2. `python -m venv .venv` and activate it (`.\.venv\Scripts\Activate.ps1` on Windows, `source .venv/bin/activate` elsewhere).
3. `python -m pip install -r requirements.txt` (numpy, scipy, scikit-learn, joblib, pytest, all pinned).
4. Optional: copy `.env.example` to `.env`. The only variable is `CLOUDSERVE_AUDIT_DB`. No API key is needed.
5. Verify: `python -m pytest -q` (71 tests pass).

## 2. Data and discovery (Stage 1 and 2)

1. Load `data/development_tickets.json` (500 tickets), `data/validation_tickets.json` (80), `data/documentation.json` (corpus). The hidden set (120) is never distributed.
2. Run `python scripts/analyze_data.py` (outputs stored in `reports/discovery_metrics.json`): intent mix, channel mix, urgency mix, and the finding that answerability labels contradict each other for near-identical text (hence the ceiling documented in section 8).
3. Findings that shaped the design: (a) intent is almost perfectly recoverable from text; (b) urgency is barely recoverable (43.75% = majority baseline); (c) whether a ticket should be auto-answered does not follow from intent alone; (d) some intents carry risk that must always go to humans.

## 3. Ingestion (`src/ingestion.py`)

1. `normalize_ticket(raw)` returns a `NormalizedTicket` with ticket id, channel, subject, body, timestamps, customer metadata.
2. Original text and channel are preserved; whitespace and odd characters are cleaned only in a derived field.
3. Missing id gets a deterministic `AUTO-<sha256>` id; empty body is allowed (the ticket escalates later); non-dict input raises a handled error that the batch runner converts to a logged escalation.
4. `load_tickets(path)` reads a JSON array and fails with exit code 2 and a clear message when unreadable.

## 4. Classification (`src/classification.py`)

1. Text is normalised (`normalize_text`) and vectorised with TF-IDF (word n-grams).
2. Logistic regression is trained for intent and for urgency.
3. Cross-validation uses `StratifiedGroupKFold` with groups built from normalised text, so near-duplicate tickets never sit in both train and test folds.
4. Probabilities are calibrated with sigmoid calibration, then **temperature scaling** (intent T = 0.2048, urgency T = 0.8748) fitted on out-of-fold predictions. Intent expected calibration error dropped from 0.239 to 0.003.
5. Each result records the top-3 alternatives and confidences. A defined fallback (`unclear_request`, confidence 0) is returned instead of raising.
6. Models are saved to `models/*.joblib`; retrain with `python -m src.classification`.

## 5. Retrieval (`src/retrieval.py`)

1. The documentation corpus is split into **section-level passages** (headings define boundaries) so a citation points at a coherent unit of guidance.
2. TF-IDF vectors plus cosine similarity rank passages. A relevance floor discards weak matches: the retriever returns nothing rather than something irrelevant.
3. Every result carries `doc_id`, section, score and text; `doc_id` resolves to the real corpus, which is what validation checks.
4. Measured retrieval hit rate on answerable validation tickets: 52 of 53 (98.1%).

## 6. Routing (`src/decision.py`, `src/policy.py`)

1. **Ground truth stripped first.** `strip_ground_truth` removes `labels` and `history` before the engine sees a ticket. A test proves that changing labels never changes the decision.
2. **Policy file** `models/routing_policy.json` is derived from development data only by `scripts/tune_routing_dev.py`. It never reads validation data.
3. Decision order: always-escalate intents (compliance_request, feature_request, security_incident, unclear_request); prior-risk intents (configuration_help, database_issue, performance_degradation); independent risk-signal regexes on the text (breach, legal, outage and similar); calibrated intent confidence below 0.75; no retrieved sources. Anything else auto-responds.
4. The escalation threshold follows a cost rule: escalate an intent when its development escalate rate exceeds 1 / (1 + cost_ratio). Default cost ratio is 2 (a wrong auto-reply costs twice a needless escalation); `--cost-ratio 3` produces the conservative profile.
5. Each decision stores a reason in plain language and the full list of triggered reasons.
6. Select a profile at run time with `CLOUDSERVE_POLICY=models/routing_policy_conservative.json`.

## 7. Generation and validation

0. **Intent and document must agree.** `scripts/build_intent_doc_map.py` learns from development data which documents answer which intent (a document must do so at least twice). Generation only quotes a document linked to the predicted intent and otherwise escalates. This was added after reading 50 released replies and finding a billing article sent for a sign-in problem and a "revoke all keys" article sent for a permissions question (see section 16).

1. **Generation is extractive**: the best-matching document's relevant passages are quoted with `[DOC-ID]` citations. No LLM is called, so customer text cannot redirect the system; ticket content is only ever used as a query.
2. If nothing relevant exists the engine returns no answer; `process_ticket` escalates with the reason "no sufficiently relevant guidance".
3. Output structure is a dict: `answer`, `citations`, `sources` (parseable, tested).
4. **Validation runs on every draft** before release: ten prompt-injection patterns on the customer text; PII patterns (email, phone, API-key shapes) on the outbound text; every `[DOC-ID]` must resolve to a retrieved passage. Any failure blocks release and escalates. Activations are recorded by type.
5. Escalations carry the draft, sources and reason so a human starts from a prepared case.

## 8. Audit log and metrics

1. `initialize_database()` creates the `decisions` table (`run_id`, channel, input SHA-256, action, reason, intent, urgency, confidences, source ids, validation JSON, draft). Older databases are migrated in place.
2. Every ticket writes exactly one row, including failures.
3. `src/run_evaluation.py` runs the whole file unattended, then writes `evaluation_metrics.json`, `evaluation_results.json`, `ticket_results.csv`.
4. Metrics produced by code: Volume (processed, auto, escalated, blocked); Business (system first contact resolution, escalation rate, mean and median response time, plus historical baselines); Technical (per-class precision and recall and F1, retrieval hit rate, latency median and p95, calibration table and ECE, grounding); Governance (decisions logged, reconciliation by `run_id`, guardrail activations by type, PII detections); Fairness (gaps by tier, region, fluency, channel with a seeded permutation test).

## 9. API (`src/api`)

`python -m src.api` starts a JSON service on 127.0.0.1:8000. `POST /tickets/<channel>` processes one ticket, `GET /decisions/<ticket_id>` reads the audit row, `GET /health` reports liveness. Set `CLOUDSERVE_API_TOKEN` to require `Authorization: Bearer <token>` on every endpoint except `/health`; the server refuses to bind a non-loopback host without a token. `GET /decisions/<id>` returns audit metadata only (no reply text or passages). There is no TLS; use a TLS proxy before any network exposure. See README for curl examples.

## 10. Testing and CI

* `python -m pytest tests/ -v` runs 71 tests: ingestion, retrieval, decision logic, label-ignoring, determinism, fail-closed policy, audit scoping and migration, guardrails, malformed batch, unreadable input, permutation test, API.
* `.github/workflows/ci.yml` installs requirements and runs the suite on every push and pull request. No secrets are used.

## 11. End-to-end run

`python -m evaluation.harness --input <tickets.json> --output <dir>` (or `python -m src.run_evaluation`). One command, no intervention, every ticket accounted for.

## 12. Results (validation set, 80 tickets, default policy)

| Measure | Baseline | Target | Achieved | Confidence in figure |
|---|---|---|---|---|
| System first contact resolution (auto-closed share) | 42% | 60% | 63.75% (51/80) | Low: closure is not verified; 15 of 51 auto-sent tickets disagree with the reference route |
| Escalation rate | 58% | 30% or lower | 36.25% (29/80) | Moderate |
| Mean time to first reply | 8 to 12 h | under 5 min | 0.014 s median in-process | High for compute time, not for real-world queueing |
| Intent precision and recall | n/a | 85% | 100% (80/80; 35/35 on text unseen in development) | Moderate: labels look templated; may not transfer |
| Retrieval hit rate | n/a | n/a | 98.1% | Moderate |
| Latency p95 | n/a | under 3 s | 23 ms (about 170 ms with 8 concurrent clients) | High |
| Private data in outbound text | n/a | 0 | 0 | High on the patterns scanned |
| Route agreement with reference | 60% (always auto) | n/a | 66.25% | Low to moderate; n = 80 |
| Calibration (intent ECE) | n/a | within 5 points | 0.003 on out-of-fold; confidence saturated at 0.997 mean on validation | Calibrated but uninformative for routing |
| Cross-group variation | n/a | under 5 points | Not demonstrated; fluency gap flagged (p = 0.017); ticket length passes (2.7 points) | Low |
| Decision logging | n/a | complete | 80/80 reconciled by run_id | High |
| Hallucination rate, satisfaction | n/a | 5% / 4.0 | Not yet measured: awaiting two human raters (section 14) | n/a |

**The figures above should be treated with caution because** the validation set is 80 tickets, the answerability labels contradict each other for near-identical tickets (best AUC 0.65), urgency is no better than the majority baseline, intent labels appear templated, and nothing here measures real customers. The 30% wrong auto-send rate is a data ceiling, not a bug; the conservative profile (35 auto, 45 escalated, 9 of 35 wrong) trades automation for safety.

## 13. Governance and risk register

| ID | Risk | Likelihood | Impact | Control | Residual | Owner (role) |
|---|---|---|---|---|---|---|
| R-01 | Confident, wrong reply | High | High | Policy escalation lists, confidence floor, intent/document check, conservative profile | Material | Lakshmi Prasanna (Support lead) |
| R-02 | Private data in a reply | Low | Severe | Outbound scan; quoted public documentation | Low | Venkat Rao Gadde (Security lead) |
| R-03 | Ticket text treated as instruction | Medium | High | Ten injection patterns; ticket text only used as a query | Low | Srinivas Reddy (Engineering) |
| R-04 | Worse service for some groups | Medium | High | Permutation-tested fairness report; length, tier, fluency, region, channel | Fluency gap flagged | Lakshmi Prasanna (Support lead) |
| R-05 | Documentation goes stale | High | Medium | No automated control; review cadence; every reply cites its document | Open | Harika Chowdary (Documentation owner) |
| R-06 | Provider unavailable | n/a | n/a | No external provider; fail closed; /health and /metrics | Low | Srinivas Reddy (Engineering) |
| R-07 | Latency under load | Low | Medium | p95 23 ms single request, about 170 ms with 8 concurrent clients (0 errors in 240 requests); `response_seconds` histogram; no sustained or availability test | Not tested under load | Srinivas Reddy (Engineering) |
| R-08 | Cost with volume | Low | Low | No per-ticket model charge | Low | Ramesh Babu Nalla (Engineering lead) |
| R-09 | Reply makes a commitment | Low | High | Commitment guardrail blocks release | Low | Lakshmi Prasanna (Support lead) |
| R-10 | Credential exposed publicly | Medium | Severe | Risk-signal patterns escalate | Low | Venkat Rao Gadde (Security lead) |

Owners are assumed staff of the fictional client CloudServe, one per role; CloudServe would confirm them before go-live.

Guardrails that block release: prompt injection, private data, commitments (tone and scope), runtime grounding, citation resolution, and a missing-confidence floor.

Decision log: one row per ticket with run id, channel, input hash, action, reason, predicted intent and urgency with confidences, alternatives, threshold applied, policy provenance, system version, sources, validation result and draft.

Monitoring: `GET /metrics` (Prometheus text), `monitoring/prometheus.yml`, `monitoring/grafana/cloudserve_dashboard.json`. The endpoint is tested; Prometheus and Grafana were not run here.

Incident procedure: freeze auto-respond by pointing `CLOUDSERVE_POLICY` at a policy whose `always_escalate_intents` lists every intent; pull affected rows by `run_id`; review drafts; retune.

## 14. Limitations and next steps

**Limitations, in order of consequence**

1. **Answerability labels are inconsistent.** Near-identical tickets carry opposite auto-answer labels (best AUC 0.65), so roughly 30% of auto-sent replies disagree with the reference route. More modelling cannot fix this; relabelling can.
2. **Urgency is not predictable from the data** (43.75%, equal to the majority class), so it is reported but not used for routing.
3. **Fairness within 5 points is not demonstrated.** The language-fluency gap is flagged (p = 0.017) and untested for causes.
4. **Intent labels look templated.** 100% accuracy on validation (35/35 on text unseen in development) should not be expected on real traffic.
5. **Confidence is saturated** (mean 0.997), so the threshold rarely separates tickets; routing is driven by the policy rules.
6. **Extractive answers are rigid.** They quote documentation and cannot combine documents or rephrase for the customer. This is the price of near-zero hallucination.
7. **Small sample.** 80 validation tickets; one hidden-set run is expected.
8. **Hallucination and satisfaction are not yet measured.** The framework requires two independent human raters on at least 50 replies. The repository contains the full procedure but no scores, because none have been collected. The automated grounding check (every sentence quoted from a cited passage) is a regression test, not a substitute.

**Human review procedure (to be run by two real raters)**

1. `python -m scripts.make_rating_sheet --results reports/evaluation/evaluation_results.json --tickets data/validation_tickets.json --n 60 --out evaluation/human_review` writes `rating_sheet_rater_a.csv` and `rating_sheet_rater_b.csv`.
2. Each rater fills their own sheet alone: hallucination (1 if any claim is not in the cited passages), citation supports claim (0/1), helpfulness 1 to 5.
3. `python -m scripts.score_human_review --a ... --b ... --rater-a "<name>" --rater-b "<name>"` reports hallucination rate, citation accuracy, mean helpfulness, raw agreement and Cohen's kappa, and refuses incomplete sheets.
4. Copy the figures, the rater names and the date into the report. Only 50 replies are released on the 80-ticket validation file; use the development file for a larger pool.

**Next steps:** relabel answerability with one rubric; run the human review; put a grounded language model behind the same validator for fluency; track repeat contacts; schedule retuning and a fairness review.

## 16. Review of released replies (change log)

Reading the 50 released validation replies end to end found three defects that label-based metrics missed:

| Ticket | Problem | Fix | Result |
|---|---|---|---|
| VAL-0052 (cannot sign in) | Billing steps sent; billing and auth passages tied at 0.116 and generation took the maximum | Intent-document map restricts sources | Now receives the account-lock steps |
| VAL-0019 (member cannot open project) | "Revoke all API keys immediately" sent | Same map | Now receives the effective-permissions steps |
| VAL-0039 (key pushed to public repo) | First fix made this worse: scope-check steps instead of revoke | Added risk-signal patterns for credentials pushed or posted publicly | Escalates to a human |

Before and after on the 80 validation tickets: intent-document mismatches among released replies 3 to 0; route agreement 65.0% to 66.25%; auto-sent 50 to 51; wrong auto-sends unchanged at 15, because that figure is bounded by the inconsistent answerability labels, not by reply quality. The fixes were made after looking at validation replies, so the validation set is no longer a clean hold-out for them; the hidden set is the unbiased test.

Still open: VAL-0037 asks whether backups are replicated outside the region and receives the region-setting steps; the corpus has no backup-replication passage and the extractive generator cannot say that the documentation does not cover the point. Retrieval scores are low overall (about 0.1 to 0.16 for the top passage), so the 98.1% hit rate is a ranking figure, not a statement of confidence.

## 15. Repository map

`src/` application, `evaluation/` harness, `scripts/` tuning and discovery, `models/` artefacts and policies, `data/` samples, `reports/` generated evidence, `tests/`, `docs/`, `prompts/` (documents that no LLM prompts exist), `.github/workflows/ci.yml`.
