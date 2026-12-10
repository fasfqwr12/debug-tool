"""完整三段回放逐帧事实的聚焦契约。

只校验公共 DLL 已输出事实及 Controller 动作的对应关系，不在测试中复制算法。
"""

from __future__ import annotations

from core.tof_platform.synthetic_smoke_service import run_synthetic_stp1


def test_recursive_replay_exposes_native_frame_facts_after_decision_commit() -> None:
    payload = run_synthetic_stp1()
    replay = payload["recursive_replay"]
    frames = replay["frame_traces"]

    assert replay["status"] == "DONE"
    assert replay["consumed_frames"] == {"S0": 1, "S1": 1, "S2": 1}
    assert replay["pipeline_steps"] == 3
    assert len(frames) == replay["pipeline_steps"]
    assert [item["stage_id"] for item in frames] == [0, 1, 2]
    assert [item["capture_sequence"] for item in frames] == [1, 2, 3]
    assert all(item["native_pipeline_proof_sha256"] for item in frames)

    # 动作必须取自 STAGE_DECIDE 提交后的公共输出，而不是 ANALYSIS_READY 的 NONE。
    assert [item["controller_action"] for item in frames] == [5, 6, 7]
    assert [item["controller_action"] for item in frames] == [
        item["action"]["code"] for item in replay["controller_trace"]
    ]
    assert [item["action"]["name"] for item in replay["controller_trace"]] == [
        "GOTO_S1", "GOTO_S2", "NO_TARGET"
    ]

    for item in frames:
        assert item["accumulation_total"] == 1
        assert item["candidate_count"] == 1
        assert item["selected_target"]["valid"] is True
        assert item["selected_target"]["physical_peak_q16_bins"] > 0
        assert item["raw_distance_mm"] == item["solved_distance_mm"]
        assert item["policy_input"]["feature_valid_mask"] != 0
        assert item["policy_input"]["strength_norm_q16"] >= 0

    assert replay["release_eligible"] is False
    assert payload["qualification"] == {
        "T1": "NOT_RUN", "V1": "NOT_RUN", "F1": "NOT_RUN"
    }
