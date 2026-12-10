# 枪瞄 HUD 仿真器 设计规范 (J57AA Scope HUD Spec)

> 版本: v1.0
> 日期: 2026-06-15
> 适用: `web/pages/scope_hud.html`
> 对标竞品: Burris Eliminator 6 4-20x52mm
> 资料来源: [burrisoptics.com/eliminator-6-4-20x52mm](https://www.burrisoptics.com/riflescopes/eliminator-6-4-20x52mm) 官方原文 + 本地 `competitor_burris_e6/` 资料

本文档是 scope_hud 页面 UI 重做的唯一依据。任何视觉/字段/交互改动必须先回查本文档。

---

## 1. 工具定位（三层目的）

scope_hud 不是给终端猎人的产品，是 J57AA 瞄具研发期的**调试 + 原型**工具。同时承担三层职责：

### 1.1 协议层 —— 验证 BLE 显示协议链路
对应固件 `bsp_ble_protocol.c` 的 `FE FF FF FE ... EF FF FF EF` 帧体系。前端调用：
- `scope_read_sensor` → 解析 20B 环境数据帧（海拔/温度/湿度/气压）
- `scope_read_measurement` → 监听 33B 测量结果帧（距离/电量/风偏/俯仰/弹降）
- `scope_ballistic_solve` → 发 52B 弹道查询帧，收 23B 偏移量回复

### 1.2 算法层 —— 调本地 C 弹道引擎
`scope_ballistic_solve_local` 调用 [core/algo_c/ballistics/ballistics_core.c](../core/algo_c/ballistics/ballistics_core.c)。该 C 引擎最终要移植到 J57AA 主控 MCU，上位机先做可视化测试床。

### 1.3 UI/UX 层 —— J57AA 产品 App 主界面原型
未来 J57AA 配套手机 App 的主界面形态对标 BurrisConnect + Eliminator 6 HUD。scope_hud 是它的可交互原型。

**关键差异**：产品版只给猎人看精简数据；工具版必须额外暴露原始帧和算法中间结果。但主视图必须保持产品级的简洁。

---

## 2. 竞品分析（Burris Eliminator 6）

### 2.1 官方原文（逐字引用）

> "The Eliminator 6 presents **up to 10 data points** in the HUD. This information is **divided into zones** that can be turned on or off at the shooter's preference via the Burris Connect app. **The ranged distance and wind hold value can also be swapped** per the user's preference."

> "Available for display in the HUD are **bullet velocity** and **bullet energy** **at the ranged distance**. ... the scope also offers a **Shotcall Indicator**. The SCI will display an **'X'** if the user-defined ballistic terminal performance is inadequate at the ranged distance."

> "The digital DOPE card works with the scope's illuminated **X177 reticle** to display the **precise holdover aiming point** for the ranged distance. Combined with the reticle's **windage hold-off points**, the Eliminator 6 offers a massive **177 aim points** with **1/5 MOA precision**."

> "The Eliminator 6 features a built-in **thermometer, barometer, and inclinometer**, automatically measuring **density altitude** (which can also be manually selected)."

### 2.2 竞品核心特征

| 特征 | 说明 |
|---|---|
| HUD 数据点 | 最多 10 个，分区可由 App 开关 |
| DIST / WIND 互换 | 位置可换（左撇子射手友好） |
| VEL / ENERGY | 是"测距点处"的剩余值，不是枪口值 |
| Shotcall Indicator (SCI) | 超出伦理射程时**直接在分划板显示 X**，不是独立警告框 |
| X177 分划板 | 177 个 LED 发光点 = 垂直 holdover × 水平 windage 网格 |
| 点亮逻辑 | 测距后对应距离的 holdover 点亮，多 profile 时最多 4 点同亮 |
| 精度 | 1/5 MOA |
| 放大倍率 | 4-20x 变倍，点视觉间距随倍率压缩（物理位置不动） |
| 传感器 | 温度计 + 气压计 + 倾角计，自动算 DA |
| 配置入口 | BurrisConnect App，蓝牙同步 internal DOPE card |
| 测距范围 | 反射目标 2000yd，鹿皮 1400yd |

### 2.3 竞品交互流程（必学）

```
[在家]
  BurrisConnect App 建 profile（弹种/BC/初速/弹重/弹道模型/基线/归零/SCI阈值）
  ↓ 蓝牙同步
  瞄具内部生成 DOPE card

[猎场]
  开镜 → 分划板对准目标
  ↓
  按测距键（1秒内完成）
  ↓
  HUD 显示 DIST + WIND + ANGLE
  X177 对应距离的 holdover 点自动亮起
  ↓
  射手用亮点对准目标 → 扣扳机
  ↓
  若 ENERGY < SCI阈值 → 分划板中心显示 X（别打）
```

**竞品精髓**：用户只做"对准 + 扣扳机"，所有计算 1 秒内自动完成。

---

## 3. UI 布局规范

### 3.1 整体结构（核心：目镜占满，不是卡片网格）

**错误版本**（之前做错的）：上半数据卡片网格 + 下半点阵分两块。
**正确版本**：整个屏幕就是圆形目镜视野，HUD 文字像 overlay 贴在视野上下两端，X177 点阵在中央。

```
┌──────────────────────────────────────────┐
│ [ELIMINATOR·J57AA] [SIM/REAL] [BLE] [▶测距]│ 顶部工具条 (薄)
├──────────────────────────────────────────┤
│                                          │
│        ╭─── 圆形目镜视野 ───╮           │
│        │ ┌─ 上贴边条 ─┐     │           │
│        │ │DIST 387  WIND 2.3│            │
│        │ │ANGLE 15°         │           │
│        │ └────────────┘     │           │
│        │      ┼              │           │
│        │    ● ● ●            │           │
│        │  ● ─╪─ ●  ← 亮起    │  X177    │
│        │    ● ● ●            │   点阵    │
│        │      ●              │           │
│        │ ┌─ 下贴边条 ─┐     │           │
│        │ │T72 P29.92 DA4500│            │
│        │ │V2800 E1200 B3/3 │           │
│        │ └────────────┘     │           │
│        ╰────────────────────╯           │
│                                          │
├──────────────────────────────────────────┤
│ ▼ 参数控制 / 弹道解算详情（可折叠抽屉）   │ 底部抽屉 (默认收起)
└──────────────────────────────────────────┘
```

### 3.2 视觉规范

| 元素 | 规格 |
|---|---|
| 主色调 | Burris 红 `#e8453c`（不是纯 `#ff0000`，带橙调） |
| HUD 文字色 | `#ff5040` 配 3 层 LED 辉光阴影 |
| 背景层 | 目镜外 `#02050a`；目镜内径向暗角到中心黑 |
| 字体 | HUD 数字 `Consolas / Menlo / SF Mono` 等宽 |
| DIST 字号 | 最大，34-48px，weight 800 |
| WIND/ANGLE | 次大，22-26px，weight 700 |
| 底部条字段 | 14-16px，weight 600 |
| 标签字号 | 9-10px，letter-spacing 1.5-2px，uppercase |
| 目镜边框 | 圆形 + 内阴影 + 金属拉丝质感（conic-gradient） |
| 点阵点（暗）| 6px 圆点，灰 0.18 透明 |
| 点阵点（亮）| 10px 圆点 + 红光晕（box-shadow 三层） |
| 扫描动画 | 测距时水平激光线 1.2s 上下扫一次 |

### 3.3 目镜内 HUD 条布局

**上贴边条**（视野顶部 8-12% 位置）：
```
[DIST 387m]  [WIND 2.3mil]  [ANGLE 15°]
```
- DIST 与 WIND 位置可通过开关互换（学竞品左撇子友好）
- DIST 单元红色高亮 + 红背景（primary cell）
- 数字右侧紧跟小号单位（m / mil / °）

**下贴边条**（视野底部 12-18% 位置）：
```
T72°F  P29.92  DA4500ft
V2800fps  E1200J  B3/3
```
- 单行排不下时分两行
- ENERGY 单元在接近 SCI 阈值时变橙，超阈值变红
- BATT 用 icon + 等级（不用百分比，瞄具只有 3 档：低/中/满）

---

## 4. 字段清单（10 个，对齐竞品）

| # | 字段 | 单位（公制） | 单位（英制） | 来源 | 出现位置 |
|---|---|---|---|---|---|
| 1 | **DIST** 距离 | m | yd | 激光测距 / 滑块模拟 | 上条 primary |
| 2 | **WIND** 风偏保持 | mil | MOA | 弹道解算输出 | 上条 |
| 3 | **ANGLE** 射角 | ° | ° | inclinometer / 滑块 | 上条 |
| 4 | **TEMP** 温度 | ℃ | °F | SHT40 传感器 | 下条 |
| 5 | **PRESS** 气压 | hPa | inHg | BMP388 传感器 | 下条 |
| 6 | **DA** 密度高度 | m | ft | 自动算 / 手动覆盖 | 下条 |
| 7 | **VEL** 末速度（测距点处）| m/s | fps | 弹道引擎输出 | 下条 |
| 8 | **ENERGY** 动能（测距点处）| J | ft·lb | 由 VEL + 弹重算 | 下条（SCI 判定） |
| 9 | **HOLD** 垂直保持 | 不显示数字，靠亮点位置 | — | X177 点亮 | 中央点阵 |
| 10 | **BATT** 电量 | 3 档 icon | — | measurement 帧上报 | 角落 |

**字段开关**：每个字段可单独显隐（学竞品分区开关），存在 localStorage。

---

## 5. X177 分划板点阵规范

### 5.1 点阵几何

- **总数**：177 个发光点（中心 1 + 上下对称共 177）
- **分布**：菱形网格，中心断口留给十字主线
- **每个点对应一个距离档**：5m ~ 1500m，约 8-10m 一档
- **十字主线**：水平 + 垂直，中心 24px 范围断口（让位点阵）
- **中心精瞄点**：14px 细十字，半透明白

### 5.2 点亮逻辑

- 测距后调 `_activateDot(range)`
- 找到距离档最接近 range 的点 → 加 `.lit` class（红光晕）
- 多 profile 激活时（未来扩展）：最多 4 点同亮，次要点用 `.lit-multi`（橙色）
- 亮点旁浮出 `HOLD 387m` 小标签

### 5.3 放大倍率光学特性

- 滑块 4x-20x
- 改变倍率时整个点阵 `transform: scale(4/zoom)`
- 4x = scale 1.0（点间距最大）
- 20x = scale 0.2（点压缩到中心附近）
- **物理距离档不变，只是视觉间距变**

### 5.4 Shotcall 显示规则

- **不是独立警告条**，是分划板中心叠加一个大号 `✕`
- 触发条件：`ENERGY_at_dist < SCI_threshold` （用户可设，默认 1000J）
- 或 `DIST > 最大测距范围`（默认 1500m）
- 显示时 X 用红色 + 强辉光 + 0.8s 闪烁动画
- 同时 ENERGY 单元格变红

---

## 6. 参数体系（三层，学竞品）

### 6.1 第 1 层：Profile（弹药配置，对应 BurrisConnect App）

存于 localStorage，可多组切换。每组字段：

| 字段 | key | 默认值 | 说明 |
|---|---|---|---|
| Profile 名 | `ammo` | DA_556 | 用户命名 |
| 弹道系数 | `bc` | 0.480 | 无量纲 |
| 弹道模型 | `model` | G7 | G1/G2/GA/G5/G6/G7/G8/GL |
| 枪口初速 | `velocity_ms` | 850 | m/s |
| 弹头重量 | `bullet_weight_g` | 4.0 | g（用于算动能） |
| 基线高度 | `baseline_mm` | 20 | sight height |
| 归零距离 | `zero_range_m` | 100 | m |
| SCI 阈值 | `shotcall_j` | 1000 | J（伦理射程动能下限） |

**多 profile 管理**：
- 顶部加 profile 切换下拉（DA_556 / HP_308 / ...）
- 每个改动自动存当前 profile
- "导出"按钮可生成 JSON，模拟蓝牙同步给瞄具

### 6.2 第 2 层：环境（对应瞄具传感器）

| 字段 | key | 默认值 | 传感器 |
|---|---|---|---|
| 海拔 | `altitude_m` | 200 | BMP388 推算 |
| 温度 | `temp_c` | 25 | SHT40 |
| 湿度 | `humidity_pct` | 50 | SHT40 |
| 气压 | `pressure_pa` | 101325 | BMP388 |
| 密度高度 | `da_m` | 自动算 | 派生量 |

**REAL 模式**：从 `scope_read_sensor` 拉真值覆盖
**SIM 模式**：手填，DA 自动算也可手动覆盖

### 6.3 第 3 层：目标（现场操作）

| 字段 | key | 范围 | 说明 |
|---|---|---|---|
| 目标距离 | `range_m` | 5-2000 | 滑块，模拟测距 |
| 射角 | `angle_deg` | -60 ~ 60 | 滑块，模拟倾角 |
| 纵风 | `head_wind_ms` | -20 ~ 20 | 滑块 |
| 横风 | `cross_wind_ms` | -20 ~ 20 | 滑块 |
| 放大倍率 | `zoom` | 4-20 | 滑块 |

"测距"按钮（▶）：SIM 模式下随机扰动距离模拟实测，REAL 模式下调用 `scope_read_measurement` 拉真值。

---

## 7. 计算公式

### 7.1 密度高度（DA）

```
ISA_temp = 15 - 0.0065 × altitude_m
DA_m = altitude_m + 120 × (ISA_temp - actual_temp_c)
```

简化公式，满足工程精度。高级模式可换完整 NASA 标准大气模型。

### 7.2 弹头动能（在测距点处）

```
ENERGY_j = 0.5 × (bullet_weight_g / 1000) × VEL_at_dist_ms²
```

VEL_at_dist 由 `scope_ballistic_solve_local` 输出的 `final_velocity_ms` 给出。

### 7.3 Shotcall 判定

```
if (ENERGY_j < shotcall_j) OR (range_m > MAX_RANGE):
    show X on reticle center
```

### 7.4 水平距离（cos 修正）

```
HORIZ_m = range_m × cos(angle_deg × π / 180)
```

用于显示"水平等效距离"（高级用户参考）。

---

## 8. 单位制

顶部 METRIC / IMPERIAL 切换开关。一次切换全字段联动：

| 量 | METRIC | IMPERIAL | 换算 |
|---|---|---|---|
| 距离 | m | yd | ×1.09361 |
| 速度 | m/s | fps | ×3.28084 |
| 风速 | m/s | mph | ×2.23694 |
| 气压 | hPa | inHg | ÷33.8639 |
| 密度高度 | m | ft | ×3.28084 |
| 温度 | ℃ | °F | ×1.8 + 32 |
| 动能 | J | ft·lb | ×0.73756 |
| 弹重 | g | gr | ×15.4324 |

---

## 9. 调试增强（工具独有，竞品没有）

为不影响主视图简洁性，全部放进折叠抽屉深处。

### 9.1 原始协议帧 hex
显示最近一次 `scope_read_sensor` / `scope_read_measurement` 的 raw hex，便于对照固件帧格式。

### 9.2 算法中间结果
显示 `scope_ballistic_solve_local` 返回的：
- `h_offset_mm` / `v_offset_mm`（水平/垂直偏移）
- `x_offset_px` / `y_offset_px`（显示器像素坐标）
- `time_s`（飞行时间）
- `final_velocity_ms`（末速度）

### 9.3 本地 C 引擎管理
- "重载 DLL" 按钮（调 `scope_ballistic_core_build`）
- 显示当前 DLL 版本/编译时间

### 9.4 仿真/真机切换
- SIM：所有输入手填，本地 C 引擎解算
- REAL：BLE 连接真机，从瞄具拉实测数据

---

## 10. 接口契约（必须保留，不能动）

scope_hud 页面依赖的后端 API，重做时必须保持调用不变：

| API 方法 | 用途 | 返回关键字段 |
|---|---|---|
| `debug_get_status` | 检查连接状态 | `connected` / `port` |
| `debug_connect_ble` | BLE 连接瞄具 | `success` / `port` |
| `scope_read_sensor` | 读环境传感器 | `sensor.{altitude_m, temperature_c, humidity_pct, pressure_pa}` |
| `scope_read_measurement` | 监听测距结果 | `measurement.{distance_m, battery, windage_correction, ...}` |
| `scope_ballistic_solve_local` | 本地 C 弹道解算 | `result.{h_offset_mm, v_offset_mm, x_offset_px, y_offset_px, time_s, final_velocity_ms, windage_mil, elevation_mil}` |
| `scope_ballistic_core_build` | 重载本地 DLL | `success` |

前端对象 `window.ScopeHUD` 暴露的方法（外部调用，不能改名）：
- `init()` / `deactivate()`
- `setMode(mode)` / `setUnits(sys)`
- `connectBLE()` / `toggleRanging()` / `resetDefaults()`
- `updateHUD()` / `onRangeSlide()` / `onZoomSlide()` / `toggleControls()`

DOM ID 前缀统一 `hud-`，已有外部依赖的 ID 不能改：
`hud-p-ammo` / `hud-p-bc` / `hud-p-model` / `hud-p-velocity` / `hud-p-baseline` / `hud-p-zero` / `hud-p-altitude` / `hud-p-temp` / `hud-p-humid` / `hud-p-press` / `hud-s-range` / `hud-s-angle` / `hud-s-hwind` / `hud-s-cwind` / `hud-p-focal` / `hud-p-pixel` / `hud-p-detw` / `hud-p-deth` / `hud-p-dispw` / `hud-p-disp` 等。

---

## 11. 实现检查清单

重做完成后必须逐项验证：

- [ ] 主视图是圆形目镜占满，不是数据卡片网格
- [ ] HUD 文字贴在目镜视野上下边，不是独立区块
- [ ] 10 个字段全部能显示，可独立开关
- [ ] DIST/WIND 互换开关有效
- [ ] X177 点阵 177 个点，菱形分布
- [ ] 测距后对应距离的 holdover 点亮起 + HOLD 标签
- [ ] 放大倍率滑块改变点阵视觉间距（scale 变换）
- [ ] Shotcall 触发时分划板中心显示 X（不是独立警告条）
- [ ] ENERGY 单元接近阈值变橙，超阈值变红
- [ ] Profile 多组切换 + 自动存 localStorage
- [ ] METRIC/IMPERIAL 单位切换全字段联动
- [ ] 顶部 SIM/REAL 切换
- [ ] 抽屉默认收起，主视图干净
- [ ] 抽屉深处有原始 hex / 算法中间值 / DLL 重载
- [ ] 所有 API 调用不变（10 节列表）
- [ ] 所有 DOM ID 不变（10 节列表）
- [ ] 测距扫描线动画 1.2s 一周期
- [ ] 字体：HUD 数字 Consolas 等宽
- [ ] 配色：Burris 红 #e8453c 主调
- [ ] 响应式：窄屏（<720px）布局自适应

---

## 12. 变更记录

| 日期 | 版本 | 变更 |
|---|---|---|
| 2026-06-15 | v1.0 | 初版，基于竞品官网原文 + Burris_Eliminator_6_使用流程图解_FINAL.docx 整理 |
