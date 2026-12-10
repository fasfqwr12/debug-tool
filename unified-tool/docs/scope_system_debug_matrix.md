# Scope 整机功能调试矩阵

## 目标

基于 Eliminator 6 手册和当前上位机/固件现状，把调试范围从测距/弹道扩大到整机系统功能。本文用于跟踪每个功能是否需要交互、是否需要设置、当前是否已有 API/固件入口，以及后续闭环测试方法。

## 当前结论

升级链路和基础 API 已经可用，下一阶段应优先补齐整机状态、显示状态、按键事件、配置读写和故障闭环。页面可以后做，先把可调试 API 和固件协议清单对齐，否则前端只能做假状态。

## 2026-07-03 闭环快照

固定入口：

```powershell
powershell -ExecutionPolicy Bypass -File "E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\tool\run_bottom_layer_debug_closure.ps1" -Cases "api-audit,status,n32-probe,sensor,angle,angle-diag,angle-cal,resource,resource-write,measurement,ballistic-local,ballistic-device"
```

本次结果目录：`E:\tof\qiangmiao\data\J57AACode_20260507\J57AACode_20260507\tool\logs\ble_ota_closure\20260703-140821`

已通过：

- API/连接：`8766` 后端、BLE 连接、`/api/call` 能正常调用。
- W515 传感器：SHT40/BMP388 环境数据可读。
- W515 姿态：系统状态、QMI8658/QMC6309、MC3416 诊断可读。
- W515 资源：背光、亮度、自动关机配置可读写并恢复。
- N32 状态：代理启动、N32 probe、代理停止可闭环。
- 弹道链路：本地 C 解算和设备 52 字节帧识别/回包可闭环。

仍需补：

- 测距触发：当前无光学回包，触发链路可发但结果为 WARN。
- LCD：只有粗状态，缺全显/快照/页面状态 API。
- 按键：已有 raw/events 字段，缺事件队列和组合键闭环。
- 电源：已有 shutdown 配置和计数，缺 HOLD/睡眠状态/debug no-sleep 总状态。
- N32 业务状态：缺 SP56622 状态/错误/最近测距原因码。
- 外接串口板：已定位 USART2，缺 API 闭环。

## 功能调试优先级

| 优先级 | 模块 | 功能 | 交互/设置要求 | 当前覆盖 | 缺口 | 闭环测试方法 |
|---|---|---|---|---|---|---|
| P0 | 系统状态 | 读取当前电源态、显示态、亮度、BLE、电池、剩余显示时间 | 必须可读 | BLE 状态、电池部分间接有 | 缺系统统一状态命令 | 上位机轮询状态，按键/超时/连接变化后验证状态迁移 |
| P0 | 按键 | Range/Up/Down/组合键/远程键事件队列 | 必须可读 | 固件有按键入口线索 | 缺按键事件 API 和事件缓存 | 实按短按/长按/组合键，读取 key/action/duration/handled_state |
| P0 | 显示 | LCD/HUD 当前页面、Z1-Z10 内容、故障码、瞄点、亮度 | 必须可读 | 前端有 HUD 模拟，本机显示未读 | 缺显示快照协议 | 触发测距/错误/菜单后读取 display_state 对照实物 |
| P0 | 测距 | 上位机触发测距、监听设备测距上报 | 必须可触发/可读 | 已有监听测距上报 | 缺主动触发测距命令；失败细节不足 | 上位机触发一次测距，校验距离、电量、错误原因和弹道联动 |
| P0 | 故障 | RANGE ERROR、TOO FAR、ZOOM OUT、Shot Call X、传感器/配置错误 | 必须可读/可清 | 现有仅部分原始状态 | 缺标准故障码读清 | 制造近距/远距/超出视场/阈值条件，验证 HUD 和 fault_code 一致 |
| P1 | 电源配置 | Initial/Extended/Sleep/Auto Off、BLE keep awake、OTA/debug no sleep | 必须可读写 | 手册需求明确；固件有低功耗线索 | 缺配置读写命令和持久化校验 | 设置短超时，观察状态机；断电重启后读回 |
| P1 | 亮度 | 9 档手动亮度、关机后恢复自动亮度 | 必须可读写 | 按键调亮度线索 | 缺亮度读写/自动亮度标志 | Up/Down 调节，读 brightness；关机重启确认 auto 恢复 |
| P1 | Profile | 当前弹道 Profile ID/name/摘要读取 | 必须可读 | 本地 Profile 在前端 localStorage；设备解算已有 | 缺设备 Profile 读写 | Range 长按 5s 显示摘要，同时 API 读取比对 |
| P1 | Profile 写入 | BC、弹重、初速、零点、镜高、环境、风、G1/G7 | 必须可写/读回 | 本地/设备解算参数已有 | 缺设备持久化 Profile 写入协议 | 写入 Profile，读回校验，测距后设备解算输出变化 |
| P1 | 弹道解算 | 设备解算、本地 C 解算、差异对比 | 必须可读 | 已有设备/本地 C 解算 | 缺与当前 Profile/测距状态绑定 | 同一输入对比瞄点、下坠、风偏、末速、能量、可射击标志 |
| P1 | DA | 自动/手动，0-15000 ft，1000 ft 步进，断电保持 | 必须可读写 | 手册需求明确 | 缺 DA 模式读写和菜单状态读取 | Up+Down 进菜单设置，API 读回；API 设置后 HUD 显示一致 |
| P1 | 单位 | 距离、温度、能量、速度、风速单位 | 必须可读写 | 手册需求明确 | 缺单位配置协议 | 设置单位后测距/HUD/API 字段同步变化，重启读回 |
| P1 | 水平仪 | bubble/ball、外观、校准零点 | 必须可读写/校准 | 手册需求明确 | 缺水平仪状态、模式、校准 API | 切换 bubble/ball，倾斜设备验证方向；执行 zero 校准后读回 |
| P1 | Shot Call | 最小能量/最小速度阈值，X 标记 | 必须可读写 | 本地弹道能量/速度可算 | 缺阈值配置和设备可射击输出 | 设置阈值，选择远距离触发 X，校验 display_state 和 ballistic_state |
| P2 | HUD 布局 | Z1-Z10 显示项布局和开关 | 必须可读写 | 前端 HUD 可模拟 | 缺设备布局读写/持久化 | 改 Z 区域，实机 HUD 变化，读回校验 |
| P2 | 蓝牙 | 连接状态、连接时保持唤醒、远程按键配对状态 | 必须可读，部分可设置 | BLE 连接 API 已有 | 缺设备侧 BLE/HUD 标志和 remote 状态 | App/上位机连接后 HUD 蓝牙符号和 status 一致 |
| P2 | 遥控器 | 遥控测距、唤醒但不冷开机、配对状态 | 必须可读 | 手册定义明确 | 缺遥控事件识别和配对状态 API | OFF/SLEEP/ON 分别按遥控，确认唤醒/测距/不能开机规则 |
| P2 | 传感器 | 温度、气压、DA 输入、电池、电压、倾角 | 必须可读 | 读传感器已有 | 缺字段标准化和与显示/弹道绑定 | 读取 sensor_state，对比 HUD 温度/DA 和弹道输入 |
| P2 | 测距板状态 | App/Boot、版本、CRC、UART 状态 | 必须可读 | N32 OTA/探测已有 | 缺业务态统一查询 | 进入 APP/Boot 分别查询版本/CRC/UART 状态 |
| P2 | 调试日志 | 按键日志、电源日志、原始帧、错误日志 | 必须可读/可清 | RAW 帧已有 | 缺结构化日志队列 | 执行操作后读取日志，导出用于问题复盘 |
| P3 | 工厂模式 | 进入/退出测试模式、读设备信息、清错误 | 必须可控 | OTA/探测基础已有 | 缺业务测试模式 API | 进入测试模式后禁用自动睡眠，执行读写/清错，退出恢复 |

## 建议 API 清单

| API 名 | 方向 | 主要字段 | 作用 |
|---|---|---|---|
| get_system_status | 读 | power_state, display_state, brightness, auto_brightness, remain_ms, key_locked, ble_connected, battery | 整机状态总入口 |
| get_key_events | 读 | key, action, duration_ms, timestamp_ms, handled_state, source | 验证实体按键和遥控按键 |
| get_display_state | 读 | mode, zones, fault_code, aim_point, shot_call, brightness | 验证 LCD/HUD 当前显示 |
| get_power_config | 读 | initial_ms, extended_ms, sleep_ms, auto_off_ms, ble_keep_awake, debug_no_sleep | 读取电源/显示周期配置 |
| set_power_config | 写 | 同上 | 设置并持久化电源/显示周期 |
| get_button_config | 读 | long_press_ms, combo_press_ms, debounce_ms, remote_enabled | 读取按键判定参数 |
| set_button_config | 写 | 同上 | 调整短按/长按/组合键/遥控规则 |
| trigger_measurement | 写 | source, timeout_ms | 上位机主动触发测距 |
| get_measurement_state | 读 | distance, error, timestamp, quality, battery, raw_status, ballistic_triggered | 获取最近测距结果/失败原因 |
| get_ballistic_state | 读 | profile_id, profile_name, input, device_output, local_output, diff | 获取当前弹道输入输出和差异 |
| get_profile | 读 | profile_id, name, bc, bullet_weight, muzzle_velocity, zero, sight_height, env, wind, drag_model | 读取设备 Profile |
| set_profile | 写 | 同上 | 写入设备 Profile 并触发读回校验 |
| get_da_config | 读 | mode, manual_ft, auto_ft, source | 读取 DA 自动/手动状态 |
| set_da_config | 写 | mode, manual_ft | 设置 DA 模式和手动值 |
| get_unit_config | 读 | distance, temperature, energy, velocity, wind_speed | 读取单位配置 |
| set_unit_config | 写 | 同上 | 设置单位配置 |
| get_level_config | 读 | mode, appearance, zero_offset, raw_roll | 读取水平仪配置和当前倾角 |
| set_level_config | 写 | mode, appearance | 设置水平仪显示方式 |
| calibrate_level_zero | 写 | confirm | 校准水平仪零点 |
| get_shot_call_config | 读 | min_energy, min_velocity, enabled | 读取 Shot Call 阈值 |
| set_shot_call_config | 写 | 同上 | 设置 Shot Call 阈值 |
| get_hud_layout | 读 | z1-z10 mapping, visible flags | 读取 HUD 区域布局 |
| set_hud_layout | 写 | 同上 | 设置 HUD 区域布局 |
| get_faults | 读 | active_faults, history_faults | 读取当前/历史故障 |
| clear_faults | 写 | scope | 清除故障 |
| get_device_info | 读 | main_version, range_version, ballistic_version, config_version, crc | 读取整机版本信息 |
| get_debug_logs | 读 | key_log, power_log, raw_rx_tx, display_log | 调试复盘 |
| enter_test_mode | 写 | no_sleep, raw_log, lcd_hold | 进入工厂/调试测试模式 |
| exit_test_mode | 写 | restore | 退出测试模式 |

## 手册映射出来的关键行为

| 行为 | 手册要求 | 调试关注点 |
|---|---|---|
| Range 短按 | 开机、唤醒、测距、Initial Display | OFF/SLEEP/ON 不同状态下结果不同，要有状态机记录 |
| Range 长按 5s | HUD 滚动显示当前 Profile 和显示配置 | 需要 profile/display config 读回与 HUD 一致 |
| Up/Down 短按 | 调节显示和分划亮度 | 9 档、关机后恢复自动亮度 |
| Up+Down 长按 5s | 进入 DA 手动覆盖菜单 | 组合键识别、菜单状态、Range 确认 |
| Power Ring 变化 | 重新点亮 HUD 并重启 sleep timer | 需要倍率环事件或 display timer 变化可读 |
| 遥控按钮 | 唤醒 sleep 并触发测距，不冷开机 | OFF/SLEEP/ON 状态下分别实测固化规则 |
| Initial Display | 默认 15s，显示全部区域，可配置 | 需要 initial_ms 可读写，区域显示快照可读 |
| Extended Display | 默认 15s，显示最小射击信息，可配置 | 需要 extended_ms 可读写，最小信息定义要明确 |
| Sleep Mode | 默认 10min | BLE/OTA/debug 模式下是否禁止睡眠要可控 |
| DA Manual | 0-15000 ft，1000 ft 步进，断电保持，可回 AUTO | 需要持久化读回和菜单/API 双向同步 |
| Range Error | 显示 RANGE ERROR，同时按 100-900 默认瞄点 | 失败原因、默认瞄点、是否保留上次距离要明确 |
| TOO FAR | 弹道够到但当前分划无法显示所需下坠 | 需要设备解算输出 fault_reason |
| ZOOM OUT | 当前倍率下瞄点超视场，需要降低倍率 | 需要倍率输入和瞄点范围判断 |
| Shot Call X | 能量/速度低于阈值时显示 X | 需要阈值配置、末速/能量输出、可射击标志 |

## 当前代码覆盖情况

| 已有能力 | 位置/说明 | 下一步 |
|---|---|---|
| BLE 连接/断开 | 上位机已有 debug_connect_ble/debug_disconnect 和 OTA 控制台连接能力 | 复用连接层，不要动升级流程 |
| 读传感器 | scope_read_sensor 已有 | 扩展成 sensor_state，并绑定温度/DA/电池显示 |
| 监听测距上报 | scope_read_measurement 已有 | 补 trigger_measurement 和失败原因解析 |
| 本地 C 弹道解算 | scope_ballistic_solve_local 已有 | 与设备 profile/测距结果绑定做差异表 |
| 设备弹道解算 | scope_ballistic_solve 已有 | 补 profile 读写和当前解算状态读取 |
| RAW 帧调试 | scope_send_raw / OTA raw_send 类能力已有 | 保留作为协议未定时的底层验证手段 |
| N32 OTA/探测 | range_n32_ota/range_n32_probe 已有 | 扩展业务态版本/CRC/UART 查询，不影响 OTA |

## 明显缺口

| 缺口 | 影响 | 建议先后顺序 |
|---|---|---|
| 系统状态总查询 | 不知道设备当前 OFF/ON_INITIAL/ON_EXTENDED/SLEEP/菜单态 | 第一批补 |
| 显示快照 | 页面无法验证实机 HUD 到底显示什么 | 第一批补 |
| 按键事件队列 | 无法确认短按/长按/组合键识别是否正确 | 第一批补 |
| 主动触发测距 | 上位机不能完整闭环测距流程 | 第一批补 |
| 电源/显示时间配置 | 无法调 Initial/Extended/Sleep/Auto Off | 第二批补 |
| Profile 读写 | 弹道调试不能真正落到设备配置 | 第二批补 |
| DA/单位/水平仪/Shot Call 配置 | 手册高级功能无法验证 | 第二批补 |
| 故障码读清 | RANGE ERROR/TOO FAR/ZOOM OUT 无结构化判断 | 第二批补 |
| HUD 布局持久化 | 只能本地模拟，不能调设备显示 | 第三批补 |
| 工厂/调试模式 | 自动睡眠会干扰长时间调试 | 第三批补 |

## 推荐实施顺序

1. 不动升级链路，新增业务调试协议命令段。
2. 先做只读接口：get_system_status、get_key_events、get_display_state、get_measurement_state、get_device_info、get_faults。
3. 再做低风险控制：trigger_measurement、clear_faults、enter_test_mode、exit_test_mode。
4. 再做配置读写：power/button/unit/DA/level/shot_call/HUD layout。
5. 最后做 Profile 持久化写入和设备/本地弹道差异闭环。

## 第一阶段最小闭环

| 步骤 | 操作 | 期望结果 |
|---|---|---|
| 1 | 连接 BLE | get_system_status 显示 ble_connected=true |
| 2 | Range 短按开机 | power_state=ON，display_state=ON_INITIAL，HUD 有电池符号/区域值 |
| 3 | 读取 display_state | Z1-Z10 与实机 HUD 一致 |
| 4 | Up/Down 短按 | key_events 有事件，brightness 变化 |
| 5 | Range 长按 5s | key_events 为 long，display_state=PROFILE_DISPLAY |
| 6 | Up+Down 长按 5s | display_state=DA_MENU，DA 可切换 |
| 7 | 上位机 trigger_measurement | measurement_state 有距离/错误，display_state 刷新 |
| 8 | 等待 Initial timeout | display_state 从 ON_INITIAL 变 ON_EXTENDED |
| 9 | 等待 Extended/Sleep timeout | display_state 进入 SLEEP |
| 10 | 遥控按键 | SLEEP 可唤醒并测距，OFF 不冷开机 |

## 协议定义待确认项

| 项 | 需要固件确认 |
|---|---|
| 远程按键是否绝对不能冷开机 | 手册说不会 turn on，需要实测或固化规则 |
| Range 在 ON_EXTENDED 下短按后回 ON_INITIAL 还是只刷新 extended | 需要产品规则 |
| RANGE ERROR 是否保留上一测距结果 | 需要确定 UI/API 行为 |
| RANGE ERROR 默认 100-900 档单位跟随 yards/meters 还是固定 | 需要确定 |
| TOO FAR 与 ZOOM OUT 的判定边界 | 需要弹道模块输出原因码 |
| BLE 连接是否保持唤醒 | 手册说 awake 时保持连接，是否反向 keep awake 需定 |
| OTA/debug/test mode 是否禁止自动睡眠 | 调试建议禁止，需要固件策略 |
| Initial/Extended 完全自定义是区域布局还是显示时间也包括 | 手册两者都提到，需要配置结构明确 |
