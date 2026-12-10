# unified-tool 项目总览 (供下次快速上手)

> 写作日期: 2026-05-12
> 适用范围: unified-tool 项目根目录
> 目的: 把现有架构 / 协议管理 / 滑台测试 / 测试报告 / 微影 i2 集成方案
> 一次性固化, 下次回到这个项目不再花时间反复摸索.

---

## 0. 一句话概括

unified-tool 是一台 **"测距生产线综合上位机"**:
- 通用浏览器前端 + Python 后端 (.pyc 为主, .py 做 hybrid 入口)
- 一套滑台测试基础设施 (运动控制 + 测距循环 + 误差统计 + 报告)
- 解耦"测的是哪种 DUT"和"怎么测" — 通过 **测距 Profile (provider)** 抽象
- 已就绪 6 个 GD303 家族机型, 后续要接入微影 i2 / 其他公司标品 / 竞品

---

## 1. 运行时入口与端口

| 服务 | 端口 | 说明 |
|---|---|---|
| HTTP API (REST) | `8766` | `http://localhost:8766/` 浏览器进入主页 |
| WebSocket 事件总线 | `8767` | `ws://localhost:8767` 推送 `ui_notify` / `slipway_event` 等 |
| 启动入口 | `main_web.py` | 真正逻辑在 .pyc + runtime_loader hybrid 加载 |
| 日志 | `run_stdout_live.log` / `run_stderr_live.log` | 项目根目录 |

启动后日志关键节点 (确认服务健康):
```
HTTP API服务器启动: http://localhost:8766
WebSocket服务器启动: ws://localhost:8767
设备已注册: slipway_01 (slipway)
设备已注册: rotary_01 (rotary)
设备已注册: lift_01 (lift)
DeviceHub 初始化完成
```

---

## 2. 目录布局

```
unified-tool/
├── main_web.py(c)            启动入口
├── runtime_loader.py         .py + .pyc hybrid 加载机制
├── runtime/                  打包后的 .pyc 主体 (与开发环境镜像)
├── _backup/                  历史备份
├── _recovered* /             反编译产物 (部分)
├── dist/                     PyInstaller 打包输出
│
├── web/                      纯静态前端
│   ├── index.html            主壳 (左侧导航 + 内容区 + 右上角 DeviceToolbar)
│   ├── pages/                业务子页 (slipway / protocol_manager / settings / test_data / ...)
│   ├── js/
│   │   ├── api.js            前端统一 API 入口 (DeviceConfig / settings / slipway / ...)
│   │   ├── pages/            对应 pages/*.html 的 JS 模块 (全局 ProtocolPage / SlipwayPage / ...)
│   │   ├── device_toolbar.js DeviceToolbar (右上角浮动协议/运动/流程工具栏)
│   │   ├── device_config_manager.js 全局机型切换
│   │   └── ...
│   └── lib/                  shoelace 等三方 UI
│
├── web_api/                  .pyc REST 路由
│   ├── base.py(c)            WebApi 总壳
│   ├── slipway_api.py(c)     滑台 REST
│   ├── device_manager_api*.py(c) 机型配置 REST
│   ├── ui_test_api.py(c)     UI 自动化测试
│   ├── event_inject_api.py(c) 事件注入 (键映射 / 触发器)
│   └── ...
│
├── core/                     业务核心
│   ├── device_hub.pyc        设备总线 (slipway / rotary / lift / measurer)
│   ├── protocol_manager.pyc  我司固件协议管理 (默认 34 命令, GD303 家族)
│   ├── serial_manager.pyc    串口管理 (打开 / 注册 on_data / 写)
│   ├── data_manager.pyc      SQLite 测试数据访问层
│   ├── device_tracker.pyc    设备追踪 (序列号 / 机型识别)
│   ├── simulation_manager.pyc 模拟器
│   └── measure_providers/    ★ 测距 provider 注册中心 (i2 接入点见 §6)
│       ├── l1_ascii.pyc         ASCII 命令式 (iLD:1 / iGET:4 等)
│       ├── custom_ascii.pyc     自定义 ASCII
│       ├── custom_fixed_frame.pyc 自定义定长二进制帧
│       └── modbus_rtu.pyc       Modbus RTU
│
├── modules/
│   └── device_control/       slipway/rotary/lift 设备实现
│
├── calibration/              校准引擎
│   └── engine/_runtime_protocol_engine.pyc
│
├── data/                     运行期/配置数据
│   ├── devices/              ★ "机型"配置库 (info.json + protocols/commands.json)
│   ├── device_tracker.db     设备追踪 SQLite
│   └── ...
└── runtime/data/
    └── test_records.db       ★ 测试记录 SQLite (sessions / data_points)
```

---

## 3. "机型" (Device Config) 体系

每个机型 = `data/devices/<id>/` 一个子目录, 通过 `API.deviceConfig.*` REST 管理.

### 现有机型 (全部 GD303 家族)

| id | name | model_pattern | 用途 |
|---|---|---|---|
| `gd303_mini` | GD303-MINI | `^(GD303-MINI\|gd303-mini\|...)$` | MINI 30m 段码 |
| `gd303_80m` | GD303-80M | `^GD303-80M$` | 80m 段码 |
| `gd303_pt` | gd303_pt | — | PT 变种 |
| `mini30` | MINI30 | `^(MINI30\|mini30\|mini-30\|GD303-MINI\|...)$` | mini30 别名 |
| `lg_150` | LG-150 | `^(LG-150\|lg-150)$` | LG-150 |
| `_templates/segment_lcd` | — | — | 新建机型模板 |

### 机型配置结构

```
gd303_mini/
├── info.json                 deviceId / name / lcdType / bufferSize / frameFormat
├── protocols/commands.json   id / name / model_pattern / frame_format / commands{...}
├── flow/                     测试流程定义
├── functions.json            内置函数 (LCD 控制等)
├── lcd/                      LCD 段码定义
├── tests/                    UI 测试用例
├── debug/                    调试配置
├── ui/                       UI 自定义
└── generated_code/           代码生成器输出
```

### `frame_format` (GD303 家族通用)

```json
{
  "header": "AA",
  "direction": { "send": "EE", "recv": "FE" },
  "footer": "BB FF",
  "checksum": "XOR"
}
```

发送帧: `AA EE CMD [params...] XOR BB FF`
接收帧: `AA FE CMD [data...] XOR BB FF`

> ⚠️ **微影 i2 / 公司其他标品 / 竞品** 协议帧通常**不**符合这个家族, 因此**不要新建 "weiying_i2" 机型**, 而是用 §6 的 measure_provider 路径.

---

## 4. 协议管理页 (`pages/protocol_manager.html`)

页面位置: 左侧导航 → 测距 → 协议管理.
5 个 tab:

| tab | 数据载体 | 作用 |
|---|---|---|
| 🛠 命令管理 | `data/devices/<id>/protocols/commands.json` | 编辑当前机型的我司固件命令 (F0/F1/...) |
| 📋 流程管理 | 同上 | 编辑测试流程 (`slipway_calibration` 等) |
| 🤖 UI 测试命令 | `data/.../tests/` | UI 自动化用例 (18 条内置) |
| ⚡ 快捷参数 | 同 commands.json | 滑台位置默认值 P1 / P2 / P3 mm |
| 🧪 **外部测距协议** *(原名 "竞品协议")* | 后端 `API.settings.competitorProto*` | ★ 接入第三方/标品测距设备的入口 |

### "外部测距协议" tab — i2 接入点

按钮:
- ➕ **新建 Profile** → 在协议库新增一项
- 🗑️ **删除**
- 🔄 **刷新**
- 💾 **保存** (编辑当前 Profile JSON)
- 📌 **绑定到当前工位测距** ← **关键操作**: `tool_profile.measure = <profile_id>`
- 📏 **测距一次** (验证 Profile 是否能拿到 mm)

Profile JSON 必须含 `kind`, 4 种枚举:
- `l1_ascii`
- `custom_ascii`
- `custom_fixed_frame`  ← 二进制定长帧, **微影 i2 std 帧适用**
- `modbus_rtu`

> ⚠️ **命名说明**: tab 标签内部 ID 仍是 `competitor` / API 字段仍是 `competitor_profile`, 仅修改了用户可见字串. 见 `docs/I2_INTEGRATION.md` 改名清单.

---

## 5. 滑台测试 (`pages/slipway.html`)

### 数据流

```
用户配置测试计划 (segments: 起止位置 + step + 反射率 + samples)
   │
   ▼
启动测试 → 滑台运动到第一个位置点
   │
   ▼
for each point in segments:
   │  滑台到位 (lift 升降到目标反射率 / rotary 切换反射率板, 视配置)
   ▼
   measure_once(serial_mgr, tool_profile.measure)
       │ 根据 profile.kind 分派:
       │   l1_ascii → l1_ascii_measure_once()
       │   custom_fixed_frame → custom_fixed_frame_measure_once()
       │   ...
       │
       ▼ 拿到 {ok, distance_mm, raw, error}
       │
       ▼ 滑台 worker 算误差 = measured - target
       │ 把单点结果包装成 raw_data (JSON), 写 SQLite data_points
       │ WS 推 slipway_event → 前端实时刷误差曲线
   │
   ▼
所有点测完 → 统计 stats (avg_error / max_error / std_dev / pass_rate)
            写 SQLite test_sessions
            前端报告页可查询
```

### 关键: 滑台测试**与 DUT 解耦**

滑台测试 worker 不知道也不关心你测的是 GreenLaser / i2 / 竞品.
它只调 `measure_once(profile)` 拿距离, 算误差, 存数据库.
**所以接入 i2 = 加一个 measure_provider, 滑台测试零改动.**

---

## 6. 测距 provider 体系 (★ i2 接入点)

### 已有 4 种 (位置: `core/measure_providers/`)

| kind | 文件 | 用途 | 帧形态 |
|---|---|---|---|
| `l1_ascii` | `l1_ascii.pyc` | 兼容某 L1 协议族 | ASCII (例 `iLD:1\r\n` → `iLD:OK,5023\r\n`) |
| `custom_ascii` | `custom_ascii.pyc` | 自定义 ASCII | ASCII, 通过 JSON 配置解析正则 |
| `custom_fixed_frame` | `custom_fixed_frame.pyc` | **定长二进制帧** | 任意 header + len + parser |
| `modbus_rtu` | `modbus_rtu.pyc` | Modbus RTU | 寄存器读取 |

### `custom_fixed_frame` schema (反编译确认)

```python
@dataclass
class FixedFrameConfig:
    poll_hex:    str        # 主动发送的 hex 串 (空格分隔), e.g. "55 AA 88 FF FF FF FF 84"
    timeout_ms:  int = 350
    send_cmd:    bool = True
    parser:      Optional[Dict[str, Any]]
        # parser 内字段:
        # sync:     str/hex      帧同步头, e.g. "55 AA 88"
        # len:      int          定长帧长 (字节)
        # distance: {offset, len, endian, signed?}
        # refl:     {offset, ...} (可选 反射率)
        # checksum: {algo, ...}   (算法名见 _check_checksum 反编译)

# 入口:
def custom_fixed_frame_measure_once(serial_manager, cfg: FixedFrameConfig) -> Dict:
    # 返回:
    # {
    #   "ok": True/False,
    #   "raw": hex_str,
    #   "distance_mm": int,
    #   "error": str
    # }
```

### 微影 i2 标准帧 (`0x55 0xAA 0x88`) → 直接套 custom_fixed_frame

```json
{
  "name": "微影i2-标准测距(快速)",
  "kind": "custom_fixed_frame",
  "baud": 115200,
  "poll_hex": "55 AA 88 FF FF FF FF 84",
  "timeout_ms": 200,
  "send_cmd": true,
  "parser": {
    "sync": "55 AA 88",
    "len": 8,
    "distance": {"offset": 5, "len": 2, "endian": "big"},
    "checksum": {"algo": "sum_byte_low", "offset": 7, "range": [0, 6]}
  }
}
```

> ⚠️ **待确认**: `checksum.algo` 是否真支持 `sum_byte_low`. 反编译只看到 `_crc16_modbus`, `_check_checksum`. 未确认前 i2 std 帧能不能直接用要在 UI "📏 测距一次" 试. 若不支持需要扩展 provider.

### 微影 i2 调试帧 (`0xAA 0xEE 0x20`) → 需要新 provider

- 发送 10B: `AA EE 20 [stage] 01 00 00 00 BB FF`
- 接收 ~2016B: 字段区 (cal_dist/uncal_dist/max_value/max_index/width/freq/...) + 1000 点 ADC 波形 (u16) + `BB FF`
- 现有 `custom_fixed_frame` provider 只返回 `distance_mm` 单值, **塞不下波形**
- 方案: 新增 `core/measure_providers/weiying_i2.py` (待实现, 详见 `docs/I2_INTEGRATION.md`)

---

## 7. 测试报告 (`pages/test_data.html` + `js/pages/test_data.js`)

### SQLite Schema (`runtime/data/test_records.db`)

```sql
-- 4 张表 (现有 27 个 session, 1413 个 data_point)

CREATE TABLE test_sessions (
    id TEXT PRIMARY KEY,
    device_id INTEGER,
    model_name TEXT,           -- 例 Green150M_DRX
    sw_version TEXT, hw_version TEXT, app_crc INTEGER,
    test_type TEXT,            -- 'plan' / 'manual' / ...
    test_name TEXT,            -- '精度测试 2026-03-21 16:28'
    operator TEXT,
    created_at TEXT, updated_at TEXT,
    status TEXT DEFAULT 'pending',
    params TEXT,               -- JSON: { segments: [...] }
    stats TEXT,                -- JSON: { total_points, avg_error, max_error, min_error, std_dev, pass_rate }
    remark TEXT,
    firmware_version TEXT, build_number TEXT, release_id TEXT,
    test_environment TEXT, station_id TEXT, batch_number TEXT,
    serial_number TEXT, device_alias TEXT,
    test_temperature REAL DEFAULT 25.0,
    test_reflectance INTEGER DEFAULT 0,
    tags TEXT DEFAULT ''
);

CREATE TABLE data_points (
    id TEXT PRIMARY KEY,
    session_id TEXT,           -- FK -> test_sessions.id
    timestamp TEXT,
    position REAL,             -- 滑台位置 mm
    reflectance INTEGER,       -- 反射率 %
    measured REAL,             -- 测距值 mm
    error REAL,                -- 误差 mm = measured - position
    raw_data TEXT              -- ★ JSON, 每点详情 (见下)
);

CREATE TABLE releases (...);          -- 版本发布 (空)
CREATE TABLE release_reports (...);   -- 报告关联 (空)
```

### `test_sessions.params.segments` JSON 实例

```json
{
  "segments": [
    { "reflectance": 90, "start_pos": 38000, "end_pos": 0,     "step": 1000, "samples": 1 },
    { "reflectance": 10, "start_pos": 0,     "end_pos": 38000, "step": 1000, "samples": 1 }
  ]
}
```

### `test_sessions.stats` JSON 实例

```json
{ "total_points": 78, "avg_error": 3.56, "max_error": 8.0,
  "min_error": 0.0, "std_dev": 0, "pass_rate": 1.0 }
```

### `data_points.raw_data` JSON 实例 (现有 GreenLaser)

```json
{
  "step": 78, "segment": 2, "segment_idx": 1,
  "reflectance": 10, "sample": 1, "samples": 1,
  "target": 38000.0, "actual": 37996.0, "error": -4.0,
  "time_ms": 1043, "fw_time_ms": 980,
  "amplitude": 600, "range_mm": 5.0,
  "quality": 1.0, "quality_x1000": 1000,
  "apd_voltage": 707,
  "good_shots": 1, "total_shots": 1, "retry_count": 0,
  "power_mode": 1, "status": "ok",
  "timestamp": "2026-03-21T16:28:03.599942"
}
```

### 报告页消费 raw_data 自动渲染的列

`test_data.js: _getPointDetailFields()` 把 raw_data 映射到表格列:

| 列 | raw_data 字段 |
|---|---|
| 目标位置 | `target` |
| 反射率 | `reflectance` |
| 测量值 | `actual` 或 `measured` |
| 误差 | `error` |
| 耗时 | `time_ms` |
| FW耗时 | `fw_time_ms` 或 `measure_time_ms` |
| 幅值 | `amplitude` |
| 极差 | `range_mm` |
| 质量 | `quality` 或 `quality_x1000` (后者 ‰ 表达) |
| APD | `apd_voltage` |
| Shots | `good_shots`/`total_shots` |
| 重试 | `retry_count` |
| 功率模式 | `power_mode` |
| 测量类型 | (自定义 chip) |

**点击列标题切换趋势图指标**: 误差 / 耗时 / FW耗时 / 幅值 / 极差 / 质量 / APD.

### 给 i2 接入的"机制利好"

i2 接入后, 把 i2 字段映射到现有 raw_data 名:

| i2 实测字段 | → raw_data 字段 | 自动出现位置 |
|---|---|---|
| `Cal_dist (mm)` | `actual` | 测量值列 + 误差列 |
| `max_value` | `amplitude` | 幅值列 + 趋势图 |
| `score / score×10` | `quality_x1000` | 质量列 + 趋势图 |
| `apd_voltage` | `apd_voltage` | APD 列 + 趋势图 |
| 一次测距耗时 | `fw_time_ms` | FW 耗时列 + 趋势图 |
| 分段次数 (实际 / 总) | `good_shots` / `total_shots` | Shots 列 |
| 阶段 (stage) / 模式 | `power_mode` 或 chip | 功率模式 / 测量类型 |

i2 专属字段 (新加, 报告页不展示也无害, 后续可扩展):
`cal_dist_mm` `uncal_dist_mm` `peak_index` `noise_max` `pulse_width` `freq_hz` `valid` `wave_b64`

**结论**: 现有报告页能展示 i2 测试结果. 新增功能 — 点击行/趋势点弹窗用现有 Chart.js 显示波形 (`wave_b64` 解析).

---

## 8. WebSocket 总线 (`ws_bus.pyc`)

```
客户端连接 → 收 {"type":"hello", "data":{"version":1}}
客户端发  → {"type":"subscribe", "topics":["ui_notify","slipway_event"]}
服务端发  → {"type":"<topic>", "data":{...}}
```

主要 topics:
- `ui_notify` — 通知/吐司
- `slipway_event` — 滑台运动 / 测距点完成 / 测试结束
- 其他 (设备状态变化等, 看具体注册)

---

## 9. 测距 Profile 与工位 (multi-station)

`tool_profile` 是 **工位级** 配置, 字段中:
- `measure` (或 `measure_profile_id`) — 当前工位测距用哪个 Profile
- 其他 (机型 / 流程 / 协议参数)

"📌 绑定到当前工位测距" 按钮 = `tool_profile.measure = <competitor_profile_id>`.

多工位场景下: 工位 A 可以绑 i2 profile, 工位 B 绑 GreenLaser default. 滑台测试启动时按当前活动工位读 `tool_profile.measure` 选 provider.

---

## 10. 命名约定 / 内部 ID 不可改

以下名字虽然界面字串改了, 但 **代码 / API / 数据库 ID 全部保留不动** (后端 .pyc 写死):

| 类型 | ID | 改名后界面文字 |
|---|---|---|
| Settings tab id | `competitor` | 外部测距协议 |
| Protocol Manager tab id | `competitor` | 外部测距协议 |
| HTML 元素 id | `tab-competitor`, `pm-tab-competitor`, `pm-comp-*`, `competitor-proto-select` | — |
| JS 字段 | `competitorProfiles`, `currentCompetitorId`, `currentCompetitorProto` | — |
| API | `API.settings.competitorProto*`, `compMeasureOnce`, `compApplyToStation` | — |
| 数据库字段 | (无, 都在 settings JSON 里) | — |

---

## 11. 微影 i2 集成路线 (摘要, 详见 `docs/I2_INTEGRATION.md`)

| 阶段 | 工作 | 工作量 | 改动面 |
|---|---|---|---|
| **A. 文档 + 改名** ✅ 本次 | 本文档 + 改名 7 处 | 30 min | 7 个前端文件可见字串 + 2 份 markdown |
| **B0. std 帧验证** | 用 `custom_fixed_frame` 配 i2 std profile, 在 "📏 测距一次" 试 | 5 min | 0 代码 (UI 操作) |
| **B1. checksum 兼容性确认** | 若 B0 失败, 反编译 `_check_checksum` 看支持算法; 不支持 sum_byte_low 则补 patch 或新 provider | 1-2 h | core/measure_providers/_check_checksum 或新文件 |
| **B2. weiying_i2 dbg provider** | 新 `core/measure_providers/weiying_i2.py`, 处理 `AA EE 20 → 2016B` 帧, 解析全字段 + 波形 | 2-3 h | 加 .py, 注册到调度 (若调度是 hardcoded switch 需 patch) |
| **B3. provider 返回值塞波形** | extra 字段透传到 data_points.raw_data | 1 h | 滑台 worker 处 (.pyc, 可能需 monkey-patch) |
| **C. 报告页扩展波形弹窗** | 点击行/趋势点 → Chart.js 显示 1000 点波形 | 1-2 h | 加 test_data.js 一处 |
| **D. 多场景模式切换** | "快速测距" 用 std 帧, "完整测距" 用 dbg 帧, profile 可切 | 1 h | 加一个 profile 字段 |

---

## 12. 常见操作速查

### 启动上位机
```powershell
# 在 unified-tool 项目根目录执行
# main_web.py 是 hybrid 加载器, 直接 python 即可
# 默认开 webview 桌面端; 设 GL_NO_WEBVIEW=1 改用系统浏览器
python main_web.py
# 或后台:
python main_web.py *> run_stdout_live.log 2> run_stderr_live.log &
```

### 探活 / 调 API
```powershell
Invoke-WebRequest "http://localhost:8766/" -UseBasicParsing
# 列机型
Invoke-WebRequest "http://localhost:8766/api/device_config/list" -UseBasicParsing
```

### 反编译 .pyc 看 schema
```powershell
python -c "
import marshal
with open(r'path\to\xxx.pyc', 'rb') as f: data = f.read()
code = marshal.loads(data[16:])
print(code.co_names)
for c in code.co_consts:
    if hasattr(c, 'co_name'):
        print(c.co_name, c.co_varnames[:c.co_argcount])
"
```

### 看测试数据库
```powershell
python -c "
import sqlite3
con = sqlite3.connect(r'runtime\data\test_records.db')
for r in con.execute('SELECT id, test_name, model_name FROM test_sessions ORDER BY created_at DESC LIMIT 5'): print(r)
"
```

---

## 13. 下次回来要重新摸清的点 (TODO)

1. **`custom_fixed_frame._check_checksum` 反编译** — 支持的算法清单 (CRC16/XOR/sum_byte/sum_byte_low/...)
2. **measure_providers 调度入口** — 反编译看是 importlib 动态扫描还是 hardcoded switch (决定加新 provider 是否需要 monkey-patch)
3. **滑台 worker 在 .pyc 里如何把 measure 结果包装成 raw_data** — 决定 i2 extra 字段透传需不需要前端处理还是后端 patch
4. **WebSocket 完整 topic 清单** — 当前只见 `ui_notify` / `slipway_event`, 完整列表要扫 `ws_bus.pyc`
5. **`tool_profile.measure` 字段全名 / 持久化位置** — 是工位 config 还是全局 settings, 影响多工位场景
6. **报告导出格式** — 是否有 PDF / Excel, 在哪里触发, 是否能含波形截图
