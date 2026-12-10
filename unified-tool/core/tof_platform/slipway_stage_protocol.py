"""i2 滑台强制分段协议的纯函数定义。

本模块只负责把 S0/S1/S2 编码为现有 AA EE CC 轮询帧。旧滑台执行器与
统一 ToF dry-run 任务包共同调用这里，避免两边复制命令格式后发生漂移；本
模块本身不导入串口、设备、滑台或数据库代码。
"""

from __future__ import annotations


def build_i2_stage_poll_hex(stage: object, apd_pwm: object = 0, ld_pwm: object = 0) -> str:
    """按旧链兼容语义把阶段钳位到 0..2，并返回可展示的十六进制帧。

    `apd_pwm/ld_pwm` 默认 0 表示由固件沿用阶段默认 PWM；显式传入
    0..479 则编码为 `AA EE CC ST APD_H APD_L LD_H LD_L BB FF`。
    """

    try:
        stage_id = max(0, min(2, int(stage)))
    except (TypeError, ValueError, OverflowError):
        stage_id = 0
    try:
        apd = max(0, min(479, int(apd_pwm or 0)))
    except (TypeError, ValueError, OverflowError):
        apd = 0
    try:
        ld = max(0, min(479, int(ld_pwm or 0)))
    except (TypeError, ValueError, OverflowError):
        ld = 0
    return (
        f"AA EE CC {stage_id:02X} "
        f"{apd >> 8:02X} {apd & 0xFF:02X} "
        f"{ld >> 8:02X} {ld & 0xFF:02X} BB FF"
    )


__all__ = ["build_i2_stage_poll_hex"]
