"""电压工具跨页面串口回包路由门禁，不连接真实设备。"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WS_NOTIFY = ROOT / "web/js/ws_notify.js"
DEVICE_TOOLBAR = ROOT / "web/js/device_toolbar.js"


def test_i2_bias_rx_route_gate() -> None:
    """验证全局订阅、嵌套路由租约和既有接收器所有权。"""

    node = shutil.which("node")
    assert node, "缺少 Node.js"
    script = r"""
'use strict';
const assert = require('assert');
global.window = globalThis;
const domReady = [];
const listeners = new Map();
global.CustomEvent = class CustomEvent {
  constructor(type, options = {}) { this.type = type; this.detail = options.detail; }
};
global.document = {
  addEventListener(type, callback) {
    if (type === 'DOMContentLoaded') domReady.push(callback);
    if (!listeners.has(type)) listeners.set(type, new Set());
    listeners.get(type).add(callback);
  },
  removeEventListener(type, callback) { listeners.get(type)?.delete(callback); },
  dispatchEvent(event) {
    [...(listeners.get(event.type) || [])].forEach(callback => callback(event));
    return true;
  },
  getElementById() { return null; },
  querySelector() { return null; },
  querySelectorAll() { return []; },
};
global.localStorage = { getItem() { return null; }, setItem() {} };
global.navigator = {};
global.location = { protocol: 'http:', hostname: '127.0.0.1', port: '8766' };

class FakeWebSocket {
  static OPEN = 1;
  static CONNECTING = 0;
  constructor(url) { this.url = url; this.readyState = FakeWebSocket.CONNECTING; FakeWebSocket.last = this; }
  send(payload) { this.lastPayload = JSON.parse(payload); }
}
global.WebSocket = FakeWebSocket;
eval(__WS_SOURCE__);

(async () => {
window.WsToast.init();
FakeWebSocket.last.readyState = FakeWebSocket.OPEN;
FakeWebSocket.last.onopen();
assert.ok(FakeWebSocket.last.lastPayload.topics.includes('debug_rx_batch'));
assert.strictEqual(await window.WsToast.ensureDebugRxReady(50), true);

eval(__TOOLBAR_SOURCE__);
window.DeviceToolbar._requireSerialReady = async () => true;
let active = false;
let activateCalls = 0;
let deactivateCalls = 0;
window.API = { debug: {
  async getStatus() { return { connected: true, raw_debug_exclusive: active }; },
  async activate() { activateCalls += 1; active = true; return { success: true }; },
  async deactivate() { deactivateCalls += 1; active = false; return { success: true }; },
} };

const first = await window.DeviceToolbar.i2BiasAcquireRxRoute();
const second = await window.DeviceToolbar.i2BiasAcquireRxRoute();
assert.strictEqual(first.success, true);
assert.strictEqual(second.success, true);
assert.strictEqual(activateCalls, 1);
assert.strictEqual(window.DeviceToolbar._i2BiasRxRouteDepth, 2);

// 不加载调试助手页面，直接让全局WS收到一条合法F8回包并穿透到电压解析事件。
function responseFrame(op, slot, channel, rc, pwm, fb, status) {
  const bytes = [0xAA, 0xFE, 0xF8, 0x08, op, ((slot & 0x0F) << 4) | (channel & 0x0F), rc,
    (pwm >> 8) & 0xFF, pwm & 0xFF, (fb >> 8) & 0xFF, fb & 0xFF, status, 0, 0xBB, 0xFF];
  bytes[12] = bytes.slice(2, 12).reduce((sum, value) => sum ^ value, 0) & 0xFF;
  return bytes.map(value => value.toString(16).toUpperCase().padStart(2, '0')).join(' ');
}
let parsedFrame = null;
document.addEventListener('device-toolbar:i2-bias-frame', event => { parsedFrame = event.detail; });
FakeWebSocket.last.onmessage({ data: JSON.stringify({ type: 'debug_rx_batch', data: {
  items: [{ hex: responseFrame(0x82, 0, 1, 0, 900, 11, 0) }],
} }) });
assert.ok(parsedFrame, '全局debug_rx_batch必须在非调试助手页面进入电压解析器');
assert.deepStrictEqual(
  { op: parsedFrame.op, slot: parsedFrame.slot, channel: parsedFrame.channel,
    rc: parsedFrame.rc, pwm: parsedFrame.pwm, fb: parsedFrame.fb },
  { op: 0x82, slot: 0, channel: 1, rc: 0, pwm: 900, fb: 11 },
);
await window.DeviceToolbar.i2BiasReleaseRxRoute();
assert.strictEqual(deactivateCalls, 0);
await window.DeviceToolbar.i2BiasReleaseRxRoute();
assert.strictEqual(deactivateCalls, 1);

active = true;
const reused = await window.DeviceToolbar.i2BiasAcquireRxRoute();
assert.strictEqual(reused.reused, true);
assert.strictEqual(reused.owned, false);
await window.DeviceToolbar.i2BiasReleaseRxRoute();
assert.strictEqual(deactivateCalls, 1, '不能关闭调试助手已拥有的接收器');
process.stdout.write('I2_BIAS_RX_ROUTE_GATE_PASS\n');
})().catch(error => {
  console.error(error && error.stack ? error.stack : error);
  process.exitCode = 1;
});
"""
    script = script.replace("__WS_SOURCE__", json.dumps(WS_NOTIFY.read_text(encoding="utf-8")))
    script = script.replace("__TOOLBAR_SOURCE__", json.dumps(DEVICE_TOOLBAR.read_text(encoding="utf-8")))
    with tempfile.TemporaryDirectory(prefix="i2_bias_route_") as tmp:
        fixture = Path(tmp) / "route_gate.js"
        fixture.write_text(script, encoding="utf-8")
        result = subprocess.run(
            [node, str(fixture)], cwd=ROOT, capture_output=True, text=True, timeout=10, check=False
        )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "I2_BIAS_RX_ROUTE_GATE_PASS" in result.stdout
