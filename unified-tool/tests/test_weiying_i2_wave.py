"""微影 i2 波形协议解析自检脚本。

用法 (在 unified-tool 项目根目录执行):

    python -m tests.test_weiying_i2_wave

或:

    python tests/test_weiying_i2_wave.py

脚本只校验离线解析逻辑, 不依赖串口, 不依赖运行中的 unified-tool 服务.
"""

from __future__ import annotations

import sys
from pathlib import Path

# 允许直接 `python tests/test_weiying_i2_wave.py` 时找到 core 包.
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.measure_providers.weiying_i2 import _extract_wave_frame, _parse_wave_frame


def _build_frame(wave_values, dist=25, width=410, stage=1, front=37, thr=33) -> bytes:
    d_len = len(wave_values)
    wave = b"".join(int(v).to_bytes(2, "big") for v in wave_values)
    return (
        b"\xAA\xEE"
        + int(dist).to_bytes(2, "big")
        + int(width).to_bytes(2, "big")
        + int(stage).to_bytes(2, "big")
        + int(front).to_bytes(2, "big")
        + int(thr).to_bytes(2, "big")
        + d_len.to_bytes(2, "big")
        + wave
        + b"\xBB\xFF"
    )


def _build_sample_frame(d_len: int = 1000) -> bytes:
    return _build_frame([i for i in range(d_len)])


def main() -> int:
    # ---- 1. 监控分布单调上升的人造帧, 校验基本字段 + 单位 ----
    frame = _build_sample_frame(1000)
    parsed = _parse_wave_frame(frame)

    # default firmware Cal_dist unit = dm, parser scales by 10 to mm
    assert parsed["distance_mm"] == 250.0
    assert parsed["cal_dist_raw"] == 25
    assert parsed["uncal_dist_mm"] == 330.0
    assert parsed["uncal_dist_raw"] == 33
    assert parsed["distance_scale_mm"] == 10.0
    assert parsed["pulse_width"] == 410
    assert parsed["stage"] == 1
    assert parsed["front_x10"] == 37
    assert parsed["wave_count"] == 1000

    # 新语义: amplitude/peak_index 以 firmware front (=3.7 → idx 4) ±5 为窗
    # 单调上升 wave[i]=i, 窗内 [0..9] 的最大值 = 9 @ idx 9
    assert parsed["amplitude"] == 9, f"expected amplitude=9 in [0..9], got {parsed['amplitude']}"
    assert parsed["peak_index"] == 9, f"expected peak_index=9, got {parsed['peak_index']}"
    assert parsed["raw_amplitude"] == 999  # 全局最大保留作调试
    assert parsed["raw_peak_index"] == 999
    assert isinstance(parsed["wave_b64"], str) and parsed["wave_b64"]

    parsed_raw = _parse_wave_frame(frame, distance_scale_mm=1.0)
    assert parsed_raw["distance_mm"] == 25.0
    assert parsed_raw["uncal_dist_mm"] == 33.0

    buf = bytearray(b"junk" + frame + b"tail")
    extracted = _extract_wave_frame(buf, 2048)
    assert extracted == frame
    assert bytes(buf) == b"tail"

    # ---- 2. 回归: trigger 污染 (wave[0]=4750), 真实回波在 idx≈4 ----
    # 模拟实测场景: wave[0] 是 trigger 大值, idx 4 附近是真正的回波 ~150,
    # 尾部噪声 ~17. 若派生指标仍用 argmax, peak_index 会错为 0.
    poisoned = [4750, 19, 71, 130, 156, 137, 94, 59, 33] + [17] * 991
    f2 = _build_frame(poisoned, front=39)  # firmware: peak_point = 3.9
    p2 = _parse_wave_frame(f2)
    assert p2["peak_index"] == 4, f"trigger 污染回归: expected peak_index=4, got {p2['peak_index']}"
    assert p2["amplitude"] == 156, f"trigger 污染回归: expected amplitude=156, got {p2['amplitude']}"
    assert p2["raw_amplitude"] == 4750
    assert p2["raw_peak_index"] == 0
    # baseline 应该接近尾部 17, 不是被污染过的低分位
    assert 15 <= p2["baseline"] <= 19, f"baseline should track tail noise ~17, got {p2['baseline']}"
    # quality 用 ADC 满量程: signal=156-17=139, 139/4096*1000 ≈ 33
    assert 25 <= p2["quality_x1000"] <= 45, f"quality_x1000 should be ~33, got {p2['quality_x1000']}"

    print("OK", parsed["distance_mm"], parsed["wave_count"], len(parsed["wave_b64"]))
    print("OK  trigger-poisoned: peak={}, amp={}, base={}, q={}".format(
        p2["peak_index"], p2["amplitude"], p2["baseline"], p2["quality_x1000"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
