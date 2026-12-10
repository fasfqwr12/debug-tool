"""Runtime patch for HEX page flashing options.

The original HEX API lives in bytecode.  Patch the public flash methods here so
the editable web page can request a full-chip erase and so both ST-LINK Utility
and STM32CubeProgrammer command syntaxes are handled explicitly.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Any, Dict

from loguru import logger

try:
    from .hex_api import HexApiMixin
except Exception as exc:  # pragma: no cover - import-time safety
    HexApiMixin = None  # type: ignore[assignment]
    logger.warning(f"HEX flash patch skipped: {exc!r}")


_ORIGINAL_HEX_CHECK_TOOLS = getattr(HexApiMixin, "hex_check_tools", None) if HexApiMixin is not None else None
_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "hex_flash_settings.json"
_FLASH_SETTING_DEFAULTS: Dict[str, Any] = {
    "flash_tool": "pyocd",
    "pyocd_target": "gd32f150r8",
    "pyocd_frequency": "auto",
    "flash_mode": "auto",
    "mass_erase": False,
    "last_boot_file": "",
    "last_app_file": "",
    "recent_boot_files": [],
    "recent_app_files": [],
}
_J57AA_ROOT = Path(r"E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507")
_J57AA_N32_BOOT = {
    "key": "n32_boot",
    "label": "N32 Boot",
    "chip": "N32G430F8Q7",
    "vendor": "Nationstech",
    "project": _J57AA_ROOT / "MCU_Slave_Boot_N32" / "Keil_project" / "Range_N32_Boot.uvprojx",
    "script": _J57AA_ROOT / "MCU_Slave_Boot_N32" / "Keil_project" / "stlink_download_range_boot.ps1",
    "hex": _J57AA_ROOT / "MCU_Slave_Boot_N32" / "output" / "range_n32_boot.hex",
    "bin": _J57AA_ROOT / "MCU_Slave_Boot_N32" / "output" / "range_n32_boot.bin",
    "stlink_sn": "01430149524300163638414B",
    "irom": "0x08000000 / 0x2000",
    "pack": "Nationstech.N32G430_DFP.1.2.0",
    "flm": Path(r"D:\Users\Administrator\AppData\Local\Arm\Packs\Nationstech\N32G430_DFP\1.2.0\Flash\N32G430.FLM"),
}
_J57AA_W515_APP = {
    "key": "w515_app",
    "label": "W515 App",
    "chip": "GD32W515PIQ6",
    "vendor": "GigaDevice",
    "project": _J57AA_ROOT / "MCU_Master_W515PIQ6_APP" / "Template" / "Keil_Project" / "Project.uvprojx",
    "script": _J57AA_ROOT / "MCU_Master_W515PIQ6_APP" / "Template" / "Keil_Project" / "stlink_download_app.ps1",
    "hex": _J57AA_ROOT / "MCU_Master_W515PIQ6_APP" / "Template" / "Keil_Project" / "Objects" / "Project.hex",
    "bin": _J57AA_ROOT / "MCU_Master_W515PIQ6_APP" / "Template" / "Keil_Project" / "J57AA_APP.bin",
    "stlink_sn": "01720148524300163638414B",
    "irom": "0x08008000 / App",
    "pack": "GigaDevice.GD32W51x_DFP.1.0.3",
    "flm": Path(r"D:\Users\Administrator\AppData\Local\Arm\Packs\GigaDevice\GD32W51x_DFP\1.0.3\Flash\GD32W515_NS.FLM"),
}
_J57AA_PROJECTS = {
    _J57AA_N32_BOOT["key"]: _J57AA_N32_BOOT,
    _J57AA_W515_APP["key"]: _J57AA_W515_APP,
}
_COMMON_CHIP_PACKS = [
    {
        "key": "gd32f150",
        "part": "GD32F150R8",
        "pyocd_target": "gd32f150r8",
        "vendor": "GigaDevice",
        "pack": "GigaDevice.GD32F1x0_DFP",
        "pyocd_query": "GD32F150R8",
        "flm_names": ["GD32F1x0_64.FLM"],
        "note": "GD32F1x0 用 pyOCD + CMSIS-Pack 可直接通过 ST-Link 烧录。",
    },
    {
        "key": "gd32w515",
        "part": "GD32W515PIQ6",
        "pyocd_target": "gd32w515piq6",
        "vendor": "GigaDevice",
        "pack": "GigaDevice.GD32W51x_DFP",
        "pyocd_query": "GD32W515PIQ6",
        "flm_names": ["GD32W515_NS.FLM", "GD32W515_S.FLM"],
        "note": "GD32W515 有 Secure/NonSecure 双 FLM，生产烧录优先用项目自带 Keil/FLM 脚本或 BLE OTA。",
    },
    {
        "key": "n32g430",
        "part": "N32G430F8Q7",
        "pyocd_target": "n32g430f8q7",
        "vendor": "Nationstech",
        "pack": "Nationstech.N32G430_DFP",
        "pyocd_query": "N32G430F8Q7",
        "flm_names": ["N32G430.FLM"],
        "note": "N32G430 的 pyOCD 在线索引可能搜不到，优先导入/使用本机 Keil Pack 和项目脚本。",
    },
    {
        "key": "n32wb03x",
        "part": "N32WB031",
        "pyocd_target": "n32wb031",
        "vendor": "Nationstech",
        "pack": "Nationstech.N32WB03X_DFP",
        "pyocd_query": "N32WB03X",
        "flm_names": ["N32WB03x.FLM"],
        "note": "N32WB03x 的烧录算法只在 CMSIS-Pack 里，Keil 装了 Pack 也要带 --pack，否则 pyOCD 认不出型号。",
    },
]
_VALID_FLASH_TOOLS = {"pyocd", "stlink", "jlink"}
_VALID_FLASH_MODES = {"auto", "merge", "boot", "app"}
_VALID_PYOCD_FREQUENCIES = {"auto", "1000k", "4000k", "8000k", "12000k"}
_PYOCD_TARGET_NAMES = (
    "gd32f130c4",
    "gd32f130c6",
    "gd32f130c8",
    "gd32f130f4",
    "gd32f130f6",
    "gd32f130f8",
    "gd32f130g4",
    "gd32f130g6",
    "gd32f130g8",
    "gd32f130k4",
    "gd32f130k6",
    "gd32f130k8",
    "gd32f130r8",
    "gd32f150c4",
    "gd32f150c6",
    "gd32f150c8",
    "gd32f150g4",
    "gd32f150g6",
    "gd32f150g8",
    "gd32f150k4",
    "gd32f150k6",
    "gd32f150k8",
    "gd32f150r4",
    "gd32f150r6",
    "gd32f150r8",
    "gd32f170c4",
    "gd32f170c6",
    "gd32f170c8",
    "gd32f170r8",
    "gd32f170t4",
    "gd32f170t6",
    "gd32f170t8",
    "gd32f190c4",
    "gd32f190c6",
    "gd32f190c8",
    "gd32f190r4",
    "gd32f190r6",
    "gd32f190r8",
    "gd32f190t4",
    "gd32f190t6",
    "gd32f190t8",
)
_PYOCD_TARGET_CACHE: list[Dict[str, str]] | None = None


def _load_config() -> Dict[str, Any]:
    try:
        if _CONFIG_PATH.exists():
            return json.loads(_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        logger.warning("读取HEX烧录配置失败", exc_info=True)
    return {}


def _save_config(data: Dict[str, Any]) -> None:
    try:
        _CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        _CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        logger.warning("保存HEX烧录配置失败", exc_info=True)


def _fallback_pyocd_target_options() -> list[Dict[str, str]]:
    options = []
    for name in _PYOCD_TARGET_NAMES:
        part = name.upper()
        options.append({"value": name, "label": part, "family": part[:8] if len(part) >= 8 else part})
    return options


def _parse_pyocd_target_list(output: str) -> list[Dict[str, str]]:
    options: list[Dict[str, str]] = []
    seen: set[str] = set()
    for line in output.splitlines():
        text = line.strip()
        if not text or text.startswith("-") or text.lower().startswith("name "):
            continue
        cols = re.split(r"\s{2,}", text)
        if len(cols) < 3:
            continue
        name = cols[0].strip().lower()
        vendor = cols[1].strip()
        part = cols[2].strip().upper()
        families = cols[3].strip() if len(cols) >= 4 else ""
        source = cols[4].strip().lower() if len(cols) >= 5 else ""
        # 不再按厂商/型号前缀过滤：装了什么就列什么，否则"装了却选不到"。
        if not name or name in seen:
            continue
        seen.add(name)
        family = families.split(",")[-1].strip() if families else re.sub(r"([A-Z]+\d+).*", r"\1", part)
        options.append({"value": name, "label": part or name.upper(), "family": family, "vendor": vendor, "source": source})
    # pack 来源排前面：用户自己装的那批一眼就能看到
    return sorted(options, key=lambda item: (item.get("source") != "pack", item.get("vendor", ""), item.get("family", ""), item.get("label", "")))


def _parse_pyocd_pack_table(output: str) -> list[Dict[str, Any]]:
    packs: list[Dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for line in output.splitlines():
        text = line.strip()
        if not text or text.startswith("-") or text.lower().startswith(("name ", "part ")):
            continue
        cols = re.split(r"\s{2,}", text)
        if len(cols) >= 5:
            part, vendor, pack, version, installed = cols[:5]
            key = (part.upper(), pack)
            if key in seen:
                continue
            seen.add(key)
            packs.append(
                {
                    "part": part.upper(),
                    "vendor": vendor,
                    "pack": pack,
                    "version": version,
                    "installed": installed.lower() in ("true", "yes", "installed"),
                }
            )
        elif len(cols) >= 2 and "." in cols[0]:
            pack, version = cols[:2]
            key = ("", pack)
            if key in seen:
                continue
            seen.add(key)
            vendor = pack.split(".", 1)[0]
            packs.append({"part": "", "vendor": vendor, "pack": pack, "version": version, "installed": True})
    return packs


def _arm_pack_roots() -> list[Path]:
    roots = [
        Path(r"D:\Users\Administrator\AppData\Local\Arm\Packs"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Arm" / "Packs",
        Path.home() / "AppData" / "Local" / "Arm" / "Packs",
        Path(r"D:\Keil_v5\ARM\PACK"),
        Path(r"C:\Keil_v5\ARM\PACK"),
    ]
    result = []
    seen = set()
    for root in roots:
        try:
            norm = str(root.resolve()).lower()
        except Exception:
            norm = str(root).lower()
        if norm not in seen:
            seen.add(norm)
            result.append(root)
    return result


def _split_pack_id(pack_id: str) -> tuple[str, str, str]:
    parts = [p for p in str(pack_id or "").split(".") if p]
    if len(parts) >= 3:
        return parts[0], parts[1], ".".join(parts[2:])
    if len(parts) >= 2:
        return parts[0], parts[1], ""
    return "", str(pack_id or ""), ""


def _parse_pdsc_identity(text: str, fallback_name: str = "") -> Dict[str, str]:
    def first(pattern: str) -> str:
        m = re.search(pattern, text, re.S | re.I)
        return m.group(1).strip() if m else ""

    vendor = first(r"<vendor>\s*([^<]+)\s*</vendor>")
    name = first(r"<name>\s*([^<]+)\s*</name>")
    description = first(r"<description>\s*([^<]+)\s*</description>")
    release = first(r"<release\b[^>]*\bversion=[\"']([^\"']+)[\"']")
    if not name and fallback_name:
        name = Path(fallback_name).stem
        if "." in name:
            parts = name.split(".")
            vendor = vendor or parts[0]
            name = parts[1] if len(parts) > 1 else name
    pack_id = ".".join([p for p in (vendor, name, release) if p])
    return {"vendor": vendor, "name": name, "version": release, "pack_id": pack_id, "description": description}


def _find_local_pack_assets(vendor: str = "", pack: str = "", flm_names: list[str] | None = None) -> Dict[str, Any]:
    flm_names = flm_names or []
    pack_vendor, pack_name, _ = _split_pack_id(pack)
    vendor = vendor or pack_vendor
    found_dirs: list[str] = []
    found_pdsc: list[str] = []
    found_flm: list[str] = []
    found_pack: list[str] = []

    for root in _arm_pack_roots():
        if not root.exists():
            continue
        search_roots = [root]
        if vendor and (root / vendor).exists():
            search_roots = [root / vendor]
        for search_root in search_roots:
            try:
                if pack_name:
                    for pack_file in search_root.rglob(f"*{pack_name}*.pack"):
                        found_pack.append(str(pack_file))
                if pack_name:
                    for d in search_root.rglob(pack_name):
                        if d.is_dir():
                            found_dirs.append(str(d))
                for pdsc in search_root.rglob("*.pdsc"):
                    pdsc_name = pdsc.name.lower()
                    if pack_name and pack_name.lower() not in pdsc_name:
                        continue
                    found_pdsc.append(str(pdsc))
                for flm_name in flm_names:
                    for flm in search_root.rglob(flm_name):
                        found_flm.append(str(flm))
            except Exception:
                continue

    def uniq(items: list[str]) -> list[str]:
        out = []
        seen = set()
        for item in items:
            key = item.lower()
            if key not in seen:
                seen.add(key)
                out.append(item)
        return out

    return {
        "available": bool(found_dirs or found_pdsc or found_flm or found_pack),
        "pack": uniq(found_pack)[:20],
        "pack_dirs": uniq(found_dirs)[:20],
        "pdsc": uniq(found_pdsc)[:20],
        "flm": uniq(found_flm)[:20],
    }


def _make_pack_archive_from_dir(source_dir: Path, pack_id: str) -> str:
    if not source_dir.exists() or not source_dir.is_dir():
        return ""
    out_dir = Path(__file__).resolve().parents[1] / "config" / "pyocd_packs"
    out_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", pack_id or source_dir.name).strip("._") or source_dir.name
    out_file = out_dir / f"{safe_name}.pack"
    latest_src = max((p.stat().st_mtime for p in source_dir.rglob("*") if p.is_file()), default=source_dir.stat().st_mtime)
    if out_file.exists() and out_file.stat().st_mtime >= latest_src:
        return str(out_file)
    with zipfile.ZipFile(out_file, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in source_dir.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(source_dir).as_posix())
    return str(out_file)


def _pack_archive_for_chip(chip: Dict[str, Any]) -> str:
    local = _find_local_pack_assets(chip.get("vendor", ""), chip.get("pack", ""), chip.get("flm_names", []))
    for pack_path in local.get("pack", []):
        if Path(pack_path).exists():
            return str(pack_path)
    pack_id = chip.get("pack") or chip.get("key") or "local_pack"
    for pack_dir in local.get("pack_dirs", []):
        path = Path(pack_dir)
        version_dirs = [p for p in path.iterdir() if p.is_dir()] if path.exists() else []
        if version_dirs:
            best = sorted(version_dirs, key=lambda p: p.name, reverse=True)[0]
            made = _make_pack_archive_from_dir(best, f"{pack_id}.{best.name}")
            if made:
                return made
        made = _make_pack_archive_from_dir(path, str(pack_id))
        if made:
            return made
    for flm in local.get("flm", []):
        root = Path(flm).parent.parent
        if root.exists():
            made = _make_pack_archive_from_dir(root, str(pack_id))
            if made:
                return made
    return ""


def _pack_path_for_target(target: str) -> str:
    t = str(target or "").lower()
    for chip in _COMMON_CHIP_PACKS:
        if chip.get("key") == "n32g430" and t.startswith("n32g430"):
            return _pack_archive_for_chip(chip)
        if chip.get("key") == "n32wb03x" and t.startswith("n32wb03"):
            return _pack_archive_for_chip(chip)
    return ""


def _safe_extract_pack(pack_path: Path) -> Dict[str, Any]:
    if pack_path.suffix.lower() == ".pdsc":
        text = pack_path.read_text(encoding="utf-8", errors="ignore")
        identity = _parse_pdsc_identity(text, pack_path.name)
        return {"success": True, "installed": False, "path": str(pack_path), "identity": identity, "message": "已选择PDSC。PDSC是描述文件，不需要解压安装。"}

    if pack_path.suffix.lower() != ".pack":
        return {"success": False, "error": "请选择 .pack 或 .pdsc 文件"}

    with zipfile.ZipFile(pack_path, "r") as zf:
        pdsc_names = [n for n in zf.namelist() if n.lower().endswith(".pdsc")]
        if not pdsc_names:
            return {"success": False, "error": "PACK里没有找到 .pdsc 描述文件"}
        pdsc_name = pdsc_names[0]
        pdsc_text = zf.read(pdsc_name).decode("utf-8", errors="ignore")
        identity = _parse_pdsc_identity(pdsc_text, pdsc_name)
        vendor = identity.get("vendor") or "UnknownVendor"
        name = identity.get("name") or pack_path.stem
        version = identity.get("version") or "0.0.0"
        target_root = _arm_pack_roots()[0] / vendor / name / version
        target_root.mkdir(parents=True, exist_ok=True)
        resolved_root = target_root.resolve()
        for member in zf.infolist():
            dest = (target_root / member.filename).resolve()
            if not str(dest).lower().startswith(str(resolved_root).lower()):
                return {"success": False, "error": f"PACK包含非法路径: {member.filename}"}
        zf.extractall(target_root)

    flm = [str(p) for p in target_root.rglob("*.FLM")]
    pdsc = [str(p) for p in target_root.rglob("*.pdsc")]
    return {
        "success": True,
        "installed": True,
        "path": str(pack_path),
        "install_dir": str(target_root),
        "identity": identity,
        "flm": flm[:20],
        "pdsc": pdsc[:20],
        "message": "本地PACK已解压到 Arm/Packs，可供 Keil/FLM 工程使用。",
    }


def _compact_lines(output: str, limit: int = 30) -> str:
    lines = [line.rstrip() for line in output.splitlines() if line.strip()]
    return "\n".join(lines[-limit:])[-5000:]


def _pyocd_pack_find(query: str) -> Dict[str, Any]:
    q = str(query or "").strip()
    if not q:
        q = "GD32"
    cmd = _find_pyocd_tool() + ["pack", "find", q, "--no-header"]
    result = _run(cmd, timeout=60)
    output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
    packs = _parse_pyocd_pack_table(output)
    return {
        "success": result.returncode == 0,
        "query": q,
        "packs": packs,
        "output": _compact_lines(output),
        "command": cmd,
    }


def _pyocd_pack_show() -> Dict[str, Any]:
    cmd = _find_pyocd_tool() + ["pack", "show", "--no-header"]
    result = _run(cmd, timeout=60)
    output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
    return {"success": result.returncode == 0, "packs": _parse_pyocd_pack_table(output), "output": _compact_lines(output), "command": cmd}


_LOCAL_PACK_TARGETS: Dict[str, str] = {}   # 型号 -> 打包好的 .pack（Keil 里已安装的那批）


def _ver_key(text: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(text))[:4])


def _keil_dfp_candidates(skip_vendors: set) -> list[tuple[str, str]]:
    """列出 Keil 侧可用、且 pyOCD 还不认识的 DFP：解压目录和 .Download 里的 .pack 都算。

    同一个包可能有多个版本，只取最高版本；没有 Flash 算法的通用 Pack 直接跳过。
    """
    skip = {str(v).lower() for v in (skip_vendors or set())}
    skip_packs = {"cmsis", "cmsis-driver", "mdk-middleware", "arm_compiler"}
    best: dict[tuple[str, str], tuple[tuple, str]] = {}

    def add(vendor: str, pack: str, version: str, path: str) -> None:
        if not vendor or not pack or vendor.lower() in skip or pack.lower() in skip_packs:
            return
        key = (vendor.lower(), pack.lower())
        cur = best.get(key)
        if cur is None or _ver_key(version) > cur[0]:
            best[key] = (_ver_key(version), path)

    for root in _arm_pack_roots():
        if not root.exists():
            continue
        try:
            vendors = [d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")]
        except Exception:
            continue
        for vdir in vendors:
            try:
                packs = [d for d in vdir.iterdir() if d.is_dir()]
            except Exception:
                continue
            for pdir in packs:
                try:
                    versions = [d for d in pdir.iterdir() if d.is_dir()]
                except Exception:
                    continue
                for ver in versions:
                    try:
                        if not list((ver / "Flash").glob("*.FLM")) or not list(ver.glob("*.pdsc")):
                            continue
                    except Exception:
                        continue
                    add(vdir.name, pdir.name, ver.name, str(ver))
    return [item[1] for item in best.values()]


def _keil_dfp_pack_lines(skip_vendors: set | None = None) -> str:
    """把 Keil 侧能用的 DFP 逐个交给 pyOCD 列型号，并记住型号对应的 .pack。

    pyOCD 只认自己的 pack 库，Keil 的 Arm/Packs 它完全不看 —— "装了一堆却选不到"
    就是这一步缺的。命令行为此要带 --pack，`_pack_path_for_target` 负责回填。
    """
    _LOCAL_PACK_TARGETS.clear()
    chunks: list[str] = []
    for path in _keil_dfp_candidates(skip_vendors or set()):
        src = Path(path)
        if src.is_dir():
            pack_path = _make_pack_archive_from_dir(src, f"{src.parent.parent.name}.{src.parent.name}.{src.name}")
        else:
            pack_path = str(src)
        if not pack_path:
            continue
        result = _run(_find_pyocd_tool() + ["list", "--targets", "--pack", pack_path, "--source", "pack"], timeout=45)
        text = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        chunks.append(text)
        for item in _parse_pyocd_target_list(text):
            _LOCAL_PACK_TARGETS[item["value"]] = pack_path
    return "\n".join(chunks)


def _installed_pyocd_target_options(refresh: bool = False) -> list[Dict[str, str]]:
    global _PYOCD_TARGET_CACHE
    if _PYOCD_TARGET_CACHE is not None and not refresh:
        return _PYOCD_TARGET_CACHE
    outputs = []
    try:
        # 一次列出所有厂商：以前只问 GD32/N32 三家，别的 Pack 装了也永远不出现。
        result = _run(_find_pyocd_tool() + ["list", "--targets"], timeout=60)
        plain = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        outputs.append(plain)
        if refresh:
            # Keil Arm/Packs 里装好的 DFP，pyOCD 默认不认识，压成 .pack 再列
            known = {item.get("vendor", "").lower() for item in _parse_pyocd_target_list(plain)}
            try:
                outputs.append(_keil_dfp_pack_lines(known))
            except Exception:
                # 扫 Pack 失败只影响增量型号，不能把 pyOCD 已有的整张表一起丢掉
                logger.warning("Keil Pack 扫描失败，仅使用 pyOCD 已装型号", exc_info=True)
        parsed = _parse_pyocd_target_list("\n".join(outputs))
        by_value = {item["value"]: item for item in parsed if item.get("value")}
        for target, pack_path in _LOCAL_PACK_TARGETS.items():
            if target in by_value:
                by_value[target]["pack_path"] = pack_path
                by_value[target]["source"] = "pack"
            else:
                by_value[target] = {"value": target, "label": target.upper(), "family": "", "vendor": "Keil Pack", "source": "pack", "pack_path": pack_path}
        for chip in _COMMON_CHIP_PACKS:
            target = str(chip.get("pyocd_target") or "").lower()
            pack_path = _pack_archive_for_chip(chip)
            if target and pack_path and target not in by_value:
                by_value[target] = {
                    "value": target,
                    "label": str(chip.get("part") or target.upper()),
                    "family": str(chip.get("part") or target.upper())[:7],
                    "vendor": str(chip.get("vendor") or ""),
                    "pack_path": pack_path,
                }
            elif target and target in by_value and pack_path:
                by_value[target]["pack_path"] = pack_path
        parsed = sorted(by_value.values(), key=lambda item: (item.get("source", "") != "pack", item.get("vendor", ""), item.get("family", ""), item.get("label", "")))
        if parsed:
            _PYOCD_TARGET_CACHE = parsed
            return parsed
    except Exception:
        logger.warning("读取pyOCD目标型号列表失败，使用内置GD32F1x0兜底", exc_info=True)
    _PYOCD_TARGET_CACHE = _fallback_pyocd_target_options()
    return _PYOCD_TARGET_CACHE


def _pyocd_target_options() -> list[Dict[str, str]]:
    return _installed_pyocd_target_options()


def _quick_pyocd_target_options() -> list[Dict[str, str]]:
    if _PYOCD_TARGET_CACHE:
        return _PYOCD_TARGET_CACHE
    return _fallback_pyocd_target_options()


def _pyocd_target_names() -> set[str]:
    return {str(item.get("value", "")).lower() for item in _pyocd_target_options() if item.get("value")}


def _normalize_pyocd_target(value: Any) -> str:
    target = str(value or _FLASH_SETTING_DEFAULTS["pyocd_target"]).strip().lower()
    if target.startswith(("gd32", "n32")):
        return target
    valid = _pyocd_target_names()
    default_target = str(_FLASH_SETTING_DEFAULTS["pyocd_target"])
    if target in valid:
        return target
    if default_target in valid:
        return default_target
    return sorted(valid)[0] if valid else default_target


def _normalize_pyocd_frequency(value: Any) -> str:
    frequency = str(value or _FLASH_SETTING_DEFAULTS["pyocd_frequency"]).strip().lower()
    return frequency if frequency in _VALID_PYOCD_FREQUENCIES else str(_FLASH_SETTING_DEFAULTS["pyocd_frequency"])


def _recommended_pyocd_frequency(target: str) -> str:
    target = str(target or "").lower()
    if target.startswith("gd32f1"):
        return "8000k"
    if target.startswith(("gd32f30", "gd32f3", "gd32w", "n32")):
        return "4000k"
    return "4000k"


def _normalize_flash_settings(raw: Dict[str, Any] | None) -> Dict[str, Any]:
    raw = raw if isinstance(raw, dict) else {}
    settings = dict(_FLASH_SETTING_DEFAULTS)
    for key in settings:
        if raw.get(key) is not None:
            settings[key] = raw.get(key)

    tool = str(settings.get("flash_tool") or "").strip().lower()
    settings["flash_tool"] = tool if tool in _VALID_FLASH_TOOLS else _FLASH_SETTING_DEFAULTS["flash_tool"]

    mode = str(settings.get("flash_mode") or "").strip().lower()
    settings["flash_mode"] = mode if mode in _VALID_FLASH_MODES else _FLASH_SETTING_DEFAULTS["flash_mode"]

    settings["pyocd_target"] = _normalize_pyocd_target(settings.get("pyocd_target"))
    settings["pyocd_frequency"] = _normalize_pyocd_frequency(settings.get("pyocd_frequency"))
    settings["mass_erase"] = bool(settings.get("mass_erase"))
    for key in ("last_boot_file", "last_app_file"):
        value = str(settings.get(key) or "").strip()
        settings[key] = value if value and Path(value).exists() else ""
    for key, last_key in (("recent_boot_files", "last_boot_file"), ("recent_app_files", "last_app_file")):
        values = settings.get(key)
        values = values if isinstance(values, list) else []
        candidates = [settings.get(last_key)] + values
        recent = []
        seen = set()
        for item in candidates:
            value = str(item or "").strip()
            normalized = os.path.normcase(os.path.abspath(value)) if value else ""
            if not value or normalized in seen or not Path(value).exists():
                continue
            seen.add(normalized)
            recent.append(value)
            if len(recent) >= 30:
                break
        settings[key] = recent
    return settings


def _flash_settings() -> Dict[str, Any]:
    return _normalize_flash_settings(_load_config())


def _update_flash_settings(raw: Dict[str, Any] | None) -> Dict[str, Any]:
    current = _flash_settings()
    if isinstance(raw, dict):
        for key in _FLASH_SETTING_DEFAULTS:
            if raw.get(key) is not None:
                current[key] = raw.get(key)
    settings = _normalize_flash_settings(current)
    cfg = _load_config()
    cfg.update(settings)
    _save_config(cfg)
    return settings


def _creationflags() -> int:
    if sys.platform == "win32":
        return getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return 0


def _run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str]:
    logger.info("执行烧录命令: {}", " ".join(cmd))
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=_creationflags(),
    )


def _run_cwd(cmd: list[str], timeout: int = 120, cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    logger.info("执行命令: {}", " ".join(cmd))
    return subprocess.run(
        cmd,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        encoding="utf-8",
        errors="replace",
        creationflags=_creationflags(),
    )


def _browse_path(title: str, filetypes: list[tuple[str, str]]) -> str:
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        try:
            root.attributes("-topmost", True)
        except Exception:
            pass
        path = filedialog.askopenfilename(title=title, filetypes=filetypes)
        root.destroy()
        return path or ""
    except Exception:
        logger.exception("打开文件选择框失败")
        return ""


def _find_keil_uv4() -> str:
    candidates = []
    try:
        import winreg

        for hive, subkey in (
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Keil\Products\MDK"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Keil\Products\MDK"),
            (winreg.HKEY_CURRENT_USER, r"Software\Keil\Products\MDK"),
        ):
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    arm_path, _ = winreg.QueryValueEx(key, "Path")
                    root = Path(str(arm_path)).parent
                    candidates += [root / "UV4" / "uVision.com", root / "UV4" / "UV4.exe"]
            except OSError:
                pass
    except Exception:
        pass

    candidates += [
        Path(r"D:\Keil_v5\UV4\uVision.com"),
        Path(r"D:\Keil_v5\UV4\UV4.exe"),
        Path(r"C:\Keil_v5\UV4\uVision.com"),
        Path(r"C:\Keil_v5\UV4\UV4.exe"),
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    found = shutil.which("uVision.com") or shutil.which("UV4.exe")
    return found or ""


def _find_openocd_tool(self: Any = None) -> str:
    finder = getattr(self, "_find_openocd", None) if self is not None else None
    if callable(finder):
        try:
            found = finder()
            if found:
                return str(found)
        except Exception:
            logger.warning("调用原始OpenOCD检测失败", exc_info=True)

    candidates = [
        Path(r"D:\ST\STM32CubeIDE_1.10.1\STM32CubeIDE\plugins\com.st.stm32cube.ide.mcu.externaltools.openocd.win32_2.2.100.202206011703\tools\bin\openocd.exe"),
        Path(r"C:\ST\STM32CubeIDE_1.10.1\STM32CubeIDE\plugins\com.st.stm32cube.ide.mcu.externaltools.openocd.win32_2.2.100.202206011703\tools\bin\openocd.exe"),
    ]
    for path in candidates:
        if path.exists():
            return str(path)
    found = shutil.which("openocd.exe") or shutil.which("openocd")
    return found or ""


def _find_pyocd_tool() -> list[str]:
    found = shutil.which("pyocd.exe") or shutil.which("pyocd")
    if found:
        return [found]
    scripts = Path.home() / "AppData" / "Roaming" / "Python" / f"Python{sys.version_info.major}{sys.version_info.minor}" / "Scripts" / "pyocd.exe"
    if scripts.exists():
        return [str(scripts)]
    return [sys.executable, "-m", "pyocd"]


def _pyocd_version() -> Dict[str, Any]:
    cmd = _find_pyocd_tool() + ["--version"]
    try:
        result = _run(cmd, timeout=20)
        output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        return {
            "available": result.returncode == 0,
            "path": " ".join(_find_pyocd_tool()),
            "version": output.strip(),
            "command": cmd,
        }
    except Exception as exc:
        return {"available": False, "path": " ".join(_find_pyocd_tool()), "error": str(exc)}


def _parse_keil_project(project_path: str) -> Dict[str, Any]:
    path = Path(project_path)
    if not path.exists():
        return _result(False, error=f"Keil工程不存在: {project_path}")
    text = path.read_text(encoding="utf-8", errors="ignore")

    def tag(name: str) -> str:
        m = re.search(fr"<{name}>(.*?)</{name}>", text, re.S | re.I)
        return m.group(1).strip() if m else ""

    return {
        "success": True,
        "path": str(path),
        "file": path.name,
        "target": tag("TargetName"),
        "device": tag("Device"),
        "vendor": tag("Vendor"),
        "output": tag("OutputName"),
        "flash_driver": tag("FlashDriverDll"),
        "uses_gd32_flm": "GD32F1x0_64" in text or "GD32F1x0" in text,
    }


def _configured_flm() -> Dict[str, Any]:
    cfg = _load_config()
    path = str(cfg.get("gd32_flm_path") or "")
    if path and Path(path).exists():
        return {"available": True, "path": path, "name": Path(path).name}

    candidate_roots = [
        Path(r"D:\Users\Administrator\AppData\Local\Arm\Packs\GigaDevice\GD32F1x0_DFP"),
        Path(os.environ.get("LOCALAPPDATA", "")) / "Arm" / "Packs" / "GigaDevice" / "GD32F1x0_DFP",
        Path.home() / "AppData" / "Local" / "Arm" / "Packs" / "GigaDevice" / "GD32F1x0_DFP",
        Path(r"D:\Keil_v5\ARM\PACK\GigaDevice\GD32F1x0_DFP"),
        Path(r"C:\Keil_v5\ARM\PACK\GigaDevice\GD32F1x0_DFP"),
    ]
    for root in candidate_roots:
        try:
            if not root.exists():
                continue
            matches = sorted(root.rglob("Flash/GD32F1x0_64.FLM"), key=lambda p: str(p), reverse=True)
            if matches:
                return {"available": True, "path": str(matches[0]), "name": matches[0].name, "auto_detected": True}
        except Exception:
            continue

    references = []
    pdsc = Path(r"D:\Keil_v5\ARM\PACK\.Web\GigaDevice.GD32F1x0_DFP.pdsc")
    if pdsc.exists():
        references.append(str(pdsc))
    return {
        "available": False,
        "path": path,
        "name": "GD32F1x0_64.FLM",
        "references": references,
        "message": "未找到实体FLM；Keil工程可通过Pack虚拟路径引用该算法。",
    }


def _configured_keil_project() -> Dict[str, Any]:
    path = str(_load_config().get("keil_project_path") or "")
    if not path:
        return {"available": False, "path": "", "name": "Keil工程"}
    info = _parse_keil_project(path)
    return {
        "available": bool(info.get("success")),
        "path": path,
        "name": Path(path).name,
        "info": info,
    }


def _tool_result(available: bool, path: str = "", **extra: Any) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"available": available, "path": path}
    payload.update(extra)
    return payload


def _hex_check_tools(self) -> Dict[str, Any]:
    if callable(_ORIGINAL_HEX_CHECK_TOOLS):
        try:
            result = _ORIGINAL_HEX_CHECK_TOOLS(self)
            if not isinstance(result, dict):
                result = {"success": True}
        except Exception:
            logger.warning("原始HEX工具检测失败", exc_info=True)
            result = {"success": True}
    else:
        result = {"success": True}

    keil = _find_keil_uv4()
    openocd = _find_openocd_tool(self)
    pyocd = _pyocd_version()
    project = _configured_keil_project()
    flm = _configured_flm()
    result["keil"] = _tool_result(bool(keil), keil, name=Path(keil).name if keil else "uVision.com")
    result["openocd"] = _tool_result(bool(openocd), openocd, name=Path(openocd).name if openocd else "openocd.exe")
    result["pyocd"] = pyocd
    result["pyocd_targets"] = _quick_pyocd_target_options()
    result["flash_settings"] = _flash_settings()
    result["keil_project"] = project
    result["gd32_flm"] = flm
    result["gd32_note"] = (
        "GD32F150 用 ST-LINK_CLI 会被识别成 STM32F10xx，容易擦除成功但写入失败；"
        "pyOCD(ST-Link/GD32) 使用CMSIS-Pack里的GD32算法直接烧所选HEX。"
    )
    return result


def _hex_get_flash_settings(self) -> Dict[str, Any]:
    return {"success": True, "settings": _flash_settings(), "pyocd_targets": _pyocd_target_options()}


def _hex_save_flash_settings(self, settings: Dict[str, Any] | None = None) -> Dict[str, Any]:
    return {"success": True, "settings": _update_flash_settings(settings)}


def _hex_refresh_pyocd_targets(self) -> Dict[str, Any]:
    return {"success": True, "pyocd_targets": _installed_pyocd_target_options(refresh=True), "settings": _flash_settings()}


def _hex_find_pyocd_packs(self, query: str = "GD32") -> Dict[str, Any]:
    return _pyocd_pack_find(query)


def _hex_show_pyocd_packs(self) -> Dict[str, Any]:
    return _pyocd_pack_show()


def _hex_install_pyocd_pack(self, query: str) -> Dict[str, Any]:
    q = str(query or "").strip()
    if not q:
        return {"success": False, "error": "请输入要安装的型号或Pack，例如 GD32F303CC"}
    cmd = _find_pyocd_tool() + ["pack", "install", q]
    try:
        result = _run(cmd, timeout=240)
        output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        no_match = bool(re.search(r"\b(no matching devices|no matching packs|not found)\b", output, re.I))
        success = result.returncode == 0 and not no_match and not re.search(r"\b(error|failed)\b", output, re.I)
        targets = _installed_pyocd_target_options(refresh=True) if success else _pyocd_target_options()
        return {
            "success": success,
            "query": q,
            "pyocd_targets": targets,
            "settings": _flash_settings(),
            "output": _compact_lines(output),
            "command": cmd,
            "no_match": no_match,
            "error": "" if success else (output.strip()[-1200:] or "Pack安装失败"),
        }
    except subprocess.TimeoutExpired:
        return {"success": False, "query": q, "error": "Pack安装超时，请检查网络或稍后重试", "command": cmd}
    except Exception as exc:
        logger.exception("pyOCD Pack安装异常")
        return {"success": False, "query": q, "error": str(exc), "command": cmd}


def _common_pack_rows() -> list[Dict[str, Any]]:
    rows = []
    for chip in _COMMON_CHIP_PACKS:
        row = dict(chip)
        row["local"] = _find_local_pack_assets(chip.get("vendor", ""), chip.get("pack", ""), chip.get("flm_names", []))
        rows.append(row)
    return rows


def _hex_common_chip_packs(self) -> Dict[str, Any]:
    return {"success": True, "packs": _common_pack_rows(), "roots": [str(p) for p in _arm_pack_roots()]}


def _hex_install_common_pack(self, key: str) -> Dict[str, Any]:
    chip = next((item for item in _COMMON_CHIP_PACKS if item["key"] == str(key or "").strip().lower()), None)
    if not chip:
        return {"success": False, "error": f"未知常用芯片: {key}"}
    result = _hex_install_pyocd_pack(self, chip["pyocd_query"])
    result["chip"] = chip
    result["local"] = _find_local_pack_assets(chip.get("vendor", ""), chip.get("pack", ""), chip.get("flm_names", []))
    target = str(chip.get("pyocd_target") or "").lower()
    if target:
        result["settings"] = _update_flash_settings({"flash_tool": "pyocd", "pyocd_target": target})
        result["pyocd_targets"] = _installed_pyocd_target_options(refresh=True)
    pack_path = _pack_archive_for_chip(chip)
    if pack_path:
        result["pack_path"] = pack_path
    if not result.get("success") and result["local"].get("available"):
        result["success"] = True
        result["local_only"] = True
        result["pyocd_installed"] = False
        result["hint"] = "pyOCD在线索引没有这个芯片，但本机已找到Keil Pack/FLM；本工具会用 --pack 本地包方式交给pyOCD。"
    return result


def _hex_browse_pack_file(self) -> Dict[str, Any]:
    path = _browse_path("选择芯片 Pack/PDSC", [("CMSIS Pack", "*.pack *.pdsc"), ("所有文件", "*.*")])
    if not path:
        return {"success": False, "cancelled": True}
    pack_path = Path(path)
    if not pack_path.exists():
        return {"success": False, "error": f"文件不存在: {pack_path}"}
    try:
        result = _safe_extract_pack(pack_path)
        result["common"] = _common_pack_rows()
        result["pyocd_targets"] = _installed_pyocd_target_options(refresh=True)
        return result
    except Exception as exc:
        logger.exception("本地Pack导入异常")
        return {"success": False, "error": str(exc), "path": str(pack_path)}


def _hex_probe_keil_project_pack(self, project_path: str = "") -> Dict[str, Any]:
    path = str(project_path or "").strip()
    if not path:
        chosen = _hex_browse_keil_project(self)
        if not chosen.get("success"):
            return chosen
        path = str(chosen.get("path") or "")
        info = chosen.get("info") or {}
    else:
        info = _parse_keil_project(path)
        if not info.get("success"):
            return info

    device = str(info.get("device") or "")
    vendor = str(info.get("vendor") or "")
    flash_driver = str(info.get("flash_driver") or "")
    inferred = []
    device_upper = device.upper()
    for chip in _COMMON_CHIP_PACKS:
        if device_upper.startswith(chip["part"].upper()[:7]) or chip["part"].upper().startswith(device_upper[:7]):
            inferred.append(dict(chip))
        elif chip["vendor"].lower() in vendor.lower() or any(name.lower() in flash_driver.lower() for name in chip.get("flm_names", [])):
            inferred.append(dict(chip))
    if not inferred and device:
        inferred.append(
            {
                "key": "project_device",
                "part": device,
                "vendor": vendor,
                "pack": "",
                "pyocd_query": device,
                "flm_names": [Path(flash_driver).name] if flash_driver else [],
                "note": "从Keil工程读取到的芯片型号，可先搜索Pack；若搜不到请导入厂商.pack或使用Keil脚本。",
            }
        )
    for chip in inferred:
        chip["local"] = _find_local_pack_assets(chip.get("vendor", ""), chip.get("pack", ""), chip.get("flm_names", []))
    return {"success": True, "project": path, "info": info, "chips": inferred}


def _hex_browse_flm(self) -> Dict[str, Any]:
    path = _browse_path("选择 GD32F1x0_64.FLM", [("Keil Flash Loader", "*.FLM"), ("所有文件", "*.*")])
    if not path:
        return {"success": False, "cancelled": True}
    cfg = _load_config()
    cfg["gd32_flm_path"] = path
    _save_config(cfg)
    return {"success": True, "path": path, "info": _configured_flm()}


def _hex_browse_keil_project(self) -> Dict[str, Any]:
    path = _browse_path("选择 Keil 工程 (*.uvprojx)", [("Keil Project", "*.uvprojx"), ("所有文件", "*.*")])
    if not path:
        return {"success": False, "cancelled": True}
    info = _parse_keil_project(path)
    if not info.get("success"):
        return info
    cfg = _load_config()
    cfg["keil_project_path"] = path
    _save_config(cfg)
    return {"success": True, "path": path, "info": info}


def _file_meta(path: Path, parse_hex: bool = False) -> Dict[str, Any]:
    meta: Dict[str, Any] = {"path": str(path), "name": path.name, "exists": path.exists()}
    if path.exists():
        stat = path.stat()
        meta.update({"size": stat.st_size, "mtime": stat.st_mtime})
        if parse_hex and path.suffix.lower() == ".hex":
            image = _parse_hex_image(str(path))
            if image.get("success"):
                meta.update(
                    {
                        "min_addr_hex": image.get("min_addr_hex"),
                        "max_addr_hex": image.get("max_addr_hex"),
                        "total_bytes": image.get("total_bytes"),
                        "segments": image.get("segments", []),
                    }
                )
    return meta


def _j57aa_project_status() -> Dict[str, Any]:
    projects = []
    for item in (_J57AA_N32_BOOT, _J57AA_W515_APP):
        project_info = _parse_keil_project(str(item["project"])) if Path(item["project"]).exists() else {"success": False}
        projects.append(
            {
                "key": item["key"],
                "label": item["label"],
                "chip": item["chip"],
                "vendor": item["vendor"],
                "irom": item["irom"],
                "pack": item["pack"],
                "stlink_sn": item["stlink_sn"],
                "project": _file_meta(Path(item["project"])),
                "script": _file_meta(Path(item["script"])),
                "hex": _file_meta(Path(item["hex"]), parse_hex=True),
                "bin": _file_meta(Path(item["bin"])),
                "flm": _file_meta(Path(item["flm"])),
                "keil": project_info,
            }
        )
    return {"success": True, "root": str(_J57AA_ROOT), "projects": projects}


def _hex_j57aa_status(self) -> Dict[str, Any]:
    return _j57aa_project_status()


def _hex_j57aa_select_artifact(self, key: str) -> Dict[str, Any]:
    item = _J57AA_PROJECTS.get(str(key or "").strip().lower())
    if not item:
        return {"success": False, "error": f"未知J57AA项目: {key}"}
    hex_path = Path(item["hex"])
    if not hex_path.exists():
        return {"success": False, "error": f"HEX不存在: {hex_path}"}
    image = _parse_hex_image(str(hex_path))
    if not image.get("success"):
        return image
    info = dict(image)
    info.update({"file": hex_path.name, "path": str(hex_path), "size_kb": round(float(image.get("total_bytes") or 0) / 1024, 2)})
    return {"success": True, "key": item["key"], "role": "boot" if item["key"] == "n32_boot" else "app", "path": str(hex_path), "info": info}


def _run_j57aa_script(item: Dict[str, Any], build_first: bool = True, close_uv4: bool = True) -> Dict[str, Any]:
    script = Path(item["script"])
    if not script.exists():
        return {"success": False, "error": f"脚本不存在: {script}"}
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    if build_first:
        cmd.append("-BuildFirst")
    if close_uv4:
        cmd.append("-CloseUv4")
    if item.get("stlink_sn"):
        cmd += ["-StlinkSn", str(item["stlink_sn"])]
    try:
        result = _run_cwd(cmd, timeout=900, cwd=str(script.parent))
        output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        text = output.lower()
        success = result.returncode == 0 and not re.search(r"\b(error|failed|失败|异常)\b", text, re.I)
        if not success and ("verify ok" in text or "flash load finished" in text or "programming done" in text):
            success = "error" not in text and "failed" not in text
        payload = {
            "success": success,
            "key": item["key"],
            "label": item["label"],
            "chip": item["chip"],
            "command": cmd,
            "output": output[-12000:],
            "artifact": _file_meta(Path(item["hex"]), parse_hex=True),
            "bin": _file_meta(Path(item["bin"])),
        }
        if not success:
            payload["error"] = output[-3000:] or f"{item['label']} 烧录失败"
        return payload
    except subprocess.TimeoutExpired:
        return {"success": False, "key": item["key"], "error": f"{item['label']} 脚本超时", "command": cmd}
    except Exception as exc:
        logger.exception("J57AA项目脚本执行异常")
        return {"success": False, "key": item["key"], "error": str(exc), "command": cmd}


def _hex_j57aa_flash_n32_boot(self, options: Dict[str, Any] | None = None) -> Dict[str, Any]:
    options = options or {}
    return _run_j57aa_script(_J57AA_N32_BOOT, build_first=bool(options.get("build_first", True)), close_uv4=bool(options.get("close_uv4", True)))


def _hex_j57aa_flash_w515_app(self, options: Dict[str, Any] | None = None) -> Dict[str, Any]:
    options = options or {}
    return _run_j57aa_script(_J57AA_W515_APP, build_first=bool(options.get("build_first", True)), close_uv4=bool(options.get("close_uv4", True)))


def _hex_j57aa_w515_ble_ota(self, options: Dict[str, Any] | None = None) -> Dict[str, Any]:
    wrapper = Path.home() / ".codex" / "skills" / "j57aa-n32-ota-closure" / "scripts" / "run_j57aa_n32_closure.ps1"
    if not wrapper.exists():
        return {"success": False, "error": f"BLE OTA脚本不存在: {wrapper}"}
    cmd = ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(wrapper), "-UpgradeW515AppBle"]
    try:
        result = _run_cwd(cmd, timeout=900, cwd=str(_J57AA_ROOT))
        output = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        success = result.returncode == 0 and not re.search(r"\b(error|failed|失败|异常)\b", output, re.I)
        payload = {"success": success, "command": cmd, "output": output[-12000:], "artifact": _file_meta(Path(_J57AA_W515_APP["bin"]))}
        if not success:
            payload["error"] = output[-3000:] or "W515 BLE OTA失败"
        return payload
    except subprocess.TimeoutExpired:
        return {"success": False, "error": "W515 BLE OTA超时", "command": cmd}
    except Exception as exc:
        logger.exception("W515 BLE OTA异常")
        return {"success": False, "error": str(exc), "command": cmd}


def _hex_stem(hex_file: str) -> str:
    return Path(hex_file).stem.lower()


def _find_keil_project_for_hex(hex_file: str) -> str:
    cfg_project = str(_load_config().get("keil_project_path") or "")
    if cfg_project and Path(cfg_project).exists():
        return cfg_project

    stem = _hex_stem(hex_file)
    for parent in Path(hex_file).resolve().parents:
        try:
            for project in parent.glob("*.uvprojx"):
                info = _parse_keil_project(str(project))
                if info.get("success") and str(info.get("output", "")).lower() == stem:
                    return str(project)
        except Exception:
            pass
    return ""


def _mass_erase_enabled(value: Any, kwargs: Dict[str, Any]) -> bool:
    if isinstance(value, dict):
        return bool(value.get("mass_erase") or value.get("full_erase") or value.get("erase_all"))
    if "mass_erase" in kwargs:
        return bool(kwargs["mass_erase"])
    if "full_erase" in kwargs:
        return bool(kwargs["full_erase"])
    return bool(value)


def _result(success: bool, output: str = "", error: str = "", command: list[str] | None = None) -> Dict[str, Any]:
    payload: Dict[str, Any] = {"success": success}
    if output:
        payload["output"] = output
    if error:
        payload["error"] = error
    if command:
        payload["command"] = command
    return payload


def _stlink_verify_ok(output: str) -> bool:
    text = output.lower()
    if "error" in text or "failed" in text or "unable to connect" in text or "no target connected" in text:
        return False
    if "verify ok" in text or "verification...ok" in text or "programming complete" in text:
        return True
    if "programmed memory checksum" in text and "mcu reset" in text:
        return True
    return False


def _keil_flash_ok(output: str) -> bool:
    text = output.lower()
    if re.search(r"\b[1-9]\d*\s+error\(s\)", text):
        return False
    bad_terms = (
        "*** error",
        "flash download failed",
        "target not created",
        "cannot load",
        "no st-link",
        "no ulink",
        "could not stop cortex-m device",
        "error: flash download failed",
    )
    if any(term in text for term in bad_terms):
        return False
    ok_terms = (
        "flash load finished",
        "verify ok",
        "programming done",
        "application running",
        "load \"",
    )
    return any(term in text for term in ok_terms)


def _project_output_matches(info: Dict[str, Any], hex_file: str) -> bool:
    output = str(info.get("output") or "").strip().lower()
    stem = _hex_stem(hex_file)
    return bool(output) and (output == stem or Path(output).stem.lower() == stem)


def _configured_project_paths(role: str = "") -> list[str]:
    cfg = _load_config()
    keys = []
    role = (role or "").lower()
    if role in ("boot", "app"):
        keys.append(f"keil_{role}_project_path")
    keys.append("keil_project_path")

    paths = []
    for key in keys:
        path = str(cfg.get(key) or "")
        if path and Path(path).exists() and path not in paths:
            paths.append(path)
    return paths


def _iter_keil_project_candidates(hex_file: str, role: str = ""):
    seen = set()
    for path in _configured_project_paths(role):
        norm = str(Path(path).resolve()).lower()
        if norm not in seen:
            seen.add(norm)
            yield Path(path)

    try:
        hex_path = Path(hex_file).resolve()
        roots = [hex_path.parent]
        roots.extend(list(hex_path.parents)[:7])
        roots.extend([Path(r"E:\tof\weiyingi2"), Path(r"E:\tof")])
    except Exception:
        roots = [Path(r"E:\tof\weiyingi2"), Path(r"E:\tof")]

    for root in roots:
        if not root.exists() or not root.is_dir():
            continue
        try:
            iterator = root.rglob("*.uvprojx")
            for idx, project in enumerate(iterator):
                if idx > 3000:
                    break
                norm = str(project.resolve()).lower()
                if norm in seen:
                    continue
                seen.add(norm)
                yield project
        except Exception:
            continue


def _select_keil_project(hex_file: str, role: str = "") -> Dict[str, Any]:
    inspected = []
    gd32_fallback = None
    for project in _iter_keil_project_candidates(hex_file, role):
        info = _parse_keil_project(str(project))
        if not info.get("success"):
            continue
        inspected.append(
            {
                "path": info.get("path"),
                "target": info.get("target"),
                "output": info.get("output"),
                "uses_gd32_flm": info.get("uses_gd32_flm"),
            }
        )
        if info.get("uses_gd32_flm") and gd32_fallback is None:
            gd32_fallback = info
        if _project_output_matches(info, hex_file):
            return {"success": True, "info": info, "inspected": inspected}

    return {
        "success": False,
        "error": "未找到输出名与所选HEX一致的Keil工程；请点击“Keil工程”选择对应 .uvprojx。",
        "expected_output": _hex_stem(hex_file),
        "gd32_fallback": gd32_fallback,
        "inspected": inspected[:30],
    }


def _flash_keil_single(self, hex_file: str, role: str = "", options: Dict[str, Any] | None = None) -> Dict[str, Any]:
    options = options or {}
    if not os.path.exists(hex_file):
        return _result(False, error=f"文件不存在: {hex_file}")

    image = _parse_hex_image(hex_file)
    if not image.get("success"):
        return image

    keil = _find_keil_uv4()
    if not keil:
        return _result(False, error="未找到 Keil uVision.com / UV4.exe")

    selected = _select_keil_project(hex_file, role)
    if not selected.get("success"):
        return {
            "success": False,
            "error": selected.get("error", "未找到Keil工程"),
            "expected_output": selected.get("expected_output"),
            "inspected": selected.get("inspected", []),
        }

    info = selected["info"]
    project = str(info["path"])
    target = str(info.get("target") or "")
    if not target:
        return _result(False, error=f"Keil工程缺少TargetName: {project}")

    if not info.get("uses_gd32_flm"):
        return {
            "success": False,
            "error": "该Keil工程没有引用 GD32F1x0 Flash算法，不能用来验证GD32F150烧录。",
            "project": project,
            "target": target,
            "output_name": info.get("output"),
        }

    log_file = ""
    try:
        with tempfile.NamedTemporaryFile("w", suffix=".log", delete=False, encoding="utf-8") as fh:
            log_file = fh.name

        cmd = [keil, "-f", project, "-t", target, "-j0", "-o", log_file]
        result = _run(cmd, timeout=240)
        combined = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        try:
            log_text = Path(log_file).read_text(encoding="utf-8", errors="ignore")
            if log_text:
                combined += "\n" + log_text
        except Exception:
            pass

        success = result.returncode == 0 and _keil_flash_ok(combined)
        payload = _result(success, output=combined[-6000:], command=cmd)
        payload.update(
            {
                "project": project,
                "target": target,
                "device": info.get("device"),
                "output_name": info.get("output"),
                "uses_gd32_flm": info.get("uses_gd32_flm"),
                "hex_range": f"{image.get('min_addr_hex')} - {image.get('max_addr_hex')}",
                "total_bytes": image.get("total_bytes"),
                "note": "Keil会下载工程当前输出文件；已要求Keil工程OutputName与所选HEX文件名一致。",
            }
        )
        if not success and not payload.get("error"):
            payload["error"] = "Keil烧录未确认成功，请复制日志查看"
        return payload
    except subprocess.TimeoutExpired:
        return _result(False, error="Keil烧录超时")
    except Exception as exc:
        logger.exception("Keil 烧录异常")
        return _result(False, error=str(exc))
    finally:
        if log_file:
            try:
                os.unlink(log_file)
            except OSError:
                pass


def _checksum_ok(raw: str) -> bool:
    try:
        values = bytes.fromhex(raw[1:].strip())
    except ValueError:
        return False
    return (sum(values) & 0xFF) == 0


def _parse_hex_image(file_path: str) -> Dict[str, Any]:
    """Parse Intel HEX into contiguous byte segments for readback compare."""

    if not os.path.exists(file_path):
        return _result(False, error=f"文件不存在: {file_path}")

    raw_records = []
    upper = 0
    bad_checksum = []

    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as fh:
            for line_no, line in enumerate(fh, 1):
                raw = line.strip()
                if not raw:
                    continue
                if not raw.startswith(":") or len(raw) < 11:
                    return _result(False, error=f"HEX格式错误: 第{line_no}行")
                try:
                    count = int(raw[1:3], 16)
                    offset = int(raw[3:7], 16)
                    rec_type = int(raw[7:9], 16)
                    data_hex = raw[9 : 9 + count * 2]
                    data = bytes.fromhex(data_hex)
                except ValueError:
                    return _result(False, error=f"HEX解析失败: 第{line_no}行")
                if len(data) != count:
                    return _result(False, error=f"HEX长度错误: 第{line_no}行")

                if not _checksum_ok(raw):
                    bad_checksum.append(line_no)

                if rec_type == 0x00:
                    start = upper + offset
                    raw_records.append({"line": line_no, "address": start, "data": data})
                elif rec_type == 0x04:
                    upper = int(data_hex, 16) << 16
                elif rec_type == 0x02:
                    upper = int(data_hex, 16) << 4
                elif rec_type == 0x01:
                    break

        if bad_checksum:
            return _result(False, error="HEX checksum异常: 第{}行".format(",".join(map(str, bad_checksum[:20]))))

        segments = []
        for rec in raw_records:
            start = rec["address"]
            data = rec["data"]
            end = start + len(data) - 1
            if segments and segments[-1]["end_addr"] + 1 == start:
                segments[-1]["data"].extend(data)
                segments[-1]["end_addr"] = end
                segments[-1]["size"] += len(data)
                segments[-1]["records"] += 1
            else:
                segments.append(
                    {
                        "start_addr": start,
                        "end_addr": end,
                        "size": len(data),
                        "records": 1,
                        "data": bytearray(data),
                    }
                )

        total = sum(s["size"] for s in segments)
        min_addr = min((s["start_addr"] for s in segments), default=None)
        max_addr = max((s["end_addr"] for s in segments), default=None)
        return {
            "success": True,
            "file": os.path.basename(file_path),
            "path": file_path,
            "segments": segments,
            "total_bytes": total,
            "min_addr": min_addr,
            "max_addr": max_addr,
            "min_addr_hex": f"0x{min_addr:08X}" if min_addr is not None else "--",
            "max_addr_hex": f"0x{max_addr:08X}" if max_addr is not None else "--",
        }
    except Exception as exc:
        logger.exception("HEX镜像解析异常")
        return _result(False, error=str(exc))


def _hex_info(file_path: str) -> Dict[str, Any]:
    image = _parse_hex_image(file_path)
    if not image.get("success"):
        return image

    total = int(image.get("total_bytes") or 0)
    public_segments = []
    for seg in image.get("segments", []):
        start = int(seg.get("start_addr") or 0)
        end = int(seg.get("end_addr") or 0)
        public_segments.append(
            {
                "start_addr": start,
                "end_addr": end,
                "start_addr_hex": f"0x{start:08X}",
                "end_addr_hex": f"0x{end:08X}",
                "size": int(seg.get("size") or 0),
                "records": int(seg.get("records") or 0),
            }
        )

    return {
        "success": True,
        "file": os.path.basename(file_path),
        "path": file_path,
        "size": total,
        "size_kb": round(total / 1024, 2),
        "total_bytes": total,
        "min_addr": image.get("min_addr"),
        "max_addr": image.get("max_addr"),
        "min_addr_hex": image.get("min_addr_hex"),
        "max_addr_hex": image.get("max_addr_hex"),
        "segments": public_segments,
        "total_records": sum(int(s.get("records") or 0) for s in public_segments),
    }


def _parse_hex_records(file_path: str, preview_bytes: int = 8, max_records: int = 2000) -> Dict[str, Any]:
    """Return every Intel HEX data record with its absolute address."""

    if not os.path.exists(file_path):
        return _result(False, error=f"文件不存在: {file_path}")

    records = []
    segments = []
    upper = 0
    total = 0
    truncated = False
    min_addr = None
    max_addr = None
    bad_checksum = []

    try:
        with open(file_path, "r", encoding="utf-8", errors="ignore") as fh:
            for line_no, line in enumerate(fh, 1):
                raw = line.strip()
                if not raw:
                    continue
                if not raw.startswith(":") or len(raw) < 11:
                    return _result(False, error=f"HEX格式错误: 第{line_no}行")
                try:
                    count = int(raw[1:3], 16)
                    offset = int(raw[3:7], 16)
                    rec_type = int(raw[7:9], 16)
                    data_hex = raw[9 : 9 + count * 2]
                except ValueError:
                    return _result(False, error=f"HEX解析失败: 第{line_no}行")

                if not _checksum_ok(raw):
                    bad_checksum.append(line_no)

                if rec_type == 0x00:
                    start = upper + offset
                    end = start + count - 1 if count else start
                    total += count
                    min_addr = start if min_addr is None else min(min_addr, start)
                    max_addr = end if max_addr is None else max(max_addr, end)

                    if segments and segments[-1]["end_addr"] + 1 == start:
                        segments[-1]["end_addr"] = end
                        segments[-1]["size"] += count
                        segments[-1]["records"] += 1
                    else:
                        segments.append({"start_addr": start, "end_addr": end, "size": count, "records": 1})

                    if len(records) < max_records:
                        preview = data_hex[: max(0, preview_bytes) * 2].upper()
                        records.append(
                            {
                                "line": line_no,
                                "address": start,
                                "address_hex": f"0x{start:08X}",
                                "end_address": end,
                                "end_address_hex": f"0x{end:08X}",
                                "offset_hex": f"0x{offset:04X}",
                                "length": count,
                                "data_preview": preview,
                                "checksum_ok": line_no not in bad_checksum,
                            }
                        )
                    else:
                        truncated = True
                elif rec_type == 0x04:
                    upper = int(data_hex, 16) << 16
                elif rec_type == 0x02:
                    upper = int(data_hex, 16) << 4
                elif rec_type == 0x01:
                    break

        return {
            "success": True,
            "file": os.path.basename(file_path),
            "path": file_path,
            "record_count": len(records),
            "total_records": sum(s["records"] for s in segments),
            "total_bytes": total,
            "min_addr": min_addr,
            "max_addr": max_addr,
            "min_addr_hex": f"0x{min_addr:08X}" if min_addr is not None else "--",
            "max_addr_hex": f"0x{max_addr:08X}" if max_addr is not None else "--",
            "segments": segments,
            "records": records,
            "truncated": truncated,
            "max_records": max_records,
            "bad_checksum_lines": bad_checksum,
        }
    except Exception as exc:
        logger.exception("HEX记录解析异常")
        return _result(False, error=str(exc))


def _hex_get_records(self, file_path: str, max_records: int = 2000) -> Dict[str, Any]:
    return _parse_hex_records(file_path, max_records=max_records)


def _hex_get_info(self, file_path: str) -> Dict[str, Any]:
    return _hex_info(file_path)


def _extract_r8_bytes(output: str, expected_len: int) -> bytes:
    """Extract bytes from ST-LINK_CLI -r8 output."""

    values = []
    for line in output.splitlines():
        if ":" not in line:
            continue
        prefix, body = line.split(":", 1)
        if not re.search(r"(0x)?[0-9A-Fa-f]{8}", prefix):
            continue
        for token in re.findall(r"\b[0-9A-Fa-f]{2}\b", body):
            values.append(int(token, 16))
            if len(values) >= expected_len:
                return bytes(values[:expected_len])
    return bytes(values)


def _read_stlink_memory(stlink_cli: str, address: int, size: int, chunk_size: int = 4096) -> Dict[str, Any]:
    data = bytearray()
    commands = []
    outputs = []
    remaining = size
    current = address

    while remaining > 0:
        count = min(chunk_size, remaining)
        # ST-LINK_CLI parses bare numeric sizes as hex-like text, so 4096 can
        # be treated as 0x4096 and rejected. Pass an explicit hex byte count.
        cmd = [stlink_cli, "-c", "SWD", "-r8", f"0x{current:08X}", f"0x{count:X}"]
        result = _run(cmd, timeout=60)
        combined = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        commands.append(cmd)
        outputs.append(combined[-1200:])
        if result.returncode != 0:
            return _result(False, output=combined, error=result.stderr or result.stdout or "读回失败", command=cmd)
        chunk = _extract_r8_bytes(combined, count)
        if len(chunk) != count:
            return _result(
                False,
                output=combined,
                error=f"读回长度不一致: 0x{current:08X} 期望{count}字节, 实际{len(chunk)}字节",
                command=cmd,
            )
        data.extend(chunk)
        current += count
        remaining -= count

    return {"success": True, "data": bytes(data), "commands": commands, "output": "\n".join(outputs)}


def _hex_verify_stlink_readback(self, hex_file: str, options: Dict[str, Any] | None = None, **kwargs: Any) -> Dict[str, Any]:
    """Read target flash back with ST-LINK and compare programmed bytes to HEX."""

    try:
        image = _parse_hex_image(hex_file)
        if not image.get("success"):
            return image

        stlink_cli = self._find_stlink_cli()
        if not stlink_cli:
            return _result(False, error="未找到 ST-Link CLI 工具")

        cmp_cmd = [stlink_cli, "-c", "SWD", "-CmpFile", hex_file]
        cmp_result = _run(cmp_cmd, timeout=90)
        cmp_output = (cmp_result.stdout or "") + ("\n" + cmp_result.stderr if cmp_result.stderr else "")

        all_commands = []
        verify_segments = []
        mismatch_total = 0
        output_tail = [cmp_output[-1200:]]

        for seg in image["segments"]:
            expected = bytes(seg["data"])
            read = _read_stlink_memory(stlink_cli, seg["start_addr"], seg["size"])
            all_commands.extend(read.get("commands") or ([read["command"]] if read.get("command") else []))
            if read.get("output"):
                output_tail.append(str(read["output"])[-1200:])
            if not read.get("success"):
                return _result(False, output=read.get("output", ""), error=read.get("error", "读回失败"), command=read.get("command"))

            actual = read["data"]
            first_mismatch = None
            mismatch_count = 0
            expected_byte = None
            actual_byte = None
            for idx, (exp, got) in enumerate(zip(expected, actual)):
                if exp != got:
                    mismatch_count += 1
                    if first_mismatch is None:
                        first_mismatch = seg["start_addr"] + idx
                        expected_byte = exp
                        actual_byte = got

            mismatch_total += mismatch_count
            verify_segments.append(
                {
                    "start_addr": seg["start_addr"],
                    "end_addr": seg["end_addr"],
                    "start_addr_hex": f"0x{seg['start_addr']:08X}",
                    "end_addr_hex": f"0x{seg['end_addr']:08X}",
                    "size": seg["size"],
                    "records": seg["records"],
                    "match": mismatch_count == 0,
                    "mismatch_count": mismatch_count,
                    "first_mismatch_addr": first_mismatch,
                    "first_mismatch_addr_hex": f"0x{first_mismatch:08X}" if first_mismatch is not None else "",
                    "expected_hex": f"0x{expected_byte:02X}" if expected_byte is not None else "",
                    "actual_hex": f"0x{actual_byte:02X}" if actual_byte is not None else "",
                }
            )

        verified = mismatch_total == 0
        return {
            "success": verified,
            "verified": verified,
            "cmp_success": cmp_result.returncode == 0 and _stlink_verify_ok(cmp_output),
            "file": image["file"],
            "path": image["path"],
            "total_bytes": image["total_bytes"],
            "min_addr_hex": image["min_addr_hex"],
            "max_addr_hex": image["max_addr_hex"],
            "segments": verify_segments,
            "mismatch_count": mismatch_total,
            "error": "" if verified else "读回数据与HEX不一致",
            "command": [" ".join(cmp_cmd)] + [" ; ".join(cmd) for cmd in all_commands],
            "output": "\n".join(output_tail)[-4000:],
        }
    except subprocess.TimeoutExpired:
        return _result(False, error="读回校验超时")
    except Exception as exc:
        logger.exception("ST-Link 读回校验异常")
        return _result(False, error=str(exc))


def _flash_stlink(self, hex_file: str, mass_erase: bool = False, **kwargs: Any) -> Dict[str, Any]:
    """Flash with ST-LINK, optionally doing a full-chip erase first."""

    try:
        if not os.path.exists(hex_file):
            return _result(False, error=f"文件不存在: {hex_file}")

        stlink_cli = self._find_stlink_cli()
        if not stlink_cli:
            return _result(False, error="未找到 ST-Link CLI 工具")

        do_mass_erase = _mass_erase_enabled(mass_erase, kwargs)
        tool_name = os.path.basename(stlink_cli).lower()
        if "stm32_programmer_cli" in tool_name:
            connect = ["-c", "port=SWD"]
            if do_mass_erase:
                erase_cmd = [stlink_cli] + connect + ["-e", "all"]
                erase = _run(erase_cmd)
                if erase.returncode != 0:
                    return _result(False, erase.stdout, erase.stderr or erase.stdout or "全片擦除失败", erase_cmd)
            cmd = [stlink_cli] + connect + ["-w", hex_file, "-v", "-rst"]
        else:
            cmd = [stlink_cli, "-c", "SWD"]
            if do_mass_erase:
                cmd.append("-ME")
            cmd += ["-P", hex_file, "-V", "-Rst"]

        result = _run(cmd)
        combined = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        if result.returncode == 0 and _stlink_verify_ok(combined):
            return _result(True, output=combined, command=cmd)
        return _result(False, output=combined, error=result.stderr or result.stdout or "烧录/校验未确认成功", command=cmd)
    except subprocess.TimeoutExpired:
        return _result(False, error="烧录超时")
    except Exception as exc:
        logger.exception("ST-Link 烧录异常")
        return _result(False, error=str(exc))


def _pyocd_flash_ok(output: str) -> bool:
    text = output.lower()
    hard_fail_terms = (
        "no available debug probes",
        "no connected debug probes",
        "unable to connect",
        "failed to connect",
        "flash programming failed",
        "programming failed",
        "erase failed",
        "verify failed",
        "transfer fault",
        "failed",
        "timed out",
    )
    if any(term in text for term in hard_fail_terms):
        return False
    if re.search(r"erased\s+chip,\s+programmed\s+\d+\s+bytes", text):
        return True
    if re.search(r"programmed\s+\d+\s+bytes", text):
        return True
    return "flash programming complete" in text or "verified" in text


def _compact_pyocd_output(output: str, success: bool, svd_warning: bool) -> str:
    if not success or not svd_warning:
        return output[-6000:]

    keep_patterns = (
        "[load_cmd]",
        "[loader]",
        "loading ",
        "erasing",
        "programming",
        "programmed",
        "skipped",
        "reset",
    )
    lines = []
    for line in output.splitlines():
        lower = line.lower()
        if any(pattern in lower for pattern in keep_patterns):
            lines.append(line)
    if svd_warning:
        lines.insert(0, "pyOCD SVD解析异常已忽略；Flash擦除/编程日志有效。")
    return "\n".join(lines[-20:])[-4000:] if lines else output[-1200:]


def _build_pyocd_load_cmd(hex_file: str, target: str, frequency: str, erase_mode: str, do_mass_erase: bool, pack_path: str = "", connect_mode: str = "under-reset") -> list[str]:
    cmd = _find_pyocd_tool() + ["load"]
    if pack_path:
        cmd += ["--pack", pack_path]
    cmd += [
        "--target",
        target,
        "--frequency",
        frequency,
        "--connect",
        connect_mode,
        "--erase",
        erase_mode,
    ]
    if do_mass_erase:
        cmd += ["-O", "smart_flash=False"]
    cmd += ["--format", "hex", hex_file]
    return cmd


def _pyocd_frequency_fallbacks(selected: str) -> list[str]:
    ordered = ["12000k", "8000k", "4000k", "1000k", "500k", "250k"]   # 慢速档留给接触不良/长线
    selected = _normalize_pyocd_frequency(selected)
    try:
        start = ordered.index(selected)
    except ValueError:
        return [selected, "4000k", "1000k"]
    return ordered[start:]


def _flash_pyocd(self, hex_file: str, options: Dict[str, Any] | None = None, **kwargs: Any) -> Dict[str, Any]:
    """Flash selected HEX with pyOCD using ST-Link and CMSIS-Pack."""

    try:
        if not os.path.exists(hex_file):
            return _result(False, error=f"文件不存在: {hex_file}")

        image = _parse_hex_image(hex_file)
        if not image.get("success"):
            return image

        opts = options if isinstance(options, dict) else {}
        saved = _flash_settings()
        if any(k in opts for k in ("mass_erase", "full_erase", "erase_all")) or any(k in kwargs for k in ("mass_erase", "full_erase", "erase_all")):
            do_mass_erase = _mass_erase_enabled(opts, kwargs)
        else:
            do_mass_erase = bool(saved.get("mass_erase"))
        target = _normalize_pyocd_target(opts.get("target") or kwargs.get("target") or saved.get("pyocd_target"))
        requested_frequency = _normalize_pyocd_frequency(opts.get("frequency") or kwargs.get("frequency") or saved.get("pyocd_frequency"))
        frequency = _recommended_pyocd_frequency(target) if requested_frequency == "auto" else requested_frequency
        _update_flash_settings(
            {
                "flash_tool": "pyocd",
                "pyocd_target": target,
                "pyocd_frequency": requested_frequency,
                "flash_mode": opts.get("mode") or saved.get("flash_mode"),
                "mass_erase": do_mass_erase,
            }
        )
        erase_mode = "chip" if do_mass_erase else "sector"
        pack_path = str(opts.get("pack_path") or kwargs.get("pack_path") or _pack_path_for_target(target) or "")
        primary_connect = str(opts.get("connect") or kwargs.get("connect") or "under-reset")
        frequency_candidates = _pyocd_frequency_fallbacks(frequency)

        attempts = []
        result = None
        combined = ""
        cmd: list[str] = []
        active_frequency = frequency
        for candidate_frequency in frequency_candidates:
            active_frequency = candidate_frequency
            cmd = _build_pyocd_load_cmd(hex_file, target, candidate_frequency, erase_mode, do_mass_erase, pack_path, primary_connect)
            result = _run(cmd, timeout=240)
            combined = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
            ok = result.returncode == 0 and _pyocd_flash_ok(combined)
            attempts.append(
                {
                    "connect": primary_connect,
                    "frequency": candidate_frequency,
                    "success": ok,
                    "command": cmd,
                    "output": _compact_pyocd_output(combined, ok, False),
                }
            )
            if ok:
                break
            lower = combined.lower()
            recoverable = (
                "memory transfer fault" in lower
                or "invalid coresight component" in lower
                or "get idcode error" in lower
                or "stlink error (9)" in lower
                or "unable to connect" in lower
                or "failed to connect" in lower
            )
            if not recoverable:
                break
            if target.startswith("gd32") and pack_path:
                pack_path = ""

        if result is not None and not (result.returncode == 0 and _pyocd_flash_ok(combined)):
            lower = combined.lower()
            connection_fault = (
                "get idcode error" in lower or "stlink error (9)" in lower
                or "unable to connect" in lower or "failed to connect" in lower
                or "no cores were discovered" in lower          # 能连到 DP，读不到核：多为供电/复位/SWD 接触
                or "rom table" in lower
                or "transfer error while reading" in lower
                or "dp error" in lower
            )
            if connection_fault:
                for connect_mode in ("pre-reset", "halt", "attach"):
                    if connect_mode == primary_connect:
                        continue
                    cmd = _build_pyocd_load_cmd(hex_file, target, "1000k", erase_mode, do_mass_erase, pack_path, connect_mode)
                    result = _run(cmd, timeout=240)
                    combined = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
                    ok = result.returncode == 0 and _pyocd_flash_ok(combined)
                    attempts.append(
                        {
                            "connect": connect_mode,
                            "frequency": "1000k",
                            "success": ok,
                            "command": cmd,
                            "output": _compact_pyocd_output(combined, ok, False),
                        }
                    )
                    active_frequency = "1000k"
                    if ok:
                        break

        if result is None:
            return _result(False, error="pyOCD未执行")
        success = result.returncode == 0 and _pyocd_flash_ok(combined)
        svd_warning = "exception in thread load-svd" in combined.lower() or "svd" in combined.lower() and "parseerror" in combined.lower()
        payload = _result(success, output=_compact_pyocd_output(combined, success, svd_warning), command=cmd)
        payload.update(
            {
                "target": target,
                "frequency": active_frequency,
                "requested_frequency": requested_frequency,
                "erase_mode": erase_mode,
                "pack_path": pack_path,
                "attempts": attempts,
                "hex_range": f"{image.get('min_addr_hex')} - {image.get('max_addr_hex')}",
                "total_bytes": image.get("total_bytes"),
                "note": "pyOCD直接烧录当前选中的HEX；N32/GD32可通过本地CMSIS-Pack传入 --pack。",
            }
        )
        if svd_warning:
            payload["svd_warning"] = "pyOCD后台SVD解析异常，但Flash写入日志显示已擦除/编程；用读回校验确认即可。"
        if not success:
            if len(attempts) > 1:
                payload["retry_note"] = "pyOCD失败后已自动降速到1MHz；连接错误时也会尝试 pre-reset/halt/attach。"
            had_memory_fault = any("memory transfer fault" in str(item.get("output") or "").lower() for item in attempts)
            if had_memory_fault and target == "gd32f303cc":
                payload["target_hint"] = (
                    "Flash算法无法访问GD32F303CC定义的48KB SRAM顶部。请核对芯片丝印/Keil Device："
                    "如果实际是GD32F303CB，应选择gd32f303cb；如果确为CC，优先检查SWD线、电压和复位连接。"
                )
            payload["error"] = result.stderr or result.stdout or "pyOCD烧录未确认成功"
        return payload
    except subprocess.TimeoutExpired:
        return _result(False, error="pyOCD烧录超时")
    except Exception as exc:
        logger.exception("pyOCD 烧录异常")
        return _result(False, error=str(exc))


def _flash_jlink(
    self,
    hex_file: str,
    device: str | Dict[str, Any] = "GD32F303CC",
    mass_erase: bool = False,
    **kwargs: Any,
) -> Dict[str, Any]:
    """Flash with J-Link, optionally erasing the chip before loadfile."""

    script_file = ""
    try:
        if not os.path.exists(hex_file):
            return _result(False, error=f"文件不存在: {hex_file}")

        jlink_exe = self._find_jlink()
        if not jlink_exe:
            return _result(False, error="未找到 J-Link 工具，请点击'设置工具'选择 JLink.exe")

        if isinstance(device, dict):
            options = device
            device_name = str(options.get("device") or "GD32F303CC")
            do_mass_erase = _mass_erase_enabled(options, kwargs)
        else:
            device_name = str(device or "GD32F303CC")
            do_mass_erase = _mass_erase_enabled(mass_erase, kwargs)

        lines = ["r"]
        if do_mass_erase:
            lines.append("erase")
        lines += [f"loadfile {hex_file}", "r", "g", "exit"]
        script_content = "\n".join(lines) + "\n"

        with tempfile.NamedTemporaryFile("w", suffix=".jlink", delete=False, encoding="utf-8") as fh:
            fh.write(script_content)
            script_file = fh.name

        cmd = [
            jlink_exe,
            "-device",
            device_name,
            "-if",
            "SWD",
            "-speed",
            "4000",
            "-CommandFile",
            script_file,
        ]
        result = _run(cmd)
        combined = (result.stdout or "") + ("\n" + result.stderr if result.stderr else "")
        if "O.K." in combined or result.returncode == 0:
            return _result(True, output=combined, command=cmd)
        return _result(False, output=combined, error=result.stderr or result.stdout or "烧录失败", command=cmd)
    except subprocess.TimeoutExpired:
        return _result(False, error="烧录超时")
    except Exception as exc:
        logger.exception("J-Link 烧录异常")
        return _result(False, error=str(exc))
    finally:
        if script_file:
            try:
                os.unlink(script_file)
            except OSError:
                pass


if HexApiMixin is not None:
    HexApiMixin.hex_get_info = _hex_get_info
    HexApiMixin.hex_get_records = _hex_get_records
    HexApiMixin.hex_get_flash_settings = _hex_get_flash_settings
    HexApiMixin.hex_save_flash_settings = _hex_save_flash_settings
    HexApiMixin.hex_refresh_pyocd_targets = _hex_refresh_pyocd_targets
    HexApiMixin.hex_find_pyocd_packs = _hex_find_pyocd_packs
    HexApiMixin.hex_show_pyocd_packs = _hex_show_pyocd_packs
    HexApiMixin.hex_install_pyocd_pack = _hex_install_pyocd_pack
    HexApiMixin.hex_common_chip_packs = _hex_common_chip_packs
    HexApiMixin.hex_install_common_pack = _hex_install_common_pack
    HexApiMixin.hex_browse_pack_file = _hex_browse_pack_file
    HexApiMixin.hex_probe_keil_project_pack = _hex_probe_keil_project_pack
    HexApiMixin.hex_j57aa_status = _hex_j57aa_status
    HexApiMixin.hex_j57aa_select_artifact = _hex_j57aa_select_artifact
    HexApiMixin.hex_j57aa_flash_n32_boot = _hex_j57aa_flash_n32_boot
    HexApiMixin.hex_j57aa_flash_w515_app = _hex_j57aa_flash_w515_app
    HexApiMixin.hex_j57aa_w515_ble_ota = _hex_j57aa_w515_ble_ota
    HexApiMixin.hex_verify_stlink_readback = _hex_verify_stlink_readback
    HexApiMixin.hex_check_tools = _hex_check_tools
    HexApiMixin.hex_browse_flm = _hex_browse_flm
    HexApiMixin.hex_browse_keil_project = _hex_browse_keil_project
    HexApiMixin.hex_flash_stlink = _flash_stlink
    HexApiMixin.hex_flash_pyocd = _flash_pyocd
    HexApiMixin.hex_flash_jlink = _flash_jlink
    logger.info("HEX flash patch installed: ST-Link/pyOCD GD32 support")
