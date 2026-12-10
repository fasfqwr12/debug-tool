# 主控与测距板 BLE 升级完整说明

更新时间：2026-06-17

## 1. 文档目的

本文档说明当前系统中主控 W515 和测距 N32 的 BLE 升级机制，覆盖：

- 最初始状态下两个板子都处于 Boot 的情况
- 先刷主控，再刷测距的完整路径
- 两个板子都进入 App 后的循环升级逻辑
- 主控代理协议 GLPX、N32 Boot 协议、N32 App 进 Boot 命令
- 关键状态机、超时恢复和异常处理

本文对应的核心代码位置：

- `e:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Master_W515PIQ6_APP\BSP\src\bsp_rangefinder.c`
- `e:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Master_W515PIQ6_APP\BSP\boot_sdk\app_upgrade\upgrade_proxy.c`
- `e:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Master_W515PIQ6_APP\BSP\src\bsp_usart.c`
- `e:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Master_W515PIQ6_APP\Template\gd32w51x_it.c`
- `e:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave_Boot_N32\src\main.c`
- `e:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\MCU_Slave\SeerLib\SystemAPI\MiniModule_SystemConfig.c`
- `e:\phase1\debug_toll\unified-tool\web_api\debug_api.py`
- `e:\phase1\debug_toll\unified-tool\web\pages\debug_pro.html`

---

## 2. 系统拓扑

当前升级链路不是“上位机直接连测距板”，而是“上位机先连主控，再由主控代理测距板”。

```text
┌──────────────┐
│ 上位机 / UI  │
└──────┬───────┘
       │ BLE / HTTP
       ↓
┌──────────────┐
│ BLE 模块     │
│ E104-BT5005A │
└──────┬───────┘
       │ UART2
       ↓
┌──────────────┐
│ W515 主控    │
│ Boot / App   │
└──────┬───────┘
       │ UART1
       ↓
┌──────────────┐
│ N32 测距板   │
│ Boot / App   │
└──────────────┘
```

### 2.1 角色分工

- **上位机**：发起升级、校验固件、管理代理会话、完成最终结果判断
- **BLE 模块**：只负责无线透传，不理解业务协议
- **W515 主控**：负责自己的升级，也负责在 App 状态下代理测距板升级
- **N32 测距板**：负责测距业务与自身 Boot/App 切换

### 2.2 最重要的结论

- **W515 Boot 只能升级 W515 自己**
- **N32 的无线升级必须依赖 W515 App 的代理能力**
- **两个都在 Boot 时，不能直接刷 N32**
- **先让 W515 进 App，才有测距板的无线升级能力**

---

## 3. 存储与分区

### 3.1 N32 Flash 分区

```text
0x08000000 - 0x08001FFF   N32 Boot
0x08002000 - 0x0800F7FF   N32 App
0x0800F800 - 0x0800FFFF   配置区 / SYS_STATUS
```

### 3.2 约束

- Boot 固定烧录到 `0x08000000`
- App 起始地址必须是 `0x08002000`
- `0x0800F800..0x0800FFFF` 配置页必须保留
- App 升级过程不能误擦配置区

### 3.3 App 入口要求

N32 App 需要做到：

- 向量表偏移到 `0x08002000`
- 具备 `0x38` App 进 Boot 协议能力
- 支持通过写 Boot magic 后复位进入 Boot

---

## 4. 传输速率与时序

当前链路统一使用：

- **460800 8N1**

适用范围：

- 上位机到主控 BLE 透传
- 主控代理到 N32 Boot
- 主控代理到 N32 App
- N32 Boot / App UART1 收发

统一波特率的目的：

- 减少代理切换复杂度
- 降低主控侧重新配置串口的成本
- 避免 App / Boot 波特率不一致导致探测失败

---

## 5. 三种关键协议

## 5.1 主控代理控制协议 GLPX

GLPX 是主控 App 处理的代理控制协议，不会被转发给测距板。

### 帧格式

```text
AA 7E LEN_H LEN_L PAYLOAD CRC_H CRC_L
```

### PAYLOAD 结构

```text
magic[4]      = "GLPX"
mode[1]       = 0x01 start
              = 0x02 stop
              = 0x03 status
              = 0x04 keepalive
session[4]    = 会话号，大端
baud[4]       = 代理波特率，大端
idle_ms[4]    = 空闲超时，大端
total_ms[4]   = 总超时，大端
```

### 当前固件行为

- 只支持测距板代理
- 收到 `start` 后，目标固定为 `range`
- CRC16 采用 Modbus 风格
- CRC 覆盖 `AA + 7E + LEN_H + LEN_L + PAYLOAD`

### 常用参数

- `baud = 460800`
- `idle_ms = 60000`
- `total_ms = 300000`

### 示例帧

启动代理：

```text
AA 7E 00 15 47 4C 50 58 01 00 00 00 01 00 07 08 00 00 00 EA 60 00 04 93 E0 2F AB
```

停止代理：

```text
AA 7E 00 15 47 4C 50 58 02 00 00 00 01 00 07 08 00 00 00 EA 60 00 04 93 E0 DF 5B
```

---

## 5.2 N32 Boot 协议

N32 Boot 负责真正的 App 擦写、校验和跳转。

### 帧格式

```text
AA CMD LEN_H LEN_L DATA CRC_H CRC_L 55
```

### 响应格式

标准响应：

```text
AA (CMD|0x80) LEN_H LEN_L STATUS PAYLOAD CRC_H CRC_L 55
```

兼容短 ACK：

```text
AA (CMD|0x80) 00 00 CRC_H CRC_L 55
```

`0x31` 状态探测允许返回短 ACK，表示 Boot 在线但没有携带 `N32B` payload。上位机必须把它识别为有效响应，不能按超时处理。

### 命令定义

| CMD | 含义 |
| --- | --- |
| `0x31` | handshake / status，payload 为 `N32B` |
| `0x33` | 擦除 App 区 |
| `0x34` | 写入数据块 |
| `0x35` | 校验 CRC32 |
| `0x37` | 跳转 App |

### 状态码

| 状态 | 含义 |
| --- | --- |
| `0x00` | 成功 |
| `0x01` | 命令非法 |
| `0x02` | 长度错误 |
| `0x03` | 地址/范围错误 |
| `0x04` | CRC 错误 |
| `0x05` | Flash 错误 |
| `0x06` | 校验失败 |

### Boot 魔数

- `N32B` = `0x4E333242`
- 用于确认当前确实在 Boot

---

## 5.3 N32 App 进 Boot 命令

N32 App 现在统一使用协议帧进入 Boot：

```text
AA 38 00 04 4E 33 32 41 CRC_H CRC_L 55
```

其中：

- `0x38` 是 N32 App 进 Boot 的协议命令
- `N32A` 表示从 App 侧触发进入 Boot
- CRC 按现有升级协议算法计算
- N32 App 收到后写 `N32B` 到备份寄存器并复位

这样上位机、W515 代理、N32 App 的交互就统一成同一套协议帧。

---

## 6. 主控 W515 的状态机

W515 App 不是一直处于代理模式，而是有清晰状态机。

```text
NORMAL
  │
  │ proxy_start target=range
  ↓
RANGE_PROXY_ARMING
  │
  │ UART1 ready + ACK
  ↓
RANGE_PROXY
  │
  ├─ proxy_stop
  ├─ idle_timeout
  ├─ total_timeout
  └─ uart_error
  ↓
RANGE_PROXY_EXITING
  │
  └─ restored
  ↓
NORMAL
```

### 6.1 NORMAL

- 主控正常业务状态
- 处理普通 BLE 命令
- 不转发测距升级流量

### 6.2 RANGE_PROXY_ARMING

- 收到 `GLPX start`
- 准备 UART1 代理
- 切换波特率并清理状态

### 6.3 RANGE_PROXY

- BLE 收到的字节直接发往 UART1
- UART1 收到的字节直接回发 BLE
- 上位机与 N32 实际通过主控中转通信

### 6.4 EXITING

- 收到 stop 或超时
- 恢复 UART1 默认配置
- 回到 NORMAL

---

## 7. 从最原始状态开始的完整升级流程

## 7.1 初始状态：两个都是 Boot

初始可能是：

```text
W515 = Boot
N32  = Boot
```

这时有一个关键限制：

- **W515 Boot 不做代理**
- **N32 Boot 的升级数据不能直接从 BLE 发过去**

所以第一步一定是：

> 先刷 W515 主控 App

### 流程图

```text
上位机
  │
  │ 连接 BLE
  ↓
W515 Boot
  │
  │ 主控 Boot 升级协议
  │
  ├─ 擦写 W515 App
  └─ 跳转 W515 App
```

### 结果

```text
W515 = App
N32  = Boot
```

---

## 7.2 第二步：刷测距 N32

当主控已经是 App 时，才能开始测距板升级。

### 大流程

```text
上位机
  │
  │ BLE 连接主控 App
  ↓
W515 App
  │
  │ 1) GLPX start
  │ 2) 打开代理
  │ 3) 透传 UART1
  ↓
N32 Boot / N32 App
```

### 推荐顺序

1. 上位机确认主控当前是 `NORMAL`
2. 上位机发 `GLPX start`
3. 主控进入 `RANGE_PROXY`
4. 上位机确认 N32 当前状态
5. 如果 N32 已经在 Boot，直接发 Boot 握手 `0x31`
6. 如果 N32 还在 App，先发 `0x38` 协议帧让 N32 App 进 Boot，再发 `0x31`
7. 进行擦除、写入、校验、跳 App
8. 最后发 `GLPX stop`
9. 主控恢复 `NORMAL`

---

## 8. N32 处于 Boot 时的升级流程

### 8.1 代理已经打开

```text
上位机 -> BLE -> W515 App -> UART1 -> N32 Boot
```

### 8.2 握手

发送：

```text
AA 31 00 04 4E 33 32 42 75 B8 55
```

其中：

```text
AA                 帧头
31                 handshake
00 04              payload 长度
4E 33 32 42        "N32B"
75 B8              CRC16
55                 帧尾
```

期望回应：

```text
AA B1 ... N32B ... 55
```

### 8.3 擦除

- 擦除 N32 App 区
- 起始 `0x08002000`
- 结束 `0x0800F7FF`
- 不动 Boot 和配置页

### 8.4 写入

- 按 512 字节分包最稳妥
- 每包都通过代理透传
- 写入过程中主控只转发，不参与业务判断

### 8.5 校验

- 上位机计算完整固件 CRC32
- Boot 侧读取 Flash 计算 CRC32
- 两边一致则通过

### 8.6 跳转 App

发送 `0x37` 跳转 App，N32 回到运行态。

---

## 9. N32 处于 App 时如何再次进 Boot

如果测距板现在已经在 App，而你还想再升级一次，就不能直接发 Boot 命令。

### 正确顺序

1. 先 `GLPX start`
2. 保持 `RANGE_PROXY` 不退出
3. 通过同一代理发送 `0x38` 协议帧
4. N32 App 收到后写 Boot magic
5. N32 复位进入 Boot
6. 继续在代理窗口内发送 `0x31` 握手
7. 继续 Boot 升级流程

### 关键点

- `AA 31 ...` 是 **Boot 协议**，只对 Boot 有效
- `AA 38 ...` 是 **App 进 Boot 协议**
- 所以 App 和 Boot 的入口是两套不同协议

---

## 10. 两个都是 App 后的循环升级逻辑

当系统稳定运行后，典型状态是：

```text
W515 = App
N32  = App
```

此后会有两条升级路径。

### 10.1 升级主控 W515

```text
W515 App -> W515 Boot -> W515 App
```

流程：

1. 上位机发主控升级入口
2. W515 App 切到自己的升级流程
3. W515 复位进 Boot
4. BLE 继续或重连
5. 上位机按 W515 Boot 协议刷主控
6. 完成后跳回 App

### 10.2 升级测距 N32

```text
N32 App -> N32 Boot -> N32 App
```

流程：

1. 上位机先让主控进入 `RANGE_PROXY`
2. 上位机通过代理发 App 进 Boot 协议 `0x38`
3. N32 App 写 Boot magic 并复位
4. N32 进入 Boot
5. 上位机通过代理执行擦写校验
6. N32 跳回 App
7. 上位机发 `proxy_stop`
8. 主控恢复 NORMAL

---

## 11. 完整时序图

## 11.1 最原始两个都是 Boot

```mermaid
sequenceDiagram
    participant PC as 上位机
    participant BLE as BLE模块
    participant W515B as W515 Boot
    participant W515A as W515 App
    participant N32B as N32 Boot

    PC->>BLE: 连接
    BLE->>W515B: 主控Boot升级请求
    W515B->>W515B: 擦除并刷写主控App
    W515B->>W515A: 校验成功后跳转App
    PC->>BLE: GLPX start
    BLE->>W515A: 启动测距代理
    PC->>BLE: 0x31 Boot握手
    BLE->>W515A: 作为代理数据接收
    W515A->>N32B: 透传到UART1
    N32B-->>W515A: Boot握手响应
    W515A-->>BLE: 回传响应
    BLE-->>PC: 上位机收到N32 Boot响应
    PC->>BLE: 0x33/0x34/0x35/0x37
    W515A->>N32B: 透传擦除/写入/校验/跳App
```

## 11.2 两个都是 App 后循环升级

```mermaid
sequenceDiagram
    participant PC as 上位机
    participant W515 as W515 App
    participant N32 as N32 App

    PC->>W515: 主控升级入口
    W515->>W515: 切 Boot 并重启
    PC->>W515: 主控Boot升级
    W515->>W515: 完成后回App

    PC->>W515: GLPX start
    PC->>N32: 通过代理发0x38进Boot协议
    N32->>N32: 写Boot magic并复位
    PC->>N32: 通过代理发 Boot 握手/擦写/校验
    N32->>N32: 升级完成后跳App
    PC->>W515: GLPX stop
    W515->>W515: 恢复NORMAL
```

---

## 12. 协议细节和匹配逻辑

### 12.1 为什么直接发 `AA 31` 不会自动进代理

因为主控先做命令分发：

- BLE 数据先进入 `APP_BLE_CMD_TABLE`
- `AA 31` 本身不是主控固定命令
- 只有在 `upgrade_proxy_is_active()` 为真时，`APP_BLE_CMD_PROXY_DATA` 才会把后续字节转发给 UART1

### 12.2 代理控制帧和透传数据的区别

- `AA 7E ... GLPX ...`：主控自己识别并处理
- 普通 N32 Boot 数据：在代理打开后，原样转发到 UART1

### 12.3 `AA 31` 何时能到 N32

只有满足下面条件时：

1. 主控 App 已进入代理模式
2. 代理目标是 range
3. 代理已成功启动
4. `AA 31` 被当作透传字节发往 UART1

---

## 13. 超时与恢复

代理模式必须有退出机制，否则上位机异常时主控会被卡住。

### 13.1 主控侧超时

- **idle timeout**：长时间没有有效收发，自动退出代理
- **total timeout**：代理总时长过长，强制退出

### 13.2 上位机侧恢复

无论成功还是失败，都必须尝试：

1. `proxy_stop`
2. `upgrade_end`
3. 恢复普通读写线程

### 13.3 异常场景

以下情况都应该走恢复逻辑：

- Boot 探测失败
- 擦除失败
- 写入失败
- CRC 校验失败
- 用户取消
- BLE 中断
- 主控无响应

---

## 14. 典型命令顺序

### 14.1 测距板 App 进 Boot

```text
GLPX start
0x38 enter boot    AA 38 00 04 4E 33 32 41 CRC_H CRC_L 55
Boot 探测
```

### 14.2 测距板 Boot 升级

```text
GLPX start
0x31 handshake    AA 31 00 04 4E 33 32 42 75 B8 55
0x33 erase        AA 33 00 08 08 00 20 00 00 00 D8 00 A6 CD 55
0x34 write        AA 34 LEN_H LEN_L ADDR[4] OFFSET[4] DATA[...] CRC_H CRC_L 55
0x35 verify       AA 35 LEN_H LEN_L START[4] SIZE[4] CRC32[4] CRC_H CRC_L 55
0x37 enter app    AA 37 00 00 0E C0 55
GLPX stop
```

`0x34` 和 `0x35` 的具体长度与 CRC 会随固件分包、固件大小和固件 CRC32 变化。

### 14.3 主控升级

```text
主控升级入口
主控 Boot 升级协议
```

---

## 15. 一句话总结

这套系统的本质是：

- **W515 Boot 只负责主控自己**
- **W515 App 才负责测距板代理升级**
- **N32 App 通过 `0x38` 协议帧进 Boot**
- **N32 Boot 通过 `0x31/0x33/0x34/0x35/0x37` 完成刷写**
- **两个都 Boot 时，先刷 W515 App；两个都 App 时，进入循环升级**

如果你要，我下一步可以继续给你补一版：**适合直接发给别人看的“正式版 DOC 结构”**，我会把标题、章节编号、表格和流程图再统一润色成更像交付文档的格式。