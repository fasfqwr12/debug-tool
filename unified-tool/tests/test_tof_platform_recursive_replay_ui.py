"""统一 ToF 工作台完整三段回放区域的静态聚焦门。"""

from __future__ import annotations

from pathlib import Path


def test_workbench_exposes_recursive_replay_identity_frames_and_controller_trace() -> None:
    root = Path(__file__).resolve().parents[1]
    page = (root / "web/pages/tof_training_platform.html").read_text(encoding="utf-8")
    script = (root / "web/js/pages/tof_training_platform.js").read_text(encoding="utf-8")

    for element_id in (
        "tof-recursive-status",
        "tof-recursive-consumed",
        "tof-recursive-identity",
        "tof-recursive-frame-body",
        "tof-recursive-controller-body",
    ):
        assert element_id in page
        assert element_id in script

    assert "完整三段状态机回放" in page
    assert "SYNTHETIC / NEVER / 不可发布" in page
    assert "renderRecursiveReplay" in script
    assert "recursive_replay" in script
    assert "training_delta_sha256" in script
    assert "replay_delta_sha256" in script
    assert "frame_traces" in script
    assert "controller_trace" in script
    assert "stageActionName(item.controller_action)" in script
    assert "不在 JavaScript/Python 中重新找峰" in page


def test_workbench_has_no_release_or_device_write_action_in_replay_section() -> None:
    root = Path(__file__).resolve().parents[1]
    page = (root / "web/pages/tof_training_platform.html").read_text(encoding="utf-8")
    section = page.split("完整三段状态机回放", 1)[1].split("最佳 STP1 参数", 1)[0]

    assert "写Flash" not in section
    assert "烧录" not in section
    assert "发布参数" not in section
    assert "不可发布" in section
