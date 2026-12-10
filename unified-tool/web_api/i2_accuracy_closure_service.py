from __future__ import annotations

from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from web_api.i2_accuracy_closure import I2AccuracyClosureProbe


DbCall = Callable[..., Dict[str, Any]]
ReplayFn = Callable[[Dict[str, Any]], Dict[str, Any]]
BoolParser = Callable[[Any, bool], bool]


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "y", "on"):
        return True
    if text in ("0", "false", "no", "n", "off"):
        return False
    return default


def parse_snapshot_ids(value: Any) -> List[int]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw_items = value
    else:
        raw_items = str(value).replace("，", ",").split(",")
    out: List[int] = []
    for item in raw_items:
        try:
            mid = int(str(item).strip())
        except Exception:
            continue
        if mid > 0 and mid not in out:
            out.append(mid)
    return out


def _int_param(data: Dict[str, Any], key: str, alt_key: str = "", default: int = 0,
               min_value: Optional[int] = None, max_value: Optional[int] = None) -> int:
    raw = data.get(key)
    if raw in (None, "") and alt_key:
        raw = data.get(alt_key)
    try:
        value = int(raw)
    except Exception:
        value = int(default)
    if min_value is not None:
        value = max(int(min_value), value)
    if max_value is not None:
        value = min(int(max_value), value)
    return value


def closure_flow_contract() -> Dict[str, Any]:
    return {
        "name": "i2_accuracy_closure",
        "rule": "Do not fit or export compensation until waveform replay and firmware fields agree enough to share one coordinate system.",
        "steps": [
            {
                "id": "capture",
                "label": "capture waveform",
                "input": "hardware measurement",
                "output": "range_snapshots.wave_b64 plus firmware telemetry fields",
                "must_hold": "wave_b64 is the waveform used for later replay; stage/freq/add context is saved with it",
            },
            {
                "id": "dll_replay",
                "label": "replay same waveform",
                "input": "range_snapshots.wave_b64",
                "output": "DLL C core out.front_x10/out.uncal_dist_mm/out.cal_dist_mm",
                "must_hold": "DLL and firmware C are expected to produce comparable algorithm coordinates for the same waveform",
            },
            {
                "id": "physical_alignment",
                "label": "physical K/b alignment",
                "input": "front_x10 or peak_x10, stage_id, true_mm",
                "output": "base_mm / uncal_dist_mm",
                "must_hold": "K/b only maps physical point to distance; it must not absorb freq/pulse residual compensation",
            },
            {
                "id": "residual_fit",
                "label": "fit aligned residual",
                "input": "base_mm residual plus runtime features such as freq_raw and pulse_width",
                "output": "target compensation correction_mm",
                "must_hold": "fit target is true_mm - base_mm; true_mm is not a runtime input",
            },
            {
                "id": "sync_to_c",
                "label": "push and verify C",
                "input": "generated C block and physical alignment defines",
                "output": "rebuilt replay DLL and MCU C source ready for firmware build",
                "must_hold": "Python correction and C/DLL correction match before calling it synced",
            },
        ],
    }


def _issue_hint(issue: Any) -> str:
    issue = str(issue or "")
    if issue == "front_coordinate_delta":
        return "Firmware DB front/peak coordinate differs from DLL replay; inspect firmware acquisition path before fitting compensation."
    if issue == "physical_alignment_or_firmware_distance_delta":
        return "Firmware distance differs while coordinates are close; inspect physical K/b, stage offsets, or the firmware distance output path."
    if issue == "target_compensation_too_small_for_residual":
        return "DLL replay is still far from truth and target compensation is too small; refit residual after physical alignment."
    if issue == "dll_model_residual_large":
        return "DLL replay residual is large even after compensation; check model family, feature grouping, and validation split."
    return "No large closure issue detected by this coarse probe."


class I2AccuracyClosureService:
    def __init__(
        self,
        db_call: DbCall,
        replay_fn: Optional[ReplayFn],
        *,
        bool_parser: Optional[BoolParser] = None,
        replay_error: str = "",
    ):
        self.db_call = db_call
        self.replay_fn = replay_fn
        self.bool_parser = bool_parser or _as_bool
        self.replay_error = replay_error or ""

    def load_rows(self, params: Optional[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Optional[str]]:
        data = params if isinstance(params, dict) else {}
        ids = parse_snapshot_ids(data.get("ids") or data.get("snapshot_ids") or data.get("snapshotIds"))
        limit = _int_param(data, "limit", default=200, min_value=1, max_value=1000)
        offset = _int_param(data, "offset", default=0, min_value=0)
        rows: List[Dict[str, Any]] = []

        if ids:
            for mid in ids[:limit]:
                one = self.db_call("get_range_snapshot", int(mid), True)
                if isinstance(one, dict) and one.get("success") and isinstance(one.get("item"), dict):
                    rows.append(one["item"])
            return rows, {"ids": ids, "session_id": data.get("session_id", data.get("sessionId")), "limit": limit, "offset": offset}, None

        sid = data.get("session_id", data.get("sessionId"))
        if sid in (None, ""):
            return [], {"ids": [], "session_id": None, "limit": limit, "offset": offset}, "session_id or ids required"
        filters: Dict[str, Any] = {"session_id": int(sid)}
        for key in ("force_stage", "forceStage", "record_type", "source_tab"):
            if key in data and data.get(key) not in (None, ""):
                filters[key] = data.get(key)
        q = self.db_call("query_range_snapshots", filters, limit, offset, True)
        if not isinstance(q, dict) or not q.get("success"):
            return [], {"ids": [], "session_id": sid, "limit": limit, "offset": offset, "filters": filters}, (q or {}).get("error") or "query_range_snapshots failed"
        rows = list(q.get("items") or [])
        return rows, {"ids": [], "session_id": sid, "limit": limit, "offset": offset, "filters": filters}, None

    def probe(self, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if self.replay_fn is None:
            return {"success": False, "error": self.replay_error or "i2 replay dll unavailable"}
        data = params if isinstance(params, dict) else {}
        rows, query, error = self.load_rows(data)
        if error:
            return {"success": False, "error": error, "query": query, "closure_flow": closure_flow_contract()}

        filter_mode = _int_param(data, "filter_mode", "filterMode", default=0)
        include_trace = self.bool_parser(data.get("include_trace", data.get("includeTrace")), False)
        trace_tail_chars = _int_param(data, "trace_tail_chars", "traceTailChars", default=800, min_value=0, max_value=20000)
        max_detail_rows = _int_param(data, "max_detail_rows", "maxDetailRows", default=300, min_value=0, max_value=1000)

        probe = I2AccuracyClosureProbe(self.replay_fn)
        result = probe.analyze_rows(
            rows,
            filter_mode=filter_mode,
            include_trace=include_trace,
            trace_tail_chars=trace_tail_chars,
            max_detail_rows=max_detail_rows,
        )
        result["query"] = query
        result["closure_flow"] = closure_flow_contract()
        result["next_action_hint"] = _issue_hint(result.get("primary_issue"))
        return result

