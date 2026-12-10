# i2 物理对齐后按频率/脉宽补偿记录

日期: 2026-05-25

## 当前结论

本轮先不再把补偿问题归因到 UI 或软件版本。当前思路是:

```text
base_mm = k * point + b_stage
residual_mm = true_mm - base_mm
final_mm = base_mm + correction_mm
```

其中 `k` 是三段共用的物理比例系数，`b_stage` 是每段独立偏移。也就是先做物理对齐，再只对物理对齐后的残差做补偿。

S2 当前看起来物理对齐后已经够好，先保持:

```text
S2: correction_mm = 0
```

S0/S1 再讨论残差补偿。

## 公开方案对照

行业里类似问题一般叫 `range-walk` / `time-walk` compensation。常见形式不是直接对最终距离乱拟合，而是先得到基础距离，再根据回波强弱相关变量补触发时间偏差。

典型形式:

```text
D = c * t / 2
D_final = D_base + compensation(width / TOT / amplitude / range / temperature)
```

固定阈值前沿触发时，触发时间会随幅值变化。用一个简化脉冲模型可写成:

```text
U(t) = A * sin^2(pi * t / (2 * tau))
t_trigger = (2 * tau / pi) * asin(sqrt(Uth / A))
delta_D = c * delta_t / 2
```

工程实现常见几类:

- LUT / 查表补偿
- 分段线性补偿
- 多项式补偿，常见二次、三次，也有更高阶
- 树/规则分段用于发现分叉，最终落地成规则表或 LUT
- NN 可做分析或小型 MLP 固化，但要限制补偿幅度

参考资料:

- Allegro MicroSystems, `ToT Range Walk Correction`: https://www.allegromicro.com/en/insights-and-innovations/technical-documents/p0179-tot-range-walk-correction
- Sensors/MDPI 短距 pulsed ToF 灰度/脉宽修正方向: https://www.mdpi.com/1424-8220/21/24/8492

## 我们当前要验证的形式

建议优先验证这个固件友好的形式:

```text
point = peak 或 front 统一算法输出的物理时间点
base_mm = k * point + b_stage

if stage == S2:
    correction_mm = 0
else:
    correction_mm = f(stage, freq_bin, pulse_width)
    correction_mm = clamp(correction_mm, -limit_mm, +limit_mm)

final_mm = base_mm + correction_mm
```

`freq_bin` 当前按运行时 `freq_raw` 分:

```text
2k:      freq_raw < 3000
3-10k:   3000 <= freq_raw < 10000
>=10k:   freq_raw >= 10000
```

后续可以改成更细的频率桶，比如 500Hz / 1000Hz 一档，但要防止每个桶样本太少。

## 142 会话已跑结果

输入:

```text
session_id = 142
baseline = firmware
physical_point = pickoff
features = freq_raw/1000, pulse_width/100
model = nn_mlp_stage
S2 bypass
target = ±500mm
```

当前几个结果:

```text
stage, clamp=750:
  all_mae = 146.357mm
  all_max = 650.0mm
  p95 = 450.0mm
  <=500mm = 95.43%

stage_freq, clamp=750:
  all_mae = 144.276mm
  all_max = 650.0mm
  p95 = 450.0mm
  <=500mm = 95.43%

stage, clamp=1200:
  all_mae = 75.028mm
  all_max = 592.616mm
  p95 = 200.0mm
  <=500mm = 99.85%

stage_freq, clamp=1200:
  all_mae = 69.257mm
  all_max = 579.732mm
  p95 = 200.0mm
  <=500mm = 99.85%

stage_freq, clamp=1500:
  all_mae = 68.155mm
  all_max = 579.732mm
  p95 = 195.802mm
  <=500mm = 99.85%
```

观察:

- `stage_freq + NN` 比纯 `stage + NN` 更好一点，尤其在高补偿上限时 MAE 更低。
- 最大误差还没压进 ±500mm，主要卡在 S0 低频 2k 的个别点。
- `clamp=750` 太保守时，32.5m 一类点被正向补偿卡住。
- `clamp=1200/1500` 指标明显更好，但是否允许这么大补偿需要硬件验证，不能直接当最终上板结论。

## 当前代码侧记录

已接通/调整过的方向:

- `maxCorrectionMm` 从 UI/API 传入拟合核心，不再固定写死 750。
- `stage_freq` 已按思路升级为可同步 C 的运行时分组方向:
  - 运行时输入仍是 `freq_raw` 和 `pulse_width`
  - S0/S1 可按 `stage + freq_bin` 独立模型
  - S2 仍然旁路，`correction_mm = 0`
- 这条路径已经做过 Python 语法检查，但还没有作为最终方案完整推送 DLL 闭环定版。

## 下一步验证

等算法侧点位/峰值/前沿统一之后，再按这个顺序闭环:

1. 用新算法重新回放 142，确认 `point`、`freq_raw`、`pulse_width` 没有协议/解析错位。
2. 先只看物理对齐:

```text
base_mm = k * point + b_stage
error_base = base_mm - true_mm
```

3. 分 stage 看误差:

```text
S0/S1/S2: MAE, max_abs, p95, <=300, <=500
```

4. S2 如果仍然 max_abs <= 200mm 左右，继续保持不补偿。
5. S0/S1 分别测试:

```text
stage
stage_freq
stage_freq + pulse_width
freq LUT / piecewise linear
small MLP(freq_k, pulse_100)
```

6. 对每个模型同时输出:

```text
Python拟合指标
C推送后DLL回放指标
Python/C correction delta
最差20条记录
```

7. 补偿上限建议先比较:

```text
±750mm
±900mm
±1200mm
```

最终是否超过 ±750mm，要等真实硬件重复采集验证。

