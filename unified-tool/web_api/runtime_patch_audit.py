from __future__ import annotations

from pathlib import Path


DEFAULT_CRITICAL_PATCHES = (
    "runtime_patch_audit",
    "protocol_measure_once",
    "test_start_accuracy",
    "test_start_plan",
    "debug_db_query_range_snapshots",
    "debug_db_get_range_snapshot",
    "i2_accuracy_fit_sessions",
    "i2_accuracy_fit_run",
    "i2_accuracy_workflow_run",
    "i2_accuracy_auto_workflow_run",
    "i2_accuracy_formula_export",
    "i2_accuracy_validate_formula",
    "i2_accuracy_apply_formula_to_core",
    "i2_accuracy_apply_physical_alignment_to_core",
    "algo_dll_status",
    "algo_dll_reload",
    "algo_dll_build_i2",
)


class RuntimePatchAuditor:
    """Track source patches applied onto a runtime-pyc mixin class."""

    def __init__(self, runtime_module, mixin_name="SlipwayApiMixin", source_file=None, critical=None):
        self.runtime_module = runtime_module
        self.mixin_name = mixin_name
        self.source_file = str(source_file or "")
        self.critical = tuple(critical or DEFAULT_CRITICAL_PATCHES)
        self.registry = {}

    @property
    def mixin(self):
        return getattr(self.runtime_module, self.mixin_name)

    def obj_info(self, obj):
        info = {
            "type": type(obj).__name__ if obj is not None else None,
            "repr": repr(obj)[:160] if obj is not None else None,
        }
        target = obj
        if isinstance(obj, staticmethod):
            target = obj.__func__
            info["descriptor"] = "staticmethod"
        code = getattr(target, "__code__", None)
        if code is not None:
            info.update({
                "name": getattr(target, "__name__", None),
                "qualname": getattr(target, "__qualname__", None),
                "module": getattr(target, "__module__", None),
                "file": code.co_filename,
                "line": code.co_firstlineno,
            })
            try:
                info["source_file_match"] = (
                    str(Path(code.co_filename).resolve()).lower()
                    == str(Path(self.source_file).resolve()).lower()
                )
            except Exception:
                info["source_file_match"] = False
        else:
            info.update({
                "name": getattr(target, "__name__", None),
                "qualname": getattr(target, "__qualname__", None),
                "module": getattr(target, "__module__", None),
                "file": None,
                "line": None,
                "source_file_match": False,
            })
        return info

    def register(self, name, group="misc", note="", required=False):
        cls = self.mixin
        raw = cls.__dict__.get(name)
        if raw is None and hasattr(cls, name):
            raw = getattr(cls, name)
        item = {
            "name": str(name),
            "group": str(group or "misc"),
            "note": str(note or ""),
            "required": bool(required),
            "bound": raw is not None,
            "object": self.obj_info(raw),
        }
        self.registry[str(name)] = item
        return raw

    def bind(self, name, func, group="misc", note="", required=False):
        setattr(self.mixin, name, func)
        return self.register(name, group=group, note=note, required=required)

    def declared_bindings(self):
        prefix = "_runtime_module.SlipwayApiMixin."
        out = []
        try:
            lines = Path(self.source_file).read_text(encoding="utf-8").splitlines()
        except Exception:
            return out
        for lineno, line in enumerate(lines, 1):
            stripped = line.strip()
            if prefix not in stripped or "=" not in stripped:
                continue
            left, rhs = stripped.split("=", 1)
            idx = left.find(prefix)
            if idx < 0:
                continue
            attr = left[idx + len(prefix):].strip()
            if not attr or any(ch in attr for ch in " ()[]{}"):
                continue
            out.append({
                "line": lineno,
                "name": attr,
                "rhs": rhs.strip(),
                "conditional": stripped.startswith("if ") or bool(line[:len(line) - len(line.lstrip())]),
            })
        return out

    def binding_state(self, name):
        cls = self.mixin
        raw = cls.__dict__.get(name)
        inherited = False
        if raw is None and hasattr(cls, name):
            raw = getattr(cls, name)
            inherited = True
        registered = self.registry.get(str(name))
        return {
            "name": str(name),
            "bound": raw is not None,
            "inherited": inherited,
            "registered": bool(registered),
            "registry": registered,
            "object": self.obj_info(raw),
        }

    def helper_state(self, module_globals):
        helper = module_globals.get("_i2_force_session_context")
        protocol = module_globals.get("protocol_measure_once")
        protocol_file = None
        protocol_line = None
        protocol_calls_helper = False
        try:
            code = getattr(protocol, "__code__", None)
            if code is not None:
                protocol_file = code.co_filename
                protocol_line = code.co_firstlineno
                protocol_calls_helper = "_i2_force_session_context" in code.co_names
        except Exception:
            pass
        return {
            "_i2_force_session_context": {
                "defined": callable(helper),
                **self.obj_info(helper),
            },
            "protocol_measure_once": {
                "defined": callable(protocol),
                "file": protocol_file,
                "line": protocol_line,
                "calls_i2_force_session_context": protocol_calls_helper,
                "binding": self.binding_state("protocol_measure_once"),
            },
        }

    def audit(self, module_globals, params=None):
        data = params if isinstance(params, dict) else {}
        declared = self.declared_bindings()
        declared_by_name = {}
        for item in declared:
            declared_by_name.setdefault(item["name"], []).append(item)
        names = data.get("names") if isinstance(data.get("names"), list) else None
        if not names:
            names = sorted(set(self.critical) | set(self.registry) | set(declared_by_name))
        states = [self.binding_state(name) for name in names]
        missing_critical = [
            name for name in self.critical
            if not self.binding_state(name).get("bound")
        ]
        runtime_pyc_critical = [
            state["name"] for state in states
            if state["name"] in self.critical
            and state.get("bound")
            and not ((state.get("object") or {}).get("source_file_match"))
        ]
        unregistered_declared = sorted(
            name for name in declared_by_name
            if name not in self.registry
            and name in self.critical
        )
        return {
            "success": True,
            "source_file": self.source_file,
            "runtime_pyc": getattr(self.runtime_module, "__file__", None),
            "mixin": self.mixin_name,
            "rule": "源码函数只有赋值到 _runtime_module.SlipwayApiMixin.xxx 后才覆盖 runtime pyc；未覆盖的方法仍走 runtime pyc。",
            "declared_binding_count": len(declared),
            "registered_patch_count": len(self.registry),
            "declared_bindings": declared if data.get("include_all") else [
                item for item in declared
                if item["name"] in set(self.critical) or item["name"] in set(self.registry)
            ],
            "registered_patches": list(self.registry.values()),
            "states": states,
            "critical": list(self.critical),
            "missing_critical": missing_critical,
            "runtime_pyc_critical": runtime_pyc_critical,
            "unregistered_critical_declared": unregistered_declared,
            "helper_chain": self.helper_state(module_globals),
        }
