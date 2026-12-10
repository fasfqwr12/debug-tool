# i2 调试数据库 + 项目化记录 + 异常筛选导出 — 交付清单

> 状态: **DELIVERED 2026-05-12**
> 关联设计: `docs/I2_DEBUG_DB.md`
> 入口: 调试测距实时浮窗 (右上工具栏 🧪 按钮)

---

## 你拿到了什么

```
┌── 浮窗顶部 (跟原来一样, 多 3 个按钮) ──────────────────────┐
│ 🧪 调试测距实时   [统计]   🔍筛选 📜历史 📥导出 🔒跟峰 🗑 ×│
└────────────────────────────────────────────────────────┘
┌── 项目/会话条 (新) ────────────────────────────────────┐
│ 📁 项目 [输入 ▼]  ▶开始  ⏹结束  📂会话列表  状态  统计  │
└────────────────────────────────────────────────────────┘
┌── 筛选条 (默认收起, 🔍 切换) ──────────────────────────┐
│ 范围 异常 距离 幅值 ID 关键字  [应用][重置]  已用条件   │
└────────────────────────────────────────────────────────┘
┌── 表格 (跟原来一样, 多 异常 / 备注 / 📝 三列, 行染色) ─┐
│ # 时间 状态 异常 距离 ... 备注 📝                      │
└────────────────────────────────────────────────────────┘
┌── ADC 波形 (原样不动) ─────────────────────────────────┐
└────────────────────────────────────────────────────────┘
```

## 主要功能

### 1. 手动勾选落库 (2026-05-19 更新)
- 右上角 `机型控件` 增加 `记录入库` 勾选框，默认关闭。
- 未勾选时，`现场快照`、`设备信息`、`测一次`、`连测` 只做临时测试，结果显示 `临时未入库`。
- 勾选后，成功记录才写入 `data/i2_debug.db` 对应分类表，并在状态栏显示 `db=<id>`。
- `protocol_measure_once(..., save_record=False)` 默认不入库。
- `slipway_measure_once_live(..., save_record=False)` 默认不入库。
- 空响应 / 串口无响应强制 `saved=false`，避免保存空快照。
- 旧的 `debug_measures` 兼容链路保留，但机型控件主流程以人工勾选为准。

### 2. 项目化分组
- 顶部输入项目名 + ▶ 开始 → 后续测距全归这个会话
- 历史项目自动出现在 datalist (输入框下拉建议)
- ⏹ 结束 关闭当前会话
- 📂 会话列表 看历史所有会话, 点 "查看" 切换到该会话的历史

### 3. 自动异常分类
- 上位机本地启发式 (源码: `core/debug_db.py:_classify_anomaly`):
  - `saturate` baseline > 3500
  - `no_target` cal=0 且 amp<30
  - `drift` cal=0 且 stage>=3
  - `weak` cal>0 且 amp<50
  - `normal` cal>0
  - `fail` success=false
- 表格按 anomaly_code **行染色** (饱和=红, 漂移=橙, 弱=黄, 无目标=灰, 正常=透明)
- 后续固件支持 `reject_code` 后会优先用真实分类 (设计文档第 5 节)

### 4. 筛选 (实时 + 历史都生效)
- 范围: 全部 / 今天 / 近 1h / 近 10min
- 异常: 多选 (ok / normal / weak / drift / saturate / ...)
- 距离 / 幅值 / ID 区间
- 备注关键字搜索

### 5. 历史模式
- 📜 历史 切换实时 ↔ 历史
- 历史模式下从 DB 拉, 不接收 ws ingest
- 默认 500 条/页, 不够时下方有 "加载更多 (还有 N 条)" 按钮
- 点行异步拉波形 (节省带宽)

### 6. 导出
- 📥 导出 弹 modal:
  - 显示当前筛选匹配多少条
  - 选格式: CSV / JSONL (含波形, 仿真用) / ZIP
  - 自定义文件名 (默认: `i2_debug_<项目>_<时间戳>.<格式>`)
- 落到 `data/exports/i2_debug/`

### 7. 备注 / Tag
- 表格行末 📝 按钮 → modal:
  - 显示该行 anomaly_code
  - 快捷 tag: ⭐ ⚠️ 🚫 + 自由输入
  - 长备注 textarea
- 改完保存到 DB, 下次进来还在

---

## 文件清单

### 新增

| 文件 | 行数 | 用途 |
|---|---:|---|
| `core/debug_db.py` | 470 | DB 模块: schema 初始化, CRUD, 异常分类, 导出 |
| `tests/test_debug_db.py` | 110 | smoke test (14 步覆盖会话/落库/筛选/备注/导出) |
| `tools/test_debug_db_rpc.ps1` | 35 | RPC 端到端测试脚本 |
| `tools/inspect_db.py` | 25 | 一次性 db schema 查看脚本 |
| `docs/I2_DEBUG_DB.md` | 500+ | 设计文档 (12 节, 含固件 reject_code 计划) |
| `docs/I2_DEBUG_DB_DELIVERY.md` | 当前 | 交付清单 (你正在看) |

### 修改

| 文件 | 改动 |
|---|---|
| `web_api/slipway_api.py` | + ingest hook (落库 + 回灌 db_id) <br>+ 11 个 `debug_db_*` RPC <br>+ `SlipwayApiMixin` 挂载 |
| `web/js/debug_measure_panel.js` | UI 大改 (~600 行新增): 项目/会话条, 筛选条, 历史模式, 导出 modal, 会话列表 modal, 备注 modal, 异常染色 |
| `web/index.html` | cache-buster bump 到 `?v=20260512-final-1` |

### 数据

| 路径 | 说明 |
|---|---|
| `data/i2_debug.db` | **独立** SQLite, 跟 `test_records.db` 完全分离 |
| `data/exports/i2_debug/` | 导出文件目录 |

---

## 后端 RPC 接口 (`API.call('debug_db_*', ...)`)

| 方法 | 入参 | 用途 |
|---|---|---|
| `debug_db_session_start` | `(project, note?, operator?)` | 开会话 |
| `debug_db_session_end` | `(session_id?)` | 关会话 (默认当前活跃) |
| `debug_db_session_active` | `()` | 当前活跃会话 |
| `debug_db_session_list` | `(project?, limit?)` | 会话列表 (含每个的 measure 计数) |
| `debug_db_session_recent_projects` | `(limit?)` | 最近用过的项目名 |
| `debug_db_session_update_note` | `(session_id, note)` | 改会话备注 |
| `debug_db_query` | `(filters?, limit?, offset?, order?, include_wave?)` | 测距查询 |
| `debug_db_get` | `(measure_id, include_wave?)` | 单条详情 |
| `debug_db_update` | `(measure_id, fields)` | 改 note/user_tag/anomaly_code |
| `debug_db_delete` | `(measure_id)` | 物理删除 |
| `debug_db_export` | `(filters?, fmt?, filename?)` | 导出 csv/jsonl/zip |
| `debug_db_stats` | `()` | 顶部聚合 (sessions/measures/anomaly) |

`filters` 字段: `session_id, range, ts_min, ts_max, id_min, id_max, anomaly, stage, dist_min, dist_max, amp_min, amp_max, note_keyword, success_only`

2026-05-19 追加:

- 分类表查询已支持按 `device_model` 和 `mcu_uid` 过滤。
- `debug_db_query_fast_range(filters, limit, offset)` 支持 `session_id + device_model + mcu_uid`。
- `debug_db_query_range_snapshots(filters, limit, offset, include_wave)` 支持 `session_id + device_model + mcu_uid`。
- `debug_db_query_device_info(filters, limit, offset)` 支持 `session_id + device_model + mcu_uid`。

---

## 数据库 schema (`data/i2_debug.db`)

```sql
debug_sessions(
    id, project_name, note, started_at, ended_at, operator
)

debug_measures(
    id, session_id, ts, success, error_msg,
    -- 协议原始
    cal_dist_raw, uncal_dist_raw, pulse_width, stage, front_x10, wave_count,
    -- 上位机派生
    distance_mm, uncal_dist_mm, amplitude, peak_index, baseline, quality_x1000,
    -- 复盘必需
    raw_hex, wave_b64, time_ms,
    -- 固件 telemetry (现 NULL, 后续 Session 3 填)
    reject_code, seg_count, drift, noise_max, peak_val, apd_vol, mcu_temp,
    -- 自动 + 人工
    anomaly_code, user_tag, note
)
```

---

## 验证步骤 (你照做一遍即可)

### A. 后端 (无设备也能验)

```powershell
cd e:\phase1\debug_toll\unified-tool

# 单元测试
python tests\test_debug_db.py
# 期望: ALL OK

# RPC 端到端 (后端要先起)
python main_web.py    # 另一个终端
powershell -File tools\test_debug_db_rpc.ps1
# 期望: 6 个步骤全部 success=true (cli once 除外, 没接设备时是 'FAIL 串口未连接' 这是预期)
```

### B. 前端 (浏览器)

1. 浏览器打开 unified-tool 页面
2. **F5 刷新** (cache-buster `?v=20260512-final-1`, 不需 Ctrl+Shift+R)
3. 按 **F12** 打开 Console, 看到:
   ```
   [debug_measure_panel] build v2026-05-12f (modal + sessions + pagination)
   ```
4. 工具栏点 **🧪** 打开调试测距浮窗
5. 顶部多了一行: `📁 项目  [输入框]  ▶ 开始  📂 会话列表 ...`
6. 输入 `i2-验收-1` → ▶ 开始 → 状态变绿
7. 接设备测距, 表格自动出新行, 末尾有 📝 按钮可点
8. 点 🔍 筛选 → 选 "异常 = saturate" → 应用 → 表格只剩饱和的
9. 点 📜 历史 → 从 DB 查回, 哪怕没开会话之前的 auto 数据也能看
10. 点 📂 会话列表 → 看到所有会话 → 点某个 "查看" 切到那个项目历史
11. 点 📥 导出 → modal 弹出, 选格式 → 文件落到 `data/exports/i2_debug/`

---

## 已知限制 / 设计取舍

| | 现状 | 后续 |
|---|---|---|
| 异常分类 | 上位机启发式 | 固件 `reject_code` 真实理由 (设计文档第 5 节, 需 Keil + IAP 烧录) |
| telemetry 字段 (drift/noise_max/...) | 全 NULL | 同上, 固件 telemetry 帧落地后填 |
| 历史分页 | 加载更多按钮 | 可能加自动滚动加载 |
| 导出大文件 | 同步阻塞返回 | jsonl > 100MB 时考虑流式 |
| 多用户并发 | SQLite WAL, 单机 OK | 真要多人远程访问加锁/迁 PostgreSQL |
| 备份 | 直接 copy db 文件 | 可加自动定时归档 |

---

## 2026-05-19 机型控件 / 入库控制补充交付

### 交付内容

- UI 文案从“外部测距 / 竞品”调整为“机型协议 / 机型控件”。
- `J5A10-F-1200M` 的机型控件包括:
  - `现场快照`
  - `设备信息`
  - `查快照`
  - `实时面板`
- `记录入库` 默认关闭，避免临时调试污染数据库。
- `protocol_measure_once()` 增加 `save_record=False` 参数。
- `slipway_measure_once_live()` 增加 `save_record=False` 参数。
- `fast_range_records` / `range_snapshots` / `device_info_records` 查询支持 `device_model + mcu_uid`。

### 测试记录

已通过:

```powershell
python -c "import ast,pathlib; ast.parse(pathlib.Path('web_api/slipway_api.py').read_text(encoding='utf-8')); ast.parse(pathlib.Path('core/debug_db.py').read_text(encoding='utf-8')); print('python syntax ok')"
node --check web/js/device_toolbar.js
```

浏览器模式已验证:

- `python main_web.py` with `GL_NO_WEBVIEW=1` 可启动 HTTP `8766` 和 WS `8767`。
- 首页加载到 `toolbar-record-enable`。
- 首页加载到 `机型专属控件`。
- `device_toolbar.js?v=20260519-product-controls-1` 能加载到新逻辑。

RPC 冒烟已验证:

- `debug_db_query_range_snapshots({ device_model: 'j5a10_f_1200m' }, 5, 0, false)` 返回 `success=true`。
- `debug_db_query_device_info({ device_model: 'j5a10_f_1200m', mcu_uid: '__NO_SUCH_UID__' }, 5, 0)` 返回 `success=true/count=0`。
- 临时 SQLite 自测确认三张分类表均可按 `device_model + mcu_uid` 过滤。

### 测试中发现并修复

#### `protocol_measure_once` 串口桥接

问题:

```text
'SerialManager' object has no attribute 'read_all'
```

原因:

- 当前运行时 `SerialManager` 暴露 `write_and_wait()`，不暴露 `read_all()`。

修复:

- `web_api/slipway_api.py::serial_write_read()` 优先调用 `serial_manager.write_and_wait(tx, timeout=...)`。
- 只在旧运行时存在 `read_all()` 时 fallback。

#### 空响应误判成功

问题:

- 串口未连接 / 无响应时，`protocol_measure_once` 可能得到 `success=true` 且 `raw_response=""`。
- 勾选入库时存在保存空快照风险。

修复:

- `fast_range` / `range_snapshot` / `device_info` 若 `raw_response` 为空，强制返回:

```text
success=false
saved=false
error=未收到协议响应，未入库
```

### 待复测

- 空响应保护已写入并通过语法检查，但最后一次服务重启未完成新代码加载后的 RPC 复测。
- 接真实 `J5A10-F-1200M` 串口后，需要验证:
  1. 不勾选 `记录入库` -> 成功测量但不入库。
  2. 勾选 `记录入库` -> 成功测量写入分类表。
  3. `查快照` 只返回当前 `device_model/mcu_uid` 数据。
  4. `设备信息` 正确记录 `mcu_uid/version/fingerprint`。

---

## 下次接手 (如何快速上手)

```
读 docs/I2_DEBUG_DB.md          → 设计原理 (12 节)
读 docs/I2_DEBUG_DB_DELIVERY.md → 你看的这份, 干啥用啥
读 core/debug_db.py             → 改 DB 逻辑入口
读 web_api/slipway_api.py L459  → ingest hook + RPC 注入
读 web/js/debug_measure_panel.js → UI 全部在这
跑 tests/test_debug_db.py       → 任何改动后第一时间跑
```

固件 `reject_code` 落地路径 (Session 3 范畴):

```
1) Measuring_F_FPGA.c   加 s_reject 文件级变量, 8 个 reject 点填 code
2) Measuring_F_FPGA.h   _Acquisition_tab 加 reject_code/seg_count 字段
3) Data_Acquisition.c   实现 Measure_telemetry_transmit_Protocol() (AA ED 帧)
4) weiying_i2.py        AA EE 帧后再读 AA ED 帧 (timeout 100ms), merge 到 result
5) 烧录: 用 tool/flash_app.ps1
6) 验证: 跟峰 ON 跑 cli once, anomaly_code 列开始显示真实分类 (而不是启发式)
```

---

**交付完成. 有问题随时找我.**
