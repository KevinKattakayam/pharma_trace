"""Challenge partition and measurement integrity checks, not accuracy claims."""
from eval.identity_challenge_v2 import CASES, run


def test_challenge_partitions_and_metrics_are_explicit():
    names = [case.name for case in CASES]
    assert len(names) == len(set(names))
    assert {case.partition for case in CASES} == {"development", "evaluation"}
    result = run()
    assert result["frozen_evaluation_cases"] >= 20
    assert result["independently_reviewed_real_cases"] == 0
    assert result["false_regulatory_matches"] == 0
    for evaluation in result["evaluation"].values():
        assert evaluation["cases"] == result["frozen_evaluation_cases"]
        assert "false_automatic_merge_rate" in evaluation
        assert "correct_resolution_coverage" in evaluation
        assert "abstention_rate" in evaluation
