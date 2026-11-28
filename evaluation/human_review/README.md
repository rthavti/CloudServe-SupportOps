# Human review sheets

`rating_sheet_rater_a.csv` and `rating_sheet_rater_b.csv` are **blank templates**. They hold the same sampled replies (fixed seed), so the two files are
supposed to be identical until someone fills them in. They are not ratings and not evidence of a review.

**Status: human evaluation has not been done. No hallucination or satisfaction score is reported anywhere in this project.**

To run it: give one file to each of two different people. They score independently, without discussion, then:

    python -m scripts.score_human_review --a <sheet A> --b <sheet B> --rater-a "Name A" --rater-b "Name B"

The scorer refuses incomplete sheets, the same name for both raters, and sheets whose ratings are identical on every row (a sign of copying).
It writes `human_review_metrics.json` next to the sheets only when it succeeds.
