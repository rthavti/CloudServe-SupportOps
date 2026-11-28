# CloudServe AI Support Automation

## Product Requirements Document, Version 2.0

Revised after implementation and evaluation. Evidence snapshot: 28 November 2026, run `20261128T164859Z-f9e60e`
(`reports/evaluation/`, copy in `submission/evidence/`; run id `20261128T164859Z-f9e60e`), 80 validation tickets, default policy profile, 71 automated tests.
`docs/PRD_v1.md` is kept unchanged as the original discovery-based version.

### 1. What changed and why (summary)

| # | Change from v1 | Reason |
|---|---|---|
| 1 | Routing no longer uses urgency | Urgency model equals the majority-class baseline (43.75% vs 43.75%); labels for identical text conflict, so it cannot support a decision. Urgency is still reported. |
| 2 | Routing policy is derived from development data only (cost-ratio rule, per-intent escalation rates) | First build read the validation answer key (`labels.must_not_auto_respond`); that was label leakage and was removed. |
| 3 | Answers are extractive excerpts with `[DOC-ID]` citations; no LLM provider | Local, deterministic, no outage mode, no cost; trade-off is non-tailored wording. |
| 4 | Generation only draws on documents mapped to the predicted intent (`intent_doc_map`, dev data) | Retrieval alone returned plausible but off-topic passages. |
| 5 | Two operating points (balanced default, conservative) | Wrong auto-answers cannot be removed without more escalation; the trade-off is a business choice. |
| 6 | Added runtime guardrails: commitment detection, sentence-level grounding, citation resolution | Promised refunds/credits and unsupported sentences are the highest business risk. Regex checks are defence in depth, not semantic understanding. |
| 7 | Added `/metrics` (Prometheus text) and a JSON API with optional bearer token | Operability; the second review found the API unauthenticated. |
| 8 | Added governance: risk register with named owners (assumed CloudServe staff), fairness audit with permutation test, run-scoped decision log | Requirement 15 of the brief. |
| 9 | Added human-review tooling (rating sheets, scoring, Cohen's kappa) | Hallucination and satisfaction need human raters. The tooling exists; the review has not been done. |

### 2. Functional requirements: original vs implemented

| ID | Requirement (v1) | Status | Implementation and deviation |
|---|---|---|---|
| FR01 | Ingest email, chat, docs comments, forum | Met | `src/ingestion.py`; 4 channels; test coverage. |
| FR02 | Normalise, preserve original text | Met | Original text kept; normalised copy used for matching and overlap checks. |
| FR03 | Classify intent and urgency with confidence | Met for intent; urgency not useful | Intent 100% on 80 (35/35 unseen text). Urgency 43.75%, equals baseline. Confidence saturated (see section 4). |
| FR04 | Ranked, identifiable passages | Met | Section-level TF-IDF cosine, relevance floor 0.03; expected-document hit 98.1% (52/53). |
| FR05 | Deterministic confidence-based routing | Revised | Deterministic policy file; confidence threshold 0.75 rarely fires; decisions driven by intent policy and risk-signal rules. Urgency removed. |
| FR06 | Grounded answers with real citations | Met, revised | Extractive; 642 sentences, 0 unsupported; every citation resolves. Human check not done. |
| FR07 | Detect sensitive content, block unsafe replies | Met, limited | Injection, PII, commitment checks are regular expressions; 0 PII in released replies; not comprehensive. |
| FR08 | Persist every automated decision | Met | SQLite log, 80/80 reconciled for the run; stores alternatives, threshold, policy and system version. |
| FR09 | Process arbitrary input files unattended | Met | `evaluation/harness.py`; malformed ticket is escalated and the batch continues. |
| FR10 | Generate evaluation metrics automatically | Met | `evaluation_metrics.json`, now including reliability table, Brier, log loss. |
| FR11 | Handle provider outages, timeouts, malformed input | Met for what exists | No provider, so outage cases do not apply; malformed input and audit failure fail closed. |
| FR12 | Automated tests | Met | 72 tests; CI workflow runs pytest and the harness. |
| FR13 | (new) Runtime grounding and commitment guardrails | Met, limited | See change 6. |
| FR14 | (new) Metrics endpoint and dashboard definition | Partly met | `/metrics` tested; Prometheus and Grafana configs written but never run together. Counters are in memory and reset on restart. |
| FR15 | (new) HTTP API with access control | Partly met | Bearer token on every endpoint except `/health`; non-loopback host refused without a token; `/decisions` omits reply text. No TLS, no per-user authorisation, no rate limit. |
| FR16 | (new) Governance framework | Met on paper | Risk register R-01 to R-10 with owners assumed for CloudServe and to be confirmed by the company; incident procedure; fairness audit. |

### 3. Success metrics: target vs measured

| Metric (v1 target) | Measured | Status |
|---|---|---|
| Intent classification precision >= 85% | 100% accuracy on 80; 100% on 35 unseen-text tickets | Met on this data. Text is templated, so expect lower on real traffic. |
| Hallucination rate <= 5% | 0 of 642 sentences unsupported (automated, extractive) | **Human rate not measured.** Not verified. |
| Citation accuracy >= 95% | 100% resolve to retrieved passages (automated) | Automated only; human check pending. |
| P95 latency < 3 s | 23 ms in-process (median 15 ms); about 170 ms p95 with 8 concurrent clients, 0 errors in 240 requests | Met for processing time; not customer response time. |
| Zero private data in outbound responses | 0 detected | Met by regex check; not proven. |
| Complete decision-log coverage | 80 of 80 | Met. |
| Cross-group variation < 5 points | Tier 21.7, fluency 31.7 (p=0.017, not significant after correction), region 26.5, channel 11.4, ticket length 2.7 | **Not demonstrated** for tier, fluency, region, channel; groups are small. |

Business measures (not in v1 targets): escalation rate 36.25% (human baseline 58%, goal 30%); routing agreement 66.25% (always-auto baseline 60%);
**15 of 51 automatic replies should have been escalated**; escalation recall 17 of 32. Conservative profile: 35 auto / 45 escalated, 9 of 35 wrong, recall 23 of 32.
First-contact resolution, CSAT and customer response time need live traffic and are not measured.

### 4. Acceptance status

| Criterion | Status |
|---|---|
| A2 ingestion, A3 classification, A4 retrieval, A5 routing, A6 generation, A7 safety, A8 audit, A9 unattended run, A10 metrics, A12 tests | Implemented and evidenced as in section 2. |
| A11 failure handling | Implemented for local components (no model provider). |
| A1 setup | Environment file, requirements, README run steps. |
| Independent human evaluation | **Not completed.** Blank rating sheets only. |
| Hidden test set | Not run (the grade-deciding set is not available to the author). |

### 5. Known limitations

- About 29% of automatic replies are wrong by the labels. All come from tickets labelled "not answerable from documentation"; development data cannot separate them (answerability AUC about 0.65; 36 groups of identical text carry both labels).
- Intent confidence is saturated; ECE 0 on 80 tickets means nothing. The temperature (0.2048) is fitted against one out-of-fold error. See `docs/DETAILED_RESULTS.md` section 4b.
- The validation file was read by diagnostic scripts earlier in the project, so it is not a clean hold-out.
- Regex guardrails miss paraphrased promises and unusual PII formats.
- Risk owners are assumed CloudServe staff, not confirmed people.
- No model provider, no Prometheus/Grafana run, no TLS.

### 6. Open requirements for a next version

1. Two independent human raters score at least 50 replies; publish `human_review_metrics.json`.
2. Run the hidden set once and report it separately from validation.
3. Deploy Prometheus and Grafana and confirm the dashboard panels populate; move counters to a store that survives restarts if needed.
4. Collect cleaner answerability labels or live outcomes to reduce wrong auto-replies.
5. Add TLS termination and per-user authorisation before any network exposure.

### 7. Revision log

| Version | Date | Change |
|---|---|---|
| 1.0 | Initial | Discovery-based requirements (`docs/PRD_v1.md`). |
| 2.0 | 28 Nov 2026 | Revised after implementation and evaluation (this document). |
