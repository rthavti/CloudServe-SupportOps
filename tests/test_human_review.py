import csv
import json

import pytest

from scripts import make_rating_sheet, score_human_review as shr


def _rows(h, c, s):
    return [{"sample_id": str(i), "ticket_id": f"T{i}", "hallucination_0_or_1": str(h[i]),
             "citation_supports_claim_0_or_1": str(c[i]), "helpfulness_1_to_5": str(s[i])}
            for i in range(len(h))]


def test_scoring_arithmetic():
    # Test-only fixture values, not review data.
    a = _rows([0, 0, 1, 0], [1, 1, 1, 0], [4, 5, 3, 4])
    b = _rows([0, 1, 1, 0], [1, 1, 0, 0], [4, 4, 3, 5])
    m = shr.score(a, b, "A", "B")
    assert m["hallucination_rate_either_rater"] == 0.5
    assert m["hallucination_agreement"] == 0.75
    assert m["citation_accuracy_both_raters"] == 0.5
    assert m["meets_framework_minimum_sample"] is False


def test_blank_sheet_is_refused():
    a = _rows([0], [1], [4])
    b = _rows([0], [1], [4])
    b[0]["helpfulness_1_to_5"] = ""
    with pytest.raises(ValueError):
        shr.score(a, b, "A", "B")


def test_kappa_perfect_and_chance():
    assert shr.cohen_kappa([0, 1, 0, 1], [0, 1, 0, 1]) == 1.0
    assert shr.cohen_kappa([0, 0, 1, 1], [0, 1, 0, 1]) == 0.0


def test_sheet_generation():
    import tempfile
    from pathlib import Path
    tmp_path = Path(tempfile.mkdtemp())
    res = tmp_path / "r.json"
    tk = tmp_path / "t.json"
    res.write_text(json.dumps({"results": [
        {"ticket_id": "T1", "response_released": True, "released_response": "reply",
         "retrieved_sources": [{"doc_id": "D1", "content": "text"}]}]}))
    tk.write_text(json.dumps([{"ticket_id": "T1", "subject": "s", "body": "b"}]))
    make_rating_sheet.main(["--results", str(res), "--tickets", str(tk), "--n", "5", "--out", str(tmp_path)])
    rows = list(csv.DictReader(open(tmp_path / "rating_sheet_rater_a.csv", encoding="utf-8-sig")))
    assert rows[0]["hallucination_0_or_1"] == "" and rows[0]["system_reply"] == "reply"
