# MCU 协议与上位机解析对应说明

本文整理当前微影 i2 MCU 固件里实际存在的测距/采集协议，以及 unified-tool 里对应的解析方式、适用场景和兼容边界。

主要依据：

- MCU 协议入口：
  - [Serial_Measure.c](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/device/Com_protocol/Serial_Measure/Serial_Measure.c>)
  - [Serial_Measure.h](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/device/Com_protocol/Serial_Measure/Serial_Measure.h>)
- MCU 测距主流程：
  - [Measuring_F_FPGA.c](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/Measuring/Measuring_F_FPGA.c>)
  - [I2_Debug_Switch.h](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/application/I2_Debug_Switch.h>)
- MCU 数据采集回包：
  - [Data_Acquisition.c](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/device/Com_protocol/Data_Acquisition/Data_Acquisition.c>)
- 上位机解析：
  - [weiying_i2.py](</E:/phase1/debug_toll/unified-tool/core/measure_providers/weiying_i2.py>)
  - [runtime/data/settings.json](</E:/phase1/debug_toll/unified-tool/runtime/data/settings.json>)

## 1. 先说结论

当前固件里至少有三类测距相关协议：

1. 普通串口测距协议
2. `AA EE ... BB FF` 数据采集协议
3. `AA BB ... BB AA` 微影自定义调试协议

其中：

- `AA EE` 和 `AA BB` 已经接入 unified-tool 的外部测距解析链
- 老普通测距协议还没有完整做成 unified-tool 的独立 provider

## 2. MCU 串口状态字段

MCU 用 `_Serial_measure_protocol` 保存串口测距状态，关键字段在 [Serial_Measure.h:86](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/device/Com_protocol/Serial_Measure/Serial_Measure.h:86>)：

- `distance_measurement`
  - `0`: 空闲
  - `1`: 单次
  - `2`: 连续
  - `3`: 停止
- `dist_measurement_mode`
  - `1`: 普通测距协议
  - `2`: 数据采集协议
  - `3`: 微影调试协议
- `dist_measurement_stage`
  - 测距阶段，通常用于 `stage0/stage1/stage2`
- `serial_com_type`
  - 普通串口协议变体

这几个字段决定了后续 `measured_distance()` 走哪条路径。

## 3. 普通串口测距协议

### 3.1 普通单次/连续命令

在 [Serial_Measure.c:1230](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/device/Com_protocol/Serial_Measure/Serial_Measure.c:1230>) 附近：

- `SERIAL_CMD_MEASURE_DIST_SINGLE`
  - `distance_measurement = 1`
  - `dist_measurement_mode = 1`
- `SERIAL_CMD_MEASURE_DIST_CONTINUOUS`
  - `distance_measurement = 2`
  - `dist_measurement_mode = 1`
- `SERIAL_CMD_MEASURE_DIST_CONT_STOP`
  - `distance_measurement = 3`
  - `dist_measurement_mode = 1`

### 3.2 普通回包格式

普通单次距离返回由 [Serial_distance_Protocol](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/device/Com_protocol/Serial_Measure/Serial_Measure.c:540>) 或 [Serial_distance_Protocol55](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/device/Com_protocol/Serial_Measure/Serial_Measure.c:575>) 生成：

- `0xFB ...`
- `0x55 0xAA ...`

这两类回包的特点是：

- 只关注距离结果
- 不带完整波形
- 更偏量产/普通用户态测距

### 3.3 unified-tool 当前兼容情况

这类“老普通测距协议”当前没有作为外部测距协议库里的独立 provider 明确落地。
所以它不是“不能接”，而是：

- 当前工具主要没有把它做成单独的解析器入口
- 更多是用来服务固件原有串口链路，不是现在外部测距调试主链

## 4. `AA EE ... BB FF` 数据采集协议

### 4.1 MCU 收命令入口

在 [Serial_Measure.c:1272](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/device/Com_protocol/Serial_Measure/Serial_Measure.c:1272>) 开始解析 `AA EE` 帧。

最关键的是 `cmd = 0xCC`：

- `distance_measurement = 1`
- `dist_measurement_mode = 2`
- `dist_measurement_stage = buff[3]`

也就是：

```text
AA EE CC [stage] 00 00 00 00 BB FF
```

例如当前上位机常用：

```text
AA EE CC 02 00 00 00 00 BB FF
```

表示：

- mode = 2
- stage = 2

### 4.2 与强制 Stage2 的关系

当前固件里：

- `__TESTCFG_DATA_ACQ_EN__ = 1`，见 [test_config.h](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/external/test_config.h:15>)
- `MEAS_SYNC_STAGE2_DIRECT = 1`，见 [Measuring_F_FPGA.c:42](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/Measuring/Measuring_F_FPGA.c:42>)

因此在 [Measuring_F_FPGA.c:1371](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/Measuring/Measuring_F_FPGA.c:1371>)：

- 只要 `(mode == 2 || mode == 3) && stage == 2`
- 就会 `dispatch -> FORCE_STAGE2`

所以：

`AA EE CC 02 ...`

不是“正常自动量产测距”，而是：

- 明确进入调试/采集链
- 并且会直接强制进 stage2

### 4.3 当前 force stage2 实际走什么

虽然入口是新的 sync direct，但当前编译配置里 [I2_Debug_Switch.h:66](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/application/I2_Debug_Switch.h:66>)：

```c
#define I2_MEAS_STAGE2_LEGACY_ONE 1
```

因此在 [Measuring_F_FPGA.c:1431](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/Measuring/Measuring_F_FPGA.c:1431>) 实际优先走的是：

- `force_stage2 route=legacy_pipe`

也就是：

- 调试入口
- 强制 stage2
- 老接口拆段兼容路径

### 4.4 `AA EE` 回包格式

测距完成后，在 [Measuring_F_FPGA.c:2150](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/Measuring/Measuring_F_FPGA.c:2150>)：

- 如果 `dist_measurement_mode == 2`
- 调用 `Measure_data_transmit_Protocol(&ctx->measure_acq_tab)`

其结构在 [Data_Acquisition.c:146](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/device/Com_protocol/Data_Acquisition/Data_Acquisition.c:146>)：

```text
AA EE
dist(2B)
width(2B)
stage(2B)
front(2B)
thr(2B)
d_len(2B)
wave[0..d_len-1] (每点 2B, BE)
BB FF
```

字段含义：

- `dist`
  - 校准距离
- `width`
  - 脉宽
- `stage`
  - 实际测量阶段
- `front`
  - 峰位相关字段
- `thr`
  - 未校准距离或阈值相关量
- `d_len`
  - 波形点数
- `wave`
  - 原始波形数据

### 4.5 上位机如何解析 `AA EE`

unified-tool 里由 [weiying_i2.py](</E:/phase1/debug_toll/unified-tool/core/measure_providers/weiying_i2.py>) 解析。

关键配置类：

- `WeiyingI2WaveConfig`

关键流程：

1. 可选先发握手
   - 默认握手：`AA EE AF 00 00 00 00 00 BB FF`
2. 再发测距命令
   - 默认按 `stage` 生成 `AA EE CC [stage] ... BB FF`
3. 从串口流中找 `AA EE`
4. 先读固定头
5. 从 offset 12 取 `d_len`
6. 再按 `16 + 2 * d_len` 取完整帧
7. 解析字段并提取波形

关键函数：

- `_extract_wave_frame`
- `_parse_wave_frame`
- `weiying_i2_wave_measure_once`

目前 `runtime/data/settings.json` 里的默认 profile 是：

- `weiying_i2_wave_default`
- `handshake_hex = AA EE AF ...`
- `poll_hex = AA EE CC 02 ...`

也就是上位机当前默认把它当成：

- 微影 i2 完整波形协议
- 且默认走 stage2 调试测量

## 5. `AA BB ... BB AA` 微影自定义调试协议

### 5.1 MCU 收命令入口

在 [Serial_Measure.c:1345](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/device/Com_protocol/Serial_Measure/Serial_Measure.c:1345>)：

- 头尾为 `AA BB ... BB AA`

如果：

- `buff[2] == 0x01`

则：

- `distance_measurement = 1`
- `dist_measurement_mode = 3`
- `dist_measurement_stage = buff[3]`

即：

```text
AA BB 01 [stage] 00 00 00 00 BB AA
```

### 5.2 与强制 Stage2 的关系

因为 [Measuring_F_FPGA.c:1373](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/Measuring/Measuring_F_FPGA.c:1373>) 的分发条件写的是：

- `(mode == 2 || mode == 3) && stage == 2`

所以 `AA BB` 若指定 `stage=2`，同样会：

- 强制进 stage2
- 走调试测距逻辑

### 5.3 `AA BB` 回包格式

在 [Measuring_F_FPGA.c:2154](</E:/tof/微影i2/MCU_研发_YUAN_F_9501-000-02171_MCU/components/Measuring/Measuring_F_FPGA.c:2154>)：

- 如果 `dist_measurement_mode == 3`
- 调用 `Measure_data_transmit_weiying(&ctx->measure_acq_tab)`

现场兼容的 `AA BB` 回包并不只一种，而是至少三种：

1. 老 12B 精简帧
2. 38B telemetry 帧
3. 长帧 telemetry + wave

这部分上位机已经在解析器里兼容了。

### 5.4 上位机如何解析 `AA BB`

同样还是在 [weiying_i2.py](</E:/phase1/debug_toll/unified-tool/core/measure_providers/weiying_i2.py>) 中完成。

关键函数：

- `_extract_compact_frame`
- `_parse_compact_frame`
- `weiying_i2_compact_measure_once`

它能识别：

1. `AA BB 06 ... BB AA`
2. `AA BB 1E ... BB AA`
3. `AA BB 22 ... d_len wave[] ... BB AA`

当前 `runtime/data/settings.json` 默认 profile：

- `weiying_i2_compact_default`
- `cmd_hex = AA BB 01 00 00 00 00 00 BB AA`

## 6. unified-tool 当前已接入的 provider

目前外部测距协议库里主要有这些 kind：

- `l1_ascii`
- `modbus_rtu`
- `weiying_i2_compact`
- `weiying_i2_wave`

当前实际配置见 [runtime/data/settings.json](</E:/phase1/debug_toll/unified-tool/runtime/data/settings.json>)。

它们大致对应：

- `l1_ascii`
  - 文本命令/文本回包
- `modbus_rtu`
  - 工业寄存器轮询
- `weiying_i2_wave`
  - `AA EE` 完整波形
- `weiying_i2_compact`
  - `AA BB` 微影调试帧

## 7. 当前哪些“已经兼容解析”

### 7.1 已经兼容得比较完整的

- `AA EE ... BB FF`
- `AA BB ... BB AA`
- ASCII
- Modbus RTU

### 7.2 还没有做成独立 provider 的

- MCU 老普通测距返回协议：
  - `0xFB ...`
  - `0x55 0xAA ...`

它们在固件里存在，但当前 external provider 体系没有把它们明确做成独立解析链。

## 8. 从“用途”角度怎么理解这几种协议

建议不要只按包头理解，而是按用途理解：

### 8.1 普通快速测试

更适合：

- 老普通测距协议
- 只关心距离
- 快速验证通讯与数值

### 8.2 强制选段

更适合：

- `AA EE` / `AA BB`
- 指定 `stage`
- 直接测试 stage0 / stage1 / stage2

### 8.3 调试测距

更适合：

- `AA EE` 完整波形
- `AA BB` 精简/长帧调试协议
- 看波形、看原始字段、看算法跟踪

## 9. 当前最容易混淆的点

最容易误会的是：

- 用户以为自己点的是“普通测距”
- 实际上上位机发的是 `AA EE CC 02 ...`
- MCU 直接强制走了 stage2 调试路径

所以 UI 和文档里最好明确分开：

- 普通快速测试
- 强制选段
- 调试测距

不要把它们都叫“测距一次”。

## 10. 推荐的上位机兼容策略

### 10.1 保留三组概念

1. 普通测距
2. 强制选段
3. 调试采集

### 10.2 协议与用途的推荐映射

- 普通测距
  - 后续可补一个老协议 provider，专门吃 `0xFB/0x55AA`
- 强制选段
  - 基于 `AA EE` 或 `AA BB`
  - 显示 stage 选择器
- 调试采集
  - `AA EE` 完整波形
  - `AA BB` 精简调试帧

### 10.3 UI 上应该显式写清楚

- 当前协议是“普通测距”还是“调试采集”
- 当前是否强制 stage2
- 当前回包是否包含波形

## 11. 一句话总结

当前 MCU 不是只有一种测距协议，而是：

- 老普通测距链
- `AA EE` 数据采集链
- `AA BB` 微影调试链

unified-tool 现在已经比较完整兼容的是：

- `AA EE`
- `AA BB`

而不是 MCU 里所有历史协议都已经统一成一个解析器。
