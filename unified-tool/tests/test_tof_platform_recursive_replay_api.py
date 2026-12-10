"""统一 ToF 工作台完整三段合成状态机的聚焦纵向测试。

本测试只证明候选 Profile/Delta、完整 FrameBundle、公共 DLL Pipeline、
Controller 与 Trace 接口闭合；合成数据永久不能证明 T1/V1/F1 或测距性能。
"""

from __future__ import annotations

from core.tof_platform.synthetic_smoke_service import run_synthetic_stp1


def test_synthetic_training_also_runs_complete_framebundle_controller_replay():
    payload = run_synthetic_stp1()

    assert payload["success"] is True
    assert payload["release_policy"] == "NEVER"
    assert payload["release_eligible"] is False
    assert payload["device_connected"] is False
    assert payload["database_written"] is False

    replay = payload["recursive_replay"]
    assert replay["status"] == "DONE"
    assert replay["evidence_scope"] == "CONTROL_AND_INTERFACE_ONLY"
    assert replay["release_eligible"] is False
    assert replay["input"] == {
        "contract": "FrameBundleRecord-v2 / COMMITTED / S0S1S2",
        "bundle_count": 1,
        "frames_per_stage": 1,
        "actual_accumulation_pattern": [1],
    }
    assert replay["profile_binding"]["training_delta_sha256"] == payload["delta"]["sha256"]
    assert replay["profile_binding"]["replay_delta_sha256"] == replay["profile_binding"]["delta_package_sha256"]
    assert replay["profile_binding"]["replay_baseline_kind"] == "SYNTHETIC_SINGLE_FRAME_CONTROLLER_SMOKE"
    assert replay["profile_binding"]["acquisition_profile_hash"]
    assert replay["profile_binding"]["applied_profile_hash"]
    assert replay["pipeline_steps"] >= 1
    assert sum(replay["consumed_frames"].values()) == replay["pipeline_steps"]
    assert replay["controller_trace"]
    assert [item["action"]["name"] for item in replay["controller_trace"]] == [
        "GOTO_S1", "GOTO_S2", "NO_TARGET"
    ]
    assert replay["final_result"]["status"] == 0
    assert payload["qualification"] == {
        "T1": "NOT_RUN",
        "V1": "NOT_RUN",
        "F1": "NOT_RUN",
    }
