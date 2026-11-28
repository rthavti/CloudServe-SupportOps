"""Documents and evidence must point at one evaluation run."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run_id(path):
    return json.load(open(path, encoding="utf-8"))["run"]["run_id"]


def test_submission_evidence_matches_reports_run():
    assert _run_id(ROOT / "reports/evaluation/evaluation_metrics.json") == \
        _run_id(ROOT / "submission/evidence/evaluation_metrics.json")


def test_detailed_results_cites_the_official_run():
    rid = _run_id(ROOT / "submission/evidence/evaluation_metrics.json")
    assert rid in (ROOT / "docs/DETAILED_RESULTS.md").read_text(encoding="utf-8")
    assert rid in (ROOT / "docs/PRD_v2.md").read_text(encoding="utf-8")


def test_load_test_smoke():
    from scripts.load_test import run
    out = run(clients=2, requests=6)
    assert out["completed"] == 6 and out["errors"] == 0
