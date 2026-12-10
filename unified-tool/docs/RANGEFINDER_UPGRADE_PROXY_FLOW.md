# 测距板 BLE 代理升级交互流程

更新时间: 2026-06-03

本文说明现在两个板子和上位机之间的真实交互流程。当前对象是 `E:\tof\qiangmiao` 的 SP56622/N32G430 单光子测距板, 不再走 `weiyingi2/jswyll` 旧 IAP 作为默认路线。

## 1. 固件位置

测距板 Boot:

```text
E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave_Boot_N32\output\range_n32_boot.hex
```

测距板 Boot Keil 工程:

```text
E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave_Boot_N32\Keil_project\Range_N32_Boot.uvprojx
```

如果用 `.bin` 烧录, 基地址是 `0x08000000`:

```text
E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave_Boot_N32\output\range_n32_boot.bin
```

测距板 App Keil 工程:

```text
E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave\Keil_project\SP56622-Coaxial-N32G430.uvprojx
```

测距板 App:

```text
E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave\Keil_project\output\SP56622-mMod-N32G430_v01p2.hex
```

## 2. 板子角色

| 角色 | 说明 |
| --- | --- |
| 上位机 | unified-tool, 只直接连接主控 BLE |
| E104 BLE | BLE GATT 到主控 UART2 的透传模块 |
| 主控板 W515 | 默认接管 BLE/UART2, 负责主控调试、主控升级、测距代理 |
| 测距板 N32G430 | 挂在主控 UART1 后面, 运行 SP56622 单光子测距 App/Boot |

默认链路:

```text
上位机 -> BLE/E104 -> 主控 UART2 -> 主控 App(NORMAL)
```

测距板业务/升级代理链路:

```text
上位机 -> BLE/E104 -> 主控 UART2 -> 主控 App(RANGE_PROXY) -> 主控 UART1 -> 测距板 App/Boot
```

## 3. Flash 分区

| 区域 | 地址 |
| --- | --- |
| N32 Boot | `0x08000000..0x08001FFF` |
| N32 App | `0x08002000..0x0800F7FF` |
| N32 Config | `0x0800F800..0x0800FFFF` |

注意:

- `range_n32_boot.hex` 烧到 `0x08000000`。
- App HEX 起始必须是 `0x08002000`。
- 上位机和 Boot 都禁止擦写 `0x0800F800` 配置页。

## 4. 波特率

| 链路 | 当前设置 |
| --- | --- |
| 上位机 BLE 到主控 UART2 | `460800` |
| 主控代理到测距 App UART1 | 固定 `460800` |
| 测距 N32 Boot UART1 | 固定 `460800` |
| 测距 App 内部 UART2/Ballistic | 不属于上位机测距升级链路 |

测距 App 中 UART1 默认通过宏控制:

```c
#define RANGE_UART1_BAUD 460800U
```

上位机、主控代理、测距 App UART1、测距 Boot UART1 当前统一按 `460800 8N1` 工作。

## 5. 主控状态机

```text
NORMAL
  | proxy_start target=range
  v
RANGE_PROXY_ARMING
  | UART1 ready + ACK
  v
RANGE_PROXY
  | proxy_stop / idle_timeout / total_timeout / uart_error
  v
RANGE_PROXY_EXITING
  | restored
  v
NORMAL
```

原则:

- 主控默认永远是 `NORMAL`。
- 测距板升级时主控不复位、不进主控 Boot。
- 主控只做 UART2 和 UART1 之间的透明转发。
- 主控不解析 N32 Boot 升级数据, 不替测距板写 Flash。
- 主控重启后必须回 `NORMAL`。

## 6. 代理控制帧

主控代理控制帧由主控 App 处理, 不转发给测距板。

```text
AA 7E LEN_H LEN_L PAYLOAD CRC_H CRC_L
```

`PAYLOAD`:

```text
magic[4]       = "GLPX"
mode[1]        = 0x01 start, 0x02 stop, 0x03 status, 0x04 keepalive
session_id[4]  = 上位机随机数, 大端
baud[4]        = UART1 波特率, 大端
idle_ms[4]     = 空闲超时, 大端
total_ms[4]    = 总超时, 大端
```

当前固件只支持测距板代理, 收到 `start` 后内部 target 固定为 range。CRC16 Modbus 覆盖 `AA + 7E + LEN_H + LEN_L + PAYLOAD`, 帧内 CRC 大端发送。

当前上位机默认参数:

```text
target    = range
baud      = 460800
idle_ms   = 60000
total_ms  = 300000
force     = true
timeout   = 3000
```

## 7. N32 Boot 协议

N32 Boot 只跑 UART1, 不初始化 SP56622 业务外设。

后端调用边界:

- `range_n32_enter_boot` / `range_n32_boot_probe` / `range_n32_boot_flash` / `range_n32_boot_reset` 不能单独作为传输入口使用。
- 上位机必须先调用 `upgrade_proxy_start(target=range, baud=...)`, 让主控接管 UART1 测距代理。
- 只有代理 ACK 成功以后, 才允许发送 N32 Boot/App 命令。
- 现在后端已加保护: 如果没有 `range` 代理 session, 这些 `range_n32_*` API 会直接返回 `need_proxy=true`, 不会把测距 Boot 命令误发给主控。

帧格式:

```text
AA CMD LEN_H LEN_L DATA CRC_H CRC_L 55
```

CRC:

- CRC16 Modbus
- 覆盖 `CMD + LEN_H + LEN_L + DATA`
- 帧内 CRC 大端发送

响应:

```text
AA (CMD|0x80) LEN_H LEN_L STATUS PAYLOAD CRC_H CRC_L 55
```

兼容短 ACK:

```text
AA (CMD|0x80) 00 00 CRC_H CRC_L 55
```

`0x31` 探测允许返回短 ACK，上位机按 Boot 在线处理。

命令:

| CMD | 用途 |
| --- | --- |
| `0x31` | handshake, payload 为 `N32B` |
| `0x33` | erase App 区 |
| `0x34` | write, 512 字节以内, 4B 对齐 |
| `0x35` | verify, 上位机给 size + CRC32 |
| `0x37` | enter app |

状态码:

| 状态 | 含义 |
| --- | --- |
| `0x00` | ok |
| `0x01` | bad_cmd |
| `0x02` | bad_length |
| `0x03` | bad_range |
| `0x04` | bad_crc |
| `0x05` | flash_error |
| `0x06` | verify_error |

## 8. 测距板升级流程

```text
1. 上位机 BLE 连接主控 App
2. 上位机确认主控处于 NORMAL
3. 用户选择“测距板”升级
4. 上位机校验固件:
   - 必须是 .hex/.bin 原始 App
   - 起始地址必须是 0x08002000
   - 不能超过 0x0800F7FF
5. 上位机先确认当前连接对象是主控 App:
   - 发送主控升级握手
   - 如果返回 Boot 魔数, 先提示“请先升级主控 App”
   - 如果状态未知, 先提示“请先确认主控在线”
6. 上位机调用 upgrade_start, 暂停普通读线程
7. proxy_start range @ 460800
8. 先探测测距 N32 Boot
9. 如果测距板已经在 Boot:
   - 直接进入 erase/write/verify
10. 如果不在 Boot:
   - 保持 `RANGE_PROXY` 不退出
   - 通过代理按 `460800` 发送 `0x38` 协议帧
   - 等待 N32 App 写入 Boot magic 并复位
   - 继续在代理窗口内按 Boot `460800` 探测
11. Boot 探测成功后:
    - handshake
    - erase App 区
    - write 512B chunks
    - verify 最终 CRC32
    - enter_app
12. proxy_stop
13. upgrade_end
14. 主控恢复 NORMAL
```

测距板升级期间:

- 主控不进 Boot。
- 主控不主动断 BLE。
- 测距板可以自己复位进 N32 Boot。
- 上位机负责最终 CRC 判定。
- 上位机对测距板的每一次查询、进 Boot、擦写、校验命令都必须在主控 `RANGE_PROXY` 状态内完成。
- 如果当前主控已经是 Boot, 直接拦截并提示先升级主控 App, 不进入测距升级流程。

## 9. 超时恢复

这是兜底恢复逻辑, 需要主控和上位机两边都保留。

超时只在代理窗口内生效:

```text
proxy_start 成功 -> idle/total timeout 开始计时
range_n32_* 交互 -> 每次有效收发刷新 idle
proxy_stop 成功 -> timeout 结束, 主控回 NORMAL
```

窗口外主控处于 `NORMAL`, 上位机不能直接发测距 N32 Boot 命令。

### 主控侧

| 超时 | 当前值 | 触发 | 动作 |
| --- | --- | --- | --- |
| `idle_timeout` | `60000 ms` | 代理模式下 UART2/UART1 长时间无有效数据 | 自动退出代理, 回 `NORMAL` |
| `total_timeout` | `300000 ms` | 代理会话总时长超过上限 | 强制退出代理, 回 `NORMAL` |
| `arming/response timeout` | 约 `3000 ms` | 代理启动/停止无 ACK | 上位机报错, 主控不应留在异常中间态 |

### 上位机侧

上位机必须在 `finally` 中恢复:

```text
if proxyActive:
    proxy_stop
upgrade_end
```

以下情况都要尝试 `proxy_stop`:

- 升级成功
- Boot 探测失败
- 擦除失败
- 写入失败
- CRC 校验失败
- 用户取消
- BLE/后端异常

如果 `proxy_stop` 没有回包:

1. 提示主控会按 `idle_timeout` 或 `total_timeout` 自动恢复。
2. 重新连接/重新握手主控。
3. 确认主控回到 `NORMAL` 后再继续操作。

## 10. 当前验证

已完成:

- N32 Boot 编译通过。脚本版 `range_n32_boot.bin` = 2452 B；Keil 版 clean build 后 `range_n32_boot.bin` = 2632 B，均小于 8 KB Boot 区。
- N32 App 编译通过, `0 Error(s), 1 Warning(s)`。
- 上位机前端/后端语法检查通过。
- 新增真机闭环跟踪脚本:
  - `tools\range_n32_upgrade_trace.py`
  - Source class: `project-owned`
  - 跟踪环节: `backend_status -> upgrade_start -> proxy_start -> boot_probe/0x38 -> range_n32_boot_flash(progress) -> proxy_stop -> upgrade_end`
- 协议级 5 次闭环通过:

```powershell
python tools\range_n32_protocol_selftest.py --loops 5 --chunk-size 512
```

结果:

- 5/5 通过
- App 地址: `0x08002000-0x0800976B`
- 固件大小: 30572 B
- 每轮 60 包
- CRC32: `0x4DF0E7D4`

尚未完成:

- 真机 5 次升级闭环。需要先烧录 `range_n32_boot.hex`, 再运行下面脚本。

## 11. 真机闭环跟踪

烧完测距板 Boot 后, 先跑只探测不刷写:

```powershell
python tools\range_n32_upgrade_trace.py --probe-only
```

如果这一步失败, 看输出最后一个失败环节:

| 阶段 | 含义 | 常见问题 |
| --- | --- | --- |
| `backend_status` | 上位机后端是否连着主控 BLE/串口 | 没连接主控或后端端口不对 |
| `proxy_start_boot_probe` | 主控是否能切 UART1 代理 | 主控 App 没更新/代理协议不通 |
| `boot_probe_initial` | 测距板是否已经在 N32 Boot | Boot 没烧好/波特率不对/线不通 |
| `proxy_start_app_460800` | 切到测距 App 波特率 | App UART1 波特率不一致 |
| `enter_boot_038_460800` | 发送 `0x38` 协议帧让测距 App 进 Boot | App 没烧到 `0x08002000` 或没响应 `0x38` |
| `boot_probe_after_460800` | 测距板复位后 Boot 握手 | Boot 没启动/主控代理恢复太早/硬件复位问题 |

探测通过后跑 1 次完整升级:

```powershell
python tools\range_n32_upgrade_trace.py --loops 1
```

连续 5 次闭环:

```powershell
python tools\range_n32_upgrade_trace.py --loops 5
```

脚本输出:

```text
data\range_n32_upgrade_traces\range_n32_upgrade_trace_*.jsonl
data\range_n32_upgrade_traces\range_n32_upgrade_trace_*_summary.json
data\range_n32_upgrade_traces\range_n32_upgrade_trace_*_summary.csv
```

`jsonl` 是逐环节事件流, 包含每个阶段耗时、Boot 状态名、包号、地址、已写字节、CRC、速度和错误信息。`summary.csv` 方便快速看 5 次是否都通过。
