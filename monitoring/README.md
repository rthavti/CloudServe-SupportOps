# Monitoring

The service exposes Prometheus metrics at `GET /metrics` (or run `python -m src.monitoring` for a metrics-only
endpoint on port 8001).

| Metric | Type | Labels |
|---|---|---|
| `tickets_processed_total` | counter | channel, outcome |
| `guardrail_blocks_total` | counter | guardrail |
| `response_seconds` | histogram | none |
| `intent_confidence` | histogram | none |

1. `python -m src.api`
2. `prometheus --config.file=monitoring/prometheus.yml`
3. In Grafana add the Prometheus data source and import `monitoring/grafana/cloudserve_dashboard.json`.

Panels: tickets per hour by channel and outcome, share answered automatically, latency p50 and p95,
guardrail activations by type, and the confidence distribution (where drift shows first).
Prometheus and Grafana themselves are not bundled and have not been run in this environment; the metrics
endpoint is tested, the dashboard file is not.
