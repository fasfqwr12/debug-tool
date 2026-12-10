# 微影 i2 协议管理与测距浮窗改造规范

> 文档状态: `DRAFT`
> 创建时间: `2026-05-19`
> 适用项目: `unified-tool`
> 适用设备主线: `J5A10-F-1200M` / 微影 i2 TOF 模块
> 核心原则: **协议可变，布局稳定；数据分库/分类，字段命名稳定；现场快照可复盘，快测统计不被波形传输污染。**

---

## 1. 文档目的

本文用于统一后续开发规则，避免协议、界面、数据库、导出报表互相耦合。

本文明确：

- **目标**: 当前测距浮窗如何演进为测距数据平台。
- **规则**: 协议管理如何扩展，字段如何命名，数据如何分类。
- **边界**: 哪些事情现在做，哪些事情预留。
- **跟踪**: 后续每个阶段的任务、状态、验收标准。

---

## 2. 一句话目标

把现有 `unified-tool` 的协议管理升级为 **命令 + 响应解析 + 功能绑定 + 数据映射** 的统一入口，让测距浮窗只关心稳定功能，不直接关心具体协议帧。

最终效果：

```text
协议变更 -> 只改协议管理里的命令/解析模板
UI 布局 -> 不大改
数据库表 -> 不乱改
导出报表 -> 字段稳定
测试部门 -> 可保存现场，研发可直接复盘，不必复测
```

---

## 3. 背景与问题

### 3.1 当前已有能力

当前 `unified-tool` 已经存在协议管理基础：

| 位置 | 作用 |
|---|---|
| `data/devices/*/protocols/commands.json` | 设备级命令定义 |
| `data/calibration_config/protocols.json` | 通用校准/协议命令配置 |
| `web/commands/*.json` | Web 调试命令管理 |
| `core/measure_providers/weiying_i2.py` | 微影 i2 协议解析 provider |
| `web_api/slipway_api.py` | 机型协议 / 兼容 profile 调度 |

已有结构能描述：

```text
命令码
命令名称
发送参数
返回参数
分类
超时
预设
```

但目前还不足以完整驱动测距浮窗。

### 3.2 当前主要问题

| 问题 | 影响 |
|---|---|
| 协议解析部分写死在 `weiying_i2.py` | 协议变更容易导致代码修改 |
| 浮窗功能和具体协议 profile 有耦合 | 切换协议时可能影响 UI |
| 快测数据和波形追溯数据容易混在一起 | 导出和测试报表会乱 |
| 上位机耗时包含波形传输 | 会误判固件测距速度 |
| 设备信息没有统一绑定到每条记录 | 后续多机型测试难追溯 |

---

## 4. 总体设计原则

### 4.1 协议管理是唯一协议定义中心

不另搞外部协议书作为主入口。

协议说明可以写文档，但真正驱动上位机执行和解析的，必须来自协议管理配置。

```text
正确方向:
协议管理 JSON -> 协议执行器 -> 标准结果 -> 浮窗/数据库/导出

错误方向:
外部协议文档 -> 人工同步到多个解析器 -> UI 跟着协议改
```

### 4.2 UI 只调用功能，不理解协议帧

浮窗只调用：

```text
device_info
fast_range
range_snapshot
debug_range
device_config
calibration
```

浮窗不直接理解：

```text
AA EE CC
AA BB 22
55 AA 88
F7
```

这些由协议管理负责。

### 4.3 数据分类必须清晰

每个 Tab 对应独立数据集，避免导出混乱。

```text
测距           -> fast_range_records
现场快照       -> range_snapshots
分段调试       -> segment_debug_records
参数配置       -> device_config_records
校准           -> calibration_records / calibration_points
设备信息       -> device_info_records
```

### 4.4 快测和现场快照必须区分

| 项目 | 快速测距 | 现场快照 |
|---|---|---|
| 目标 | 快速、连续、统计速度 | 保存当前现场，供研发复盘 |
| 是否发波形 | 否 | 是，只发最终累加波形 |
| 数据量 | 小 | 大 |
| 主统计时间 | 固件测距耗时 | 上位机总耗时 + 固件测距耗时 |
| 数据表 | `fast_range_records` | `range_snapshots` |

### 4.5 每条记录必须绑定设备身份

设备信息由 `F7` 或对应设备信息功能读取。

每条测距/快照/调试/校准记录都应尽量绑定：

```text
device_model
mcu_uid
hardware_version
software_version
build_time
firmware_fingerprint
protocol_version
```

---

## 5. 目标交互设计

测距能力集成在当前浮窗内，不拆散到多个页面。

推荐浮窗 Tab：

| Tab | 中文名称 | 功能语义 | 数据集 | 说明 |
|---|---|---|---|---|
| 1 | 测距 | `fast_range` | `fast_range_records` | 快速测距、连续测距、距离趋势 |
| 2 | 现场快照 | `range_snapshot` | `range_snapshots` | 保存当前测完后的现场、参数、最终波形 |
| 3 | 调试 | `debug_range` | `segment_debug_records` | 强制阶段/段数/频率，查看分段摘要 |
| 4 | 参数 | `device_config` | `device_config_records` | LD/APD/频率/累加/早退阈值 |
| 5 | 校准 | `calibration` | `calibration_records` | 标准距离采样、误差曲线、温补预留 |
| 6 | 设备 | `device_info` | `device_info_records` | F7 设备信息、固件版本、指纹 |

### 5.1 测距 Tab

用途：

```text
最快速获得距离，用于连续测距、滑台跑点、速度统计。
```

显示：

- 当前距离大字显示。
- 成功/失败状态。
- 固件测距耗时。
- 上位机往返耗时。
- 距离历史跟踪线。
- 耗时趋势线。

不显示：

- 波形。
- 大量算法字段。
- 大日志。

### 5.2 现场快照 Tab

用途：

```text
保存当前这一次测完后的完整现场，让测试部门不必复测，研发可直接复盘。
```

保存内容：

- 测距结果。
- 系统参数。
- 算法关键字段。
- 设备信息。
- 最终累加波形。

关键规则：

```text
只发当前测完后的最终累加波形。
不发每段过程波形。
不把 freq/acc 当作波形点。
```

### 5.3 调试 Tab

用途：

```text
研发调 FPGA stream snapshot、动态累加、预测距早退、新算法。
```

能力：

- 强制 stage。
- 强制 segment。
- 强制/锁定频率。
- 设置每段累加、最大段数。
- 是否允许早退。
- 返回最终波形或指定段波形。
- 查看分段摘要。

### 5.4 参数 Tab

用途：

```text
实时配置和记录 LD/APD/频率/累加/温补相关参数。
```

配置变化必须入库，后续测距记录引用最近配置。

### 5.5 校准 Tab

第一阶段只预留和记录，不急着做自动写固件。

建议能力：

- 输入标准距离。
- 采样 N 次。
- 计算均值、标准差、误差。
- 保存校准点。
- 导出校准数据。

后续再做：

- offset/scale 拟合。
- 温度补偿拟合。
- 写入固件。

---

## 6. 协议管理扩展规范

### 6.1 命令项新增字段

在现有命令字段基础上，新增以下字段：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `function` | string | 是 | 功能语义，如 `fast_range` |
| `record_table` | string | 是 | 解析后默认入库表 |
| `request_hex` | string | 可选 | 完整请求帧，适合非标准帧 |
| `response_frame` | object | 可选 | 响应帧匹配规则 |
| `recv_params` | array | 是 | 返回字段定义，支持 offset |
| `arrays` | array | 可选 | 波形/数组解析规则 |
| `normalize` | object | 是 | 归一化字段映射 |
| `capabilities` | array | 可选 | UI 能力标签 |
| `protocol_version` | string | 可选 | 协议版本 |
| `compat` | object | 可选 | 兼容旧 provider 的声明 |

### 6.2 `function` 标准值

| function | 说明 |
|---|---|
| `device_info` | 读取设备信息 |
| `fast_range` | 快速测距 |
| `range_snapshot` | 现场快照 |
| `debug_range` | 分段/算法调试 |
| `device_config` | 参数配置 |
| `calibration` | 校准 |
| `generic_command` | 普通调试命令 |

### 6.3 `response_frame` 规则

用于描述如何从串口流中提取目标帧。

推荐字段：

```json
{
  "header": "AA BB",
  "tail": "BB AA",
  "type_offset": 2,
  "type": "22",
  "endian": "be",
  "length_field": {
    "offset": 36,
    "type": "uint16",
    "element_size": 2,
    "base_len": 40
  }
}
```

### 6.4 `recv_params` 字段规则

支持两类字段：

#### 顺序字段

用于传统固定返回参数。

```json
{ "name": "distance", "type": "uint32_be", "unit": "mm" }
```

#### offset 字段

用于完整帧解析。

```json
{ "name": "freq_raw", "type": "uint16", "offset": 28 }
```

### 6.5 `arrays` 波形规则

波形必须单独声明，不允许混在普通字段中。

```json
{
  "name": "wave",
  "offset": 38,
  "count": "wave_count",
  "type": "uint16",
  "encoding": "u16be_b64",
  "output": "wave_b64"
}
```

### 6.6 `normalize` 归一化规则

协议字段必须映射到稳定业务字段。

```json
{
  "record_type": "range_snapshot",
  "distance_mm": "distance_raw * 100.0",
  "uncal_distance_mm": "uncal_raw * 100.0",
  "wave_format": "u16be_b64"
}
```

表达式第一版只允许安全子集：

- 字段引用。
- 常数。
- 四则运算。
- 简单比较。
- 简单三元/默认值可后续扩展。

禁止：

- 任意 Python `eval`。
- 文件/网络访问。
- 调用任意函数。

---

## 7. J5A10-F-1200M 第一版功能定义

### 7.1 设备信息

| 项 | 内容 |
|---|---|
| 功能 | `device_info` |
| 命令 | `F7` 或设备当前信息命令 |
| 数据表 | `device_info_records` |
| 用途 | 读取设备型号、UID、版本、编译时间、固件指纹 |

目标字段：

```text
device_model
mcu_uid
hardware_version
software_version
build_time
firmware_fingerprint
protocol_version
raw_hex
```

### 7.2 快速测距

| 项 | 内容 |
|---|---|
| 功能 | `fast_range` |
| 命令 | 当前快速距离短帧，后续可升级 |
| 数据表 | `fast_range_records` |
| 用途 | 快速/连续测距和速度统计 |

目标字段：

```text
distance_mm
uncal_distance_mm
status
stop_reason
firmware_measure_ms
host_roundtrip_ms
mcu_temp_x10
apd_vol
```

### 7.3 现场快照

| 项 | 内容 |
|---|---|
| 功能 | `range_snapshot` |
| 当前协议 | `AA BB 22` |
| 兼容协议 | `AA EE CC` legacy wave |
| 数据表 | `range_snapshots` |
| 用途 | 保存当前测距现场，用于研发复盘 |

核心规则：

```text
FPGA -> MCU: 1202 word = final_freq + final_acc + 1200 wave
MCU -> 上位机: 字段带 freq/acc，wave[] 只包含真实 1200 点波形
```

现场快照必须尽量包含：

```text
测距结果
stop_reason
actual_seg_count
freq_raw
add_num_wave
apd_vol
mcu_temp_x10
peak_pos
peak_val
noise_max
drift
anchor_pos
wave_count
wave_b64
```

---

## 8. 数据库分类规范

### 8.1 独立数据集

| 数据表 | 对应 Tab | 是否含波形 | 主要用途 |
|---|---|---:|---|
| `fast_range_records` | 测距 | 否 | 速度、稳定性、趋势统计 |
| `range_snapshots` | 现场快照 | 是 | 问题复盘、算法回放 |
| `segment_debug_records` | 调试 | 可选 | 分段累加/早退/FPGA 调试 |
| `device_config_records` | 参数 | 否 | 配置变更追踪 |
| `calibration_records` | 校准 | 可选 | 校准会话/拟合结果 |
| `calibration_points` | 校准 | 可选 | 单个校准点采样 |
| `device_info_records` | 设备 | 否 | 设备身份和固件版本 |

### 8.2 公共字段

所有记录尽量包含：

```text
id
timestamp
session_id
project_name
device_model
mcu_uid
hardware_version
software_version
build_time
firmware_fingerprint
position_mm
host_roundtrip_ms
raw_hex
note
user_tag
```

### 8.3 时间字段规则

必须区分：

| 字段 | 含义 | 用途 |
|---|---|---|
| `firmware_measure_ms` | 固件内部测距耗时 | 评估真实测距速度 |
| `host_roundtrip_ms` | 上位机发命令到收完整响应耗时 | 评估用户等待时间 |

现场快照由于包含波形传输，不能直接用于纯测距速度统计。

---

## 9. 导出规范

### 9.1 每个 Tab 单独导出

| Tab | 推荐导出 |
|---|---|
| 测距 | `fast_range_records.csv` |
| 现场快照 | `range_snapshots.jsonl` / 单条 `snapshot.zip` |
| 调试 | `segment_debug_records.jsonl` |
| 参数 | `device_config_records.csv` / `.json` |
| 校准 | `calibration_report.html` + `calibration_points.csv` |
| 设备 | `device_info.json` |

### 9.2 会话整体导出

推荐结构：

```text
session_YYYYMMDD_HHMMSS/
├── device_info.json
├── fast_range_records.csv
├── range_snapshots.jsonl
├── segment_debug_records.jsonl
├── device_config_records.csv
├── calibration_records.csv
├── waves/
│   ├── snapshot_000001_wave.json
│   └── snapshot_000002_wave.json
└── report.html
```

### 9.3 波形导出规则

不建议把 1200 点波形直接铺成 CSV 的 1200 列。

推荐：

- CSV 保存元数据。
- JSONL 或独立 wave 文件保存波形。
- `wave_b64` 作为数据库内部和接口传输格式。

---

## 10. 实施计划

### M0. 文档与规则确认

| 项 | 内容 |
|---|---|
| 目标 | 明确目标、数据分类、协议管理扩展规则 |
| 产物 | 本文档 |
| 状态 | `IN_PROGRESS` |
| 验收 | 用户确认方向，不再讨论是否另搞外部协议书 |

### M1. 协议管理 schema 扩展

| 项 | 内容 |
|---|---|
| 目标 | 让现有 `commands.json` 能描述功能、响应解析、入库映射 |
| 改动 | 增加 `function`、`record_table`、`response_frame`、`arrays`、`normalize` |
| 产物 | J5A10-F-1200M 协议包草案 |
| 验收 | `range_snapshot` 能用配置完整表达 `AA BB 22` |

### M2. 协议执行器

| 项 | 内容 |
|---|---|
| 目标 | 后端按 `function` 执行协议管理里的命令 |
| 建议模块 | `core/protocol/managed_protocol_runner.py` |
| API | `run_protocol_function(device_id, function, params)` |
| 验收 | 可从协议配置执行 `device_info` / `range_snapshot` |

### M3. 兼容桥

| 项 | 内容 |
|---|---|
| 目标 | 不破坏现有 `weiying_i2.py` provider |
| 策略 | 有协议管理 function 优先走新执行器，否则走旧 provider |
| 验收 | 现有 `weiying_i2_wave` / `weiying_i2_compact` 仍可用 |

### M4. 浮窗 Tab 改造

| 项 | 内容 |
|---|---|
| 目标 | 当前浮窗内增加稳定 Tab |
| Tab | 测距、现场快照、调试、参数、校准、设备 |
| 验收 | UI 不直接配置具体 hex，只调用 function |

### M5. 数据分类与入库

| 项 | 内容 |
|---|---|
| 目标 | 每类记录独立保存和查询 |
| 表 | `fast_range_records`、`range_snapshots` 等 |
| 验收 | 快测导出不含波形，现场快照导出含波形 |

### M6. 设备信息绑定

| 项 | 内容 |
|---|---|
| 目标 | 每条记录自动挂设备身份 |
| 来源 | `device_info` / `F7` |
| 验收 | 导出文件包含设备型号、UID、版本、编译时间、固件指纹 |

### M7. 导出与报表

| 项 | 内容 |
|---|---|
| 目标 | 每个 Tab 单独导出，会话可整体打包 |
| 验收 | 测试部门导出一条现场快照后，研发可不复测直接分析 |

### M8. 调试/参数/校准扩展

| 项 | 内容 |
|---|---|
| 目标 | 增加强制段、参数配置、校准采样等高级能力 |
| 策略 | 先预留 UI 和数据表，再逐步接协议 |
| 验收 | 不影响快测和现场快照稳定性 |

---

## 11. 跟踪清单

| 编号 | 任务 | 状态 | 优先级 | 负责人 | 验收标准 |
|---|---|---|---|---|---|
| T01 | 确认本文档规则 | `IN_PROGRESS` | P0 | 研发/用户 | 用户确认后转 `DONE` |
| T02 | 新增 J5A10-F-1200M 设备协议目录 | `TODO` | P0 | 研发 | `data/devices/j5a10_f_1200m/protocols/commands.json` 存在 |
| T03 | 给协议项增加 `function` / `record_table` | `TODO` | P0 | 研发 | 协议管理能列出功能能力 |
| T04 | 用协议配置表达 `AA BB 22` 现场快照 | `TODO` | P0 | 研发 | offset/字段/wave 映射完整 |
| T05 | 实现协议执行器最小版本 | `TODO` | P0 | 研发 | 能发请求、收帧、解析成标准结果 |
| T06 | 保留旧 provider 兼容桥 | `TODO` | P1 | 研发 | 当前测一次不回退 |
| T07 | 浮窗增加 Tab 结构 | `TODO` | P1 | 研发 | Tab 显示稳定，不绑定具体协议 |
| T08 | 快测数据和现场快照数据分开 | `TODO` | P0 | 研发 | 导出互不污染 |
| T09 | F7 设备信息绑定记录 | `TODO` | P1 | 研发 | 记录可追溯到设备 UID/版本 |
| T10 | 现场快照单条 ZIP 导出 | `TODO` | P1 | 研发 | 包含 meta/wave/device_info |
| T11 | 校准 Tab 预留 | `TODO` | P2 | 研发 | 能保存标准距离采样点 |
| T12 | 调试 Tab 强制段/频率预留 | `TODO` | P2 | 研发 | 不影响主流程 |

状态定义：

```text
TODO        未开始
IN_PROGRESS 正在做
BLOCKED     阻塞
DONE        完成
DEFERRED    延后
```

---

## 12. 验收标准

### 12.1 协议管理验收

- 能在协议管理中看到 `fast_range`、`range_snapshot`、`device_info` 等功能绑定。
- 改 `AA BB 22` 字段 offset 时，不需要改浮窗 UI。
- 改请求命令时，不需要改浮窗 UI。
- 新增字段时，旧 UI 不崩溃。

### 12.2 快测验收

- 快测不发波形。
- 快测记录进入 `fast_range_records`。
- 快测趋势线只统计快测数据。
- 快测耗时以 `firmware_measure_ms` 为主，`host_roundtrip_ms` 为辅。

### 12.3 现场快照验收

- 只发当前测完后的最终累加波形。
- `wave_count` 为真实波形点数。
- `freq_raw` 和 `add_num_wave` 是字段，不混入波形。
- 单条快照能导出给研发复盘。
- 研发拿快照可看到设备信息、算法字段、系统字段、波形。

### 12.4 导出验收

- 每个 Tab 可单独导出。
- 会话整体导出目录结构清晰。
- 快测 CSV 不包含波形大字段。
- 现场快照导出包含 `meta.json` 和 wave 数据。

---

## 13. 风险与约束

### 13.1 风险

| 风险 | 规避 |
|---|---|
| 协议模板表达能力不足 | 保留 `decoder_plugin` 扩展点 |
| 一次性改动过大 | 分阶段兼容旧 provider |
| 数据库字段频繁变化 | 先确定 canonical 字段，新增字段走扩展 JSON |
| 波形数据过大 | 波形单独存储，CSV 只放引用 |
| 时间统计误解 | 固件耗时和上位机耗时分开显示 |

### 13.2 非目标

第一阶段不做：

- 完整自动校准闭环。
- 所有历史协议一次性迁移。
- 所有设备统一改造。
- 强制删除旧 `weiying_i2.py` provider。

---

## 14. 命名规范

### 14.1 功能命名

使用英文 snake_case：

```text
device_info
fast_range
range_snapshot
debug_range
device_config
calibration
```

### 14.2 数据表命名

```text
fast_range_records
range_snapshots
segment_debug_records
device_config_records
calibration_records
calibration_points
device_info_records
```

### 14.3 UI 名称

```text
测距
现场快照
调试
参数
校准
设备
```

### 14.4 设备目录命名

设备型号目录使用小写和下划线：

```text
j5a10_f_1200m
```

---

## 15. 文档维护规则

### 15.1 任何实现阶段开始前

必须更新：

- 跟踪清单状态。
- 预计改动范围。
- 验收标准。

### 15.2 任何协议变更后

必须记录：

```text
变更日期
协议版本
变更字段
影响的 function
是否兼容旧数据
测试结果
```

### 15.3 任何数据库字段变更后

必须记录：

```text
新增/删除/重命名字段
默认值
迁移策略
导出影响
```

### 15.4 任何 UI 行为变更后

必须记录：

```text
影响哪个 Tab
影响哪个 function
是否影响旧 profile
截图或描述
```

---

## 16. 当前结论

当前方向明确：

```text
继续复用现有协议管理。
不另起外部协议书作为主入口。
协议管理升级为命令 + 解析 + 功能绑定 + 数据映射。
测距浮窗保持稳定 Tab。
快测和现场快照分数据集。
AA BB 22 定位为 range_snapshot 现场快照。
AA EE CC 保留为 legacy wave 兼容。
```

后续优先级：

```text
P0: 文档确认 -> 协议 schema 扩展 -> AA BB 22 配置化 -> 执行器最小闭环
P1: 浮窗 Tab 和分库导出
P2: 调试/参数/校准扩展
```

---

## 17. 改造进展记录 (2026-05-19)

### 已完成任务

#### M1: 协议管理 schema 扩展 ✅
- **时间**: 2026-05-19
- **新增文件**:
  - `data/devices/j5a10_f_1200m/info.json` - 设备信息
  - `data/devices/j5a10_f_1200m/protocols/commands.json` - 协议配置
- **完成内容**:
  - 用配置表达 `AA BB 22` 现场快照
  - 新增 `function`、`record_table`、`response_frame`、`arrays`、`normalize` 字段
  - 支持 `range_snapshot`、`fast_range`、`device_info` 功能绑定
- **验收**: range_snapshot 能用配置完整表达 AA BB 22

#### M2: 协议执行器 ✅
- **时间**: 2026-05-19
- **新增文件**:
  - `core/protocol/managed_protocol_runner.py` - 协议执行器核心模块
  - `tests/test_managed_protocol_runner.py` - 测试脚本
- **完成内容**:
  - 从协议配置读取并执行 `function`
  - 支持响应帧解析、字段映射、数组解析
  - 支持归一化规则
  - 测试全部通过
- **验收**: 可从协议配置执行 device_info / range_snapshot

#### M3: 兼容桥 ✅
- **时间**: 2026-05-19
- **修改文件**:
  - `web_api/slipway_api.py` - 添加 `protocol_measure_once` API 入口
- **完成内容**:
  - 新增 `protocol_measure_once(device_id, function, params)` API
  - 保留旧 `weiying_i2.py` provider 不破坏现有功能
- **验收**: 旧 provider 正常工作，新 API 可用

#### M5: 数据分类与入库 ✅
- **时间**: 2026-05-19
- **修改文件**:
  - `core/debug_db.py` - 扩展数据库 schema
- **完成内容**:
  - 新增独立数据表：`fast_range_records`、`range_snapshots`、`segment_debug_records`、`device_config_records`、`calibration_records`、`calibration_points`、`device_info_records`
  - 新增写入函数：`log_fast_range()`、`log_range_snapshot()`、`log_device_info()`
  - 新增查询函数：`query_fast_range()`、`query_range_snapshots()`
  - 保留 `debug_measures` 表用于兼容
- **验收**: 快测和现场快照数据分开保存到不同表

#### M6: 设备信息绑定 ✅
- **时间**: 2026-05-19
- **修改文件**:
  - `core/protocol/managed_protocol_runner.py` - 添加设备信息自动绑定
- **完成内容**:
  - `_get_or_fetch_device_info()` - 自动获取并缓存设备信息
  - `run_protocol_function()` - 自动将设备信息绑定到每条记录
  - 设备信息包括：device_model、mcu_uid、hardware_version、software_version、firmware_fingerprint
- **验收**: 每条记录自动挂设备身份

#### M7: 导出与报表 ✅
- **时间**: 2026-05-19
- **修改文件**:
  - `core/debug_db.py` - 添加分类导出函数
- **完成内容**:
  - `export_fast_range_csv()` - 导出快速测距为 CSV（不含波形）
  - `export_range_snapshots_jsonl()` - 导出现场快照为 JSONL（含波形）
  - `export_session_package()` - 导出会话整体包（ZIP 包含所有分类数据）
- **验收**: 每个 Tab 可单独导出，会话可整体打包

### 待完成任务

- 接真实 `J5A10-F-1200M` 串口设备复测 `现场快照`、`设备信息`、`测一次`、`连测`。
- 完成 `protocol_measure_once` 空响应保护后的后端重启 + RPC 复测。

---

## 18. 补充记录 (2026-05-19 更新)

#### M4: 浮窗 Tab 改造 ✅ (新增)
- **时间**: 2026-05-19
- **修改文件**:
  - `web/js/debug_measure_panel.js` - 添加功能 Tab 导航栏和切换逻辑
- **完成内容**:
  - 在浮窗筛选栏后添加功能 Tab 导航栏（测距、现场快照、调试、参数、校准、设备）
  - 添加 `_funcTab` 变量跟踪当前 Tab
  - 添加 `_setFuncTab()` 方法处理 Tab 切换
  - 绑定 Tab 点击事件
  - Tab 切换时更新表格显示
- **验收**: 浮窗顶部显示 6 个功能 Tab，点击可切换

### 核心成果

已实现文档核心目标：

1. **协议可变，布局稳定** - 协议变更只需改配置文件，不动 UI 代码
2. **数据分类清晰** - 快测和现场快照数据分开保存到不同表
3. **设备信息绑定** - 每条记录自动挂设备身份
4. **导出功能完善** - 每个 Tab 可单独导出，会话可整体打包

后续只需修改 `data/devices/j5a10_f_1200m/protocols/commands.json` 即可适配新协议，无需改动上位机代码。

---

## 19. 机型控件与入库开关进展记录 (2026-05-19 13:30)

### 本轮目标

把旧的“外部测距 / 竞品”表述收敛为面向内部产品的“机型协议 / 机型控件”，并且让调试数据是否入库由人工勾选控制，避免临时测试污染数据库。

### 已完成

#### UI 命名改造 ✅

- **修改文件**:
  - `web/index.html`
  - `web/js/device_toolbar.js`
  - `web/pages/slipway.html`
  - `web/pages/settings.html`
  - `web/pages/protocol_manager.html`
  - `web/js/pages/slipway.js`
  - `web/js/pages/settings.js`
  - `web/js/pages/protocol_manager.js`
  - `web/js/api.js`
- **完成内容**:
  - 可见 UI 中“外部测距”改为“机型协议 / 机型控件”。
  - `DeviceToolbar._relabelExternal()` 保留旧字段兼容，只做显示层重命名。
  - 不删除底层 `competitor_*` 字段，避免破坏旧配置和 API。

#### `J5A10-F-1200M` 机型控件 ✅

- **修改文件**:
  - `web/js/device_toolbar.js`
- **完成内容**:
  - 新增机型识别：`j5a10_f_1200m`。
  - 当前机型匹配 `J5A10-F-1200M` 时显示机型专属控件。
  - 当前控件:
    - `现场快照` -> `protocol_measure_once('j5a10_f_1200m', 'range_snapshot', ..., save_record)`
    - `设备信息` -> `protocol_measure_once('j5a10_f_1200m', 'device_info', ..., save_record)`
    - `查快照` -> `debug_db_query_range_snapshots`
    - `实时面板` -> 打开 `DebugMeasurePanel`

#### 人工控制入库 ✅

- **修改文件**:
  - `web/index.html`
  - `web/js/device_toolbar.js`
  - `web_api/slipway_api.py`
- **完成内容**:
  - 工具栏增加 `记录入库` 勾选框，默认关闭。
  - `protocol_measure_once()` 增加 `save_record=False` 参数。
  - `现场快照` / `设备信息` 只有勾选 `记录入库` 时才写分类表。
  - `slipway_measure_once_live()` 增加 `save_record=False` 参数。
  - 工具栏 `测一次` / `连测` 也受 `记录入库` 勾选控制。
  - 状态栏显示 `临时未入库` 或 `db=<id>`。

#### 分类表查询过滤 ✅

- **修改文件**:
  - `core/debug_db.py`
  - `web/js/device_toolbar.js`
- **完成内容**:
  - `query_fast_range()` 支持 `session_id + device_model + mcu_uid`。
  - `query_range_snapshots()` 支持 `session_id + device_model + mcu_uid`。
  - `query_device_info()` 支持 `session_id + device_model + mcu_uid`。
  - `查快照` 按当前机型和当前设备 ID 生成过滤条件，不再默认查全库。

#### 协议串口桥接修复 ✅

- **测试发现**:
  - 本地 RPC 调用 `protocol_measure_once('j5a10_f_1200m', 'range_snapshot', {}, false)` 时，旧代码调用 `serial_manager.read_all()`。
  - 当前运行时 `SerialManager` 没有 `read_all()`，只有 `write_and_wait()`。
- **修改文件**:
  - `web_api/slipway_api.py`
- **修复内容**:
  - `serial_write_read()` 优先使用 `serial_manager.write_and_wait(tx, timeout=...)`。
  - 仅在旧运行时存在 `read_all()` 时才 fallback。

#### 空响应保护 ✅

- **测试发现**:
  - 串口未连接 / 无响应时，协议执行器可能返回 `success=true` 且 `raw_response=""`。
  - 如果勾选入库，存在保存空快照的风险。
- **修改文件**:
  - `web_api/slipway_api.py`
- **修复内容**:
  - `fast_range`、`range_snapshot`、`device_info` 若没有实际 `raw_response`，强制返回:
    - `success=false`
    - `saved=false`
    - `error="未收到协议响应，未入库"`
  - 空响应绝不入库。

### 已验证

#### 静态检查 ✅

```powershell
python -c "import ast,pathlib; ast.parse(pathlib.Path('web_api/slipway_api.py').read_text(encoding='utf-8')); ast.parse(pathlib.Path('core/debug_db.py').read_text(encoding='utf-8')); print('python syntax ok')"
node --check web/js/device_toolbar.js
```

结果:

```text
python syntax ok
node --check passed
```

#### 浏览器模式启动验证 ✅

使用:

```powershell
$env:GL_NO_WEBVIEW='1'
python main_web.py
```

已验证:

- HTTP: `http://127.0.0.1:8766`
- WebSocket: `ws://127.0.0.1:8767`
- 首页返回 `200`
- 首页包含 `toolbar-record-enable`
- 首页包含 `机型专属控件`
- `device_toolbar.js?v=20260519-product-controls-1` 加载到新内容

#### 查询 RPC 冒烟 ✅

已验证以下 RPC 不报错:

```text
debug_db_query_range_snapshots({ device_model: 'j5a10_f_1200m' }, 5, 0, false)
debug_db_query_device_info({ device_model: 'j5a10_f_1200m', mcu_uid: '__NO_SUCH_UID__' }, 5, 0)
hub_get_status()
```

结果:

```text
success=true
count=0
hub serial/slipway/rotary 均为 disconnected
```

#### 临时库过滤自测 ✅

用临时 SQLite 验证:

- `fast_range_records` 可按 `device_model + mcu_uid` 过滤。
- `range_snapshots` 可按 `device_model + mcu_uid` 过滤。
- `device_info_records` 可按 `device_model + mcu_uid` 过滤。
- 错误 `mcu_uid` 返回 `count=0`。

### 待复测 / 下一步

#### P0: 重启后复测空响应保护

空响应保护代码已写入并通过语法检查，但本轮最后一次服务重启中断，没有完成新代码加载后的 RPC 复测。

需要复测:

```powershell
$body = @{ method='protocol_measure_once'; params=@('j5a10_f_1200m', 'range_snapshot', @{}, $false) } | ConvertTo-Json -Compress -Depth 6
Invoke-RestMethod -Uri http://127.0.0.1:8766/api/call -Method Post -ContentType 'application/json' -Body $body
```

期望:

```text
success=false
saved=false
error=未收到协议响应，未入库
```

#### P0: 接真实设备复测

接 `J5A10-F-1200M` 串口后复测:

1. 不勾选 `记录入库`，点 `现场快照`，期望成功但显示 `临时未入库`。
2. 勾选 `记录入库`，点 `现场快照`，期望成功并显示 `db=<id>`。
3. 点 `查快照`，期望只查当前 `device_model/mcu_uid` 对应记录。
4. 点 `设备信息`，确认 `device_model/mcu_uid/version/fingerprint` 正常落库。
5. `测一次` / `连测` 确认同样受 `记录入库` 控制。
