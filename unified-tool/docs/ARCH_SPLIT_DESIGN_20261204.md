# 上位机拆分与轻量化设计

> 日期：2026-12-04  
> 对象：`unified-tool`（GreenLaser 统一上位机）  
> 目标：把"一个大平台"拆成"一个内核 + 按机器类型组装的产品"，同时解决打包体积与运行内存问题。

---

## 0. 结论摘要

1. **拆分的正确切面是"机器类型 + 使用角色"，不是"功能菜单"。** 对外只保留 4 个产品：相位测距、ToF 测距、单光子测距、UI（显示）工作站；调试助手、生产烧录、算法训练作为 3 个内部工具，按需被产品引用。
2. **通信层必须只有一份。** 串口/BLE/TCP、帧编解码、事务互斥、日志属于内核；"测哪种距离"只是内核上的一个 `RangingBackend` 实现 + 一份机型 profile。这一层现在的 `core/measure_providers/` 已经是雏形，可以直接升级为正式契约。
3. **现在的"重"不是功能多，而是每次启动都把 7 个产品的东西全加载了。** 28 个 API Mixin 在 import 期全量导入、57 个页面注册进同一个 SPA、`runtime/` 整棵树被打进安装包。拆开后单产品包体可降到 50–90MB，常驻内存目标 180–250MB。

---

## 1. 现状体检（实测数据）

| 维度 | 现状 | 证据 |
|---|---|---|
| Python 源码 | 可编辑 `.py` 152 个、约 10.9 万行；另有 **99 个模块只有 `.pyc`**（`device_hub`、`protocol_manager`、`data_manager` 等核心） | `core/`、`web_api/` 文件清单 |
| RPC 接口 | 34 个 API 模块、约 600 个公开方法 | `web_api/*.py(c)` 统计 |
| API 组装方式 | 1 个 `WebApi` 类 + 28 个 Mixin，**import 期全部加载** | `web_api/base.pyc` 的 `_MIXIN_MODULES` |
| 前端页面 | 73 个 HTML，SPA 路由注册 57 个，**16 个不在路由表**（另有 2 个 `.bak`） | `web/js/app.js` 的 `pages` 表 |
| 前端体积 | `web/` 合计约 **92MB**：字体 68.6MB（4 套大字体全量打包）、`data` 10.2MB、`js` 5.9MB、`lib` 4.4MB、`pages` 2.3MB | 目录实测 |
| 运行时副本 | `runtime/` **467MB**：其中 `data` 372MB（测试库 125MB + 备份 158MB + WebView 缓存）、`web` 92MB（与 `web/` 完全镜像），真正的代码只有约 2.8MB；`build.ps1` 用 `--add-data runtime;runtime` 整棵打进包 | `GreenLaser_Tool.spec`、`build.ps1:156` |
| 打包 | `dist/` 为空；`build.ps1` 有 10+ 处 COLLECT 手工修补/覆盖/裁剪 | `build.ps1` 421 行 |
| UI 技术栈 | 3 套并存：PyQt6+qfluentwidgets（旧桌面）、WebView2（现用）、tkinter（独立小工具 23 个文件） | `app/`、`web/`、`deliver/` |
| 死代码 | PyQt6 全栈只被 `app/application.py` 引用，Web 版运行时不使用 | 全局 import 扫描 |

### 依赖导入的内存代价（本机实测，Python 3.12 / Win）

| 导入集合（各自单独启动一个进程） | 进程 RSS | 相对空进程增量 |
|---|---|---|
| 空 Python 进程 | 15.2 MB | — |
| flask + websockets + pyserial + loguru | 37.2 MB | +22.0 |
| numpy | 27.2 MB | +12.0 |
| bleak | 23.9 MB | +8.7 |
| pywebview | 26.8 MB | +11.6 |
| PyQt6 + qfluentwidgets + pyqtgraph | 64.3 MB | +49.1 |
| py_ballisticcalc | 75.5 MB | **+60.3** |
| 上述业务依赖合集（不含 Qt / 弹道） | 56.6 MB | +41.4 |

> 结论：光"把所有模块 import 一遍"就要 40–60MB，且 `slipway_api.py` 第 48 行 `import numpy` 让**所有**产品都背上 numpy。PyQt6 本地安装 196MB，打进包里纯属死重量。

---

## 2. 为什么"做成平台"之后就重了（根因）

1. **单一 RPC 命名空间。** 前端 `api.call('xxx')` 走同一个 `/api/call`，后端 `WebApi` 用 Mixin 把 28 个模块拼成一个类。任何一个产品启动，都要把全部模块 import 进来 —— 内存和启动时间被最大的那个产品绑架。
2. **单一 SPA + 单一 HTML 壳。** 57 个页面挂在同一个 `index.html` 上，共享一个渲染进程和一堆全局单例（图表、波形缓存、表格）。页面切换不释放，`max_chart_points` / `max_table_rows` 这类上限就是给内存兜底的补丁。
3. **源码树与运行时树双份。** `web/` 与 `runtime/web/`、`core/` 与 `runtime/core/` 镜像，打包脚本一半代码在修"哪份生效"的问题。
4. **打包清单是手写的。** `hiddenimports` 逐个列、datas 整目录塞，于是 `runtime/data` 里 125MB 的测试库、79MB 的备份、WebView 缓存都会被打进去（现在靠 robocopy 排除目录硬扛）。
5. **三套 UI 技术栈叠加。** 旧 PyQt 桌面版的壳还在 requirements 里，`requirements.in` 要求 `PyQt6/qfluentwidgets/pyqtgraph`，装的包 196MB。

---

## 3. 拆分原则

1. **按产品切，不按功能切。** 一个包 = 一类机器 + 一类用户。功能菜单是产品内部的事。
2. **依赖单向。** `apps → domains → core`。core 不认识任何具体测距方式；domain 不 import 别人的 app。
3. **通信只做一份。** 传输、帧、事务、日志、事件总线下沉到 core，任何 domain 不许自己开串口。
4. **能力驱动 UI。** 页面显不显示，由机型 profile 的 `capabilities` 决定，不靠在 JS 里写 if 分支。
5. **一份源码，构建期组装。** 不维护第二棵运行时树；产品差异全部由 `product.json` 描述。

---

## 4. 目标架构

### 4.1 分层

```
┌──────────────────────────────────────────────────────────┐
│ apps/          产品壳：路由 + 前端壳 + 产品清单            │
│   range-phase  range-tof  range-sp  ui-studio  (内部工具)  │
├──────────────────────────────────────────────────────────┤
│ domains/       领域：协议方言 + 算法 + 页面                │
│   range_phase  range_tof  range_sp  display               │
│   debug_assistant   production   algo_lab                 │
├──────────────────────────────────────────────────────────┤
│ glcore/        内核：与"测什么"无关的一切                   │
│   transport · protocol · session · device · store ·       │
│   events · diag · rpc                                     │
└──────────────────────────────────────────────────────────┘
```

### 4.2 目录

```
glcore/
  transport/      serial.py  ble.py  tcp.py  stream.py（收包/粘包）
  protocol/       codec.py（帧头/校验/长度）  registry.py（方言注册）
  session/        lease.py（端口租约）  transaction.py（一问一答）
  device/         hub.py  profile.py  detect.py
  store/          sqlite 会话/点位/trace；只做数据，不做业务
  events/         ws 总线（ui_notify / measure_event / log_event）
  diag/           日志、心跳、崩溃钩子
  rpc/            dispatcher.py（前缀→模块，懒加载）
domains/
  range_phase/    backend.py  panels/  profiles/  web/
  range_tof/      backend.py  algo/  panels/  profiles/  web/
  range_sp/       backend.py  panels/  profiles/  web/
  display/        model/（段码/点阵/HUD）  render/  sim/  web/
  debug_assistant/ frames.py  upgrade/  web/
  production/     flash/  trace/  web/
  algo_lab/       training/  validation/  web/
apps/
  <product>/
    product.json   # 组合清单（唯一产品差异）
    entry.py       # ~150 行：起 HTTP/WS + webview + 注册 router
    web/index.html # 只注册本产品的页面
products/
  range-phase/  range-tof/  range-sp/  ui-studio/
  debug-assistant/  prod-line/  algo-lab/
```

### 4.3 四个契约（这是"通信共用、调试助手通用"的落点）

```python
# 1) 传输：只管字节，不认识协议
class Transport(Protocol):
    def open(self) -> None: ...
    def close(self) -> None: ...
    def write(self, data: bytes) -> int: ...
    def on_bytes(self, cb: Callable[[bytes], None]) -> None: ...

# 2) 方言：怎么把字节解释成命令/应答（按机型选，不按产品选）
class Dialect(Protocol):
    name: str                     # gd303 / i2 / sp_v1 / modbus ...
    def encode(self, cmd: str, **kw) -> bytes: ...
    def feed(self, buf: bytearray) -> Iterator[Frame]: ...

# 3) 测距后端：滑台测试、报告、生产只认这个接口
class RangingBackend(Protocol):
    def capabilities(self) -> dict: ...          # 支持哪些命令/面板/量程
    def measure(self, req: MeasureRequest) -> MeasureResult: ...  # distance_mm/quality/raw/trace

# 4) 端口租约：一个物理口同一时刻只允许一个"主人"
with lease.acquire("measure", ttl=5):
    ...
```

> **现状问题**：端口占用权现在由 3 套临时标志维护 —— `_set_raw_debug_exclusive`（调试原始流）、`_upgrade_hold_raw_exclusive`（升级）、`_proxy_control_guard`（代理）。三者互相踩是本项目最典型的"玄学 bug"来源。拆模块前先把它们收口成 `lease`，否则拆完只会更难查。

### 4.4 清单文件

`domains/range_tof/module.json`
```json
{
  "id": "range_tof",
  "api_prefixes": ["range.tof", "i2"],
  "pages": ["debug_pro.measure", "i2_accuracy_fit", "i2_stage_compare", "i2_stage_strategy", "i2_algo_validation", "tof_training_platform"],
  "python_deps": ["numpy"],
  "data_packs": ["profiles/i2", "algo/dll"],
  "lazy": true
}
```

`products/range-tof/product.json`
```json
{
  "id": "range-tof",
  "title": "ToF 测距工作站",
  "modules": ["glcore", "range_tof", "debug_assistant", "production"],
  "exclude_deps": ["PyQt6", "qfluentwidgets", "pyqtgraph", "py_ballisticcalc", "matplotlib", "pandas"],
  "ports": { "http": 8766, "ws": 8767 },
  "data_dir": "%LOCALAPPDATA%/GreenLaser/range-tof"
}
```

构建器只读这两级清单生成 PyInstaller 参数，**不再手写 hiddenimports / datas**。

---

## 5. 产品矩阵

| 产品 | 面向 | 核心模块 | 关键页面 | 重依赖 | 预估包体 |
|---|---|---|---|---|---|
| **range-phase** 相位测距 | 产线/调试 | glcore + range_phase + debug + production | debug_pro、protocol_manager、calibration、slipway、range_report、test_data、lift_control | pyserial | 50–70MB |
| **range-tof** ToF 测距 | 产线/调试 | glcore + range_tof + debug | debug_pro（测量面板）、i2_*、algo_*、tof_training_platform | numpy + 算法 DLL | 70–90MB |
| **range-sp** 单光子 | 产线/调试 | glcore + range_sp + debug | 新建：直方图、计数率/死时间、峰选择、多回波 | numpy | 60–80MB |
| **ui-studio** UI/显示 | UI 组 | glcore + display | lcd_*、oled*、scope_debug、scope_hud、ui_test*、test_queue、test_script_editor、action_lib_editor、flow_editor、state_machine_editor*、ui_dev_studio、code_generator | 无 | 40–55MB |
| debug-assistant 调试助手 | 全员 | glcore + debug_assistant | debug、protocol_manager、hex_merge | pyserial + bleak | 35–50MB |
| prod-line 生产 | 产线 | glcore + production | production、prod_flash、hex_merge、traceability | intelhex | 35–50MB |
| algo-lab 算法台 | 算法组 | glcore + range_tof + algo_lab | tof_training_platform、ballistics_fit、i2_* | numpy + py_ballisticcalc | 120–160MB |

> 包体为按当前代码规模 + PyInstaller onedir 的估算，不是实测值；首轮拆分后应以构建结果回填。

**同一份代码，7 个包**；内部研发机可以只装 1 个 `algo-lab`，现场只装对应机型包。

---

## 6. 现有资产归属（迁移对照）

| 现有位置 | 去向 |
|---|---|
| `core/serial_manager`、`core/device_hub`、`modules/device_control/tcp_controller` | `glcore/transport` |
| `core/protocol*`、`web_api/protocol_api` | `glcore/protocol` + `domains/*/profiles` |
| `debug_api.py` 的串口/BLE/收包解析（文件前段约 1200 行） | `glcore/transport` + `glcore/protocol` |
| `debug_api.py` 的 `scope_*`（瞄准镜整机） | `domains/display`（读数/显示） + `algo_lab/ballistics`（弹道解算） |
| `debug_api.py` 的 `upgrade_*` / `range_n32_*` / `_proxy_*` | `domains/debug_assistant/upgrade` |
| `slipway_api.py` 的 `debug_db_*` / `i2_*` / `algo_*` / `range_report` | 拆成 4 个 domain：`store`、`range_tof`、`algo_lab`、`production/report` |
| `core/tof_platform/**`（70 个 service） | `domains/range_tof/algo`（整体搬，不改内部） |
| `core/ballistics_*`、`scope_protocol` | `domains/algo_lab/ballistics` + `range_phase` |
| `web/pages/lcd_*`、`oled*`、`ui_*`、`state_machine_*` | `domains/display/web` |
| `web/pages/debug_pro.html`（372KB） | 拆成 `debug_assistant` + 各 domain 的 `panels/*.html`，按 capability 拼装 |
| `app/`、`modules/*/ui/`（PyQt6） | `attic/legacy-desktop/`（不参与构建） |
| `_codex_*`、`_temp_*`、`*.bak`、16 个路由外的历史页 | `attic/`（保留 git 历史即可） |

---

## 7. 打包方案

### 7.1 一条命令一个产品

```powershell
.\build.ps1 -Product range-tof        # → dist\range-tof\
.\build.ps1 -Product ui-studio
.\build.ps1 -Product debug-assistant
```

构建器职责：
1. 读 `product.json` → 收集模块 → 递归读 `module.json` 得到 pages/deps/data；
2. 生成 `*.spec`（datas 只含本产品 pages 与 profiles）；
3. `--onedir --noupx`（UPX 容易被 DLP/杀软拦截，也是现在 COLLECT 丢文件的诱因之一）；
4. 输出后自检：入口能起、`/api/health` 返回、页面清单与清单一致。

### 7.2 体积控制

| 项 | 现在 | 拆分后 |
|---|---|---|
| `runtime/` 镜像 | 467MB 全量进包 | 只打包 `.pyc` 代码（≈3MB），`runtime/web`、`runtime/data` 不再镜像 |
| 字体 | 68.6MB / 4 套 | 1 套子集（≈2–5MB），其余按需下载 |
| PyQt6 全栈 | 196MB（安装态），spec 里还带 hiddenimport | 移出 requirements |
| 测试数据库/备份 | 125MB 主库 + 79MB×2 备份可能被打包 | 首启在 `%LOCALAPPDATA%` 建空库 |
| 前端页面 | 57 个路由页全量 | 每产品 3–12 个页面 |

### 7.3 WebView2 运行时策略（影响 ±120MB）

优先用系统 WebView2（Win10 1803+ 基本都有）；只有离线专供机才随包带 Fixed Runtime，并且做成可选组件（安装时勾选），不要默认内置。

---

## 8. 内存优化清单（按收益排序）

| # | 动作 | 预估收益 | 风险 |
|---|---|---|---|
| 1 | RPC 按前缀懒加载（`rpc/dispatcher`），启动只 import 本产品模块 | −20~40MB，启动 −1~2s | 低，加别名兼容旧方法名 |
| 2 | 把 `slipway_api.py:48` 的 `import numpy` 移进 i2 函数内 | −12MB（非 ToF 产品） | 低 |
| 3 | PyQt6/qfluentwidgets/pyqtgraph 移出运行时 | −49MB（若被导入）/ −150MB 包体 | 低（仅死代码引用） |
| 4 | `py_ballisticcalc` 只进 algo-lab | −60MB（其余产品） | 低，已是函数内 import |
| 5 | 前端一产品一壳；页面切换默认销毁（`noCache` 改默认），图表/波形显式 dispose | −50~150MB 渲染进程 | 中，需回归交互 |
| 6 | 取消 `--max-old-space-size=1024` 的默认值，改 256–384MB 并修保留对象 | 暴露并修掉泄漏 | 中 |
| 7 | 波形/表格上限从"兜底"改为"分页 + 环形缓冲" | −30~100MB | 中 |
| 8 | `runtime/web` 停止镜像：静态根直接指向 `web/`，`runtime/` 只留 `.pyc` | 磁盘 −92MB，消除"改了不生效"的一类问题 | 中，需验证 pyc 入口的静态根可被 patch |

> 第 6 条特别说明：现在把 V8 堆抬到 1GB，本质是"把 OOM 推后"，不是修复。拆分后单页 DOM 小一个量级，才有条件把上限降回来。

---

## 9. 迁移路线（每步可独立验收、可回退）

| 阶段 | 做什么 | 验收 | 预计 |
|---|---|---|---|
| **P0 冻结清点** | `attic/` 归位：16 个路由外的历史页、`.bak`、`_codex_*`、`_temp_*`、`app/` 旧桌面壳 | 构建产物与改造前一致 | 0.5 天 |
| **P1 内核收口** | 新增 `glcore/`，把 `serial_manager`/`device_hub`/`tcp_controller`/`lease` 包一层；旧代码改为调用内核（不删旧实现） | 现有页面全绿；端口互斥只有一个入口 | 2–3 天 |
| **P2 RPC 懒加载** | `rpc/dispatcher` 按前缀路由；`WebApi` 保留兼容壳；旧方法名加 alias | 启动 import 模块数从 34 → ≤8；启动时间记录 | 2 天 |
| **P3 前端拆壳** | 每产品一个 `index.html` + `pages` 子集；共享 `web/shared/` | 4 个壳都能独立打开，互不加载对方页面 | 3–5 天 |
| **P4 构建器** | `product.json` + 生成 spec + `build.ps1 -Product` | 4 个包构建成功，体积回填到本文档 | 2 天 |
| **P5 单光子接入** | 新建 `domains/range_sp`：1 个 backend + 1 份 profile + 2 个页面 | 不改 core、不改别人代码即可出新机型 | 3–5 天 |

P0–P2 不改变任何用户可见行为，可以先做；P3 之后才开始真正"分家"。

---

## 10. 单光子接入清单（用来验证架构是否真的解耦）

按本设计，新增一种测距方式只需要：

1. `domains/range_sp/backend.py` —— 实现 `RangingBackend`：`measure()` 发采集命令、拿回直方图、做峰检测、换算距离；
2. `domains/range_sp/profiles/sp_v1.json` —— 帧格式、命令表、量程、能力位；
3. `domains/range_sp/web/` —— 2 个页面：直方图 + 参数/标定；
4. `products/range-sp/product.json` —— 组合清单。

**不需要**动 `glcore`、不需要动其它 domain、不需要改 `debug_pro.html`。如果做不到这一点，说明 P1/P2 的契约还没切干净。

---

## 11. 风险与边界

- **pyc 入口是硬约束。** 真正逻辑在 `main_web.pyc`，无法直接重构。方案是"新写一个 ~150 行 `apps/<product>/entry.py`，逐步替换 pyc 里的启动逻辑"，在 P2 完成前两套入口并存。
- **99 个模块没有源码。** 这些只能"整包搬"，不能改：迁移时保持包名与相对路径不变（`core.*`、`web_api.*`），否则 pyc 内部的绝对导入会断。新建的 `glcore` 通过适配层包住它们，不要试图反编译重写。
- **方法名是外部契约。** 前端、脚本、外部调用都按字符串调 RPC，改名必须留 alias，至少保留一个版本周期。
- **同一台机器多产品并存**：现在靠 `GL_HTTP_PORT/GL_WS_PORT/GL_DATA_DIR` 区分实例（8766/8776）。拆分后每个产品固定自己的端口段，避免端口打架。
- **拆包不等于降内存**：如果只是把代码分目录、启动仍然全量 import，内存不会降。P2（懒加载）和 P3（前端拆壳）才是降内存的两刀。

---

## 12. 待确认

1. 四个产品里，**先拆哪个**？（建议 `ui-studio` 或 `range-tof`：前者依赖最少、最容易验证；后者收益最大）
2. 单光子机型现在有没有协议文档/命令表？没有的话 P5 只能先搭骨架。
3. 是否允许起一次当前平台实例做内存基线（会先确认没有正在运行的实例，避免误杀）。
