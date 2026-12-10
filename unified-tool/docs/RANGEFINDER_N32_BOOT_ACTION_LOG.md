# qiangmiao N32 测距板 Boot 改造记录

## 2026-06-03 纠正对象

测距板不是 `E:\\tof\\weiyingi2` 的旧 jswyll/GD32F150 板子，而是:

- 工程: `E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave`
- 芯片: N32G430, Cortex-M4
- 测距芯片/模块: SP56622 单光子测距
- 原始工程: 只有直烧 App, 无独立 Boot；当前已新增 `MCU_Slave_Boot_N32`

主控 W515 的 Boot 在 `MCU_Master_W515PIQ6_IAP`, 它只负责主控升级，不能拿来当测距板 Boot。

## 当前内存和分区

当前 App scatter:

- Flash: `0x08000000..0x0800FFFF`, 64 KB
- RAM: `0x20000000..0x20003FFF`, 16 KB

当前 build size:

- Code: 25816 B
- RO-data: 4388 B
- RW-data: 1184 B
- ZI-data: 11544 B
- Flash ROM: 约 30 KB
- RAM: 约 12.4 KB

App 空间足够做 Boot/App 分区，但 RAM 余量不大。Boot 和 App 不同时运行，Boot 必须保持小缓冲。

建议分区:

| 区域 | 地址 | 用途 |
| --- | --- | --- |
| Boot | `0x08000000..0x08001FFF` | N32 测距 Boot, 8 KB |
| App | `0x08002000..0x0800F7FF` | SP56622 测距 App, 54 KB |
| Config | `0x0800F800..0x0800FFFF` | 现有 `SYS_STATUS`, 2 KB, 必须保留 |

## 已做的上位机保险

为了避免把 qingmiao 测距板误按旧协议刷坏，已做这些保险:

- 前端测距板目标显示改为 `SP56622/N32G430`。
- App 区边界改为 `0x08002000..0x0800F7FF`, 保留最后配置页。
- `RANGE_N32_BOOT_READY=false` 时禁用测距板升级按钮。
- `startRangefinderUpgrade()` 入口直接阻止旧 jswyll/weiyingi2 协议。
- 后端 `range_iap_probe/soft_reset/flash` 默认禁用，只有显式 `allow_legacy_jswyll=true` 才能跑旧协议。
- `tools/range_iap_upgrade_loop.py` 默认退出，避免误刷旧板协议。

## N32 App 需要改

1. App 链接地址从 `0x08000000` 改为 `0x08002000`。
2. `system_n32g430.c` 的 `VECT_TAB_OFFSET` 从 `0x0` 改为 `0x2000`。
3. 保留 `SYS_STATUS_Addr=0x0800F800` 不变。
4. 新增上位机进 Boot 协议命令 `0x38`:
   - 现有 `rb\n` 只是业务状态重置，不是 MCU reset。
   - N32 App 收到 `AA 38 00 04 4E 33 32 41 CRC_H CRC_L 55` 后写 Boot magic, 然后 `NVIC_SystemReset()`。
5. App UART1 默认 `RANGE_UART1_BAUD=460800U`; 上位机进 Boot、Boot 刷写都统一使用 `460800`。

## N32 Boot 需要做

Boot 只跑 UART1, 不初始化 SP56622, 不动测距业务外设。

最小命令:

| 命令 | 用途 |
| --- | --- |
| handshake/info | 返回 Boot 版本、App 起止地址、页大小 |
| erase | 擦 App 区, 不擦 Boot 和 Config |
| write | 写 256/512 字节块 |
| verify | 上位机给 size + CRC32, Boot 只做最终 CRC 校验 |
| reset | 清 Boot magic, 跳转/复位进 App |

启动判断:

- 复位后如果 Boot magic 存在, 留在 Boot。
- 如果 App 向量表有效, 默认跳 App。
- 如果 App 无效, 留在 Boot 等升级。

## 主控代理流程

默认主控接管 BLE/UART2。测距板升级时:

1. 上位机通过 BLE 通知主控 `proxy_start target=range baud=460800`。
2. 主控不复位, 只把 UART2 数据透明转发到 UART1。
3. 上位机通过代理给测距 App 发 `0x38` 协议帧。
4. 测距板 N32 自己复位进 N32 Boot。
5. 上位机通过同一代理和 N32 Boot erase/write/verify/reset, 其中 Boot 线速固定 460800。
6. 测距板回 App 后, 上位机发 `proxy_stop`。
7. 主控恢复默认接管。
8. 如果上位机异常, 主控 idle/total timeout 自动恢复默认状态。

## 2026-06-03 当前已完成

### N32 Boot

- 已新建测距板 Boot 工程:
  `E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave_Boot_N32`
- 已补测距板 Boot Keil 工程:
  `E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave_Boot_N32\Keil_project\Range_N32_Boot.uvprojx`
- Boot 地址: `0x08000000..0x08001FFF`
- Boot UART1: `460800`
- Boot 协议: `AA cmd len data crc16 55`, 最终只做整包 CRC32 校验
- 输出:
  - `output\range_n32_boot.hex`
  - `output\range_n32_boot.bin`
- 最新编译:
  - 脚本版 `range_n32_boot.bin` = 2452 B
  - Keil 版 `range_n32_boot.bin` = 2632 B
  - Keil 版 `Program Size: Code=2340 RO-data=292 RW-data=0 ZI-data=6008`
  - 8 KB Boot 区足够

### N32 App

- App Keil 工程:
  `E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave\Keil_project\SP56622-Coaxial-N32G430.uvprojx`
- App 链接地址已改为 `0x08002000`
- App 区上限 `0x0800F7FF`, 保留配置页 `0x0800F800..0x0800FFFF`
- `VECT_TAB_OFFSET=0x2000`
- 已新增 `0x38` 进 Boot 协议: 写 `N32B` magic 后 `NVIC_SystemReset()`
- UART1 默认波特率通过宏控制:
  - `RANGE_UART1_BAUD=460800U`
- 最新输出:
  - `Keil_project\output\SP56622-mMod-N32G430_v01p2.hex`
- 最新编译:
  - `0 Error(s), 1 Warning(s)`
  - warning 是 `USART_API.h` 文件末尾无换行, 与升级逻辑无关

### 上位机

- 前端测距板目标改为 `SP56622/N32G430`
- 上位机测距升级使用 N32 Boot 协议, 旧 jswyll/weiyingi2 IAP 默认禁用
- 进 Boot 波特率:
  - 固定 `460800`
- Boot 刷写固定 `460800`
- 刷写流程:
  - `proxy_start range`
  - 探测 Boot
  - 如不在 Boot, 按 `460800` 发送 `0x38` 协议帧
  - `erase/write/verify(CRC32)/enter_app`
  - `proxy_stop`, 主控恢复 NORMAL
- 新增协议级自测脚本:
  - `tools\range_n32_protocol_selftest.py`
  - Source class: `protocol-derived`

## 已跑验证

### 编译

```powershell
powershell -ExecutionPolicy Bypass -File "E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave_Boot_N32\build_boot.ps1"
```

结果: Boot 2452 B, 可放入 8 KB Boot 区。

```powershell
& 'D:\Keil_v5\UV4\uVision.com' -b "E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave\Keil_project\SP56622-Coaxial-N32G430.uvprojx" -t "SP56622-LRF-N32G430" -j0
```

结果: App `0 Error(s), 1 Warning(s)`。

### 协议级 5 次闭环

```powershell
python tools\range_n32_protocol_selftest.py --loops 5 --chunk-size 512
```

结果:

- 5/5 通过
- 固件地址: `0x08002000-0x0800976B`
- 固件大小: 30572 B
- 每轮写入: 60 包
- CRC32: `0x4DF0E7D4`

说明: 这是协议/分包/擦除范围/最终 CRC 的本地闭环, 不等同于真机 5 次升级。

## 剩余真机闭环

板子空出来后执行真机闭环:

1. 先用 ST-Link/Keil 把 `range_n32_boot.hex` 烧到测距板 `0x08000000`。
2. 烧录或升级 App `SP56622-mMod-N32G430_v01p2.hex` 到 `0x08002000`。
3. 上位机 BLE 连接主控。
4. 选择“测距板”升级, 使用同一个 App HEX。
5. 连续跑 5 次, 记录:
   - 是否能按 `460800` 进 Boot
   - 每次耗时和速度
   - `proxy_stop` 是否成功
   - 主控是否恢复 NORMAL

