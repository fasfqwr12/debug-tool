# i2 调试数据库 + 项目化记录 + 异常筛选导出 — 设计对齐

> 目标读者: 协作干活前的需求对齐, 用户最后拍板
> 状态: **DRAFT, 等用户 OK 后实现**
> 范围: unified-tool 浮窗 (debug_measure_panel) + cli_i2_drive + 后端持久化 + 仿真复盘导出

---

## 1. 用户需求原话

> "和我们这个界面一样起始 只是说多了 可以筛选这每列的参数 和一个超级大的记忆卡数据库  
> 数据可以选全部还是几号到几号的或者自己备注 调试的时候可以加个备注"

> "我们要能追溯数据, 到时候我们获得这些数据就可以仿真算法了…  
> 搞个数据库记录这些数据, 按项目名, 还可以筛选导出异常数据"

## 2. 形态约束

- ✅ **跟现在的"调试测距实时"浮窗同款风格**: fixed 浮窗, 可拖, 可隐
- ✅ 数据落地后即使关掉工具下次再开**仍能查到**
- ✅ **每列都能筛选** (类似 Excel 列筛选)
- ✅ **范围选择**: 全部 / 今天 / 最近 1h / 最近 10min / 自定义 ID 范围 / 自定义时间范围
- ✅ **每条都能加备注**, 调试时立即写
- ✅ **导出**: 给仿真用的 jsonl (含 wave_b64) + 给 Excel 看的 csv (不含 wave)
- ✅ **项目分组**: 多次调试不要混在一起

## 3. 总体架构

```
┌─────────────────────────────────────────────────────────────────────┐
│                      浮窗 (debug_measure_panel)                      │
│                                                                       │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │ 🧪 调试测距实时   项目: [i2-室内-FOV ▼]  会话: ● 进行中       │   │
│  │  共 1284 | OK 1230 | FAIL 54 | 异常 89  [🔒跟峰][🗑清空][📥导出][×]│   │
│  └──────────────────────────────────────────────────────────────┘   │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │ 筛选: 范围[全部/今天/近1h/近10min/#__~#__/时__~时__]            │   │
│  │       异常[□all □normal □no_target □weak □drift □saturate]   │   │
│  │       距离[__~__] amp[__~__] stage[□1 □2 □3] 备注关键字[_____] │   │
│  └──────────────────────────────────────────────────────────────┘   │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │ 表格 (跟现在样式一致, 多 "异常 / 备注" 两列, 行染色, 行右键)    │   │
│  └──────────────────────────────────────────────────────────────┘   │
│  ┌──────────────────────────────────────────────────────────────┐   │
│  │ ADC 波形 canvas (现状不变)                                    │   │
│  └──────────────────────────────────────────────────────────────┘   │
└─────────────────────────────────────────────────────────────────────┘

                ▲                                          ▲
                │ ingest                                   │ query / filter / export
                │ (every measure)                          │
                │                                          │
        ┌───────┴────────┐                       ┌─────────┴──────────┐
        │ /api/debug/log │                       │ /api/debug/* CRUD  │
        └───────┬────────┘                       └─────────┬──────────┘
                │                                          │
                ▼                                          │
        ┌──────────────────────────────────────────────────┴──────┐
        │ SQLite test_records.db                                   │
        │  + debug_sessions  (按项目分组)                           │
        │  + debug_measures  (每条测距落 1 行, 含 wave_b64)         │
        └─────────────────────────────────────────────────────────┘
                                ▲
                                │
                                │ cli_i2_drive 也走同一条 ingest 路径
                                │
                        ┌───────┴───────┐
                        │ tools/cli_i2  │
                        │ drive once    │
                        │   / loop      │
                        └───────────────┘
```

## 4. 数据库表 — **独立 SQLite 文件 `data/i2_debug.db`**

> 修订: 不复用 `test_records.db`. 调试数据跟生产测试数据**完全分库**.
>
> 好处:
> - schema 自由演化, 不用考虑跟 `test_sessions / data_points` 兼容
> - 清空 / 备份 / 拷贝复盘只动一个文件
> - 不污染滑台报表
> - 任何 schema 错误都不影响生产数据

```sql
CREATE TABLE IF NOT EXISTS debug_sessions (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    project_name TEXT    NOT NULL,            -- "i2-室内-FOV"
    note         TEXT,
    started_at   REAL    NOT NULL,            -- unix timestamp
    ended_at     REAL,                         -- NULL = 进行中
    operator     TEXT                          -- 可选, 取登录用户
);
CREATE INDEX IF NOT EXISTS idx_ds_project ON debug_sessions(project_name);
CREATE INDEX IF NOT EXISTS idx_ds_started ON debug_sessions(started_at);

CREATE TABLE IF NOT EXISTS debug_measures (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id      INTEGER NOT NULL REFERENCES debug_sessions(id),
    ts              REAL    NOT NULL,         -- unix timestamp (s)
    -- 测距状态
    success         INTEGER NOT NULL,         -- 0/1
    error_msg       TEXT,                      -- 失败时填
    -- 协议原始字段
    cal_dist_raw    INTEGER,
    uncal_dist_raw  INTEGER,
    pulse_width     INTEGER,
    stage           INTEGER,
    front_x10       INTEGER,
    wave_count      INTEGER,
    -- 上位机派生
    distance_mm     REAL,
    uncal_dist_mm   REAL,
    amplitude       INTEGER,
    peak_index      INTEGER,
    baseline        INTEGER,
    quality_x1000   INTEGER,
    -- 仿真复盘必需
    raw_hex         TEXT,                      -- 完整原始帧 hex (可能 8KB+)
    wave_b64        TEXT,                      -- u16be 波形 base64
    time_ms         INTEGER,                   -- 上位机耗时
    -- 自动 + 人工
    anomaly_code    TEXT,                      -- normal | no_target | weak | drift | saturate | fail
    user_tag        TEXT,                      -- 用户快速 tag, 如 "✅" "⚠️" "❌"
    note            TEXT                       -- 用户长备注
);
CREATE INDEX IF NOT EXISTS idx_dm_session ON debug_measures(session_id);
CREATE INDEX IF NOT EXISTS idx_dm_ts      ON debug_measures(ts);
CREATE INDEX IF NOT EXISTS idx_dm_anomaly ON debug_measures(anomaly_code);
```

> 容量估算: 单条 ~10 KB (主要 wave_b64=3200B + raw_hex≈4032B 字符).
> 一天连续测 (1 Hz × 8 小时 = 28800 条) ≈ 280 MB. SQLite 完全扛得住, 加 VACUUM 即可.

## 5. 异常分类 — **由固件 `reject_code` 报, 不在上位机做启发式**

> 修订: 上位机做阈值猜测会随采样环境漂移, 不可信. 改为固件每次 measure 结束**直接把放弃/接受的真实原因写进一个 1 字节 `reject_code`**, 上位机原样落库 + 染色, 不二次解读.

### `reject_code` 枚举设计

| code | 名称 | 在固件何处填 | 含义 |
|---:|---|---|---|
| `0x00` | `OK` | Cal_dist 成功且 ≥ MINI_DIST | 正常输出, 有合格距离 |
| `0x01` | `EARLY_STOP` | Step C 机制 2 触发 break | 评分早退, 信号足够明显, **这是好事不是错** |
| `0x02` | `DRIFT_ABORT` | Step C 机制 1 `abort_by_drift = 1` | 段间峰漂移超阈, 累加器被干扰污染 |
| `0x03` | `SEG_LIMIT` | seg_idx == MEAS_MAX_SEG-1 且仍未早退 | 5 段累满仍未达评分, 信号微弱 |
| `0x04` | `NOISE_ONLY` | `max_index<20 && max_value-noise_max<100` 触发的 `Uncal_dist=0` | 没有合格回波, 整片是底噪 |
| `0x05` | `OUT_OF_RANGE` | `Cal_dist < MINI_DIST || Cal_dist > MAX_DIST` 触发的清零 | 距离落到量程外被丢弃 |
| `0x06` | `UNCAL_ZERO` | `Uncal_dist == 0` 走 reject 入口 | 测距核心算不出未校准距离 |
| `0x07` | `SATURATE` (待评估) | `baseline > 3500` (Maximum_search 内部能推算 noise floor) | 接收前端饱和 |
| `0x10..0x1F` | 预留 stage 0 早退原因 | — | 见 Measuring_F_FPGA.c L403 stage 切换判定 |
| `0xFF` | `UNKNOWN` | 兜底 | 不该出现, 出现说明状态没填 |

> EARLY_STOP `0x01` 当成"正常带早退"显示成绿色, 不染色为异常. DRIFT_ABORT/NOISE_ONLY 才是真异常.

### 固件改动点 (`Measuring_F_FPGA.c`)

```c
// 1) 在 _Acquisition_tab 加字段 (已有 dist/width/stage/front/thr/d_len/d_src, 加 1 字节)
//    实际还需 Data_Acquisition.h 同步加
typedef struct {
    os_uint16_t dist;
    os_uint16_t width;
    os_uint16_t stage;
    os_uint16_t front;
    os_uint16_t thr;
    os_uint16_t d_len;
    os_uint16_t *d_src;
    os_uint8_t  reject_code;   /* +1B */
    os_uint8_t  seg_count;     /* +1B, Step C 实际段数 (1..5) */
    /* 后续 telemetry 字段再加, 见 Session 3 telemetry 设计 */
} _Acquisition_tab;
```

```c
// 2) Step C 循环里写 reject_code (Measuring_F_FPGA.c)
static os_uint8_t s_reject = 0xFF;   // 文件级, 每次 measure 头清

void measured_distance(...) {
    s_reject = 0xFF;   // 头部清

    // stage 0 / 1 ...

    if (stage == 2) {
        for (seg_idx = 0; seg_idx < MEAS_MAX_SEG; seg_idx++) {
            ...
            if (drift > MEAS_DRIFT_THR) {
                abort_by_drift = 1;
                s_reject = 0x02;   // DRIFT_ABORT
                break;
            }
            if (cur_val - cur_noise_max >= MEAS_EARLY_STOP_THR) {
                s_reject = 0x01;   // EARLY_STOP
                break;
            }
        }
        if (seg_idx == MEAS_MAX_SEG && s_reject == 0xFF) {
            s_reject = 0x03;   // SEG_LIMIT 累满未早退
        }
    }

    if (abort_by_drift || (max_index<20 && max_value-noise_max<100)) {
        results.Uncal_dist = 0;
        if (s_reject == 0xFF) s_reject = 0x04;   // NOISE_ONLY
    }
    if (results.Uncal_dist == 0 && s_reject == 0xFF) s_reject = 0x06;  // UNCAL_ZERO

    // ... 距离校正 ...

    if (Cal_dist < MINI_DIST || Cal_dist > MAX_DIST) {
        Cal_dist = 0;
        if (s_reject == 0xFF) s_reject = 0x05;   // OUT_OF_RANGE
    }

    // 写应答帧
    measure_acq_tab.reject_code = (Cal_dist > 0 && s_reject == 0xFF) ? 0x00 : s_reject;
    measure_acq_tab.seg_count   = seg_idx + 1;   // Step C 实际段数
    Measure_data_transmit_Protocol(&measure_acq_tab);
}
```

### 协议帧扩展 (`Data_Acquisition.c`)

**方案**: 兼容现有 `AA EE ... BB FF` 帧, 在 `d_len[2]` 后插 2 字节 `reject_code[1] seg_count[1]`, **新固件 + 老上位机** 仍能解 (老上位机会把 reject_code/seg_count 当作 wave[0]/[1] 看到, 因 d_len 也变了... ⚠️ 实际不兼容).

**更稳的方案**: 在帧尾 `BB FF` 之前插 telemetry 块, 新增 magic `0xCC` 标记:

```
AA EE | dist | width | stage | front | thr | d_len | d_src[d_len*2]
    | 0xCC | reject_code[1] | seg_count[1] | [其它 telemetry 字段...] | BB FF
```

- 老上位机看到 d_src 末尾的 0xCC 会卡, **不兼容**.

**最稳的方案 (推荐)**: **追加独立第二帧** `AA ED ... CC FF`:

```
帧 1 (旧, 完全不动): AA EE | dist | width | stage | front | thr | d_len | wave | BB FF
帧 2 (新, 紧跟帧 1): AA ED | reject_code[1] | seg_count[1] | drift[2BE] | noise_max[2BE]
                            | peak_val[2BE] | apd_vol[2BE] | mcu_temp[2BE] | reserved[2] | CC FF
                    (15 字节, 固定长度)
```

老上位机会忽略 AA ED 帧 (找不到 AA EE 头, 状态机直接跳过), 新上位机两个帧都解析然后合并.

> 这就是 [Session 2 文档] 提过的 telemetry frame, 现在跟 reject_code 一起落地.

### 上位机 (`weiying_i2.py`) 改动

```python
TELEMETRY_HEAD = b"\xAA\xED"

def _parse_telemetry_frame(frame: bytes) -> Dict[str, Any]:
    # frame = AA ED rj sc dr2 nm2 pv2 av2 mt2 rs2 CC FF, len=15
    return {
        "reject_code": frame[2],
        "seg_count":   frame[3],
        "drift":       _u16be(frame, 4),
        "noise_max":   _u16be(frame, 6),
        "peak_val":    _u16be(frame, 8),
        "apd_vol":     _u16be(frame, 10),
        "mcu_temp":    _u16be(frame, 12),
    }

# 在 weiying_i2_wave_measure_once 里, AA EE 帧之后再尝试读 AA ED 帧 (timeout 100ms)
# 拿到就 merge 到 result, 拿不到 result 里 reject_code 留 None
```

数据库 `debug_measures` 表加列:

```sql
ALTER TABLE debug_measures ADD COLUMN reject_code INTEGER;
ALTER TABLE debug_measures ADD COLUMN seg_count INTEGER;
ALTER TABLE debug_measures ADD COLUMN drift INTEGER;
ALTER TABLE debug_measures ADD COLUMN noise_max INTEGER;
ALTER TABLE debug_measures ADD COLUMN peak_val INTEGER;
ALTER TABLE debug_measures ADD COLUMN apd_vol INTEGER;
ALTER TABLE debug_measures ADD COLUMN mcu_temp INTEGER;
```

UI `anomaly_code` 列直接显示 `reject_code` 的人类可读名 (OK / EARLY_STOP / DRIFT / SEG_LIMIT / NOISE / RANGE / UNCAL / SAT / UNKNOWN), 染色:

| code | 颜色 | 说明 |
|---|---|---|
| OK / EARLY_STOP | 🟢 绿 | 都是"成功了" |
| SEG_LIMIT | 🟡 黄 | 累满了仍不行, 信号微弱 |
| NOISE_ONLY | ⚪ 灰 | 无目标 |
| DRIFT | 🟠 橙 | 算法拦截 |
| SATURATE | 🔴 红 | 前端饱和 |
| RANGE / UNCAL | ⚫ 灰深 | 测出来但被丢弃 |
| UNKNOWN / 老固件 | ─ 无染色 | 没拿到 reject_code |

### 兼容性 / 灰度

- 老固件没烧, AA ED 帧根本不会发 → 上位机 timeout 拿不到, `reject_code = None`
- 上位机所有 UI 用 `reject_code ?? 'UNKNOWN'` 显示, 不依赖固件可用
- 烧新固件后, 表格立即开始显示分类

## 6. 后端 API

### 会话管理

| 路由 | 用途 | 入参 | 出参 |
|---|---|---|---|
| `POST /api/debug/session/start` | 开会话 | `{project, note?}` | `{session_id}` |
| `POST /api/debug/session/end` | 关会话 | `{session_id}` | `{success}` |
| `GET  /api/debug/session/active` | 当前活跃 | — | `{session_id, project, started_at}` or null |
| `GET  /api/debug/sessions` | 列表 | `?project=&limit=` | `[{id, project, started_at, ended_at, count}]` |
| `POST /api/debug/session/{id}/note` | 改会话备注 | `{note}` | `{success}` |

### 测距落库 + 查询

| 路由 | 用途 |
|---|---|
| `POST /api/debug/log` | 内部, 浮窗 / cli 自动调; 入参 = 一条 measure dict, 服务端补 session_id |
| `GET  /api/debug/measures` | 查询, 支持以下过滤参数 (见下) |
| `POST /api/debug/measures/{id}/update` | 改备注/tag/anomaly_code |
| `DELETE /api/debug/measures/{id}` | 删 (软删除用 anomaly_code='trash'? 待定) |

### `GET /api/debug/measures` 过滤参数

```
session       = id        (默认: 活跃会话)
range         = today | 1h | 10m | all
id_min, id_max
ts_min, ts_max   (unix s)
anomaly       = csv: normal,weak    (不传=全)
stage         = csv: 1,2,3
dist_min, dist_max
amp_min, amp_max
note_keyword  = TEXT      (LIKE %kw%)
limit         = INT (默认 500)
offset        = INT (分页)
order         = ts_desc | ts_asc | id_desc | id_asc
```

返回:
```json
{
  "total": 1234,                  // 不分页前的总数 (供前端显示 "异常 89" 等聚合)
  "stats": { "normal": 1100, "weak": 5, "no_target": 89, ... },
  "items": [ {...}, {...} ]
}
```

### 导出

| 路由 | 用途 |
|---|---|
| `POST /api/debug/export` | 入参 = 跟 `GET measures` 同样的过滤参数 + `format` |

`format`:
- `csv` — 仅基础字段, 不含 wave_b64 / raw_hex, **excel 直接打开**
- `jsonl` — 每行一条 measure 完整 JSON, **仿真复盘用**
- `zip`  — 多份 jsonl + meta.json (项目元信息), 整包

返回: `application/octet-stream` + `Content-Disposition: attachment; filename=...`

## 7. 前端 (浮窗扩展)

### 不变

- 整体 fixed 浮窗位置 / 拖动 / 标题栏 / 跟峰按钮 / 波形 canvas
- 表格列顺序: # / 时间 / 状态 / 距离 / 未校准 / 宽度 / 阶段 / 幅值 / 峰位 / FRONT×10 / 质量 / 点数 / 耗时

### 新增

#### 顶部条 (跟峰按钮右边)

```
项目 [▼ i2-室内-FOV] [📝] 会话 ● 进行中(00:12:34) [⏸]
共 1284 | OK 1230 | FAIL 54 | 异常 89  [🔍筛选][📥导出][🗑][×]
```

- "项目" 下拉: 最近 10 个项目 + "+ 新建" 选项
- "📝" 改项目备注
- "会话" 状态指示, "⏸" 关会话 / 开新会话
- "🔍筛选" 展开筛选面板 (默认收起)

#### 筛选面板 (折叠展开)

```
┌── 筛选 ──────────────────────────────────────────────────────┐
│ 范围: [● 全部] [○ 今天] [○ 近1h] [○ 近10min] [○ 自定义]      │
│       ID 范围: [____]~[____]    时间范围: [____]~[____]      │
│                                                              │
│ 异常: ☑normal ☑no_target ☑weak ☑drift ☑saturate ☐fail      │
│                                                              │
│ 距离: [____]~[____] mm    幅值: [____]~[____]              │
│ 阶段: ☑1 ☑2 ☑3            备注: [关键字_____]              │
│                                                              │
│   [应用] [重置]                                              │
└──────────────────────────────────────────────────────────────┘
```

#### 表格新增列

- 在表格末尾加 **`异常` / `备注` / `操作`** 三列
- 行染色按 anomaly_code:
  - 🟢 normal → 默认
  - 🟡 weak → 黄背景
  - 🟠 drift → 橙
  - 🔴 saturate → 红
  - ⚪ no_target → 灰
  - ❌ fail → 红斜杠
- `操作` 列两个按钮: `📝` (打开备注框) / `⭐` (打 user_tag)

#### 备注 / Tag 弹窗

点 `📝` → 弹小框:

```
┌── 备注 #1283 ───────────────────────────┐
│ 自动分类: weak                          │
│ 用户标签: [⭐][⚠️][🚫][   自定义   ]    │
│ 备注:                                   │
│ ┌─────────────────────────────────────┐ │
│ │ 镜头对准蓝色塑料板, 1.5m 处. 多次   │ │
│ │ 测都是 weak, 怀疑反射率太低         │ │
│ └─────────────────────────────────────┘ │
│         [保存]  [取消]                  │
└─────────────────────────────────────────┘
```

#### 导出弹窗

```
┌── 导出 ─────────────────────────────────┐
│ 范围: 当前筛选结果 (1284 → 89 条)        │
│ 格式: ● csv (Excel)                      │
│       ○ jsonl (含波形, 仿真复盘)         │
│       ○ zip (多文件打包)                 │
│ 文件名: [i2-室内-FOV-anomaly-202605.csv] │
│         [下载]  [取消]                   │
└─────────────────────────────────────────┘
```

## 8. cli_i2_drive 改造

仅 1 处改动: `once` / `loop` 每次拿到 result 后立即:

```python
import urllib.request, json
def log_to_debug(result):
    try:
        urllib.request.urlopen(
            'http://127.0.0.1:8766/api/debug/log',
            data=json.dumps(result).encode('utf-8'),
            timeout=2.0)
    except Exception:
        pass  # 离线/独立运行模式不强求落库
```

服务端 `/api/debug/log` 会从 `/api/debug/session/active` 拿 session_id, 没活跃就用一个默认 "cli-untitled" 项目自动建会话.

## 9. 实施步骤拆解

| Step | 内容 | 估时 | 依赖 |
|---|---|---:|---|
| 1 | 建表迁移脚本 + 启动时自动建表 | 20min | — |
| 2 | 后端 `/api/debug/session/*` + `/api/debug/log` | 1h | 1 |
| 3 | 后端 `/api/debug/measures` + 过滤实现 | 1h | 2 |
| 4 | 后端 `/api/debug/export` (csv/jsonl/zip) | 45min | 3 |
| 5 | 浮窗顶部条 (项目/会话 UI) | 45min | 2 |
| 6 | 浮窗筛选面板 + 表格染色 + 新列 | 1.5h | 3, 5 |
| 7 | 备注弹窗 + 行操作 | 30min | 6 |
| 8 | 导出弹窗 + 下载触发 | 30min | 4, 6 |
| 9 | cli_i2_drive 接入 /api/debug/log | 15min | 2 |
| 10 | 回归测试 (落库不影响现有 ws 广播 / slipway api) | 30min | all |
| **合计** | | **~6h** | |

## 10. 拍板项 (用户确认)

- [ ] 表结构 OK?
- [ ] 异常分类阈值 (base>3500 / amp<30 等) 这套阈值合理? 还是要先做可调?
- [ ] 项目名怎么管理: 自由输入 + 历史记忆 即可? 还是要"项目库" CRUD?
- [ ] cli_i2_drive 不接入也能跑 (离线模式), 是否接受?
- [ ] 备注是否要支持 markdown 或者图片附件? 默认只是 textarea 纯文本
- [ ] 同一 session 内的数据要不要"分批"概念 (例如标记 "现在我换了一个目标")? 我倾向 user_tag 解决, 不再加新层

## 11. 不做的事

- ❌ 不做实时数据回放动画 (用户没要求, 留 v2)
- ❌ 不做跨设备同步 (本机 SQLite 就够)
- ❌ 不做权限 / 审计 (单用户调试场景)
- ❌ 不做异常自动报警 (push 通知 / 邮件)

## 12. 路径与命名

| 资源 | 路径 |
|---|---|
| SQLite 文件 | **`data/i2_debug.db` (独立, 不复用 test_records.db)** |
| 模块 | `core/debug_db.py` (新建, 含 schema init + CRUD + export) |
| API 注入 | `web_api/slipway_api.py` 末尾追加 `SlipwayApiMixin.debug_db_*` 方法挂载 |
| 前端 JS | 仍在 `web/js/debug_measure_panel.js` 内, 不拆文件 |
| 导出文件目录 | `data/exports/i2_debug/{project}/{filename}` |
| 备份 | `data/i2_debug.db` 直接 copy, 没有外部依赖 |

---

**等用户在第 10 节打勾确认即可启动 Step 1.**
