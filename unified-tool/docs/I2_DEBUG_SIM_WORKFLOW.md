# i2 调试 + 仿真 总流程 + 算法可观测性

> 目的: 让 "改一行算法 → 烧到设备 → 测一次 → 看是不是这一行的问题" 这个循环能闭合.  
> 关键: **算法的每一个内部决策**都必须在测距日志里有迹可查, 不然出了问题不知道怪谁.  
> 关联文档: `docs/I2_DEBUG_DB.md` (DB schema), `docs/I2_PROTOCOL.md` (协议帧).

---

## 1. 全景: 调试闭环

```
┌─────────────────────────────────────────────────────────────────────┐
│                                                                     │
│   ┌───────────────────────┐                                         │
│   │ 改 Measuring_F_FPGA.c │  (Step C 阈值 / 漂移 / 早退 / 评分)    │
│   │ 改 sm_xxx.h 配置       │  (MINI_DIST / MAX_DIST / 增益挡)        │
│   │                       │  ★ 每改一处, 同步更新 SW_VERSION ★       │
│   └──────────┬────────────┘                                         │
│              │                                                       │
│              ▼                                                       │
│   ┌───────────────────────┐                                         │
│   │ Keil UV4 build → .axf │  (UNIT_WR target)                       │
│   └──────────┬────────────┘                                         │
│              │                                                       │
│              ▼                                                       │
│   ┌───────────────────────┐                                         │
│   │ flash_app.ps1 IAP 烧录│  (USART1, 115200, ~30s)                 │
│   │   `cd tool && .\flash_app.ps1 -ComPort COMx`                    │
│   └──────────┬────────────┘                                         │
│              │                                                       │
│              ▼                                                       │
│   ┌───────────────────────┐                                         │
│   │ unified-tool (web UI) │  (启动: 一键启动 TOF Stack.bat)          │
│   │   - ESP32 桥接 / TCP   │                                         │
│   │   - 自动连接 i2 模块   │                                         │
│   │   - 自动读 SW_VERSION  │  ← 新增 (Phase 2)                       │
│   │   - 自动新建会话 + 项目│  ← 新增 (Phase 2)                       │
│   └──────────┬────────────┘                                         │
│              │                                                       │
│              ▼                                                       │
│   ┌───────────────────────┐                                         │
│   │ 测距 (单次/连续)       │  (上位机点 📏 测距一次 / ▶ 连续)          │
│   │   ↓                   │                                         │
│   │ 协议解析 weiying_i2   │                                         │
│   │   - AA EE: 旧帧 (波形) │                                         │
│   │   - AA ED: 新帧 (telemetry) ← Phase 3                           │
│   │   ↓                   │                                         │
│   │ 按勾选策略写 i2_debug.db│  ← 已就绪                                │
│   │   - distance/wave     │                                         │
│   │   - reject_code       │                                         │
│   │   - 算法内部状态      │  ← 这是本文档关键点                       │
│   └──────────┬────────────┘                                         │
│              │                                                       │
│              ▼                                                       │
│   ┌───────────────────────┐                                         │
│   │ 浮窗实时监控 + 历史回放│                                         │
│   │   - 异常自动染色      │                                         │
│   │   - 按 reject_code 筛 │                                         │
│   │   - 按 SW_VERSION 筛  │  ← Phase 2                              │
│   │   - 行内备注 / tag    │                                         │
│   │   - 导出 jsonl/csv    │                                         │
│   └──────────┬────────────┘                                         │
│              │                                                       │
│              ▼                                                       │
│   ┌───────────────────────┐                                         │
│   │ 看波形 + 内部字段定位:│                                         │
│   │   "是 Step C 漂移挂了" │                                         │
│   │   "是评分没过早退阈值" │                                         │
│   │   "是 ADC 饱和"        │                                         │
│   │   "是距离校正系数错"   │                                         │
│   └──────────┬────────────┘                                         │
│              │                                                       │
│              └──────► 回到第一步 改算法                                │
│                                                                     │
└─────────────────────────────────────────────────────────────────────┘
```

## 2. 各环节责任 + 工具

| 环节 | 输入 | 输出 | 工具 / 文件 |
|---|---|---|---|
| 1. 改算法 | 上一轮的异常分布 | C 源码改动 | `Measuring_F_FPGA.c`, `sm_*.h` |
| 2. 编译 | .c/.h 源码 | `.axf` (Keil) | Keil UV4, target=UNIT_WR |
| 3. 烧录 | `.axf` | 设备运行新固件 | `tool\flash_app.ps1 -ComPort COMx` |
| 4. 启动上位机 | (无) | unified-tool 起来, 自动连桥接 | `一键启动 TOF Stack.bat` (含 web/→runtime/web 同步) |
| 5. 测距 | 设备发协议帧 | result dict (距离 + 波形 + telemetry) | `weiying_i2_wave_measure_once` |
| 6. 条件入库 | result dict | DB 行 (i2_debug.db) | `slipway_api.py` 内 hook (默认不入库，勾选后写入) |
| 7. 监控/筛选 | DB 行 + 实时 ws 推送 | 浮窗渲染 / 异常染色 | `debug_measure_panel.js` |
| 8. 备注/导出 | 选中行 | DB 字段 / jsonl 文件 | UI modal + `/api/debug/export` |
| 9. 算法定位 | 异常行的全部字段 | 哪一段算法出问题 | **靠本文档第 3 节列的字段** |
| 10. 仿真复盘 (Phase 4 留) | 导出的 jsonl | 不烧机替换算法 | `sim/algo_c` (后续) |

---

## 3. 算法可观测字段清单 ★ 核心

> **原则: 每一个算法分支决策, 必须有一个字段能让上位机看到它走了哪条路 / 拦截在哪 / 数值是多少.**  
> 不然出问题永远在猜.

### 3.1 协议字段 (已有, AA EE 帧, 不动)

| 字段 | 类型 | 含义 | 协议位置 |
|---|---|---|---|
| `cal_dist_raw` | u16 | 校准后距离 / 10 = mm | header[0..1] |
| `uncal_dist_raw` | u16 | 未校准距离 / 10 = mm | header[2..3] (推算) |
| `pulse_width` | u16 | 回波脉冲宽度 (ADC 阈值穿越间隔) | header[4..5] |
| `stage` | u16 | 实际选用的阶段 (1/2/3 = 累加段数) | header[6..7] |
| `front_x10` | u16 | 前沿位置 ×10 (ADC 索引) | header[8..9] |
| `thr` | u16 | 触发阈值 | header[10..11] |
| `wave_count` | u16 | 波形采样点数 | header[12..13] |
| `wave[N]` | u16 BE | ADC 原始数据 | payload (N=1200) |

### 3.2 上位机派生 (已有)

| 字段 | 含义 |
|---|---|
| `distance_mm` | cal_dist_raw / 10 |
| `uncal_dist_mm` | uncal_dist_raw / 10 |
| `amplitude` | max(wave) - min(wave[noise区]) |
| `peak_index` | argmax(wave) |
| `baseline` | mean(wave[noise区]) |
| `quality_x1000` | (peak - baseline) / peak * 1000 |

### 3.3 ★ 新增: 算法内部状态 (要加进 telemetry 帧 AA ED)

> 这些字段直接对应 `Measuring_F_FPGA.c::measured_distance` 里的关键决策点.

#### A. Reject / 接受原因 (1 字节, 最关键)

| code | 名称 | 何处填 | 调试时看到这个 → 怎么改 |
|---:|---|---|---|
| `0x00` | `OK` | Cal_dist 输出 + 范围合法 | 啥都对, 这条数据可信 |
| `0x01` | `EARLY_STOP` | 评分早退 break | 信号好, 累加 N 段就够 (好事不是异常) |
| `0x02` | `DRIFT_ABORT` | 段间漂移 > MEAS_DRIFT_THR | 看 `drift_max`, 想想是不是阈值定太严 |
| `0x03` | `SEG_LIMIT` | 5 段累完仍没达评分 | 看 `score_max` vs `score_thr`, 信号过弱, 调评分阈值或增益 |
| `0x04` | `NOISE_ONLY` | `max_index<20 && max_value-noise_max<100` | 整片就是底噪, 没回波. 设备遮光 / APD 没偏置 |
| `0x05` | `OUT_OF_RANGE` | Cal_dist < MINI_DIST 或 > MAX_DIST | 物理距离超量程, 或 Step C 算飞了 |
| `0x06` | `UNCAL_ZERO` | Uncal_dist 算不出 | 触发判定就跪 (front 没找到) |
| `0x07` | `SATURATE` | baseline > 3500 (估算) | 接收前端饱和, **硬件问题**, 调 APD 偏压 / 关环境光 |
| `0xFF` | `UNKNOWN` | 兜底 | 状态没填, 算法路径漏了 |

#### B. Step C 累加状态 (Stage 2 主算法)

| 字段 | 类型 | 含义 |
|---|---|---|
| `seg_count` | u8 | 实际累加段数 (1..MEAS_MAX_SEG, 默认 5) |
| `early_stop_idx` | u8 | 早退发生在第几段 (0xFF = 没早退) |
| `drift_max` | u16 | 段间最大漂移值 |
| `drift_thr` | u16 | 漂移触发阈值 (固件配置) |
| `score_max` | u16 | 最大评分 = peak - noise_max |
| `score_thr` | u16 | 早退评分阈值 |

> 调试场景: "段间漂移大 → 累加被污染" 这条假设, 直接看 `drift_max` vs `drift_thr` 一目了然.

#### C. ADC / 信号特征

| 字段 | 类型 | 含义 |
|---|---|---|
| `peak_val` | u16 | wave 真实最大值 (cf 上位机 amplitude 是派生) |
| `peak_idx` | u16 | wave argmax (cf 上位机 peak_index) |
| `noise_max` | u16 | 噪声段最大值 |
| `noise_floor` | u16 | 噪声平均值 (~ baseline) |

> 上位机也派生了类似的, 但**固件原生算的更准** (只用 noise 区域计算, 上位机派生有可能受波形截断影响).

#### D. 距离校正 (Stage 3)

| 字段 | 类型 | 含义 |
|---|---|---|
| `dist_correction` | i16 | 应用 distance_correction 表的修正量 (mm, 可负) |
| `dist_correction_idx` | u8 | 用了校正表的第几条 |

> 调试场景: "近距精度漂" 直接看 `dist_correction` 是否合理.

#### E. 自适应 / 重测 (Stage 0+ / 增益管理)

| 字段 | 类型 | 含义 |
|---|---|---|
| `tia_gain_idx` | u8 | TIA 增益挡 (0..N) |
| `apd_vol_x100` | u16 | APD 偏压 (V * 100, e.g. 18000 = 180.0V) |
| `retest_count` | u8 | 本次返回前试了几次 (重测) |
| `mcu_temp_x10` | i16 | MCU 温度 (℃ * 10, 可负) |

> 调试场景: 不同温度 / APD 漂压 / 增益挡的影响, 历史数据可以分组对比.

### 3.4 系统级 (会话级, 不每条都传)

| 字段 | 来源 | 用途 |
|---|---|---|
| `sw_version` | 固件 0x55 0xAA 0xC4 软件版本查询命令 | 区分不同版本测试结果 |
| `build_id` | 固件 (可选, 编译时间或 git short hash) | 精确定位是哪次编译 |
| `hw_revision` | 固件 | 不同硬件批次区分 |

> 这三个**会话级别**, 写进 `debug_sessions.firmware_version`, 不必每条 measure 重复.

---

## 4. 调试场景对照表

> **左边是症状, 右边告诉你"先看这字段"**

| 现象 | 第一眼看 | 第二眼看 | 可能根因 |
|---|---|---|---|
| 全部测距距离 = 0 | `reject_code` | 分布看哪个 code 占大头 | 见对应 code 的"怎么改" |
| 距离整体偏 | `dist_correction` | 比对不同距离段的修正量 | 校正表错 / 系数飘 |
| 同一目标, 距离抖大 | `seg_count`, `score_max` | seg_count 是不是经常达上限 | 信号弱, 累不够 |
| 偶尔抽风 | 历史模式筛 reject_code != OK | 看 wave 形状 + drift_max | 段间干扰 / 多目标 |
| 全饱和 | `noise_floor`, `peak_val` | 都接近 ADC max (4096) | 接收前端饱和 (硬件) |
| 近距测不到 | `front_x10`, `pulse_width` | front 太靠近 trigger 区 | 死区 / 触发判定阈太高 |
| 远距测不到 | `score_max`, `noise_max` | score 很低 + noise 偏高 | SNR 不够, 增益挡 / APD |
| 改了 Step C 阈值后效果不一样 | 按 `sw_version` 分组 | 比新旧两版异常率 | 阈值的 trade-off |

---

## 5. 数据库 schema (已有 vs 待加)

> 现状: `core/debug_db.py` 的 `debug_measures` 表已经预留了 `reject_code`, `seg_count`, `drift`, `noise_max`, `peak_val`, `apd_vol`, `mcu_temp` 等列, 但都是 NULL (固件没填).

**Phase 2 (上位机, 不动固件) 加列:**

```sql
ALTER TABLE debug_sessions
    ADD COLUMN firmware_version TEXT;       -- "2026-05-12-stepC-v3"
ALTER TABLE debug_sessions
    ADD COLUMN firmware_build_id TEXT;       -- 编译时间或 git short hash

ALTER TABLE debug_measures
    ADD COLUMN early_stop_idx INTEGER;        -- 早退第几段
    ADD COLUMN drift_thr INTEGER;             -- 漂移阈值快照
    ADD COLUMN score_max INTEGER;             -- 评分最大值
    ADD COLUMN score_thr INTEGER;             -- 评分阈值快照
    ADD COLUMN noise_floor INTEGER;           -- 底噪平均
    ADD COLUMN dist_correction INTEGER;       -- 距离修正量 (mm 可负)
    ADD COLUMN dist_correction_idx INTEGER;   -- 修正表条目
    ADD COLUMN tia_gain_idx INTEGER;          -- TIA 增益挡
    ADD COLUMN retest_count INTEGER;          -- 重测次数
```

---

## 6. 协议 telemetry 帧 (Phase 3, 固件改)

> 跟 `docs/I2_DEBUG_DB.md` 第 5 节"协议帧扩展"的设计**保持一致**, 此处展开字段.

### 帧格式: 紧跟 AA EE 帧之后, 独立 AA ED 帧

```
AA ED                                    ; 头 2B
reject_code        [u8]                  ; 见 3.3.A
seg_count          [u8]                  ; 见 3.3.B
early_stop_idx     [u8]                  ; 0xFF = 未早退
tia_gain_idx       [u8]
drift_max          [u16 BE]
drift_thr          [u16 BE]
score_max          [u16 BE]
score_thr          [u16 BE]
peak_val           [u16 BE]
peak_idx           [u16 BE]
noise_max          [u16 BE]
noise_floor        [u16 BE]
dist_correction    [i16 BE]              ; 可负
dist_correction_idx[u8]
retest_count       [u8]
apd_vol_x100       [u16 BE]
mcu_temp_x10       [i16 BE]
reserved           [4B]
CC FF                                    ; 尾 2B
                                         ; 总长 ≈ 32 字节, 固定
```

### 软件版本 (会话级, 单独命令)

复用 `flash_app.ps1` README 提到的旁支协议 `0x55 0xAA 0xC4`. 上位机连接成功后调一次, 拿到 `sw_version` 写进当前 session.

---

## 7. UI 上怎么用 (浮窗已有功能 + 待加)

### 已有

- 表格行末**异常列**显示 `reject_code` 中文 (饱和 / 漂移 / 累满 / 底噪 / ...) + 染色
- 行末 📝 写备注/打 tag
- 顶部 🔍 筛选 (按 reject_code / 距离 / amp / id 范围)
- 📜 历史模式 + 跨会话查询
- 📂 会话列表 (按项目分组)
- 📥 导出 csv/jsonl/zip

### Phase 2 待加

- 表格新增列: `seg_count` / `score_max` / `drift_max` / `gain` (默认折叠, 点表头展开)
- 顶部条新增: `当前固件版本: 2026-05-12-stepC-v3`
- 浮窗右下角: "对比": 选两个会话/版本, 异常率 side-by-side
- 行点击展开: 显示完整 telemetry (popover 或内嵌)

---

## 8. 仿真路径 (Phase 4 / 留作后续)

> **不在本轮做**, 但导出格式已经为它准备好.

```
DB 导出 jsonl
   ↓ (含 wave_b64 + raw_hex + 全部 telemetry)
   ↓
Python 仿真器 (sim/algo_c.dll, 同源 C 代码 ctypes 加载)
   ↓ 用同一段 wave 跑不同阈值组合
   ↓
对比: 旧固件结果 (DB 字段) vs 新算法结果 (sim 输出)
   ↓
找出阈值的最优区间 → 写回固件 → Phase 3 烧录验证
```

> 这一步不是必需的: 直接在真机上反复 (改 → 烧 → 测) 也能搞, 仿真只是省烧录次数和把环境隔离开.

---

## 9. 落地计划 (按依赖顺序)

| Phase | 内容 | 工作量 | 是否阻塞下一步 |
|---|---|---:|---|
| **1** | 本文档 (你正在看) | 完成 | 不阻塞 |
| **2** | 上位机加列 + UI 展示 + 解析 telemetry frame (固件不发就 NULL) | 1.5h | 不阻塞 (兼容老固件) |
| **2.1** | 加 `firmware_version` / `build_id` 到 session, 连接时自动读 0xC4 | 30min | 同上 |
| **2.2** | 一键 `build + flash + restart unified-tool` PowerShell 脚本 | 30min | 不阻塞 |
| **3** | 固件加 `s_reject` + Step C 内部状态填充, 加 AA ED telemetry 帧发送函数 | 1.5h | 阻塞看到真实 telemetry |
| **3.1** | Keil rebuild | 5min | 阻塞 |
| **3.2** | IAP 烧到设备 (`flash_app.ps1`) | 5min | 阻塞 |
| **3.3** | 实测验证: 浮窗能看到非 NULL 的 reject_code/drift/... | 15min | 阻塞 |
| **4** | (留) 离线仿真接入 | 3h | — |

---

## 10. 检查清单 (回答开始的问题)

> "新加的算法要能在最后的日志这个测距里面体现啊, 不然咋知道是哪个算法有问题呢"

✅ 回答: 通过本文档第 3 节列出的 **18 个新字段** + 已有 8 个字段 = 共 **26 个可观测字段**, 覆盖:

- ✅ **stage 0 (触发判定)**: `front_x10`, `pulse_width`, `noise_max`, `reject_code=NOISE_ONLY/UNCAL_ZERO`
- ✅ **stage 1/2 (Step C 累加)**: `seg_count`, `early_stop_idx`, `drift_max`, `drift_thr`, `score_max`, `score_thr`, `reject_code=DRIFT_ABORT/SEG_LIMIT/EARLY_STOP`
- ✅ **stage 3 (距离校正 + 量程拦截)**: `dist_correction`, `dist_correction_idx`, `reject_code=OUT_OF_RANGE`
- ✅ **接收链路 (前端硬件)**: `noise_floor`, `peak_val`, `tia_gain_idx`, `apd_vol_x100`, `reject_code=SATURATE`
- ✅ **重测策略**: `retest_count`
- ✅ **环境**: `mcu_temp_x10`, `sw_version`

每改算法一处, 都能在表格里看到对应字段的变化, 异常发生时**直接定位到是哪一阶段哪一行代码出了事**.

---

## 11. 文件清单 (读这些就够)

| 文件 | 用途 |
|---|---|
| `docs/I2_DEBUG_SIM_WORKFLOW.md` (本文件) | 整体流程 + 算法可观测性规范 |
| `docs/I2_DEBUG_DB.md` | DB schema + reject_code 设计原稿 |
| `docs/I2_DEBUG_DB_DELIVERY.md` | 上位机功能交付清单 |
| `docs/I2_PROTOCOL.md` | 协议帧底层格式 |
| `docs/I2_INTEGRATION.md` | 上位机集成说明 |
| `tool/README.md` (i2 MCU) | IAP 烧录流程 |
| `core/debug_db.py` | DB 模块 (470 行) |
| `web/js/debug_measure_panel.js` | 调试浮窗前端 |
| `web_api/slipway_api.py` | 条件入库 hook + RPC |
| `Measuring_F_FPGA.c` | 算法主体, 改这里 |

---

**Phase 2 (上位机加 telemetry 解析) 我可以现在开始, 不需要烧固件即可上线 (没收到 AA ED 帧时所有字段 NULL, 不影响兼容性). 你说"开干"我就开始.**
