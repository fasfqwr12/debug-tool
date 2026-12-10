# 微影 i2 接入 unified-tool 集成方案

> 写作日期: 2026-05-12
> 配套文档: `PROJECT_OVERVIEW.md` (项目总览), `I2_PROTOCOL.md` (i2 帧字段表)
> 目标: 不破坏现有 GreenLaser 体系, 把微影 i2 TOF 模块接入 unified-tool,
>       让滑台测试 / 测试报告自动支持 i2 测距 + 波形归档.

---

## 0. 集成原则

1. **不动现有 .pyc**: GreenLaser 6 个机型的所有协议/流程/UI 测试用例不能受影响
2. **复用现有 schema**: SQLite (`test_sessions` + `data_points`) 不做迁移
3. **复用现有报告页**: i2 字段映射到 `raw_data` JSON 已有字段, 报告页 0 改动展示
4. **唯一新加**: 一个测距 provider (.py) + 报告页一个波形弹窗扩展点
5. **名字纠正**: "竞品协议" 误导, 改成 "外部测距协议" (i2 是公司标品)

---

## 1. 改名清单 (Phase A — 已规划, 待执行)

**严格只改用户可见字串**, 内部 ID / CSS class / API / JS 变量全部保留 `competitor`.

### 涉及 7 个文件 / 共约 16 处可见字串

| 文件 | 行 | 原文字 | 改后 |
|---|---|---|---|
| `web/pages/protocol_manager.html` | 28 | `🧪 竞品协议` | `🧪 外部测距协议` |
| `web/pages/protocol_manager.html` | 90 | `<!-- 竞品协议库（Profile） -->` | `<!-- 外部测距协议库（Profile） -->` |
| `web/pages/protocol_manager.html` | 109 | 说明文字 "...竞品协议库..." | "...外部测距协议库..." |
| `web/pages/protocol_manager.html` | 116 | placeholder "...其他竞品命令" | "...其他设备命令" |
| `web/pages/protocol_manager.html` | 301 | `/* 竞品协议 */` CSS 注释 | `/* 外部测距协议 */` |
| `web/pages/settings.html` | 12 | `🧪 竞品协议` | `🧪 外部测距协议` |
| `web/pages/settings.html` | 144 | `<!-- 竞品协议库 -->` | `<!-- 外部测距协议库 -->` |
| `web/pages/settings.html` | 147 | `竞品协议库（本机）` | `外部测距协议库（本机）` |
| `web/pages/settings.html` | 152 | 描述 "...竞品协议..." | "...外部测距协议..." |
| `web/pages/slipway.html` | 310 | 说明 "...竞品协议..." | "...外部测距协议..." |
| `web/pages/slipway.html` | 314 | 提示 "...我司固件 / 竞品协议库..." | "...我司固件 / 外部测距协议库..." |
| `web/js/pages/slipway.js` | 908 | `未绑定竞品Profile` | `未绑定外部测距协议` |
| `web/js/pages/slipway.js` | 964 | `竞品协议库为空` | `外部测距协议库为空` |
| `web/js/pages/slipway.js` | 980 | `当前竞品Profile` | `当前外部测距协议` |
| `web/js/pages/protocol_manager.js` | 461 | 确认对话框 `...竞品Profile...` | `...外部测距协议...` |
| `web/index.html` | 320 | `竞品` tab 标签 (隐藏中) | `外部测距` |
| `web/index.html` | 339 | `竞品协议:` 标签 | `外部测距协议:` |
| `web/index.html` | 341 | `-- 选择竞品协议 --` | `-- 选择外部测距协议 --` |
| `web/index.html` | 363 | hint "...竞品测距走独立Provider..." | "...外部测距走独立Provider..." |
| `web/index.html` | 444 | `🧪 竞品基准控制` | `🧪 外部测距基准控制` |

---

## 2. i2 std 帧 → custom_fixed_frame Profile (Phase B0)

**目标**: 5 分钟出测距值, 验证现有 provider 接得通.

### 操作步骤

1. 打开 unified-tool, 浏览器进 `http://localhost:8766`
2. 左侧导航 → 测距 → 协议管理 → "🧪 外部测距协议" tab
3. 点 ➕ 新建 Profile, 命名 `weiying_i2_std`
4. 在右侧 JSON 区粘贴:

```json
{
  "name": "微影i2-标准测距(快速)",
  "kind": "custom_fixed_frame",
  "baud": 115200,
  "poll_hex": "55 AA 88 FF FF FF FF 84",
  "timeout_ms": 200,
  "send_cmd": true,
  "parser": {
    "sync": "55 AA 88",
    "len": 8,
    "distance": { "offset": 5, "len": 2, "endian": "big" },
    "checksum": { "algo": "sum_byte_low", "offset": 7, "range": [0, 6] }
  }
}
```

5. 💾 保存 → 📏 测距一次
6. 看右侧测距结果:
   - 显示距离 mm = 通过 ✓
   - 显示错误 = checksum / parser 不匹配, 进 B1

### 已知风险

- `checksum.algo: "sum_byte_low"` 是猜的字串. 反编译只确认了 `_crc16_modbus` 实存. 还要查 `_check_checksum` 支持的算法表
- i2 固件 `0x55 AA 88` 帧的实际 checksum 算法 = 低 8 位累加和, 见 `Measuring_F_FPGA.c` / `Serial_Measure.c`

### 若 B0 失败 (Phase B1)

走以下顺序判断:

1. 反编译 `_check_checksum`:
   ```python
   import marshal
   with open(r'core/measure_providers/custom_fixed_frame.pyc','rb') as f: data=f.read()
   code = marshal.loads(data[16:])
   for c in code.co_consts:
       if hasattr(c, 'co_name') and c.co_name == '_check_checksum':
           print(c.co_consts)        # 算法字串清单
           print(c.co_names)
   ```
2. 看支持哪些 algo 名字 (例 `sum_byte` / `sum_byte_low` / `xor` / `crc16`)
3. 选一个最接近的, 或扩展 `_check_checksum` (要改 .pyc, 不推荐) 或写 patch (用 monkey-patch 在启动时注入)
4. 实在不行 → 走 B2 写专用 provider 一锅端

---

## 3. i2 调试帧 → 新 provider `weiying_i2` (Phase B2)

**目标**: 滑台测试每点拿完整字段 + 1000 点波形.

### 为什么不能复用 custom_fixed_frame

| 限制 | custom_fixed_frame | i2 dbg 需求 |
|---|---|---|
| 帧长 | 定长 | ~2016B 不固定 (header + 字段区 + 波形 + sum + 尾) |
| 输出 | 仅 `{ok, raw, distance_mm, error}` | 还要 1000 点 ADC + 全字段 (peak/width/freq/...) |
| 帧识别 | sync + len | 需识别 `AA EE 20 ... BB FF` |

### 新 provider 文件位置

```
core/measure_providers/weiying_i2.py
```

### 接口约定 (跟 custom_fixed_frame 对齐)

```python
@dataclass
class WeiyingI2Config:
    poll_hex:   str       # e.g. "AA EE 20 02 01 00 00 00 BB FF" (stage=2)
    timeout_ms: int = 500
    baud:       int = 115200
    # 解析参数 (从 docs/I2_PROTOCOL.md 钉死的字段偏移):
    wave_endian:     str = "little"   # u16 字节序
    wave_offset:     int = 16         # 1000 点起始偏移 (待 I2_PROTOCOL.md 确认)
    wave_samples:    int = 1000

def weiying_i2_measure_once(serial_manager, cfg: WeiyingI2Config) -> Dict:
    """
    返回标准 measure_provider 接口扩展:
    {
      "ok": True/False,
      "raw": hex_str,
      "distance_mm": int,        # = cal_dist_mm
      "error": str,
      "extra": {                  # ★ 新增字段, 用于塞入 data_points.raw_data
        "cal_dist_mm": int,
        "uncal_dist_mm": int,
        "amplitude": int,        # max_value
        "quality_x1000": int,    # score×10
        "apd_voltage": int,
        "fw_time_ms": int,
        "good_shots": int, "total_shots": int, "retry_count": int,
        "peak_index": int, "noise_max": int,
        "pulse_width": int, "freq_hz": int,
        "valid": 0/1,
        "wave_b64": str          # 2000B → base64
      }
    }
    """
    ...
```

### 调度集成 (难点)

`measure_providers` 调度入口 (`web_api/slipway_api.pyc` 或 `core/...pyc`) 大概率是 hardcoded switch:

```python
# 推测的现有逻辑
if profile.kind == "l1_ascii":          return l1_ascii_measure_once(...)
elif profile.kind == "custom_ascii":    return custom_ascii_measure_once(...)
elif profile.kind == "custom_fixed_frame": return custom_fixed_frame_measure_once(...)
elif profile.kind == "modbus_rtu":      return modbus_rtu_measure_once(...)
else: return {"ok": False, "error": "unknown kind"}
```

注入 `weiying_i2` 三种方式:

**(a)** 反编译调度入口找出函数, 启动时 monkey-patch:
```python
# 在 main_web.py 启动早期
from core.measure_providers import weiying_i2
import core.measure_providers as mp
_orig = mp.dispatch_measure_once
def patched(serial_mgr, cfg):
    if cfg.get("kind") == "weiying_i2":
        return weiying_i2.weiying_i2_measure_once(serial_mgr, cfg)
    return _orig(serial_mgr, cfg)
mp.dispatch_measure_once = patched
```

**(b)** 修改 `core/measure_providers/__init__.py` 增加显式注册 (这是 .py 不是 .pyc, 可以改):
```python
# unified-tool/core/measure_providers/__init__.py
from . import weiying_i2  # noqa
```
不一定生效, 要看后端调度怎么发现 provider.

**(c)** 反编译 + 重打包 `.pyc` (最重, 不推荐).

→ **先反编译调度入口确定结构**, 再选 a 或 b.

### `extra` 字段透传问题

provider 标准接口只返回 `{ok, raw, distance_mm, error}`. **`extra` 字段是新加**, 现有滑台 worker 不知道.

两种处理:

**(i)** 在 weiying_i2 provider 内, 把 extra 序列化进 `raw` 字段 (raw 现在是 hex_str, 可改为 JSON string):
```python
return {
    "ok": True,
    "raw": json.dumps(extra),   # 包含 wave_b64 / cal_dist_mm / ...
    "distance_mm": cal_dist_mm,
    "error": ""
}
```
然后**前端**报告页的 `_safeParseRawData` 已经支持 JSON 解析, **直接出表 + 趋势图**.
但这破坏了 `raw` 原本是 hex_str 的语义, 其他场景可能依赖, 要谨慎.

**(ii)** 滑台 worker 拿到 result 后, 通过 WS 推一条 `slipway_event` 子事件携带 extra, 数据库写入时另查:
逻辑复杂, 不推荐.

**(iii)** 改 provider 接口返回值约定 (加 extra 字段), 滑台 worker monkey-patch 拿 extra 合并进入库逻辑.
对 .pyc 改动最大, 风险大.

→ 推荐 (i), 把 `raw` 用 JSON 替代 hex_str (i2 这条路径专属), 解析端做兼容.

---

## 4. 报告页波形弹窗 (Phase C)

### 现有报告页表格 (`test_data.js: renderFlowSection`)

每行有 14 列, 已含目标/反射率/测量/误差/耗时/幅值/极差/质量/APD/Shots/重试/功率/类型.
**新增一列 "波形"**, 显示 `🌊` 图标按钮:

```javascript
// 伪代码: 在 _getPointDetailFields 旁加
hasWave: Boolean(raw?.wave_b64),

// renderFlowSection 表格行新加一列:
`<td>${detail.hasWave 
    ? `<button class="btn-sm" onclick="TestDataPage.showWaveDialog(${JSON.stringify(point.id)})">🌊</button>` 
    : '--'}</td>`

// 新增方法:
async showWaveDialog(pointId) {
    const point = this.currentPoints.find(p => p.id === pointId);
    const raw = this._safeParseRawData(point.raw_data);
    if (!raw.wave_b64) return Utils.toast('该点无波形数据', 'warning');
    
    // base64 → bytes → BE u16 → array
    const bytes = atob(raw.wave_b64);
    const samples = new Array(1000);
    for (let i = 0; i < 1000; i++) {
        samples[i] = (bytes.charCodeAt(i*2) << 8) | bytes.charCodeAt(i*2+1);
    }
    
    // Chart.js 弹窗
    this._showWaveModal({
        x: Array.from({length: 1000}, (_, i) => i),
        y: samples,
        title: `点 #${point.position}mm 波形 (峰=${raw.peak_index})`
    });
}

_showWaveModal({x, y, title}) {
    // 创建 modal + Chart.js line chart, 使用项目已加载的 Chart.js
}
```

### Chart.js 交互配置

```javascript
new Chart(canvas, {
    type: 'line',
    data: { labels: x, datasets: [{ label: 'ADC', data: y, pointRadius: 0 }] },
    options: {
        responsive: true,
        maintainAspectRatio: false,
        animation: false
    }
});
```

### 集成位置

文件: `web/js/pages/test_data.js`
方法: `_getPointDetailFields`, `renderActiveFlowPanel`, 新加 `openWaveDialog` / `openWaveDialogByPoint` / `renderWaveformChart`
依赖: 现有 Chart.js (报告页趋势图已加载)

---

## 5. 模式切换 (Phase D)

两套 profile 同时存在:

- `weiying_i2_std` (快速, 8B std 帧, 无波形)
- `weiying_i2_dbg` (完整, 2016B dbg 帧, 含波形)

滑台测试启动前在 UI 选哪个 profile 绑定到当前工位即可.

### COM4 实测结果 (2026-05-12)

实测 CH340 `COM4` / `115200`:

- 标准快速测距 `55 AA 88 FF FF FF FF 84` 有 8B 回复。
- `AA EE AF 00 00 00 00 00 BB FF` 无握手回复。
- 直接发送 `AA EE CC 00 00 00 00 00 BB FF` 会返回完整 2016B 波形帧。
- 因此当前实机 profile 建议:

```json
{
  "kind": "weiying_i2_wave",
  "params": {
    "timeout_ms": 2500,
    "stage": 0,
    "send_handshake": false,
    "require_handshake_ack": false
  }
}
```

### `weiying_i2_std` (fast mode)

### "📌 绑定到当前工位测距" 的语义

```
tool_profile.measure_profile_id = "weiying_i2_dbg"  # 或 _std
```

滑台测试 worker 启动循环时:
```python
profile = settings.get_profile(tool_profile.measure_profile_id)
for point in segments:
    move_to(point.position)
    result = dispatch_measure_once(serial_mgr, profile)   # 自动按 kind 选 provider
    save_point(session_id, point, result)
```

---

## 6. 验证清单 (集成完成时跑)

- [ ] 协议管理 → 外部测距协议: 能新建 `weiying_i2_std` 和 `weiying_i2_dbg` 两个 profile
- [ ] 测距一次 (std): 串口 COM4 接 i2, 5m 障碍物, 显示 ~5000mm ± 5mm
- [ ] 测距一次 (dbg): 同上, 显示距离 + raw_data 含 wave_b64
- [ ] 绑定到当前工位 → 滑台测试启动 → 跑通至少 1 个 segment
- [ ] 测试完成 → 报告页查询新 session: 测量/误差/幅值/质量列正常显示
- [ ] 趋势图: 误差 / 幅值 / 质量切换正常
- [ ] 点击任一行 🌊 → 弹窗显示 1000 点波形, 支持框选放大/双击复原
- [ ] GreenLaser 旧 session 仍能正常查看 (无副作用)

---

## 7. 风险点

| 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|
| `_check_checksum` 不支持 sum_byte_low | 中 | std 帧 profile 直接不可用 | 反编译先确认, 或走 B2 |
| 调度 hardcoded switch 拒绝 weiying_i2 | 高 | 新 provider 接不进 | monkey-patch 启动时注入 |
| `raw` 字段塞 JSON 破坏其他 provider 假设 | 中 | 报告页其他场景 raw 解析失败 | 前端 _safeParseRawData 已经处理 JSON, 风险小 |
| 2000B 波形 base64 每点 2.7KB × 100 点 / 测试 = 270KB, 长期累积 | 低 | SQLite 体积膨胀 | 可加"是否归档波形"开关, 默认开 |
| 滑台 worker 在 .pyc 里, 拿 result.extra 字段需 patch | 中 | 数据库只入 distance_mm | 用方案 (i) raw 字段塞 JSON 绕开 |
