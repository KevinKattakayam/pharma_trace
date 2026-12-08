"""Freeze synthetic challenge partitions and compare acquisition policies honestly."""
from eval.multimodal_challenge_v2 import DEVELOPMENT as IMAGE_DEV_V2
from eval.multimodal_challenge_v2 import FROZEN as IMAGE_FROZEN_V2
from eval.multimodal_synthetic import DEVELOPMENT
from eval.multimodal_synthetic import FROZEN as IMAGE_FROZEN
from eval.recovery_challenge_v2 import DEVELOPMENT as RECOVERY_DEV_V2
from eval.recovery_challenge_v2 import FROZEN as RECOVERY_FROZEN_V2
from eval.recovery_challenge_v2 import run as recovery_v2_run
from eval.recovery_simulation import FROZEN as RECOVERY_FROZEN
from eval.recovery_simulation import run


def test_synthetic_image_cases_are_partitioned_and_diverse():
    assert {case[0] for case in DEVELOPMENT}.isdisjoint({case[0] for case in IMAGE_FROZEN})
    assert len({case[0] for case in IMAGE_FROZEN}) == len(IMAGE_FROZEN)
    assert {case[4] for case in IMAGE_FROZEN} >= {"clean", "low_resolution", "blur", "rotation", "glare", "crop"}


def test_recovery_simulation_reports_coverage_and_cost_together():
    assert len({case["id"] for case in RECOVERY_FROZEN}) == len(RECOVERY_FROZEN)
    outcome = run()
    assert outcome["real_user_sessions"] == 0
    for policy in outcome["policies"].values():
        summary = policy["summary"]
        assert len(policy["rows"]) == len(RECOVERY_FROZEN)
        assert 0 <= summary["correct_resolution_coverage"] <= 1
        assert summary["total_cost_units"] >= 0
    assert outcome["policies"]["A2_adaptive"]["summary"]["external_blockers_identified"] == 1


def test_separate_challenge_partitions_and_simulated_metrics():
    assert {case[0] for case in IMAGE_DEV_V2}.isdisjoint({case[0] for case in IMAGE_FROZEN_V2})
    assert len({case[0] for case in IMAGE_FROZEN_V2}) == len(IMAGE_FROZEN_V2)
    assert set(RECOVERY_DEV_V2).isdisjoint({case["id"] for case in RECOVERY_FROZEN_V2})
    outcome = recovery_v2_run()
    assert outcome["real_user_sessions"] == 0
    assert outcome["frozen_cases"] == len(RECOVERY_FROZEN_V2)
    for policy in outcome["policies"].values():
        assert policy["summary"]["total_cost_units"] >= 0
