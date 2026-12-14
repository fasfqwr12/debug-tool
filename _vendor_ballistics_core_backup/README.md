# 弹道解算 C 核（vendored）

本目录是从上位机 `unified-tool/core/algo_c/ballistics` 原样复制进来的**唯一弹道事实源**，
连同编译好的 Windows 运行时 DLL 一起纳入版本管理，保证网页、上位机、设备三端对同一份算法。

## 版本与来源

| 项 | 值 |
|---|---|
| 版本 | `ballistics_core v0.6 compact-g1-g7-euler` |
| 源目录 | `unified-tool/core/algo_c/ballistics/` |
| 运行时 | `unified-tool/core/algo_c/build/ballistics_core_runtime_1793755311505.dll` |
| DLL SHA-256 | `CA7772BEB11B7FB46DAE3B77DD70FA24430BDE54C3CD1713CC3B17CC4BD8297D` |
| DLL 大小 | 70348 B |

## 文件

| 文件 | 作用 |
|---|---|
| `src/ballistics_core.c/.h` | 对外 API：`ballistics_core_solve()` / `ballistics_core_version()` |
| `src/ballistics_physics.c` | G1/G7 阻力表 + 欧拉积分主循环 |
| `src/ballistics_policy.c` | 射击判定（能量阈值、NO SHOT、HUD 故障） |
| `src/ballistics_math.c` | 基础数学 |
| `src/ballistics_internal.h` | 内部结构定义 |
| `src/ballistics_external_compat*.c` | 与外部弹道板（设备端）口径对齐的兼容层 |
| `bin/ballistics_core_runtime_1793755311505.dll` | Windows x64 运行时（上位机加载用） |

## 三端怎么用同一份算法

| 端 | 入口 | 说明 |
|---|---|---|
| 上位机 | 直接加载 `bin/*.dll` | `scope_ballistic_solve_local` |
| 设备（瞄具） | 固件内同一份 C 源码 | 经 W515 代理，方法 `scope_ballistic_solve` |
| 网页 | **不本地解算** | 只显示上面两路的结果，未连接时为空值 |

网页侧的协议帧已与上位机逐字节对齐，见 `tests/ballistic-frame.test.mjs`：

- 52 字节弹道查询帧（`FE FF FF FE … EF FF FF EF`）
- GLPX 弹道事务 `START(flags=0x04)` 28 字节
- GLPX `STOP` 27 字节

## 注意

- DLL 是 Windows x64 二进制，浏览器无法直接加载；网页要算必须走上位机 Bridge。
- 仓库若为公开仓库，本目录内容对外可见；如需保密请先转私有仓库。
