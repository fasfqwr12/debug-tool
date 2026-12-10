# 微影 i2 串口协议说明

> 写作日期: 2026-05-12
> 来源: MCU 固件 `Data_Acquisition.c` / `Measuring_F_FPGA.c` + 官方上位机抓帧 (`slotInsertData` / `slotRefeshWave`).

---

## 1. 串口参数

- 波特率: `115200`
- 数据位: `8`
- 校验: `None`
- 停止位: `1`

---

## 2. 标准单次测距帧 (`55 AA 88`)

### 发送

```
55 AA 88 FF FF FF FF 84
```

### 返回

由 `Serial_distance_Protocol55()` 生成, 固定 8B:

| offset | 字段 | 示例 | 说明 |
|---:|---|---|---|
| 0 | header0 | `55` | 固定 |
| 1 | header1 | `AA` | 固定 |
| 2 | cmd | `88` | `SERIAL_CMD_MEASURE_DIST_SINGLE` |
| 3 | valid | `01` / `00` | `data > 0` 时为 `01`, 否则 `00` |
| 4 | reserved | `FF` | 固定 |
| 5 | dist_hi | — | 距离高字节 |
| 6 | dist_lo | — | 距离低字节 |
| 7 | checksum | — | `sum(buff[0..6]) & 0xFF` |

距离: `dist_mm = (buff[5] << 8) | buff[6]` (big-endian)

用途: 快速测距 / 校验通讯 / 可选滑台高速模式.

---

## 3. 数据采集握手 (`AA EE AF` / `AA EE EB`)

该模式用于拿完整测距结果 + 波形帧.

### 打开数据采集模式

```
TX: AA EE AF 00 00 00 00 00 BB FF
RX: AA EE AF 00 00 00 00 01 BB FF
```

固件路径: `Data_Acquisition.c::Measure_data_acquisition_com_Protocol()`

```c
if(buff[2] == 0xAF) {
    Acquisition_com_pro.state = 1;
    Measure_data_acquisition_Handshake_Protocol(buff[2], 1);
}
```

### 关闭数据采集模式

```
TX: AA EE EB 00 00 00 00 00 BB FF
RX: AA EE EB 00 00 00 00 01 BB FF
```

```c
else if(buff[2] == 0xEB) {
    Acquisition_com_pro.state = 0;
    Measure_data_acquisition_Handshake_Protocol(buff[2], 1);
}
```

---

## 4. 完整测距 + 波形 (`AA EE CC`)

### 发送

```
AA EE CC [stage] 00 00 00 00 BB FF
```

例: 官方上位机日志:

```
w: "aaeecc0000000000bbff"
```

| offset | 字段 | 说明 |
|---:|---|---|
| 0 | `AA` | header0 |
| 1 | `EE` | header1 |
| 2 | `CC` | 单次距离测量(数据采集模式) |
| 3 | `stage` | 阶段/模式, 传入 `Acquisition_com_pro.w_stage` |
| 4..7 | `00 00 00 00` | 预留 |
| 8..9 | `BB FF` | tail |

固件行为:

```c
if(buff[2] == 0xCC) {
    if(Acquisition_com_pro.state == 1) {
        Acquisition_com_pro.w_mode  = 1;
        Acquisition_com_pro.w_stage = buff[3];
        com_info = 1;
    }
}
```

### 返回 (2016B)

由 `Measuring_F_FPGA.c` 测距完成后调用:

```c
measure_acq_tab.dist  = results.Cal_dist;
measure_acq_tab.front = peak_point * 10;
measure_acq_tab.stage = measure_par.measure_stage + 1;
measure_acq_tab.width = pulse_width;
measure_acq_tab.thr   = results.Uncal_dist;
measure_acq_tab.d_len = measure_par.get_num;
measure_acq_tab.d_src = measure_par.buff;

if(Serial_com_pro.dist_measurement_mode == 2) {
    Measure_data_transmit_Protocol(&measure_acq_tab);
}
```

`Measure_data_transmit_Protocol(_Acquisition_tab *tab)` 输出:

```
AA EE
DIST_H DIST_L
WIDTH_H WIDTH_L
STAGE_H STAGE_L
FRONT_H FRONT_L
THR_H THR_L
DLEN_H DLEN_L
WAVE0_H WAVE0_L
...
WAVE999_H WAVE999_L
BB FF
```

### 返回帧字段表

| offset | size | 字段 | 字节序 | 语义 | raw_data 映射建议 |
|---:|---:|---|---|---|---|
| 0 | 1 | `0xAA` | — | 帧头 | — |
| 1 | 1 | `0xEE` | — | 帧头 | — |
| 2 | 2 | `dist` | BE u16 | `results.Cal_dist`, 校准距离 **dm (1/10 m)**, 上位机 ×10 → mm | `actual`, `cal_dist_mm`, `distance_mm` |
| 4 | 2 | `width` | BE u16 | `pulse_width` | `pulse_width`, `width` |
| 6 | 2 | `stage` | BE u16 | `measure_par.measure_stage + 1` | `stage`, `measure_stage` |
| 8 | 2 | `front` | BE u16 | `peak_point * 10` | `front_x10`, `peak_point_x10` |
| 10 | 2 | `thr` | BE u16 | `results.Uncal_dist`, 未校准距离 **dm**, 上位机 ×10 → mm | `uncal_dist_mm` |
| 12 | 2 | `d_len` | BE u16 | 波形点数, 通常 `1000` | `wave_count` |
| 14 | `2*d_len` | `d_src[]` | BE u16[] | `measure_par.buff`, 原始波形 | `wave_b64`, `amplitude`, `peak_index` |
| `14+2*d_len` | 2 | `BB FF` | — | 帧尾 | — |

> **距离单位说明 (重要, 早期版本写"mm"是错的)**:
> 固件 `Measuring_MS1003.c` 中 `results.Uncal_dist = res_buff / RES_Tref * 375`,
> 实测量级是 dm (1/10 m). raw=550 ↔ 真实 5.5 m, raw=22 ↔ 0.22 m.
> 上位机 `WeiyingI2WaveConfig.distance_scale_mm` 默认 `10.0`, 即 raw × 10 = mm.
> 浮窗有"倍率"输入框可临时覆盖, 不改后端默认.

若 `d_len=1000`, 总长度:

```
2(header) + 6*2(meta) + 1000*2(wave) + 2(tail) = 2016 bytes
```

### 官方抓帧例子解析

抓帧头:

```
aa ee 00 19 01 9a 00 01 00 25 00 21 03 e8 ... bb ff
```

解析:

| 字段 | hex | dec |
|---|---:|---:|
| `dist` | `0019` | 25 mm |
| `width` | `019a` | 410 |
| `stage` | `0001` | 1 |
| `front` | `0025` | 37 (peak_point=3.7) |
| `thr` | `0021` | 33 mm (uncal_dist) |
| `d_len` | `03e8` | 1000 |

波形前 20 点 (BE u16):

```
0, 19, 19, 71, 151, 167, 137, 94, 59, 33,
19, 10, 6, 5, 4, 4, 5, 4, 5, 5, ...
```

---

## 5. 微影 `AA BB` 调试帧 (`Measure_data_transmit_weiying`)

该路径由：

```c
if(Serial_com_pro.dist_measurement_mode == 3) {
    Measure_data_transmit_weiying(&measure_acq_tab);
}
```

触发。现场需要兼容三种版本：

### 5.1 老 12B 精简帧

```
AA BB 06 DIST_H DIST_L WIDTH_H WIDTH_L STAGE_H STAGE_L 00 BB AA
```

只带距离/脉宽/stage，不带波形。

### 5.2 38B telemetry 帧

```
AA BB 1E VER ... MCU_TEMP_X10 BB AA
```

带调试字段，但不带 `d_len/wave[]`。

### 5.3 当前正式长帧: telemetry + wave

```
AA BB 22
VER
DIST_H DIST_L
WIDTH_H WIDTH_L
STAGE_H STAGE_L
FRONT_H FRONT_L
THR_H THR_L
STOP_REASON
ACTUAL_SEG_COUNT
RESERVED
00
DRIFT_H DRIFT_L
ANCHOR_POS_H ANCHOR_POS_L
PEAK_POS_H PEAK_POS_L
PEAK_VAL_H PEAK_VAL_L
NOISE_MAX_H NOISE_MAX_L
FREQ_RAW_H FREQ_RAW_L
ADD_NUM_WAVE_H ADD_NUM_WAVE_L
APD_VOL_H APD_VOL_L
MCU_TEMP_X10_H MCU_TEMP_X10_L
DLEN_H DLEN_L
WAVE0_H WAVE0_L
...
WAVEN_H WAVEN_L
BB AA
```

其中：

| 字段 | 说明 |
|---|---|
| `dist` | 校准距离，dm，UI 侧按 `raw * 10 => mm` |
| `width` | 脉宽 |
| `stage` | 测量阶段 |
| `front` | `peak_point * 10` |
| `thr` | 未校准距离 |
| `stop_reason` | 停止原因 |
| `actual_seg_count` | 实际累加段数 |
| `drift` | 峰位漂移 |
| `anchor_pos` | 首段峰位 |
| `peak_pos` | 最终峰位 |
| `peak_val` | 最终峰值 |
| `noise_max` | 最终噪声上界 |
| `freq_raw` | 原始频率字 |
| `add_num_wave` | 等效累加次数 |
| `apd_vol` | APD 采样值 |
| `mcu_temp_x10` | MCU 温度 x10 |
| `d_len` | 波形点数 |
| `d_src[]` | 原始波形，BE u16[] |

结论：

> 当前 `AA BB` 新协议已经不是“精简帧无波形”，而是“调试参数 + 波形”的正式调试帧。

---

## 6. unified-tool 解析建议

Profile kind:

- `weiying_i2_wave` 用于 `AA EE`
- `weiying_i2_compact` 用于 `AA BB`

Provider 接收逻辑:

1. 若未 handshake 或每次首次 connect: 发送 `AA EE AF 00 00 00 00 00 BB FF`, 等 10B ack
2. 发送 `AA EE CC <stage> 00 00 00 00 BB FF`
3. 串口读流, 状态机找 `AA EE`, 然后读至少 14B 头, 从 offset 12 得 `d_len`
4. 计算总长 `2 + 12 + 2*d_len + 2`, 等足帧尾 `BB FF`
5. 解析 BE u16 字段
6. 从 wave 计算:
   - `amplitude = max(wave)`
   - `peak_index = argmax(wave)`
   - `noise_floor = median/wave tail mean` (可后续优化)
   - `quality_x1000 = simple_snr_score` (可后续替换 MCU/算法分数)
7. `AA BB` provider 需兼容：
   - 老 12B `AA BB 06`
   - 38B `AA BB 1E`
   - 新长帧 `AA BB 22 + d_len + wave[]`
8. 返回 `distance_mm=dist`, `raw` 或 `extra` 携带 JSON:

```json
{
  "actual": 25,
  "cal_dist_mm": 25,
  "uncal_dist_mm": 33,
  "pulse_width": 410,
  "stage": 1,
  "front_x10": 37,
  "wave_count": 1000,
  "amplitude": 167,
  "peak_index": 5,
  "quality_x1000": 1000,
  "wave_b64": "..."
}
```

---

## 7. 与滑台报告字段对应

| i2 字段 | 写入 `data_points.raw_data` | 报告页效果 |
|---|---|---|
| `dist` | `actual`, `cal_dist_mm` | 测量值 / 误差 / 趋势 |
| `width` | `pulse_width`, `width` | 后续可加列 |
| `stage` | `stage`, `measure_stage` | 后续可加 chip |
| `front` | `front_x10`, `peak_point_x10` | 后续可加列 |
| `thr` | `uncal_dist_mm` | 后续可加列 |
| `max(wave)` | `amplitude` | 幅值列 / 趋势 |
| `argmax(wave)` | `peak_index` | 波形弹窗标记峰值 |
| wave bytes | `wave_b64` | 波形弹窗 Chart.js |
