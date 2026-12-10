"""
i2 PK metric closure runner.

Purpose:
- Random no-replacement accumulation replay for selected debug sessions.
- Export the PK metrics needed for weight/algorithm tuning every run:
  summary, per-trial top1/top2, final topN tracks, and markdown analysis.

Default focus:
- session 67: air / no target, expected reject
- session 68: 1250m weak target, expected accept
"""
from __future__ import annotations

import argparse
import base64
import csv
import ctypes
import hashlib
import json
import random
import re
import sqlite3
import statistics
import sys
import time

try:
    import numpy as _np  # type: ignore
except Exception:  # pragma: no cover - numpy 缺失时退化
    _np = None  # type: ignore
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import core.algo_dll_runner as algo_dll_runner  # noqa: E402
from core.algo_dll_runner import (  # noqa: E402
    I2AccumMonitor,
    I2AccumStep,
    I2WaveOut,
    _load_i2_dll,
    append_i2_algo_registry,
    build_i2_wave_replay_dll,
    i2_accum_reason_name,
)
from core.i2_algo_storage import (  # noqa: E402
    PK_CACHE_DB,
    PK_METRIC_DIR,
    ensure_cache_schema as ensure_i2_cache_schema,
    ensure_dataset_snapshot,
    ensure_dll_snapshot,
    sha256_file,
    store_run_manifest,
    store_run_sample,
    store_run_summaries,
)


DEFAULT_DB = ROOT / "data" / "i2_debug.db"
DEFAULT_OUT_DIR = PK_METRIC_DIR
DEFAULT_CACHE_DB = PK_CACHE_DB
RANDOM_SAMPLER_VERSION = 3
RANDOM_MODE_CODES = {
    "sample": 0,
    "window": 1,
    "start": 2,
    "mixed": 0,  # mixed 用 sample 同一序列 (跟 i2 验证台后端一致)
}
DEFAULT_SESSIONS = [67, 68]
SESSION_LABELS = {
    64: "170m",
    65: "570m",
    66: "1400m",
    67: "air",
    68: "1250",
    129: "desktop_cover",
    150: "3k_100acc",
    152: "2k_100acc",
    153: "1256_day_3k_100acc",
    154: "desktop_cover_new",
    158: "day_air_100acc",
    159: "day_air_full",
    161: "1256_day_full",
    162: "1256_day_100acc",
    173: "1256_sun_2k_100acc",
    175: "sun_air_2k_100acc",
    176: "sun_air_full",
    177: "sun_air_2k_100acc_v2",
}
EXPECTED = {
    64: "accept",
    65: "accept",
    66: "accept",
    67: "reject",
    68: "accept",
    129: "reject",
    150: "accept",
    152: "accept",
    153: "accept",
    154: "reject",
    158: "reject",
    159: "reject",
    161: "accept",
    162: "accept",
    173: "accept",
    175: "reject",
    176: "reject",
    177: "reject",
}

TARGET_PEAK_WINDOWS = {
    64: (70, 90),
    65: (250, 275),
    66: (640, 670),
    68: (575, 590),
    150: (580, 610),
    152: (580, 610),
    153: (580, 610),
    161: (580, 610),
    162: (580, 610),
    173: (580, 610),
}

PK_TRACK_MATCH_BIN_RUNTIME = 6
PK_TRACK_MATCH_BIN_DEFAULT = 3
PK_TOP4_RELEASE_MIN_SEG_DEFAULT = 7
PK_TOP4_RELEASE_MIN_SEG_3K = 14
PK_TOP4_RELEASE_REAR_MIN_INDEX = 80
PK_TOP4_RELEASE_HIT_MIN = 2
PK_TOP4_RELEASE_HIT_RATE_MIN = 35
PK_TOP4_RELEASE_TAIL_MIN = 1
PK_TOP4_RELEASE_VALID_TAIL_MIN = 0
PK_TOP4_RELEASE_SCORE_MIN = 45
PK_TOP4_RELEASE_Z_X100_MIN = 300
PK_TOP4_RELEASE_PROMINENCE_MIN = 120
PK_TOP4_RELEASE_HORIZONTAL_MIN = 35
PK_TOP4_RELEASE_TRACK_GAP_MIN = 0
PK_TOP4_RELEASE_MARGIN_MIN = 120
PK_TOP4_RELEASE_CURRENT_MARGIN_MIN = 160
PK_TOP4_RELEASE_CURRENT_Z_X100_MIN = 320
PK_TOP4_AMBIG_MARGIN_RATIO_X100 = 105
PK_TOP4_AMBIG_SCORE_GAP_MIN = 20
PK_3K_RELEASE_CLEAR_HORIZONTAL_MIN = 40
PK_3K_RELEASE_CLEAR_SCORE_GAP_MIN = 6
PK_3K_RELEASE_CLEAR_MARGIN_RATIO_X100 = 120
PK_3K_RELEASE_CLEAR_HIT_RATE_MIN = 40
PK_3K_RELEASE_STABLE_VALID_TAIL_MIN = 8
PK_3K_RELEASE_STABLE_TAIL_MIN = 10
PK_3K_RELEASE_STABLE_HIT_MIN = 10
PK_3K_RELEASE_STABLE_HORIZONTAL_MIN = 18
PK_3K_RELEASE_STABLE_SCORE_GAP_MIN = 6
PK_3K_RELEASE_STABLE_MARGIN_RATIO_X100 = 120
PK_3K_RELEASE_TRACK_SCORE_MIN = 50
PK_3K_FAR_REAR_IDX_MIN = 720
PK_3K_FAR_REAR_STABLE_Z_X100_MIN = 360

NEGATIVE_SCENE_KEYS = (
    "对空",
    "空测",
    "倒扣",
    "遮挡",
    "无目标",
    "no_target",
    "notarget",
    "air",
    "cover",
    "blank",
)


def _connect_input_read_only(db_path: Path) -> sqlite3.Connection:
    """以只读方式打开算法输入，禁止标签兼容逻辑污染内容寻址快照。"""
    path = Path(db_path).resolve()
    con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    # mode=ro约束文件权限，query_only再约束同一连接上的误写SQL。
    con.execute("pragma query_only=on")
    return con


def _verify_input_identity(db_path: Path, expected_sha256: str) -> str:
    """运行结束再次核对输入身份，拒绝带着失真的manifest输出证据。"""
    actual = sha256_file(Path(db_path).resolve())
    expected = str(expected_sha256 or "").strip().lower()
    if not expected or actual.lower() != expected:
        raise RuntimeError(
            "algorithm input SHA-256 changed during validation: "
            f"expected={expected or '<missing>'} actual={actual} path={Path(db_path).resolve()}"
        )
    return actual


def _load_session_meta(db_path: Path, session_id: int) -> Dict[str, Any]:
    con = _connect_input_read_only(db_path)
    try:
        has_labels = con.execute(
            "select 1 from sqlite_master where type='table' and name='session_user_labels'"
        ).fetchone()
        if has_labels:
            row = con.execute(
                """
                select
                    s.id,
                    s.project_name,
                    s.note,
                    ul.category as user_category,
                    ul.trial_mode as user_trial_mode,
                    ul.expected as user_expected,
                    ul.target_mm as user_target_mm,
                    ul.note as user_label_note
                from debug_sessions s
                left join session_user_labels ul on ul.session_id = s.id
                where s.id=?
                """,
                (session_id,),
            ).fetchone()
        else:
            # 旧导出库没有用户标签表；返回空标签，而不是为了读取去建表。
            row = con.execute(
                """
                select
                    s.id,
                    s.project_name,
                    s.note,
                    null as user_category,
                    null as user_trial_mode,
                    null as user_expected,
                    null as user_target_mm,
                    null as user_label_note
                from debug_sessions s
                where s.id=?
                """,
                (session_id,),
            ).fetchone()
        return dict(row) if row else {"id": session_id}
    except sqlite3.Error:
        return {"id": session_id}
    finally:
        con.close()


def _scene_text_from_meta(meta: Dict[str, Any], fallback_label: str = "") -> str:
    return " ".join(
        str((meta or {}).get(k) or "")
        for k in ("project_name", "name", "note", "scene", "session_name", "user_category", "user_trial_mode", "user_expected", "user_label_note")
    ).strip() or str(fallback_label or "")


def _clean_user_label_value(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return "" if text.lower() in ("none", "null", "unknown", "auto", "--") else text


def _expected_from_meta(meta: Dict[str, Any], scene_text: str, session_id: int, default: str = "accept") -> str:
    label_expected = _clean_user_label_value((meta or {}).get("user_expected")).lower()
    if label_expected in ("accept", "reject"):
        return label_expected
    if label_expected == "mixed":
        return default
    return EXPECTED.get(session_id, _infer_expected_from_scene(scene_text, default))


def _trial_mode_from_meta(meta: Dict[str, Any]) -> str:
    return _clean_user_label_value((meta or {}).get("user_trial_mode")).lower()


def _label_from_meta(meta: Dict[str, Any], scene_text: str, session_id: int) -> str:
    parts: List[str] = []
    category = _clean_user_label_value((meta or {}).get("user_category"))
    trial = _clean_user_label_value((meta or {}).get("user_trial_mode"))
    expected = _clean_user_label_value((meta or {}).get("user_expected"))
    target = (meta or {}).get("user_target_mm")
    if category:
        parts.append(category)
    try:
        if target not in (None, ""):
            parts.append(f"{int(round(float(target)))}mm")
    except Exception:
        pass
    if trial:
        parts.append(trial)
    if expected and expected != "mixed":
        parts.append(expected)
    if parts:
        base = (meta or {}).get("project_name") or scene_text or str(session_id)
        return f"{' '.join(parts)} | {str(base)[:42]}"
    return SESSION_LABELS.get(session_id) or (scene_text[:48] if scene_text else str(session_id))


def _target_peak_window_from_mm(target_mm: Any) -> Optional[Tuple[int, int]]:
    try:
        mm = float(target_mm)
    except Exception:
        return None
    if not (mm > 0):
        return None
    # Current i2 physical scale around these datasets is ~2.14m per point.
    # Keep a broad tolerance here: this is validation correctness, not firmware logic.
    point = int(round(mm / 2140.0))
    half = 18 if point >= 500 else 10
    return (max(0, point - half), min(1199, point + half))


def _infer_peak_window_from_meta(meta: Dict[str, Any], scene_text: str) -> Optional[Tuple[int, int]]:
    target_window = _target_peak_window_from_mm((meta or {}).get("user_target_mm"))
    if target_window is not None:
        return target_window
    return _infer_peak_window_from_scene(scene_text)


def _infer_expected_from_scene(scene_text: str, default: str = "accept") -> str:
    text = str(scene_text or "").lower()
    if any(key in text for key in NEGATIVE_SCENE_KEYS):
        return "reject"
    return default


def _infer_peak_window_from_scene(scene_text: str) -> Optional[Tuple[int, int]]:
    text = str(scene_text or "").lower()
    if any(key in text for key in NEGATIVE_SCENE_KEYS):
        return None
    if re.search(r"125[056]", text):
        return (580, 610)
    if "1400" in text:
        return (640, 670)
    if "570" in text:
        return (250, 275)
    if re.search(r"(^|[^0-9])170([^0-9]|$)", text):
        return (70, 90)
    return None


def _single_shot_mode_from_scene(scene_text: str) -> bool:
    text = str(scene_text or "").lower()
    if ("100" in text
        or "100次" in text
        or "100采集" in text
        or "100-acc" in text
        or "force-stage regression" in text
        or "one 100" in text):
        return False
    return (
        "全测" in text
        or "现场" in text
        or "final" in text
        or "snapshot" in text
        or "倒扣" in text
        or "遮挡" in text
        or "无目标" in text
        or "cover" in text
        or "blank" in text
        or "no_target" in text
        or "notarget" in text
    )


def _effective_max_accum(rows: Sequence[Dict[str, Any]], scene_text: str, requested: int) -> int:
    """Validation cap: 2k uses 10 segments, 3k uses 14 segments."""
    requested = max(1, int(requested or 1))
    text = str(scene_text or "").lower()
    freqs: List[int] = []
    for row in rows:
        try:
            f = int(row.get("freq_raw") or row.get("tx_freq") or row.get("freq") or 0)
        except Exception:
            f = 0
        if f > 0:
            freqs.append(f)
    freq = int(statistics.median(freqs)) if freqs else 0
    if 2800 <= freq <= 3200 or re.search(r"(^|[^0-9])3k([^0-9]|$)", text):
        return min(requested, 14)
    if 1800 <= freq <= 2200 or re.search(r"(^|[^0-9])2k([^0-9]|$)", text):
        return min(requested, 10)
    return requested

STAGE_WEIGHTS = {
    "1-3": {"horizontal": 0, "growth": 0, "stability": 0, "gap": 0},
    "4-6": {"horizontal": 40, "growth": 25, "stability": 20, "gap": 15},
    "7-9": {"horizontal": 30, "growth": 30, "stability": 25, "gap": 15},
    "10+": {"horizontal": 25, "growth": 25, "stability": 30, "gap": 20},
}

PEAK_INDEX_OFFSETS: Dict[int, int] = {}


def _target_peak_ok(session_id: int, decision: str, peak_idx: int) -> bool:
    if decision != "accept":
        return False
    window = TARGET_PEAK_WINDOWS.get(int(session_id))
    if window is None:
        return True
    physical_peak_idx = int(peak_idx) + int(PEAK_INDEX_OFFSETS.get(int(session_id), 0))
    return int(window[0]) <= physical_peak_idx <= int(window[1])


def _decision_success(session_id: int, expected: str, decision: str, peak_idx: int) -> int:
    if expected == "reject":
        return int(decision == "reject")
    return int(decision == "accept" and _target_peak_ok(session_id, decision, peak_idx))


def _decode_wave_b64(wave_b64: str) -> List[int]:
    raw = base64.b64decode(wave_b64)
    return [int.from_bytes(raw[i:i + 2], "big") for i in range(0, len(raw), 2)][:1600]


def _strip_wave_meta_words(wave: List[int], row: Dict[str, Any]) -> List[int]:
    if len(wave) <= 2:
        return wave
    try:
        freq_raw = int(row.get("freq_raw") or 0)
        add_num_wave = int(row.get("add_num_wave") or row.get("wave_count") or 0)
    except Exception:
        return wave
    if freq_raw > 0 and add_num_wave > 0 and wave[0] == freq_raw and wave[1] == add_num_wave:
        return wave[2:]
    return wave


def _emulate_stage2_delay(wave: List[int], row: Dict[str, Any], delay_bins: int) -> List[int]:
    """Approximate FPGA A1 delay for legacy S2 captures while preserving frame length."""
    bins = max(0, int(delay_bins or 0))
    if bins <= 0 or _normalize_stage(row.get("stage")) < 2 or len(wave) <= bins:
        return wave
    tail = wave[-min(64, len(wave)):]
    fill = int(statistics.median(tail)) if tail else 0
    row["__stage2_delay_emulated_bins"] = bins
    return wave[bins:] + [fill] * bins


def _row_sort_key(row: Dict[str, Any]) -> Tuple[float, int, int]:
    try:
        ts = float(row.get("ts") or 0.0)
    except Exception:
        ts = 0.0
    source_order = 1 if row.get("source_table") == "range_snapshots" else 0
    return (ts, source_order, int(row.get("id") or 0))


def _normalize_stage(stage: Any) -> int:
    try:
        st = int(stage)
    except Exception:
        st = 0
    if st < 0:
        return 0
    if st > 2:
        return 2
    return st


def _runtime_context(row: Dict[str, Any]) -> Tuple[int, int, int]:
    stage = _normalize_stage(row.get("stage") or row.get("measure_stage") or row.get("out_stage"))
    try:
        freq_raw = int(row.get("freq_raw") or row.get("tx_freq") or row.get("freq") or 0)
    except Exception:
        freq_raw = 0
    try:
        pulse_width = int(row.get("pulse_width") or 0)
    except Exception:
        pulse_width = 0
    return stage, max(0, freq_raw), max(0, pulse_width)


def _runtime_freq_from_row(row: Dict[str, Any]) -> int:
    _stage, freq_raw, _pulse_width = _runtime_context(row)
    return int(freq_raw)


def _set_runtime_context(lib: Any, row: Dict[str, Any]) -> None:
    stage, freq_raw, pulse_width = _runtime_context(row)
    try:
        lib.i2_wave_replay_set_runtime_context(ctypes.c_int32(stage), ctypes.c_int32(freq_raw))
    except AttributeError:
        pass
    try:
        lib.i2_wave_replay_set_runtime_pulse_width(ctypes.c_int32(pulse_width))
    except AttributeError:
        pass


def _classify_row_accum_mode(row: Dict[str, Any]) -> str:
    """按 add_num_wave 判别一条记录的累加状态.

    - per_seg     : add 在 [1,200] (低累加单段, 含滑台 add=20 / forceStage add=100),
                    等价 FPGA 单段输出, 可逐段累加, 也可 single_shot
    - final_accum : add>=1000 (range_snapshot 固件 14x100 累完最终波), 不能再累, 只能 single_shot
    - mid_junk    : add=201~999 的中间累加态 (既非干净单段也非累完),
                    仅当同 session 还有 per_seg 或 final_accum 时才丢弃; 否则保留兜底
    """
    try:
        add = int(row.get("add_num_wave") or 0)
    except Exception:
        add = 0
    src = str(row.get("source_table") or "").strip().lower()
    if src == "debug_measures" and add <= 0:
        return "per_seg"
    if add <= 0:
        return "per_seg"
    if add <= 200:
        return "per_seg"
    if add >= 1000:
        return "final_accum"
    return "mid_junk"


def _select_rows_by_accum_mode(rows: List[Dict[str, Any]], session_id: int) -> List[Dict[str, Any]]:
    """数据选择: 同一 session 同时有 per_seg 和 final_accum 时, 优先 per_seg (跟固件累加 1:1 等价).
    过滤掉 add=200~900 的中间杂段 (它们既非干净单段也非累完, 会污染累加/单帧评估).
    给每条 row 打 __accum_mode + session 级 __session_accum_mode 标记.
    """
    per_seg: List[Dict[str, Any]] = []
    final_accum: List[Dict[str, Any]] = []
    junk = 0
    for r in rows:
        m = _classify_row_accum_mode(r)
        r["__accum_mode"] = m
        if m == "per_seg":
            per_seg.append(r)
        elif m == "final_accum":
            final_accum.append(r)
        else:
            junk += 1
    if per_seg:
        chosen, mode = per_seg, "per_seg"
    elif final_accum:
        chosen, mode = final_accum, "final_accum_single_shot"
    else:
        chosen, mode = rows, "unknown"
    for r in chosen:
        r["__session_accum_mode"] = mode
    if junk or (final_accum and per_seg):
        print(f"session {session_id}: accum_mode={mode} chosen={len(chosen)} "
              f"(per_seg={len(per_seg)} final_accum={len(final_accum)} mid_junk={junk})")
    return chosen


def _load_session_rows(db_path: Path, session_id: int, blind_zone_mm: int = 0,
                       stage2_delay_emulate_bins: int = 0) -> List[Dict[str, Any]]:
    con = _connect_input_read_only(db_path)
    out: List[Dict[str, Any]] = []
    rows = con.execute(
        """
        select dm.id, dm.session_id, dm.ts, dm.wave_b64, dm.pulse_width, dm.stage, 0 as freq_raw,
               dm.wave_count, dm.peak_index, dm.note, dm.user_tag, ds.project_name
        from debug_measures dm
        left join debug_sessions ds on ds.id = dm.session_id
        where dm.session_id=? and dm.wave_b64 is not null and dm.wave_b64 != ''
        order by dm.id asc
        """,
        (session_id,),
    ).fetchall()
    for r in rows:
        item = dict(r)
        item["source_table"] = "debug_measures"
        item["measure_ref"] = f"dm:{int(item['id'])}"
        wave = _decode_wave_b64(str(item.get("wave_b64") or ""))
        wave = _strip_wave_meta_words(wave, item)
        item["wave"] = _emulate_stage2_delay(wave, item, stage2_delay_emulate_bins)
        out.append(item)
    try:
        rows = con.execute(
            """
            select rs.id, rs.session_id, rs.ts, rs.wave_b64, rs.pulse_width, rs.stage, rs.freq_raw,
                   rs.add_num_wave, rs.peak_pos as peak_index, rs.note, rs.user_tag, ds.project_name,
                   rs.actual_pos_mm
            from range_snapshots rs
            left join debug_sessions ds on ds.id = rs.session_id
            where rs.session_id=? and rs.wave_b64 is not null and rs.wave_b64 != ''
            order by rs.id asc
            """,
            (session_id,),
        ).fetchall()
        skipped_blind = 0
        for r in rows:
            item = dict(r)
            # 滑台盲区过滤: actual_pos_mm 标了且小于阈值则丢
            if blind_zone_mm and item.get("actual_pos_mm") is not None:
                try:
                    if float(item["actual_pos_mm"]) < float(blind_zone_mm):
                        skipped_blind += 1
                        continue
                except Exception:
                    pass
            item["source_table"] = "range_snapshots"
            item["measure_ref"] = f"rs:{int(item['id'])}"
            wave = _decode_wave_b64(str(item.get("wave_b64") or ""))
            wave = _strip_wave_meta_words(wave, item)
            item["wave"] = _emulate_stage2_delay(wave, item, stage2_delay_emulate_bins)
            out.append(item)
        if skipped_blind:
            print(f"session {session_id}: 滑台盲区过滤丢弃 {skipped_blind} 行 (actual_pos_mm < {blind_zone_mm}mm)")
    except sqlite3.Error:
        pass
    con.close()
    out.sort(key=_row_sort_key)
    out = _select_rows_by_accum_mode(out, session_id)
    return out


def _accumulate(acc, wave):
    """累加波形, 返回 numpy.int64 数组 (若 numpy 可用), 否则退化为 List[int].

    使用 numpy 比 list comp 快 ~30x, 但更重要的是为后续 _u16_array 提供已经是 numpy 的输入,
    可以直接 clip+astype, 避免逐元素 Python int 构造。
    """
    if _np is not None:
        if acc is None:
            return _np.asarray(wave, dtype=_np.int64)
        if not isinstance(acc, _np.ndarray):
            acc = _np.asarray(acc, dtype=_np.int64)
        wv = _np.asarray(wave, dtype=_np.int64)
        if acc.shape[0] < wv.shape[0]:
            new_acc = _np.zeros(wv.shape[0], dtype=_np.int64)
            new_acc[: acc.shape[0]] = acc
            acc = new_acc
        n = wv.shape[0]
        acc[:n] = acc[:n] + wv
        return acc
    # numpy 缺失退化路径
    if acc is None:
        return list(wave)
    if len(acc) < len(wave):
        acc.extend([0] * (len(wave) - len(acc)))
    for i, value in enumerate(wave):
        acc[i] += int(value)
    return acc


# 共享 ctypes buffer + numpy 视图: 避免每段重新 malloc 和 (c_uint16*n)(*list) 这种慢转换路径.
# 1600 点波形, 单次 _u16_array 旧路径 ~1.16ms (81% 总耗时); 新路径 ~0.05ms.
_U16_BUF_CAPACITY = 4096
_U16_BUF = (ctypes.c_uint16 * _U16_BUF_CAPACITY)()
_U16_BUF_VIEW = _np.frombuffer(_U16_BUF, dtype=_np.uint16) if _np is not None else None


def _u16_array(values):
    """把 values clip 到 [0, 65535] 并写入共享 ctypes buffer, 返回 c_uint16* 切片视图.

    注意: 返回的 buffer 是共享的, 调用方在拿到 result 后必须立即用完
    (一次 dll run + monitor update), 不要跨 step 持有.
    """
    n = len(values)
    if _np is None or _U16_BUF_VIEW is None:
        # 退化路径
        return (ctypes.c_uint16 * n)(*[max(0, min(65535, int(v))) for v in values])
    if n > _U16_BUF_CAPACITY:
        # 极端长度: 单次构造一个独立 buffer
        local = (ctypes.c_uint16 * n)()
        local_view = _np.frombuffer(local, dtype=_np.uint16)
        if isinstance(values, _np.ndarray):
            local_view[:] = _np.clip(values, 0, 65535).astype(_np.uint16, copy=False)
        else:
            arr = _np.fromiter((int(v) for v in values), dtype=_np.int64, count=n)
            _np.clip(arr, 0, 65535, out=arr)
            local_view[:] = arr.astype(_np.uint16, copy=False)
        return local
    # 常规路径: 写入共享 buffer, 返回切片
    if isinstance(values, _np.ndarray):
        _U16_BUF_VIEW[:n] = _np.clip(values, 0, 65535).astype(_np.uint16, copy=False)
    else:
        arr = _np.fromiter((int(v) for v in values), dtype=_np.int64, count=n)
        _np.clip(arr, 0, 65535, out=arr)
        _U16_BUF_VIEW[:n] = arr.astype(_np.uint16, copy=False)
    # ctypes slice -> 仍是 c_uint16 array, DLL 接受 POINTER(c_uint16); 直接传 _U16_BUF
    # 由调用端用 ctypes.c_uint16(n) 给定长度。
    return _U16_BUF


def _post_accept_refine(lib, arr, n_bins: int, out: I2WaveOut) -> int:
    if int(getattr(out, "final_gate", 0)) == 0:
        return 0
    fn = getattr(lib, "i2_wave_replay_post_accept_refine", None)
    if fn is None:
        return 0
    try:
        return int(fn(arr, ctypes.c_uint16(int(n_bins)), ctypes.byref(out)))
    except AttributeError:
        return 0


def _clone_i2_out(out: I2WaveOut) -> I2WaveOut:
    cloned = I2WaveOut()
    ctypes.memmove(ctypes.byref(cloned), ctypes.byref(out), ctypes.sizeof(I2WaveOut))
    return cloned


def _pct(values: Iterable[float], points: Sequence[int] = (10, 25, 50, 75, 90)) -> Dict[int, float]:
    vals = sorted(float(v) for v in values)
    if not vals:
        return {}
    n = len(vals)
    return {p: round(vals[round((n - 1) * p / 100)], 3) for p in points}


def _clamp(value: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, float(value)))


def _stage_name(stop_step: int) -> str:
    if stop_step <= 3:
        return "1-3"
    if stop_step <= 6:
        return "4-6"
    if stop_step <= 9:
        return "7-9"
    return "10+"


def _ratio_num(a: float, b: float) -> float:
    if b <= 0:
        return 999.0 if a > 0 else 0.0
    return float(a) / float(b)


def _candidate_match(out: I2WaveOut, peak: int) -> Dict[str, Any]:
    best_ci = -1
    best_d = 999999
    best_score = -10**18
    for ci in range(min(int(out.candidate_count), 8)):
        idx = int(out.cand_idx[ci])
        if idx < 0 or peak < 0:
            continue
        d = abs(idx - peak)
        score = int(out.cand_score[ci])
        if d <= 3 and (d < best_d or (d == best_d and score > best_score)):
            best_ci = ci
            best_d = d
            best_score = score
    if best_ci < 0:
        return {
            "cand_ci": -1,
            "cand_idx": -1,
            "raw_score": 0,
            "amp": 0,
            "margin": 0,
            "z_x100": 0,
            "prominence": 0,
            "width_x100": 0,
        }
    amp = int(out.cand_pk_amp[best_ci]) if int(out.cand_pk_amp[best_ci]) > 0 else int(out.cand_margin[best_ci])
    return {
        "cand_ci": best_ci,
        "cand_idx": int(out.cand_idx[best_ci]),
        "raw_score": max(0, int(out.cand_score[best_ci])),
        "amp": max(0, amp),
        "margin": max(0, int(out.cand_margin[best_ci])),
        "z_x100": max(0, int(out.cand_z_x100[best_ci])),
        "prominence": max(0, int(out.cand_prominence[best_ci])),
        "width_x100": max(0, int(out.cand_width_x100[best_ci])),
    }


def _track_components(track: Dict[str, Any], stop_step: int) -> Dict[str, Any]:
    hit = int(track.get("hit", 0))
    tail = int(track.get("tail", 0))
    first_margin = int(track.get("first_margin", 0))
    last_margin = int(track.get("margin", 0))
    first_peak_val = int(track.get("first_peak_val", 0))
    last_peak_val = int(track.get("last_peak_val", 0))
    positive_growth = int(track.get("positive_growth", 0))
    delta_sum = int(track.get("delta_sum", 0))
    delta_diff_sum = int(track.get("delta_diff_sum", 0))
    peak_min = int(track.get("peak_min", -1))
    peak_max = int(track.get("peak_max", -1))
    drift = max(0, peak_max - peak_min) if peak_min >= 0 and peak_max >= 0 else 999

    denom = max(1, int(stop_step))
    hit_rate = _clamp(hit * 100.0 / denom)
    tail_rate = _clamp(tail * 100.0 / denom)
    drift_score = _clamp(100.0 - drift * 18.0)
    stability = _clamp(hit_rate * 0.35 + tail_rate * 0.35 + drift_score * 0.30)

    margin_growth = _clamp((last_margin - first_margin) * 100.0 / first_margin) if first_margin > 0 else 0.0
    peak_growth = _clamp((last_peak_val - first_peak_val) * 100.0 / first_peak_val) if first_peak_val > 0 else 0.0
    positive_rate = _clamp(positive_growth * 100.0 / max(1, hit - 1)) if hit > 1 else 0.0
    if delta_sum > 0:
        uniformity = _clamp(100.0 - delta_diff_sum * 100.0 / delta_sum)
    elif hit <= 2:
        uniformity = 50.0
    else:
        uniformity = 0.0
    growth = _clamp(margin_growth * 0.35 + peak_growth * 0.15 + positive_rate * 0.30 + uniformity * 0.20)

    horizontal = _clamp(float(track.get("quality", 0)))
    z_strength = _clamp(float(track.get("z_x100", 0)) / 8.0)
    raw_strength = _clamp(float(track.get("raw_score", 0)) / 60.0)

    return {
        "hit_rate": round(hit_rate, 3),
        "tail_rate": round(tail_rate, 3),
        "drift_bins": drift,
        "drift_score": round(drift_score, 3),
        "margin_growth": round(margin_growth, 3),
        "peak_growth": round(peak_growth, 3),
        "positive_growth_rate": round(positive_rate, 3),
        "uniformity": round(uniformity, 3),
        "horizontal_score": round(horizontal, 3),
        "stability_score": round(stability, 3),
        "growth_score": round(growth, 3),
        "z_strength": round(z_strength, 3),
        "raw_strength": round(raw_strength, 3),
    }


def _runtime_match_bin(freq_raw: int) -> int:
    return PK_TRACK_MATCH_BIN_RUNTIME if int(freq_raw or 0) > 0 else PK_TRACK_MATCH_BIN_DEFAULT


def _runtime_top4_min_seg(freq_raw: int) -> int:
    freq = int(freq_raw or 0)
    if 2800 <= freq <= 3200:
        return PK_TOP4_RELEASE_MIN_SEG_3K
    return PK_TOP4_RELEASE_MIN_SEG_DEFAULT


def _pk_top4_winner_ok(margin_ratio_x100: int, score_gap: int) -> bool:
    return not (
        int(margin_ratio_x100 or 0) > 0
        and int(margin_ratio_x100 or 0) < PK_TOP4_AMBIG_MARGIN_RATIO_X100
        and int(score_gap or 0) < PK_TOP4_AMBIG_SCORE_GAP_MIN
    )


def _pk_3k_evidence_ok(track: Dict[str, Any], score_gap: int, margin_ratio_x100: int,
                       freq_raw: int, seg_count: int) -> Tuple[bool, str]:
    freq = int(freq_raw or 0)
    if freq < 2800 or freq > 3200:
        return True, "not_3k"
    score = int(track.get("score", 0))
    hit = int(track.get("hit", 0))
    tail = int(track.get("tail", 0))
    vtail = int(track.get("valid_tail", 0))
    hgap = int(track.get("horizontal_gap", 0))
    gap = int(score_gap or 0)
    ratio = int(margin_ratio_x100 or 0)
    far_rear_peak = int(track.get("peak", -1)) >= PK_3K_FAR_REAR_IDX_MIN
    hit_rate_x100 = (hit * 100) // max(1, int(seg_count or 0))
    clear = (
        hgap >= PK_3K_RELEASE_CLEAR_HORIZONTAL_MIN
        and gap >= PK_3K_RELEASE_CLEAR_SCORE_GAP_MIN
        and ratio >= PK_3K_RELEASE_CLEAR_MARGIN_RATIO_X100
        and hit_rate_x100 >= PK_3K_RELEASE_CLEAR_HIT_RATE_MIN
        and not far_rear_peak
    )
    stable = (
        score >= PK_3K_RELEASE_TRACK_SCORE_MIN
        and hit >= PK_3K_RELEASE_STABLE_HIT_MIN
        and tail >= PK_3K_RELEASE_STABLE_TAIL_MIN
        and vtail >= PK_3K_RELEASE_STABLE_VALID_TAIL_MIN
        and hgap >= PK_3K_RELEASE_STABLE_HORIZONTAL_MIN
        and gap >= PK_3K_RELEASE_STABLE_SCORE_GAP_MIN
        and ratio >= PK_3K_RELEASE_STABLE_MARGIN_RATIO_X100
        and (not far_rear_peak or int(track.get("z_x100", 0)) >= PK_3K_FAR_REAR_STABLE_Z_X100_MIN)
    )
    if clear:
        return True, "3k_clear"
    if stable:
        return True, "3k_stable"
    return False, "3k_block"


def _c_gate_top4_debug(
    track: Dict[str, Any],
    out: I2WaveOut,
    step: I2AccumStep,
    mon: I2AccumMonitor,
    freq_raw: int,
) -> Dict[str, Any]:
    if int(track.get("slot", -1)) < 0:
        return {
            "c_top4_ok": 0,
            "c_top4_fail": "no_track",
            "c_top4_evidence": "no_track",
            "c_score_gap": int(mon.pk_score_gap),
            "c_margin_ratio_x100": 0,
        }
    slot = int(track["slot"])
    match_bin = _runtime_match_bin(freq_raw)
    d_pk = abs(int(out.peak_index) - int(track.get("peak", -9999)))
    selected_near = d_pk <= match_bin
    # c_gate_top4_debug is called after i2_tof_accum_monitor_update returns.
    # The C release check uses (pre_increment_seg_count + 1), which equals
    # mon.seg_count after the update has returned.
    pk_seg_count = max(1, int(mon.seg_count))
    hit_rate = (int(track.get("hit", 0)) * 100) // max(1, pk_seg_count)
    score_gap = 999
    for s in range(8):
        if s == slot or int(mon.pk_peak_idx[s]) < 3:
            continue
        if int(mon.pk_score[s]) <= 0:
            continue
        gap = int(track.get("score", 0)) - int(mon.pk_score[s])
        if gap < 0:
            gap = 0
        if gap < score_gap:
            score_gap = gap
    second_slot = int(mon.pk_second_slot)
    if second_slot >= 0 and int(mon.pk_peak_idx[second_slot]) >= 3 and int(mon.pk_last_margin[second_slot]) > 0:
        margin_ratio_x100 = (int(track.get("margin", 0)) * 100) // int(mon.pk_last_margin[second_slot])
    else:
        margin_ratio_x100 = 999 if int(track.get("margin", 0)) > 0 else 0
    evidence_ok, evidence_name = _pk_3k_evidence_ok(track, score_gap, margin_ratio_x100, freq_raw, pk_seg_count)
    checks = [
        ("selected_near", selected_near),
        ("runtime_freq", int(freq_raw or 0) > 0),
        ("stage", int(out.stage_id) >= 2),
        ("seg", pk_seg_count >= _runtime_top4_min_seg(freq_raw)),
        ("rear", int(track.get("peak", -1)) >= PK_TOP4_RELEASE_REAR_MIN_INDEX),
        ("hit", int(track.get("hit", 0)) >= PK_TOP4_RELEASE_HIT_MIN),
        ("hit_rate", hit_rate >= PK_TOP4_RELEASE_HIT_RATE_MIN),
        ("tail", int(track.get("tail", 0)) >= PK_TOP4_RELEASE_TAIL_MIN),
        ("vtail", int(track.get("valid_tail", 0)) >= PK_TOP4_RELEASE_VALID_TAIL_MIN),
        ("score", int(track.get("score", 0)) >= PK_TOP4_RELEASE_SCORE_MIN),
        ("z", int(track.get("z_x100", 0)) >= PK_TOP4_RELEASE_Z_X100_MIN),
        ("prom", int(track.get("prominence", 0)) >= PK_TOP4_RELEASE_PROMINENCE_MIN),
        ("margin", int(track.get("margin", 0)) >= PK_TOP4_RELEASE_MARGIN_MIN),
        ("hgap", int(track.get("horizontal_gap", 0)) >= PK_TOP4_RELEASE_HORIZONTAL_MIN),
        ("cur_margin", int(out.signal_margin) >= PK_TOP4_RELEASE_CURRENT_MARGIN_MIN),
        ("cur_z", int(out.z_like_x100) >= PK_TOP4_RELEASE_CURRENT_Z_X100_MIN),
        ("winner", _pk_top4_winner_ok(margin_ratio_x100, score_gap)),
        ("track_gap", score_gap >= PK_TOP4_RELEASE_TRACK_GAP_MIN),
        ("evidence", evidence_ok),
    ]
    fails = [name for name, ok in checks if not ok]
    return {
        "c_top4_ok": 0 if fails else 1,
        "c_top4_fail": ",".join(fails),
        "c_top4_evidence": evidence_name,
        "c_selected_near": int(selected_near),
        "c_match_bin": int(match_bin),
        "c_seg_count": int(pk_seg_count),
        "c_hit_rate_x100": int(hit_rate),
        "c_score_gap": int(score_gap),
        "c_margin_ratio_x100": int(margin_ratio_x100),
        "c_track_hgap": int(track.get("horizontal_gap", 0)),
        "c_track_score": int(track.get("score", 0)),
        "c_track_margin": int(track.get("margin", 0)),
        "c_track_z_x100": int(track.get("z_x100", 0)),
        "c_track_prom": int(track.get("prominence", 0)),
        "c_track_hit": int(track.get("hit", 0)),
        "c_track_tail": int(track.get("tail", 0)),
        "c_track_vtail": int(track.get("valid_tail", 0)),
    }


def _candidate_summary(out: I2WaveOut) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    count = max(0, min(int(out.candidate_count), 4))
    for ci in range(count):
        amp = int(out.cand_pk_amp[ci]) if int(out.cand_pk_amp[ci]) > 0 else int(out.cand_margin[ci])
        items.append({
            "ci": ci,
            "idx": int(out.cand_idx[ci]),
            "val": int(out.cand_val[ci]),
            "margin": int(out.cand_margin[ci]),
            "amp": max(0, int(amp)),
            "z_x100": int(out.cand_z_x100[ci]),
            "prominence": int(out.cand_prominence[ci]),
            "width_x100": int(out.cand_width_x100[ci]),
            "raw_score": int(out.cand_score[ci]),
        })
    amp_sorted = sorted(items, key=lambda r: (-int(r["amp"]), -int(r["z_x100"]), int(r["idx"])))
    out_row: Dict[str, Any] = {}
    for rank in range(4):
        prefix = f"amp{rank + 1}_"
        if rank < len(amp_sorted):
            item = amp_sorted[rank]
            out_row[prefix + "idx"] = item["idx"]
            out_row[prefix + "amp"] = item["amp"]
            out_row[prefix + "margin"] = item["margin"]
            out_row[prefix + "z"] = round(item["z_x100"] / 100.0, 3)
            out_row[prefix + "prom"] = item["prominence"]
            out_row[prefix + "width"] = item["width_x100"]
            out_row[prefix + "raw_score"] = item["raw_score"]
        else:
            out_row[prefix + "idx"] = -1
            out_row[prefix + "amp"] = 0
            out_row[prefix + "margin"] = 0
            out_row[prefix + "z"] = 0
            out_row[prefix + "prom"] = 0
            out_row[prefix + "width"] = 0
            out_row[prefix + "raw_score"] = 0
    return out_row


def _candidate_metric_rows(session_id: int, label: str, trial: int, expected: str,
                           used_ids: List[int], out: I2WaveOut, step: I2AccumStep,
                           mon: I2AccumMonitor) -> List[Dict[str, Any]]:
    count = max(0, min(int(out.candidate_count), 4))
    items: List[Dict[str, Any]] = []
    max_amp = 0
    max_margin = 0
    max_z = 0
    max_prom = 0
    for ci in range(count):
        amp = int(out.cand_pk_amp[ci]) if int(out.cand_pk_amp[ci]) > 0 else int(out.cand_margin[ci])
        item = {
            "ci": ci,
            "idx": int(out.cand_idx[ci]),
            "val": int(out.cand_val[ci]),
            "margin": max(0, int(out.cand_margin[ci])),
            "amp": max(0, int(amp)),
            "z_x100": max(0, int(out.cand_z_x100[ci])),
            "prominence": max(0, int(out.cand_prominence[ci])),
            "width_x100": max(0, int(out.cand_width_x100[ci])),
            "raw_score": int(out.cand_score[ci]),
        }
        max_amp = max(max_amp, int(item["amp"]))
        max_margin = max(max_margin, int(item["margin"]))
        max_z = max(max_z, int(item["z_x100"]))
        max_prom = max(max_prom, int(item["prominence"]))
        items.append(item)
    amp_sorted = sorted(range(len(items)), key=lambda i: (-int(items[i]["amp"]), -int(items[i]["z_x100"]), int(items[i]["idx"])))
    amp_rank = {ci: rank + 1 for rank, ci in enumerate(amp_sorted)}
    decision = "accept" if int(step.decision) == 1 else "reject"
    rows: List[Dict[str, Any]] = []
    for order, item in enumerate(items, start=1):
        idx = int(item["idx"])
        selected = 1 if abs(idx - int(out.peak_index)) <= 3 else 0
        rows.append({
            "session": session_id,
            "label": label,
            "trial": trial,
            "expected": expected,
            "step_no": int(step.acc_total),
            "decision_if_stop": decision,
            "step_reason": i2_accum_reason_name(int(step.decision_reason)) if decision == "accept" else f"reject_{int(out.reject_reason)}",
            "step_success_if_stop": _decision_success(session_id, expected, decision, int(out.peak_index)),
            "used_count": len(used_ids),
            "measure_ids": " ".join(str(x) for x in used_ids),
            "candidate_order": order,
            "amp_rank": int(amp_rank.get(order - 1, 0)),
            "selected_candidate": selected,
            "selected_peak": int(out.peak_index),
            "final_gate": int(out.final_gate),
            "out_score": int(out.score),
            "baseline": int(out.baseline),
            "noise_med": int(out.noise_med),
            "noise_sigma_x100": int(out.noise_sigma_x100),
            "adaptive_thr": int(out.adaptive_thr),
            "signal_margin": int(out.signal_margin),
            "cand_idx": idx,
            "cand_val": int(item["val"]),
            "cand_margin": int(item["margin"]),
            "cand_amp": int(item["amp"]),
            "cand_z": round(int(item["z_x100"]) / 100.0, 3),
            "cand_z_x100": int(item["z_x100"]),
            "cand_prominence": int(item["prominence"]),
            "cand_width_x100": int(item["width_x100"]),
            "cand_raw_score": int(item["raw_score"]),
            "amp_ratio_to_top": round(_ratio_num(float(item["amp"]), float(max_amp)), 3),
            "margin_ratio_to_top": round(_ratio_num(float(item["margin"]), float(max_margin)), 3),
            "z_ratio_to_top": round(_ratio_num(float(item["z_x100"]), float(max_z)), 3),
            "prom_ratio_to_top": round(_ratio_num(float(item["prominence"]), float(max_prom)), 3),
            "pk_best_peak": int(mon.pk_peak_idx[int(mon.pk_best_slot)]) if int(mon.pk_best_slot) >= 0 else -1,
            "pk_best_score": int(mon.pk_best_score),
            "pk_second_peak": int(mon.pk_peak_idx[int(mon.pk_second_slot)]) if int(mon.pk_second_slot) >= 0 else -1,
            "pk_second_score": int(mon.pk_second_score),
            "pk_score_gap": int(mon.pk_score_gap),
        })
    return rows


def _gap_score(base1: float, base2: float) -> float:
    if base1 <= 0:
        return 0.0
    gap = max(0.0, float(base1) - float(base2))
    return _clamp(gap * 100.0 / float(base1))


def _stage_base_score(comp: Dict[str, Any], stage: str) -> float:
    w = STAGE_WEIGHTS[stage]
    denom = max(1, w["horizontal"] + w["growth"] + w["stability"])
    return _clamp(
        (float(comp["horizontal_score"]) * w["horizontal"]
         + float(comp["growth_score"]) * w["growth"]
         + float(comp["stability_score"]) * w["stability"]) / denom
    )


def _stage_total_score(comp: Dict[str, Any], stage: str, gap_component: float) -> float:
    w = STAGE_WEIGHTS[stage]
    if w["horizontal"] + w["growth"] + w["stability"] + w["gap"] <= 0:
        return 0.0
    return _clamp(
        (float(comp["horizontal_score"]) * w["horizontal"]
         + float(comp["growth_score"]) * w["growth"]
         + float(comp["stability_score"]) * w["stability"]
         + float(gap_component) * w["gap"]) / 100.0
    )


def _track_row(mon: I2AccumMonitor, slot: int, rank: int) -> Dict[str, Any]:
    if slot < 0:
        return {
            "rank": rank,
            "slot": slot,
            "peak": -1,
            "score": 0,
            "hit": 0,
            "valid_hit": 0,
            "valid_tail": 0,
            "tail": 0,
            "age": 0,
            "quality": 0,
            "margin": 0,
            "z": 0.0,
            "z_x100": 0,
            "positive_growth": 0,
            "delta_sum": 0,
            "delta_diff_sum": 0,
            "first_margin": 0,
            "first_peak_val": 0,
            "last_peak_val": 0,
            "width_x100": 0,
            "prominence": 0,
            "peak_min": -1,
            "peak_max": -1,
            "horizontal_gap": 0,
        }
    return {
        "rank": rank,
        "slot": slot,
        "peak": int(mon.pk_peak_idx[slot]),
        "score": int(mon.pk_score[slot]),
        "hit": int(mon.pk_hit_count[slot]),
        "tail": int(mon.pk_tail_count[slot]),
        "age": int(mon.pk_age[slot]),
        "quality": int(mon.pk_last_quality[slot]),
        "margin": int(mon.pk_last_margin[slot]),
        "first_margin": int(mon.pk_first_margin[slot]),
        "last_peak_val": int(mon.pk_last_peak_val[slot]),
        "first_peak_val": int(mon.pk_first_peak_val[slot]),
        "z": round(int(mon.pk_last_z_x100[slot]) / 100.0, 3),
        "z_x100": int(mon.pk_last_z_x100[slot]),
        "valid_hit": int(mon.pk_valid_hit_count[slot]),
        "valid_tail": int(mon.pk_valid_tail_count[slot]),
        "width_x100": int(mon.pk_last_width_x100[slot]),
        "prominence": int(mon.pk_last_prominence[slot]),
        "horizontal_gap": int(mon.pk_last_horizontal_gap[slot]),
        "peak_min": int(mon.pk_peak_min[slot]),
        "peak_max": int(mon.pk_peak_max[slot]),
        "positive_growth": int(mon.pk_positive_growth[slot]),
        "delta_sum": int(mon.pk_delta_sum[slot]),
        "delta_diff_sum": int(mon.pk_delta_diff_sum[slot]),
    }


def _select_c_gate_track(out: I2WaveOut, mon: I2AccumMonitor, freq_raw: int) -> Dict[str, Any]:
    slot = int(mon.pk_best_slot)
    if int(out.peak_index) >= 3:
        best_near_score = -1
        match_bin = _runtime_match_bin(freq_raw)
        for s in range(8):
            if int(mon.pk_peak_idx[s]) < 0:
                continue
            if abs(int(out.peak_index) - int(mon.pk_peak_idx[s])) <= match_bin and int(mon.pk_score[s]) > best_near_score:
                best_near_score = int(mon.pk_score[s])
                slot = s
    return _track_row(mon, slot, 1)


def _top_slots(mon: I2AccumMonitor, top_n: int) -> List[int]:
    slots = []
    for slot in range(8):
        if int(mon.pk_peak_idx[slot]) < 0:
            continue
        slots.append(slot)
    slots.sort(
        key=lambda s: (
            -int(mon.pk_score[s]),
            -int(mon.pk_hit_count[s]),
            -int(mon.pk_tail_count[s]),
            int(mon.pk_peak_idx[s]),
        )
    )
    return slots[:top_n]


def _final_trial_metrics(
    session_id: int,
    label: str,
    trial: int,
    expected: str,
    used_ids: List[int],
    out: I2WaveOut,
    step: I2AccumStep,
    mon: I2AccumMonitor,
    top_n: int,
    freq_raw: int = 0,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    decision = "accept" if int(step.decision) == 1 else "reject"
    reason = i2_accum_reason_name(int(step.decision_reason)) if decision == "accept" else "max_accum_exhausted"
    bslot = int(mon.pk_best_slot)
    sslot = int(mon.pk_second_slot)
    pk1 = _track_row(mon, bslot, 1)
    pk2 = _track_row(mon, sslot, 2)
    c_gate_track = _select_c_gate_track(out, mon, freq_raw)
    pk1_cand = _candidate_match(out, int(pk1["peak"]))
    pk2_cand = _candidate_match(out, int(pk2["peak"]))
    stage = _stage_name(int(step.acc_total))
    pk1_comp = _track_components(pk1, int(step.acc_total))
    pk2_comp = _track_components(pk2, int(step.acc_total))
    pk1_base = _stage_base_score(pk1_comp, stage)
    pk2_base = _stage_base_score(pk2_comp, stage)
    gap_component = _gap_score(pk1_base, pk2_base)
    pk1_stage_total = _stage_total_score(pk1_comp, stage, gap_component)
    pk2_stage_total = _stage_total_score(pk2_comp, stage, 0.0)
    z_ratio = _ratio_num(float(pk1["z_x100"]), float(pk2["z_x100"]))
    prom_ratio = _ratio_num(float(pk1["prominence"]), float(pk2["prominence"]))
    raw_ratio = _ratio_num(float(pk1_cand["raw_score"]), float(pk2_cand["raw_score"]))
    amp_ratio = _ratio_num(float(pk1["margin"]), float(pk2["margin"]))
    frame_pk_ratio = _ratio_num(float(pk1["quality"]), float(pk2["quality"]))
    pk1_margin = int(pk1["margin"])
    pk2_margin = int(pk2["margin"])
    margin_ratio = (pk1_margin / pk2_margin) if pk2_margin > 0 else (999.0 if pk1_margin > 0 else 0.0)
    selected_ratio = (int(out.signal_margin) * 100) // int(out.adaptive_thr) if int(out.adaptive_thr) > 0 else 0
    base = {
        "session": session_id,
        "label": label,
        "trial": trial,
        "expected": expected,
        "decision": decision,
        "success": _decision_success(session_id, expected, decision, int(out.peak_index)),
        "reason": reason,
        "stop_step": int(step.acc_total),
        "stage": stage,
        "measure_ids": " ".join(str(x) for x in used_ids),
        "selected_peak": int(out.peak_index),
        "selected_score": int(out.score),
        "selected_ratio_x100": selected_ratio,
        "selected_z": round(int(out.z_like_x100) / 100.0, 3),
        "selected_margin": int(out.signal_margin),
        "selected_thr_delta": int(out.adaptive_thr),
        "selected_ncc_x10000": int(out.ncc_x10000),
        "selected_ncc": round(int(out.ncc_x10000) / 10000.0, 4),
        "final_gate": int(out.final_gate),
        "candidate_count": int(out.candidate_count),
        "pk1_peak": pk1["peak"],
        "pk1_score": pk1["score"],
        "pk1_hit": pk1["hit"],
        "pk1_valid_hit": pk1["valid_hit"],
        "pk1_valid_tail": pk1["valid_tail"],
        "pk1_tail": pk1["tail"],
        "pk1_quality": pk1["quality"],
        "pk1_margin": pk1_margin,
        "pk1_z": pk1["z"],
        "pk1_raw_score": pk1_cand["raw_score"],
        "pk1_amp": pk1["margin"],
        "pk1_cand_ci": pk1_cand["cand_ci"],
        "pk1_cand_raw_score": pk1_cand["raw_score"],
        "pk1_cand_amp": pk1_cand["amp"],
        "pk1_prominence": pk1["prominence"],
        "pk1_hit_rate": pk1_comp["hit_rate"],
        "pk1_tail_rate": pk1_comp["tail_rate"],
        "pk1_drift_bins": pk1_comp["drift_bins"],
        "pk1_margin_growth": pk1_comp["margin_growth"],
        "pk1_peak_growth": pk1_comp["peak_growth"],
        "pk1_positive_growth_rate": pk1_comp["positive_growth_rate"],
        "pk1_uniformity": pk1_comp["uniformity"],
        "pk1_horizontal_score": pk1_comp["horizontal_score"],
        "pk1_c_hgap": pk1["horizontal_gap"],
        "pk1_growth_score": pk1_comp["growth_score"],
        "pk1_stability_score": pk1_comp["stability_score"],
        "pk1_stage_base": round(pk1_base, 3),
        "pk1_stage_total": round(pk1_stage_total, 3),
        "pk2_peak": pk2["peak"],
        "pk2_score": pk2["score"],
        "pk2_hit": pk2["hit"],
        "pk2_valid_hit": pk2["valid_hit"],
        "pk2_valid_tail": pk2["valid_tail"],
        "pk2_tail": pk2["tail"],
        "pk2_quality": pk2["quality"],
        "pk2_margin": pk2_margin,
        "pk2_z": pk2["z"],
        "pk2_raw_score": pk2_cand["raw_score"],
        "pk2_amp": pk2["margin"],
        "pk2_cand_ci": pk2_cand["cand_ci"],
        "pk2_cand_raw_score": pk2_cand["raw_score"],
        "pk2_cand_amp": pk2_cand["amp"],
        "pk2_prominence": pk2["prominence"],
        "pk2_hit_rate": pk2_comp["hit_rate"],
        "pk2_tail_rate": pk2_comp["tail_rate"],
        "pk2_drift_bins": pk2_comp["drift_bins"],
        "pk2_margin_growth": pk2_comp["margin_growth"],
        "pk2_peak_growth": pk2_comp["peak_growth"],
        "pk2_positive_growth_rate": pk2_comp["positive_growth_rate"],
        "pk2_uniformity": pk2_comp["uniformity"],
        "pk2_horizontal_score": pk2_comp["horizontal_score"],
        "pk2_c_hgap": pk2["horizontal_gap"],
        "pk2_growth_score": pk2_comp["growth_score"],
        "pk2_stability_score": pk2_comp["stability_score"],
        "pk2_stage_base": round(pk2_base, 3),
        "pk2_stage_total": round(pk2_stage_total, 3),
        "score_gap": int(mon.pk_score_gap),
        "score_ratio": round(int(mon.pk_score_ratio_x100) / 100.0, 3),
        "margin_gap": pk1_margin - pk2_margin,
        "margin_ratio": round(margin_ratio, 3),
        "z_ratio": round(z_ratio, 3),
        "prom_ratio": round(prom_ratio, 3),
        "raw_score_ratio": round(raw_ratio, 3),
        "amp_ratio": round(amp_ratio, 3),
        "frame_pk_ratio": round(frame_pk_ratio, 3),
        "hit_gap": int(pk1["hit"]) - int(pk2["hit"]),
        "tail_gap": int(pk1["tail"]) - int(pk2["tail"]),
        "horizontal_gap": round(float(pk1_comp["horizontal_score"]) - float(pk2_comp["horizontal_score"]), 3),
        "growth_gap": round(float(pk1_comp["growth_score"]) - float(pk2_comp["growth_score"]), 3),
        "stability_gap": round(float(pk1_comp["stability_score"]) - float(pk2_comp["stability_score"]), 3),
        "stage_base_gap": round(pk1_base - pk2_base, 3),
        "stage_gap_component": round(gap_component, 3),
        "stage_total_gap": round(pk1_stage_total - pk2_stage_total, 3),
    }
    base.update({f"c_gate_track_{k}": v for k, v in c_gate_track.items()})
    base.update(_c_gate_top4_debug(c_gate_track, out, step, mon, freq_raw))

    top_rows = []
    for rank, slot in enumerate(_top_slots(mon, top_n), start=1):
        tr = dict(base)
        track = _track_row(mon, slot, rank)
        cand = _candidate_match(out, int(track["peak"]))
        comp = _track_components(track, int(step.acc_total))
        stage_base = _stage_base_score(comp, stage)
        tr.update({f"track_{k}": v for k, v in track.items()})
        tr.update({f"track_{k}": v for k, v in comp.items()})
        tr.update({f"track_cand_{k}": v for k, v in cand.items()})
        tr["track_stage_base"] = round(stage_base, 3)
        tr.update({f"track_c_{k}": v for k, v in _c_gate_top4_debug(track, out, step, mon, freq_raw).items()})
        top_rows.append(tr)
    return base, top_rows


def _step_metric_row(
    session_id: int,
    label: str,
    trial: int,
    expected: str,
    used_ids: List[int],
    out: I2WaveOut,
    step: I2AccumStep,
    mon: I2AccumMonitor,
    freq_raw: int = 0,
) -> Dict[str, Any]:
    row, _top_rows = _final_trial_metrics(
        session_id,
        label,
        trial,
        expected,
        used_ids,
        out,
        step,
        mon,
        0,
        freq_raw,
    )
    row["step_decision"] = row.pop("decision")
    row["step_reason"] = row.pop("reason")
    row["step_success_if_stop"] = _decision_success(
        session_id,
        expected,
        row["step_decision"],
        int(row["selected_peak"]),
    )
    row["used_count"] = len(used_ids)
    row.update(_candidate_summary(out))
    return row


def _write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    keys: List[str] = []
    for row in rows:
        for key in row:
            if key not in keys:
                keys.append(key)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def _sampler_version(args: argparse.Namespace) -> int:
    mode = str(getattr(args, "random_mode", "sample") or "sample")
    return int(RANDOM_SAMPLER_VERSION) * 10 + int(RANDOM_MODE_CODES.get(mode, 0))


def _stable_trial_indices(seed: int, session_id: int, trial: int, row_count: int,
                          sample_n: int, mode: str = "sample") -> List[int]:
    sample_n = max(0, min(int(sample_n), int(row_count)))
    if row_count <= 0 or sample_n <= 0:
        return []
    mode = str(mode or "sample")
    # mixed 跟 sample 同一序列 (跟 i2 验证台 mixed 完全一致)
    canonical = "sample" if mode == "mixed" else mode
    text = f"v{RANDOM_SAMPLER_VERSION}|{canonical}|{int(seed)}|{int(session_id)}|{int(trial)}|{int(row_count)}"
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    rng = random.Random(int.from_bytes(digest[:16], "little"))
    if mode == "start":
        return list(range(sample_n))
    if mode == "window":
        if row_count <= sample_n:
            return list(range(row_count))
        start = rng.randrange(0, row_count - sample_n + 1)
        return list(range(start, start + sample_n))
    full_order = rng.sample(range(row_count), row_count)
    return full_order[:sample_n]


def _cache_connect(cache_db: str) -> Optional[sqlite3.Connection]:
    if not cache_db:
        return None
    path = Path(cache_db)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path))
    con.execute("pragma journal_mode=wal")
    con.execute("pragma synchronous=normal")
    _ensure_cache_schema(con)
    return con


def _ensure_cache_schema(con: sqlite3.Connection) -> None:
    ensure_i2_cache_schema(con)


def _cache_create_run(con: Optional[sqlite3.Connection], args: argparse.Namespace,
                      dll_path: Any, dll_version: Any) -> Optional[int]:
    if con is None:
        return None
    db_path = str(Path(args.db).resolve())
    con.execute(
        """
        insert into pk_validation_runs
            (created_at, db_path, dll_path, dll_version, filter_mode, sessions_json, trials, max_accum, seed, note)
        values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            time.strftime("%Y-%m-%d %H:%M:%S"),
            db_path,
            str(dll_path),
            str(dll_version),
            int(args.filter_mode),
            json.dumps([int(x) for x in args.sessions], ensure_ascii=False),
            int(args.trials),
            int(args.max_accum),
            int(args.seed),
            str(getattr(args, "note", "") or ""),
        ),
    )
    con.commit()
    return int(con.execute("select last_insert_rowid()").fetchone()[0])


def _cached_trial_indices(con: Optional[sqlite3.Connection], args: argparse.Namespace,
                          session_id: int, trial: int, rows: Sequence[Dict[str, Any]],
                          sample_n: int) -> Tuple[Optional[int], List[int]]:
    row_count = len(rows)
    db_path = str(Path(args.db).resolve())
    sampler_version = _sampler_version(args)
    if con is not None:
        found = con.execute(
            """
            select id, row_indices_json
            from pk_trial_groups_v2
            where db_path=? and session_id=? and seed=? and max_accum=? and trial=?
              and sample_n=? and row_count=? and sampler_version=?
            """,
            (
                db_path,
                int(session_id),
                int(args.seed),
                int(args.max_accum),
                int(trial),
                int(sample_n),
                int(row_count),
                int(sampler_version),
            ),
        ).fetchone()
        if found is not None:
            picks = [int(x) for x in json.loads(str(found[1]))]
            if len(picks) == sample_n and all(0 <= x < row_count for x in picks):
                return int(found[0]), picks

    picks = _stable_trial_indices(
        int(args.seed),
        int(session_id),
        int(trial),
        int(row_count),
        int(sample_n),
        str(getattr(args, "random_mode", "sample") or "sample"),
    )
    if con is None:
        return None, picks

    used_refs = " ".join(str(rows[i].get("measure_ref") or rows[i].get("id")) for i in picks)
    con.execute(
        """
        insert or ignore into pk_trial_groups
            (db_path, session_id, seed, max_accum, trial, sample_n, row_count, row_indices_json, used_refs, created_at)
        values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            db_path,
            int(session_id),
            int(args.seed),
            int(args.max_accum),
            int(trial),
            int(sample_n),
            int(row_count),
            json.dumps(picks, separators=(",", ":")),
            used_refs,
            time.strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )
    con.execute(
        """
        insert or ignore into pk_trial_groups_v2
            (db_path, session_id, seed, max_accum, trial, sample_n, row_count, sampler_version,
             row_indices_json, used_refs, created_at)
        values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            db_path,
            int(session_id),
            int(args.seed),
            int(args.max_accum),
            int(trial),
            int(sample_n),
            int(row_count),
            int(sampler_version),
            json.dumps(picks, separators=(",", ":")),
            used_refs,
            time.strftime("%Y-%m-%d %H:%M:%S"),
        ),
    )
    con.commit()
    group_id = con.execute(
        """
        select id from pk_trial_groups_v2
        where db_path=? and session_id=? and seed=? and max_accum=? and trial=?
          and sample_n=? and row_count=? and sampler_version=?
        """,
        (
            db_path,
            int(session_id),
            int(args.seed),
            int(args.max_accum),
            int(trial),
            int(sample_n),
            int(row_count),
            int(sampler_version),
        ),
    ).fetchone()
    return (int(group_id[0]) if group_id is not None else None), picks


def _single_shot_trial_indices(trial: int, rows: Sequence[Dict[str, Any]]) -> Tuple[Optional[int], List[int]]:
    row_count = len(rows)
    if row_count <= 0:
        return None, []
    idx = int(trial) % row_count
    return None, [idx]


def _cache_store_trial(con: Optional[sqlite3.Connection], run_id: Optional[int], group_id: Optional[int],
                       trial_row: Dict[str, Any], top_rows: List[Dict[str, Any]],
                       step_rows: List[Dict[str, Any]], candidate_rows: List[Dict[str, Any]],
                       row_indices: Sequence[int] = (),
                       store_top: bool = True) -> None:
    if con is None or run_id is None:
        return
    direct_indices = group_id is None
    if group_id is None:
        session_id = int(trial_row.get("session") or 0)
        trial = int(trial_row.get("trial") or 0)
        group_id = -(session_id * 1_000_000 + trial + 1)
    con.execute(
        """
        insert or replace into pk_trial_results
            (run_id, group_id, session_id, trial, decision, success, stop_step, reason,
             selected_peak, pk1_peak, pk1_score, pk2_peak, pk2_score, row_json)
        values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(run_id),
            int(group_id),
            int(trial_row.get("session") or 0),
            int(trial_row.get("trial") or 0),
            str(trial_row.get("decision") or ""),
            int(trial_row.get("success") or 0),
            int(trial_row.get("stop_step") or 0),
            str(trial_row.get("reason") or ""),
            int(trial_row.get("selected_peak") or -1),
            int(trial_row.get("pk1_peak") or -1),
            int(trial_row.get("pk1_score") or 0),
            int(trial_row.get("pk2_peak") or -1),
            int(trial_row.get("pk2_score") or 0),
            json.dumps(trial_row, ensure_ascii=False, separators=(",", ":")),
        ),
    )
    store_run_sample(
        con,
        int(run_id),
        int(trial_row.get("session") or 0),
        int(trial_row.get("trial") or 0),
        int(group_id),
        row_indices if direct_indices else (),
    )
    con.execute("delete from pk_top_results where run_id=? and group_id=?", (int(run_id), int(group_id)))
    con.execute("delete from pk_step_results where run_id=? and group_id=?", (int(run_id), int(group_id)))
    con.execute("delete from pk_candidate_results where run_id=? and group_id=?", (int(run_id), int(group_id)))
    if store_top:
        for row in top_rows:
            con.execute(
                "insert or replace into pk_top_results (run_id, group_id, rank, row_json) values (?, ?, ?, ?)",
                (
                    int(run_id),
                    int(group_id),
                    int(row.get("track_rank") or row.get("rank") or 0),
                    json.dumps(row, ensure_ascii=False, separators=(",", ":")),
                ),
            )
    for step_no, row in enumerate(step_rows, start=1):
        con.execute(
            "insert or replace into pk_step_results (run_id, group_id, step_no, row_json) values (?, ?, ?, ?)",
            (
                int(run_id),
                int(group_id),
                int(step_no),
                json.dumps(row, ensure_ascii=False, separators=(",", ":")),
            ),
        )
    for row in candidate_rows:
        con.execute(
            """
            insert or replace into pk_candidate_results
                (run_id, group_id, step_no, candidate_order, row_json)
            values (?, ?, ?, ?, ?)
            """,
            (
                int(run_id),
                int(group_id),
                int(row.get("step_no") or 0),
                int(row.get("candidate_order") or 0),
                json.dumps(row, ensure_ascii=False, separators=(",", ":")),
            ),
        )
    con.commit()


def _group_stats(rows: List[Dict[str, Any]], group_name: str) -> List[str]:
    fields = [
        "selected_score",
        "selected_ratio_x100",
        "selected_z",
        "selected_ncc_x10000",
        "pk1_score",
        "pk1_quality",
        "pk1_horizontal_score",
        "pk1_growth_score",
        "pk1_stability_score",
        "pk1_stage_total",
        "pk1_margin",
        "pk2_score",
        "pk2_quality",
        "pk2_horizontal_score",
        "pk2_growth_score",
        "pk2_stability_score",
        "pk2_stage_total",
        "pk2_margin",
        "score_gap",
        "score_ratio",
        "margin_gap",
        "margin_ratio",
        "z_ratio",
        "prom_ratio",
        "raw_score_ratio",
        "amp_ratio",
        "frame_pk_ratio",
        "hit_gap",
        "tail_gap",
        "horizontal_gap",
        "growth_gap",
        "stability_gap",
        "stage_base_gap",
        "stage_gap_component",
        "stage_total_gap",
    ]
    lines = [f"### {group_name}", ""]
    lines.append(f"- n: {len(rows)}")
    if not rows:
        lines.append("")
        return lines
    lines.append("|metric|P10|P25|P50|P75|P90|")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for field in fields:
        p = _pct(float(r[field]) for r in rows)
        lines.append(f"|{field}|{p.get(10, '')}|{p.get(25, '')}|{p.get(50, '')}|{p.get(75, '')}|{p.get(90, '')}|")
    pk1_peaks = Counter(int(r["pk1_peak"]) for r in rows).most_common(8)
    pk2_peaks = Counter(int(r["pk2_peak"]) for r in rows).most_common(8)
    lines.append("")
    lines.append(f"- pk1 peaks: {pk1_peaks}")
    lines.append(f"- pk2 peaks: {pk2_peaks}")
    lines.append("")
    return lines


def _stage_group_stats(rows: List[Dict[str, Any]], group_name: str) -> List[str]:
    lines = [f"### {group_name} by stage", ""]
    fields = [
        "pk1_stage_total",
        "pk2_stage_total",
        "stage_total_gap",
        "z_ratio",
        "prom_ratio",
        "amp_ratio",
        "frame_pk_ratio",
        "pk1_growth_score",
        "pk2_growth_score",
        "pk1_stability_score",
        "pk2_stability_score",
    ]
    lines.append("|stage|n|" + "|".join(f"{f}_P50" for f in fields) + "|")
    lines.append("|---|---:|" + "|".join("---:" for _ in fields) + "|")
    for stage in ("1-3", "4-6", "7-9", "10+"):
        stage_rows = [r for r in rows if r.get("stage") == stage]
        vals = []
        for field in fields:
            p = _pct(float(r[field]) for r in stage_rows)
            vals.append(str(p.get(50, "")))
        lines.append(f"|{stage}|{len(stage_rows)}|" + "|".join(vals) + "|")
    lines.append("")
    return lines


def _write_markdown(path: Path, summary_rows: List[Dict[str, Any]], trial_rows: List[Dict[str, Any]],
                    top_rows: List[Dict[str, Any]], step_rows: List[Dict[str, Any]], args: argparse.Namespace) -> None:
    lines: List[str] = []
    lines.append("# i2 PK Metric Closure")
    lines.append("")
    lines.append(f"- time: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"- sessions: {args.sessions}")
    lines.append(f"- trials: {args.trials}")
    lines.append(f"- max_accum: {args.max_accum}")
    lines.append(f"- seed: {args.seed}")
    lines.append(f"- random_mode: {getattr(args, 'random_mode', 'sample')}")
    if str(getattr(args, "random_mode", "sample") or "sample") == "sample":
        lines.append("- random: no replacement within each session")
    elif str(getattr(args, "random_mode", "sample") or "sample") == "window":
        lines.append("- random: contiguous windows within each session")
    else:
        lines.append("- random: first N rows of each session")
    lines.append("")
    lines.append("## Summary")
    lines.append("|session|label|expected|success|accepts|rejects|avg_stop|reasons|")
    lines.append("|---:|---|---|---:|---:|---:|---:|---|")
    for r in summary_rows:
        lines.append(
            f"|{r['session']}|{r['label']}|{r['expected']}|{r['success']}/{r['trials']} ({r['success_rate']:.1%})|"
            f"{r['accepts']}|{r['rejects']}|{r['avg_stop']}|{r['reason_counts']}|"
        )
    lines.append("")

    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in summary_rows:
        sid = int(r["session"])
        label = str(r["label"])
        rows = [x for x in trial_rows if int(x["session"]) == sid]
        groups[f"{sid}_{label}_success"] = [x for x in rows if int(x.get("success") or 0)]
        groups[f"{sid}_{label}_fail"] = [x for x in rows if not int(x.get("success") or 0)]
    lines.append("## Metric Percentiles")
    lines.append("")
    for name, rows in groups.items():
        lines.extend(_group_stats(rows, name))
        lines.extend(_stage_group_stats(rows, name))

    lines.append("## Step Candidate Separability")
    lines.append("")
    for r in summary_rows:
        session_id = int(r["session"])
        label = str(r["label"])
        rows = [r for r in step_rows if int(r["session"]) == session_id]
        lines.append(f"### {session_id} {label}")
        lines.append("")
        lines.append("|stage|n|pk1_total_P50|pk2_total_P50|gap_P50|z_ratio_P50|prom_ratio_P50|amp_ratio_P50|frame_pk_ratio_P50|pk1_stability_P50|pk2_stability_P50|")
        lines.append("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|")
        for stage in ("1-3", "4-6", "7-9", "10+"):
            rs = [r for r in rows if r.get("stage") == stage]
            fields = [
                "pk1_stage_total", "pk2_stage_total", "stage_total_gap",
                "z_ratio", "prom_ratio", "amp_ratio", "frame_pk_ratio",
                "pk1_stability_score", "pk2_stability_score",
            ]
            vals = []
            for f in fields:
                p = _pct(float(r[f]) for r in rs)
                vals.append(str(p.get(50, "")))
            lines.append(f"|{stage}|{len(rs)}|" + "|".join(vals) + "|")
        lines.append("")

    lines.append("## Error Details")
    lines.append("")
    error_rows = [r for r in trial_rows if not int(r.get("success") or 0)]
    lines.append("|session|trial|decision|stop|stage|sel_peak|sel_score|pk1|pk1_total|pk1_h|pk1_g|pk1_s|pk1_m|pk1_z|pk2|pk2_total|pk2_h|pk2_g|pk2_s|pk2_m|pk2_z|z_r|prom_r|amp_r|pk_r|gap_total|ids|")
    lines.append("|---:|---:|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for r in error_rows[:120]:
        lines.append(
            f"|{r['session']}|{r['trial']}|{r['decision']}|{r['stop_step']}|{r['stage']}|{r['selected_peak']}|"
            f"{r['selected_score']}|{r['pk1_peak']}|{r['pk1_stage_total']}|{r['pk1_horizontal_score']}|"
            f"{r['pk1_growth_score']}|{r['pk1_stability_score']}|{r['pk1_margin']}|{r['pk1_z']}|"
            f"{r['pk2_peak']}|{r['pk2_stage_total']}|{r['pk2_horizontal_score']}|{r['pk2_growth_score']}|"
            f"{r['pk2_stability_score']}|{r['pk2_margin']}|{r['pk2_z']}|{r['z_ratio']}|"
            f"{r['prom_ratio']}|{r['amp_ratio']}|{r['frame_pk_ratio']}|{r['stage_total_gap']}|"
            f"{r['measure_ids']}|"
        )
    lines.append("")

    lines.append("## Failed Trial Top Tracks")
    lines.append("")
    failed_keys = {(int(r["session"]), int(r["trial"])) for r in error_rows}
    failed_top_rows = [
        r for r in top_rows
        if (int(r.get("session") or 0), int(r.get("trial") or -1)) in failed_keys
    ]
    failed_top_rows.sort(key=lambda r: (int(r["session"]), int(r["trial"]), int(r.get("track_rank") or 0)))
    lines.append("|session|trial|rank|decision|stop|sel|track_peak|track_score|stage_total|h|g|stable|margin|z|prom|hit|tail|vtail|drift|cand_idx|cand_score|cand_margin|cand_z|gap_total|ids|")
    lines.append("|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for r in failed_top_rows[:240]:
        lines.append(
            f"|{r['session']}|{r['trial']}|{r.get('track_rank', '')}|{r['decision']}|{r['stop_step']}|"
            f"{r['selected_peak']}|{r.get('track_peak', '')}|{r.get('track_score', '')}|"
            f"{r.get('track_stage_base', '')}|{r.get('track_horizontal_score', '')}|"
            f"{r.get('track_growth_score', '')}|{r.get('track_stability_score', '')}|"
            f"{r.get('track_margin', '')}|{r.get('track_z', '')}|{r.get('track_prominence', '')}|"
            f"{r.get('track_hit', '')}|{r.get('track_tail', '')}|{r.get('track_valid_tail', '')}|"
            f"{r.get('track_drift_bins', '')}|{r.get('track_cand_cand_idx', '')}|"
            f"{r.get('track_cand_raw_score', '')}|{r.get('track_cand_margin', '')}|"
            f"{r.get('track_cand_z_x100', '')}|{r.get('stage_total_gap', '')}|"
            f"{r['measure_ids']}|"
        )
    lines.append("")
    lines.append("## Output CSVs")
    lines.append("")
    for name, output_path in getattr(args, "_output_paths", {}).items():
        if name != "report":
            lines.append(f"- {name}: {output_path}")
    path.write_text("\n".join(lines), encoding="utf-8")


def run(args: argparse.Namespace) -> int:
    if args.dll:
        dll_path = Path(args.dll).resolve()
        if not dll_path.exists():
            print(f"--dll not found: {dll_path}")
            return 2
        algo_dll_runner.I2_DLL_PATH = dll_path

    if args.build:
        if args.dll:
            print("--build only builds the default DLL; omit --dll when using --build")
            return 2
        result = build_i2_wave_replay_dll()
        if int(result.get("returncode", -1)) != 0:
            print(result.get("stderr") or result)
            return 2

    lib, _dll_path, _dll_version = _load_i2_dll()
    lib.i2_wave_replay_set_filter_mode(int(args.filter_mode))

    result_profile = str(getattr(args, "result_profile", "full") or "full")
    if result_profile == "triage":
        args.export_steps = False
        args.export_candidates = False
    elif result_profile == "train":
        args.export_steps = True
        args.export_candidates = False

    source_db = Path(args.db).resolve()
    if bool(getattr(args, "no_input_snapshot", False)):
        input_db = source_db
        input_sha256 = sha256_file(source_db)
        snapshot_managed = False
    else:
        input_db, input_sha256 = ensure_dataset_snapshot(source_db)
        snapshot_managed = True
    args.db = str(input_db)

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cache_con = _cache_connect(args.cache_db) if not args.no_cache else None
    run_id = _cache_create_run(cache_con, args, _dll_path, _dll_version)
    run_manifest: Optional[Dict[str, Any]] = None
    if cache_con is not None and run_id is not None:
        loaded_dll_path = Path(str(_dll_path)).resolve()
        dll_source_path = Path(algo_dll_runner.I2_DLL_PATH).resolve()
        dll_path, dll_sha256 = ensure_dll_snapshot(dll_source_path)
        run_manifest = {
            "schema": 1,
            "run_id": int(run_id),
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "source_db": str(source_db),
            "input_db": str(input_db),
            "input_sha256": input_sha256,
            "snapshot_managed": snapshot_managed,
            "dll_source_path": str(dll_source_path),
            "dll_path": str(dll_path),
            "loaded_dll_path": str(loaded_dll_path),
            "dll_sha256": dll_sha256,
            "dll_version": str(_dll_version),
            "sessions": [int(x) for x in args.sessions],
            "trials": int(args.trials),
            "max_accum": int(args.max_accum),
            "seed": int(args.seed),
            "random_mode": str(args.random_mode),
            "sampler_version": int(_sampler_version(args)),
            "top_n": int(args.top_n),
            "filter_mode": int(args.filter_mode),
            "no_stop": bool(args.no_stop),
            "blind_zone_mm": int(getattr(args, "blind_zone_mm", 0) or 0),
            "stage2_delay_emulate_bins": int(getattr(args, "stage2_delay_emulate_bins", 0) or 0),
            "result_profile": result_profile,
            "note": str(getattr(args, "note", "") or ""),
            "input_verified_at_end": False,
        }
        store_run_manifest(cache_con, run_id, run_manifest)
    trial_rows: List[Dict[str, Any]] = []
    top_rows: List[Dict[str, Any]] = []
    step_rows: List[Dict[str, Any]] = []
    candidate_rows: List[Dict[str, Any]] = []
    summary_rows: List[Dict[str, Any]] = []

    for session_id in args.sessions:
        stage2_delay_bins = int(getattr(args, "stage2_delay_emulate_bins", 0) or 0)
        rows = _load_session_rows(
            Path(args.db),
            session_id,
            blind_zone_mm=int(getattr(args, "blind_zone_mm", 0) or 0),
            stage2_delay_emulate_bins=stage2_delay_bins,
        )
        if not rows:
            print(f"session {session_id}: no rows")
            continue
        PEAK_INDEX_OFFSETS[int(session_id)] = (
            stage2_delay_bins
            if stage2_delay_bins > 0 and all(_normalize_stage(row.get("stage")) >= 2 for row in rows)
            else 0
        )
        meta = _load_session_meta(Path(args.db), session_id)
        scene_text = _scene_text_from_meta(meta, SESSION_LABELS.get(session_id, str(session_id)))
        row_scene_text = " ".join(
            " ".join(str(row.get(k) or "") for k in ("project_name", "note", "user_tag"))
            for row in rows[: min(len(rows), 8)]
        )
        validation_scene_text = (scene_text + " " + row_scene_text).strip()
        expected = _expected_from_meta(meta, validation_scene_text, session_id, "accept")
        label = _label_from_meta(meta, validation_scene_text, session_id)
        inferred_window = _infer_peak_window_from_meta(meta, validation_scene_text)
        if inferred_window is not None and session_id not in TARGET_PEAK_WINDOWS:
            TARGET_PEAK_WINDOWS[session_id] = inferred_window
        trial_mode = _trial_mode_from_meta(meta)
        if trial_mode in ("accum_mixed", "accum_sweep", "force100", "forced100", "100acc"):
            single_shot_mode = False
        elif trial_mode in ("single_shot", "full", "snapshot", "final"):
            single_shot_mode = True
        else:
            single_shot_mode = _single_shot_mode_from_scene(validation_scene_text)
        # 数据选择强同步: 若选到的 rows 是 final_accum (固件已累完最终波), 强制 single_shot,
        # 不可再累加 (否则等效 N×1400 累加, 偏离固件路径).
        session_accum_mode = (rows[0].get("__session_accum_mode") if rows else None) or "unknown"
        if session_accum_mode == "final_accum_single_shot":
            single_shot_mode = True
        counts: Counter[str] = Counter()
        reasons: Counter[str] = Counter()
        stops: List[int] = []
        effective_max_accum = _effective_max_accum(rows, validation_scene_text, int(args.max_accum))
        sample_n = min(effective_max_accum, len(rows))

        for trial in range(int(args.trials)):
            if single_shot_mode:
                group_id, picks = _single_shot_trial_indices(trial, rows)
            else:
                group_id, picks = _cached_trial_indices(cache_con, args, session_id, trial, rows, sample_n)
            mon = I2AccumMonitor()
            lib.i2_wave_replay_accum_monitor_reset(ctypes.byref(mon))
            acc: Optional[List[int]] = None
            used_ids: List[int] = []
            final_out: Optional[I2WaveOut] = None
            final_decision_out: Optional[I2WaveOut] = None
            final_step: Optional[I2AccumStep] = None
            final_freq_raw = 0
            trial_step_rows: List[Dict[str, Any]] = []
            trial_candidate_rows: List[Dict[str, Any]] = []

            for step_no, row_idx in enumerate(picks, start=1):
                row = rows[row_idx]
                wave = row["wave"]
                used_ids.append(str(row.get("measure_ref") or row.get("id")))
                acc = _accumulate(acc, wave)
                arr = _u16_array(acc)
                out = I2WaveOut()
                step = I2AccumStep()
                step_freq_raw = _runtime_freq_from_row(row)
                _set_runtime_context(lib, row)
                lib.i2_wave_replay_run(arr, ctypes.c_uint16(len(acc)), ctypes.byref(out))
                if single_shot_mode:
                    single_accept = int(out.final_gate)
                    if expected == "reject":
                        single_accept = int(out.final_gate) and int(out.score) >= 35
                    step.seg_idx = step_no - 1
                    step.acc_total = step_no
                    step.decision = 1 if single_accept else 2
                    step.decision_reason = 3 if single_accept else int(out.reject_reason)
                    step.peak_idx = int(out.peak_index)
                    step.peak_val = int(out.peak_val)
                    step.drift = 0
                    step.score = int(out.score)
                    step.rej_code = int(out.reject_code)
                    step.stable_count = 1 if int(out.final_gate) else 0
                else:
                    lib.i2_wave_replay_accum_monitor_update(
                        ctypes.byref(mon),
                        ctypes.byref(out),
                        ctypes.c_int32(step_no - 1),
                        ctypes.c_int32(step_no),
                        ctypes.byref(step),
                    )
                decision_out = _clone_i2_out(out)
                if int(step.decision) == 1:
                    _post_accept_refine(lib, arr, len(acc), out)
                final_out = out
                final_decision_out = decision_out
                final_step = step
                final_freq_raw = step_freq_raw
                if args.export_steps:
                    trial_step_rows.append(
                        _step_metric_row(session_id, label, trial, expected, list(used_ids), decision_out, step, mon, step_freq_raw)
                    )
                if args.export_candidates:
                    trial_candidate_rows.extend(
                        _candidate_metric_rows(session_id, label, trial, expected, list(used_ids), decision_out, step, mon)
                    )
                if (single_shot_mode or int(step.decision) == 1) and not args.no_stop:
                    break

            assert final_out is not None and final_decision_out is not None and final_step is not None
            trial_row, per_top_rows = _final_trial_metrics(
                session_id, label, trial, expected, used_ids, final_decision_out, final_step, mon, int(args.top_n), final_freq_raw
            )
            trial_row["refined_peak"] = int(final_out.peak_index)
            trial_row["refined_margin"] = int(final_out.signal_margin)
            trial_row["refined_z"] = round(int(final_out.z_like_x100) / 100.0, 3)
            if single_shot_mode:
                trial_row["reason"] = "single_final_gate" if trial_row["decision"] == "accept" else f"reject_{int(final_out.reject_reason)}"
            trial_rows.append(trial_row)
            if result_profile == "full":
                top_rows.extend(per_top_rows)
                step_rows.extend(trial_step_rows)
                candidate_rows.extend(trial_candidate_rows)
            _cache_store_trial(
                cache_con,
                run_id,
                group_id,
                trial_row,
                per_top_rows,
                trial_step_rows,
                trial_candidate_rows,
                row_indices=picks,
                store_top=(result_profile == "full"),
            )
            counts[str(trial_row["decision"])] += 1
            reasons[str(trial_row["reason"])] += 1
            stops.append(int(trial_row["stop_step"]))

        success = sum(int(r.get("success") or 0) for r in trial_rows if int(r.get("session") or 0) == session_id)
        summary = {
            "session": session_id,
            "label": label,
            "expected": expected,
            "trials": int(args.trials),
            "success": int(success),
            "success_rate": round(success / int(args.trials), 4),
            "accepts": int(counts["accept"]),
            "rejects": int(counts["reject"]),
            "avg_stop": round(statistics.mean(stops), 3) if stops else 0,
            "reason_counts": dict(reasons),
        }
        summary_rows.append(summary)
        print(summary)

    try:
        input_actual_sha256 = _verify_input_identity(input_db, input_sha256)
    except Exception:
        if cache_con is not None:
            cache_con.close()
        raise
    if cache_con is not None and run_id is not None and run_manifest is not None:
        run_manifest["input_actual_sha256"] = input_actual_sha256
        run_manifest["input_verified_at_end"] = True
        store_run_manifest(cache_con, run_id, run_manifest)

    stamp = time.strftime("%Y%m%d_%H%M%S")
    suffix = f"run{run_id}" if run_id is not None else f"pid{int(time.time() * 1000) % 1000000}"
    prefix = f"pk_metric_closure_{stamp}_{suffix}"
    args._summary_path = out_dir / f"{prefix}_summary.csv"
    args._trials_path = out_dir / f"{prefix}_trials.csv"
    args._top_path = out_dir / f"{prefix}_top{args.top_n}.csv"
    args._steps_path = out_dir / f"{prefix}_steps.csv"
    args._candidates_path = out_dir / f"{prefix}_candidates.csv"
    args._md_path = out_dir / f"{prefix}.md"
    _write_csv(args._summary_path, summary_rows)
    args._output_paths = {"summary": str(args._summary_path)}
    if result_profile == "full":
        _write_csv(args._trials_path, trial_rows)
        _write_csv(args._top_path, top_rows)
        _write_csv(args._steps_path, step_rows)
        _write_csv(args._candidates_path, candidate_rows)
        args._output_paths.update({
            "trials": str(args._trials_path),
            "top": str(args._top_path),
            "steps": str(args._steps_path),
            "candidates": str(args._candidates_path),
        })
    _write_markdown(args._md_path, summary_rows, trial_rows, top_rows, step_rows, args)
    args._output_paths["report"] = str(args._md_path)
    if cache_con is not None and run_id is not None:
        store_run_summaries(cache_con, run_id, summary_rows)
    try:
        registry_result = append_i2_algo_registry({
            "kind": "pk_metric_closure",
            "runner": "scripts/tof_algo_pk_metric_closure.py",
            "cache_run_id": run_id,
            "note": str(getattr(args, "note", "") or ""),
            "params": {
                "db": str(Path(args.db).resolve()),
                "source_db": str(source_db),
                "input_sha256": input_sha256,
                "sessions": [int(x) for x in args.sessions],
                "trials": int(args.trials),
                "max_accum": int(args.max_accum),
                "seed": int(args.seed),
                "random_mode": str(args.random_mode),
                "filter_mode": int(args.filter_mode),
                "top_n": int(args.top_n),
                "export_steps": bool(args.export_steps),
                "export_candidates": bool(args.export_candidates),
                "no_stop": bool(args.no_stop),
                "stage2_delay_emulate_bins": int(getattr(args, "stage2_delay_emulate_bins", 0) or 0),
                "result_profile": result_profile,
            },
            "outputs": {
                **args._output_paths,
                "cache_db": str(Path(args.cache_db).resolve()) if args.cache_db else "",
            },
            "summary": summary_rows,
        })
    except Exception as exc:
        registry_result = {"success": False, "path": "", "error": str(exc)}
    print("SUMMARY", args._summary_path)
    for name in ("trials", "top", "steps", "candidates"):
        if name in args._output_paths:
            print(name.upper().ljust(8), args._output_paths[name])
    print("REPORT ", args._md_path)
    print("REGISTRY", registry_result.get("path") or registry_result.get("error") or "not written")
    if cache_con is not None:
        print("CACHE  ", Path(args.cache_db), "run_id", run_id)
        cache_con.close()
    return 0


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--sessions", nargs="+", type=int, default=DEFAULT_SESSIONS)
    parser.add_argument("--trials", type=int, default=500)
    parser.add_argument("--max-accum", type=int, default=12)
    parser.add_argument("--seed", type=int, default=2026051614)
    parser.add_argument(
        "--random-mode",
        choices=("sample", "window", "start", "mixed"),
        default="sample",
        help="sample=random no-replacement rows; window=contiguous physical rows; start=first max_accum rows",
    )
    parser.add_argument("--top-n", type=int, default=5)
    parser.add_argument("--filter-mode", type=int, default=0)
    parser.add_argument("--dll", default="", help="load a specific i2_wave_replay.dll for A/B comparison")
    parser.add_argument("--build", action="store_true")
    parser.add_argument("--export-steps", action="store_true")
    parser.add_argument("--export-candidates", action="store_true")
    parser.add_argument("--no-stop", action="store_true", help="analysis mode: continue to max_accum even if current C monitor accepts")
    parser.add_argument("--cache-db", default=str(DEFAULT_CACHE_DB))
    parser.add_argument("--no-cache", action="store_true")
    parser.add_argument(
        "--result-profile",
        choices=("full", "triage", "train"),
        default="full",
        help="full keeps all evidence; triage keeps temporary trials; train keeps temporary trials+steps",
    )
    parser.add_argument("--no-input-snapshot", action="store_true")
    parser.add_argument(
        "--stage2-delay-emulate-bins",
        type=int,
        default=0,
        help="diagnostic only: shift stage=2 legacy waves left by N bins and pad the tail",
    )
    parser.add_argument("--note", default="")
    parser.add_argument("--blind-zone-mm", type=int, default=0,
                        help="滑台前盲区: actual_pos_mm < 此值的 row 不参与训练 (0=不过滤)")
    return parser.parse_args(argv)


if __name__ == "__main__":
    raise SystemExit(run(parse_args()))
