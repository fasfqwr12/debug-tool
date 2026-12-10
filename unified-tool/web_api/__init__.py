"""
Web API 模块
为 pywebview 前端提供 Python 后端接口
"""

import importlib

from .base import WebApi


def _import_patch_modules():
    """Load editable patch modules before exposing WebApi methods."""

    for module_name in (
        ".slipway_api",
        ".debug_api",
        ".hex_flash_patch",
        ".tof_platform_api",
        ".diag_api",
    ):
        try:
            importlib.import_module(module_name, __name__)
        except Exception:
            pass


def _expose_inherited_public_methods(cls):
    """pywebview 只看 js_api 类本体的方法表, 这里把 mixin 公共方法显式挂出来."""

    def _make_proxy(name):
        def _proxy(self, *args, **kwargs):
            for base in type(self).__mro__[1:]:
                fn = base.__dict__.get(name)
                if fn is not None:
                    return fn(self, *args, **kwargs)
            raise AttributeError(name)

        _proxy.__name__ = name
        _proxy.__qualname__ = f'{cls.__name__}.{name}'
        return _proxy

    seen = set(cls.__dict__)
    for base in cls.__mro__[1:]:
        if base is object:
            continue
        for name, value in base.__dict__.items():
            if name.startswith('_') or name in seen:
                continue
            if not callable(value):
                continue
            setattr(cls, name, _make_proxy(name))
            seen.add(name)


def _expose_required_runtime_methods(cls):
    """Expose late monkey-patched runtime mixin methods to /api/call."""

    required = (
        "protocol_measure_once",
        "measure_once_current",
        "fa_range_transaction",
        "debug_route_probe",
        "debug_protocol_loopback",
        "upgrade_start",
        "upgrade_end",
        "upgrade_force_end",
        "upgrade_send_fast",
        "upgrade_send_and_wait",
        "upgrade_write_batch",
        "upgrade_select_firmware_file",
        "upgrade_api_capabilities",
        "upgrade_write_batch_fast",
        "upgrade_write_progress",
        "upgrade_proxy_start",
        "upgrade_proxy_enter_raw",
        "upgrade_proxy_enter_diagnostic_raw",
        "upgrade_proxy_enter_ballistic",
        "upgrade_proxy_clear_local",
        "upgrade_proxy_stop",
        "upgrade_proxy_status",
        "upgrade_proxy_keepalive",
        "range_n32_probe",
        "range_n32_ballistic_echo",
        "range_n32_enter_boot",
        "range_n32_boot_probe",
        "range_n32_boot_flash",
        "range_n32_boot_reset",
        "range_n32_boot_status",
        "range_n32_boot_stream_benchmark",
        "range_n32_boot_stream_benchmark_file",
        "range_n32_ble_ota_closure",
        "scope_read_system_status",
        "scope_read_attitude_diag",
        "scope_read_attitude_cal",
        "scope_write_attitude_cal",
        "scope_read_sensor",
        "scope_read_resource_status",
        "scope_read_power_debug",
        "scope_write_resource_setting",
        "scope_lcd_test",
        "scope_read_lcd_driver_diagnostic",
        "scope_read_measurement",
        "scope_trigger_measurement",
        "scope_ballistic_solve",
        "scope_ballistic_core_build",
        "scope_ballistic_solve_local",
        "scope_ballistic_device_cache_summary",
        "scope_ballistic_device_cache_list",
        "scope_ballistic_device_cache_get",
        "scope_ballistic_device_cache_resolve",
        "scope_ballistic_closure_summary",
        "scope_ballistic_closure_list",
        "scope_ballistic_closure_get_by_tx",
        "scope_ballistic_adjudication_summary",
        "scope_ballistic_adjudication_list",
        "scope_ballistic_adjudication_get",
        "scope_ballistic_external_board_model_summary",
        "scope_ballistic_external_board_model_list",
        "scope_ballistic_external_board_model_predict",
        "scope_ballistic_external_board_fit_summary",
        "scope_ballistic_external_board_fit_run",
        "scope_ballistic_external_board_fit_export_profile",
        "scope_ballistic_external_board_fit_verify_profile",
        "scope_ballistic_external_board_fit_sync_profile",
        "scope_ballistic_device_cache_import_serial_capture",
        "scope_ballistic_regression_run",
        "scope_ballistic_regression_list",
        "scope_ballistic_regression_get",
        "scope_send_raw",
    )

    def _make_proxy(name):
        def _proxy(self, *args, **kwargs):
            for base in type(self).__mro__[1:]:
                fn = base.__dict__.get(name)
                if fn is not None:
                    return fn(self, *args, **kwargs)
            raise AttributeError(name)

        _proxy.__name__ = name
        _proxy.__qualname__ = f'{cls.__name__}.{name}'
        return _proxy

    for name in required:
        for base in cls.__mro__[1:]:
            fn = base.__dict__.get(name)
            if fn is None or not callable(fn):
                continue
            setattr(cls, name, _make_proxy(name))
            break


_import_patch_modules()
_expose_inherited_public_methods(WebApi)
_expose_required_runtime_methods(WebApi)

# 诊断上报(2026-10-20): 前端 JS 错误/心跳 → logs/diag_events.log
try:
    from .diag_api import js_error_report, page_heartbeat

    setattr(WebApi, "js_error_report", js_error_report)
    setattr(WebApi, "page_heartbeat", page_heartbeat)
except Exception:
    pass

# 诊断操作埋点(2026-12-05): OOM 崩溃前的最后操作留痕
try:
    from .diag_api import diag_op_trace

    setattr(WebApi, "diag_op_trace", diag_op_trace)
except Exception:
    pass

# LCD UI 资源隔离层(2026-12-05): 按设备清单读写，替代 CONFIG_TYPES 全局写死映射。
# 旧 dm_config_load / dm_config_save 保持原样，不影响未迁移页面。
try:
    from .ui_resource_api import UiResourceApiMixin

    for _name in ("ui_resource_list", "ui_resource_read",
                  "ui_resource_save", "ui_manifest_check"):
        _fn = getattr(UiResourceApiMixin, _name, None)
        if callable(_fn):
            setattr(WebApi, _name, _fn)
except Exception:
    pass

# 项目 ⇄ 屏幕绑定(2026-12-05): 让编辑器/仿真共用同一「项目+屏版本」上下文
try:
    from .screen_binding_api import ScreenBindingApiMixin

    for _name in ("project_resolve", "screen_segments",
                  "screen_segment_render", "screen_list", "screen_geometry",
                  "product_spec", "lcd_reg_read", "lcd_reg_parse"):
        _fn = getattr(ScreenBindingApiMixin, _name, None)
        if callable(_fn):
            setattr(WebApi, _name, _fn)
except Exception:
    pass

__all__ = ('WebApi',)
