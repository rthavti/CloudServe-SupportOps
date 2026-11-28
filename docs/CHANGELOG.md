# Fixes applied after professor review

| # | Issue found | Fix | Where | Verified by |
|---|---|---|---|---|
| 1 | Router read `labels.must_not_auto_respond` (answer key) | `strip_ground_truth()`; engine never sees `labels`/`history`; router strips again | `src/decision.py`, `src/run_evaluation.py` | `test_routing_ignores_labels`; stripped-label rerun |
| 2 | Routing worse than "always auto-respond", escalation 65% | Policy from dev data only (OOF, group-aware); cost-ratio 2; threshold chosen by safety-margin rule; urgency dropped | `scripts/tune_routing_dev.py`, `models/routing_policy.json`, `src/policy.py` | Agreement 57.5% → 65.0%; escalation 65% → 37.5% |
| 3 | Validation used while building | Peeking scripts moved to `scripts/legacy_validation_peeks/` with warning; policy no longer touches validation; disclosed in README | `scripts/` | grep: no remaining script reads validation |
| 4 | 100% intent accuracy possibly optimistic | Reported separately on 35 non-overlapping tickets | `src/run_evaluation.py` | 100% on unseen text (35/35) |
| 5 | Packaging: caches, backups, no `.env.example`/CI/harness | Removed; added `.env.example`, CI, `evaluation/harness.py`, `prompts/` | repo root | CI file; harness runs |
| 6 | Urgency noise drove routing | Urgency reported, not routed | `src/decision.py` | `test_high_urgency_alone_does_not_force_escalation` |
| 7 | Missing metrics | Calibration, grounding/citation accuracy, fairness, wrong-auto rate, baselines | `src/run_evaluation.py` | `evaluation_metrics.json` |
| 8 | Audit log did not reconcile (420 rows / 87 tickets) | `run_id`, channel, input hash; in-place migration; per-run reconciliation | `src/decision.py` | `test_audit_log_is_run_scoped_and_reconciles`; 80/80 |
| 9 | Guardrail only evaluated when a draft existed | Injection checked on every ticket; patterns widened | `src/decision.py`, `src/run_evaluation.py` | `reports/guardrail_test` |
| 10 | Unreadable input file produced a stack trace | Clean error, exit code 2 | `src/run_evaluation.py` | `test_runner_exits_cleanly_on_unreadable_input` |

## Second pass (this round)

| # | Issue | Action | Outcome |
|---|---|---|---|
| 11 | `blocked_responses: 15` counted tickets that had no draft | Counts only guardrail blocks of existing drafts | Now 0; no-draft tickets reported separately |
| 12 | Urgency reported without a baseline | `urgency_vs_baseline` metric | Model equals the majority baseline (43.75%); documented |
| 13 | Fairness gaps reported without a noise test | Seeded permutation test per attribute | Fluency flagged (p=0.017), not confirmed; others consistent with noise |
| 14 | One fixed operating point | `CLOUDSERVE_POLICY` profiles; conservative profile built from dev data | Validation: 59% escalation, 27% wrong-auto (default: 37.5%, 30%) |
| 15 | My earlier claim "answerability ~55% accuracy" was misleading (balanced weights vs 71-79% base rate) | Re-measured with AUC | AUC 0.65 best case; duplicate-text labels contradict (36 groups) |
| 16 | Tried to fix wrong auto-answers and urgency with better models | Tested intent+channel+text answerability models and 4 urgency variants | No material gain, so **not shipped** (no added complexity for no benefit). Tier/region/fluency deliberately not used as features |

## Not fixed (needs data or a design change)

- **Wrong auto-answers (27-30% of auto-answers on validation).** Not predictable from the supplied fields; development labels contradict themselves. Needs cleaner labels, richer signals, or a generative step with a self-check.
- **Urgency** equals the majority baseline; same cause.
- **Fairness** within 5 points not demonstrated; fluency flagged for re-test on the hidden set.
- **Intent confidence is saturated** after calibration (mean 0.997), so the confidence threshold rarely fires.
- **PRD v2, risk register, report, video, workbooks** are outside this package.
- **Pytest was not installable offline here.** The 52 tests were run with a small stand-in runner (plain tests, parametrize, raises). Run `python -m pytest -q` on your machine to confirm.

## Governance and monitoring gaps closed

| Gap against the Governance Framework and Setup Guide | Change |
|---|---|
| No monitoring | `src/monitoring.py`, `GET /metrics`, `monitoring/prometheus.yml`, Grafana dashboard JSON |
| Risk register missed stale documentation, provider outage, load, cost | R-05 to R-10 added with honest residuals |
| No short/long ticket fairness segment | `ticket_length` segment added; gap 2.7 points |
| No tone/scope guardrail | Commitment patterns block release |
| Grounding only a metric | Runtime grounding check blocks release |
| Missing confidence not guarded | Missing score escalates |
| Decision log lacked alternatives, threshold, versions | Four columns added with in-place migration |
