#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
oled_sim_bridge.py —— 固件仿真桥（串口 ⇄ 网页）

================================ 干什么 ================================

   浏览器(oled1312_sim_live.html)  ──HTTP──▶ 本桥 ──串口──▶ 固件
                                   ◀──HTTP── 本桥 ◀──串口── 固件

   下发给固件：按键 K、测距注入 MEAS_SET、参数 PARAM_SET、PING
   固件回传：  F 帧（48 字节显存位图）、S 帧（当前页/阶段）、ACK/PONG

================================ 协议 ====================================

   帧：0xAA 0x55 | TYPE | LEN | PAYLOAD | CRC8(0x07) | 0x0D 0x0A
   CRC 覆盖 TYPE + LEN + PAYLOAD；三个保险：帧头、CRC、帧尾。
   与固件 ui/sim/ui_sim.c 完全一致（tools/test_sim_codec.py 会对账）。

================================ 用法 ====================================

   python tools/oled_sim_bridge.py --port COM23
   python tools/oled_sim_bridge.py --port COM23 --baud 115200 --http 8899
   python tools/oled_sim_bridge.py --selftest      # 不连串口，只跑编解码自检

   然后浏览器打开 http://127.0.0.1:8899/
"""
import argparse
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

SOF1, SOF2, EOF1, EOF2 = 0xAA, 0x55, 0x0D, 0x0A

T_KEY, T_MEAS_SET, T_PARAM_SET, T_PING = 0x01, 0x02, 0x03, 0x04
T_SLOTS_REQ, T_PARAMS_REQ = 0x05, 0x06
T_PAGE_GOTO = 0x07
T_EVENT     = 0x08
T_KEY_LEVEL = 0x09
T_ANGLE_SET = 0x0A      # 注入角度 pitch/yaw（0.01°）
T_MEAS_SRC  = 0x0B      # 切数据源 0=模拟 1=真机
T_MEAS_2PT  = 0x0C      # 一次给两个点 A(d,p,y)+B(d,p,y)
T_KEYS      = 0x89      # 回传：物理按键 Status/Keycount
T_FB, T_STATUS, T_ACK, T_PONG, T_SLOT, T_PARAM, T_REC = 0x81, 0x82, 0x83, 0x84, 0x85, 0x87, 0x88

FB_BYTES = 48
HERE = os.path.dirname(os.path.abspath(__file__))
PAGE_DEFAULT = os.path.join(HERE, '..', 'web', 'pages', 'oled1312_sim_live.html')


def crc8(data: bytes, crc: int = 0) -> int:
    """CRC8 多项式 0x07，初值 0，可增量累加（与固件同一个实现）"""
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = ((crc << 1) ^ 0x07) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def build_frame(ftype: int, payload: bytes = b'') -> bytes:
    """组一帧：帧头 + 类型 + 长度 + 载荷 + CRC + 帧尾"""
    body = bytes([ftype, len(payload)]) + payload
    return bytes([SOF1, SOF2]) + body + bytes([crc8(body), EOF1, EOF2])


class FrameParser:
    """逐字节状态机，规则与固件 ui_sim.c 完全对称"""

    def __init__(self):
        self.st = 0            # 0 找帧头1 1 找帧头2 2 类型 3 长度 4 载荷+CRC 5 尾1 6 尾2
        self.type = 0
        self.len = 0
        self.buf = bytearray()
        self.bad = 0

    def feed(self, data: bytes):
        frames = []
        for b in data:
            f = self._one(b)
            if f:
                frames.append(f)
        return frames

    def _one(self, b):
        st = self.st
        if st == 0:
            if b == SOF1:
                self.st = 1
        elif st == 1:
            self.st = 2 if b == SOF2 else (1 if b == SOF1 else 0)
        elif st == 2:
            self.type = b
            self.st = 3
        elif st == 3:
            if b > 48:
                self.bad += 1
                self.st = 0
            else:
                self.len = b
                self.buf = bytearray()
                self.st = 4
        elif st == 4:
            self.buf.append(b)
            if len(self.buf) >= self.len + 1:
                body = bytes([self.type, self.len]) + bytes(self.buf[:self.len])
                if crc8(body) != self.buf[self.len]:
                    self.bad += 1
                    self.st = 0
                else:
                    self.st = 5
        elif st == 5:
            self.st = 6 if b == EOF1 else 0
            if self.st == 0:
                self.bad += 1
        elif st == 6:
            if b == EOF2:
                f = (self.type, bytes(self.buf[:self.len]))
                self.st = 0
                return f
            self.bad += 1
            self.st = 0
        return None


class SimLink:
    """串口连接 + 最新状态缓存（网页轮询这里）"""

    def __init__(self, port=None, baud=115200):
        self.lock = threading.Lock()
        self.ser = None
        self.parser = FrameParser()
        self.fb = bytes(FB_BYTES)
        self.slots = {}        # 组件槽：name -> [state, sel, text]
        self.params = {}       # 全局参数：name -> int
        self.page = ''
        self.phase = 0
        self.busy = 0
        self.rx = 0
        self.tx = 0
        self.rec = {}
        self.keys = {}       # 物理按键：shot/mode/dial
        self.ack = []          # 最近几条 ACK
        self.online = False
        self.last_rx_time = 0.0
        # --- 原始字节 tee（给波形上位机用，只读旁路，不影响原有解析）---
        self.raw_buf = bytearray()
        self.raw_total = 0
        self.raw_max = 262144
        self.raw_lock = threading.Lock()
        if port:
            self._open(port, baud)

    def _open(self, port, baud):
        import serial  # 延迟导入：--selftest 不需要
        # 支持 loop:// 之类的 URL（没有板子时用来测链路）
        if '://' in port:
            self.ser = serial.serial_for_url(port, baud, timeout=0.02)
        else:
            self.ser = serial.Serial(port, baud, timeout=0.02)
        self.online = True
        threading.Thread(target=self._reader, daemon=True).start()

        # 一开机就把「全量槽 + 全量参数 + 状态」要一遍：
        # 上位机仿真器一打开就能拿到完整的 state，不用等某个组件碰巧变化
        def _bootstrap():
            time.sleep(0.3)
            self.send(T_SLOTS_REQ)
            self.send(T_PARAMS_REQ)
        threading.Thread(target=_bootstrap, daemon=True).start()
        print(f'[桥] 串口已打开 {port} @ {baud}')

    def _reader(self):
        while True:
            try:
                data = self.ser.read(256)
            except Exception as e:                     # 拔线/占用
                print(f'[桥] 串口读失败：{e}')
                self.online = False
                return
            if not data:
                continue
            self.last_rx_time = time.time()
            with self.raw_lock:
                self.raw_buf.extend(data)
                self.raw_total += len(data)
                if len(self.raw_buf) > self.raw_max:
                    del self.raw_buf[:len(self.raw_buf) - self.raw_max]
            for ftype, payload in self.parser.feed(data):
                self._on_frame(ftype, payload)

    def _on_frame(self, ftype, payload):
        with self.lock:
            self.rx += 1
            if ftype == T_FB and len(payload) == FB_BYTES:
                self.fb = payload
            elif ftype == T_STATUS and len(payload) >= 3:
                n = payload[0]
                self.page = payload[1:1 + n].decode('ascii', 'ignore')
                self.phase = payload[1 + n]
                self.busy = payload[2 + n]
            elif ftype == T_SLOT and len(payload) >= 4:
                nlen = payload[3]
                if 4 + nlen + 1 <= len(payload):
                    name = payload[4:4 + nlen].decode('ascii', 'ignore')
                    tlen = payload[4 + nlen]
                    end = 5 + nlen + tlen
                    text = payload[5 + nlen:end].decode('ascii', 'ignore') if end <= len(payload) else ''
                    self.slots[name] = [payload[1], payload[2], text]
            elif ftype == T_KEYS and len(payload) >= 6:
                self.keys = {
                    'shot': {'status': payload[0], 'hold': payload[3]},
                    'mode': {'status': payload[1], 'hold': payload[4]},
                    'dial': {'status': payload[2], 'hold': payload[5]},
                }
                if len(payload) >= 9:   # 后 3 字节是调试量：目标码数、推荐杆下标
                    self.keys['tgt'] = payload[6] | (payload[7] << 8)
                    cu = payload[8]
                    self.keys['club'] = cu - 256 if cu >= 128 else cu
            elif ftype == T_PARAM and len(payload) >= 5:
                nlen = payload[2]
                if 3 + nlen + 2 <= len(payload):
                    name = payload[3:3 + nlen].decode('ascii', 'ignore')
                    v = payload[3 + nlen] | (payload[4 + nlen] << 8)
                    if v >= 0x8000:
                        v -= 0x10000
                    self.params[name] = v
            elif ftype == T_REC and len(payload) >= 9:
                """推荐杆明细：目标码 / 两根杆概率‰ / 档位。
                概率差 <=100‰(=10 个百分点) 摆两行，否则只摆一根。"""
                self.rec = {
                    'target': payload[0] | (payload[1] << 8),
                    'p0': payload[2] | (payload[3] << 8),
                    'p1': payload[4] | (payload[5] << 8),
                    'main': payload[10] if payload[10] < 128 else payload[10] - 256,
                    'alt': payload[11] if payload[11] < 128 else payload[11] - 256,
                    'status': payload[12],
                }
                if len(payload) >= 13:
                    self.rec['n0'] = payload[6] | (payload[7] << 8)
                    self.rec['n1'] = payload[8] | (payload[9] << 8)
            elif ftype == T_ACK and len(payload) == 2:
                self.ack.append({'type': payload[0], 'code': payload[1]})
                self.ack = self.ack[-8:]

    def send(self, ftype, payload=b''):
        return self.write(build_frame(ftype, payload))

    def write(self, frame, n=1):
        """原样写字节（一个 write 里可以并多帧，顺序确定）"""
        if not self.ser:
            return False
        with self.lock:
            try:
                self.ser.write(frame)
                self.tx += n
            except Exception as e:
                print(f'[桥] 写串口失败：{e}')
                return False
        return True

    # ---------- 具体命令 ----------
    def key(self, k, e=0):
        return self.send(T_KEY, bytes([k & 0xFF, e & 0xFF]))

    def meas(self, dist_m, two_m, h_m, slope_deg, main, alt, ok=1):
        def s16(v):
            v = int(round(v))
            v = max(-32768, min(32767, v))
            return bytes([v & 0xFF, (v >> 8) & 0xFF])
        def u16(v):
            v = int(round(v))
            v = max(0, min(65535, v))
            return bytes([v & 0xFF, (v >> 8) & 0xFF])
        # 距离用 dm（0.1m）：cm 只有 int16，超 327.67m 就翻负、整发被固件丢掉
        payload = (bytes([ok & 0xFF]) + u16(dist_m * 10) + s16(two_m * 100) +
                   s16(h_m * 100) + s16(slope_deg * 10) +
                   bytes([main & 0xFF, alt & 0xFF]))
        return self.send(T_MEAS_SET, payload)

    def angle(self, pitch_deg, yaw_deg=0.0):
        def s16(v):
            v = int(round(v * 100))
            v = max(-32768, min(32767, v))
            return bytes([v & 0xFF, (v >> 8) & 0xFF])
        return self.send(T_ANGLE_SET, s16(pitch_deg) + s16(yaw_deg))

    def two(self, d1, p1, y1, d2, p2, y2):
        """两个点一次下发：距离(m)/俯仰(°)/偏航(°) ×2"""
        def s16(v, scale):
            v = int(round(v * scale))
            v = max(-32768, min(32767, v))
            return bytes([v & 0xFF, (v >> 8) & 0xFF])
        def u16(v):
            v = int(round(v))
            v = max(0, min(65535, v))
            return bytes([v & 0xFF, (v >> 8) & 0xFF])
        # 距离 dm（0.1m），和固件同口径
        payload = (u16(d1 * 10) + s16(p1, 100) + s16(y1, 100) +
                   u16(d2 * 10) + s16(p2, 100) + s16(y2, 100))
        return self.send(T_MEAS_2PT, payload)

    def shot(self, dist_m, pitch_deg, yaw_deg, main=-1, alt=-1):
        """一次把 角度+距离+按键 三帧连着写下去。

        分开发会出现"这一发用的还是上一次的距离"：按键帧和注入帧在串口上
        排队顺序不保证，屏上就是隔一发推荐杆不对。"""
        def s16(v):
            v = int(round(v)); v = max(-32768, min(32767, v))
            return bytes([v & 0xFF, (v >> 8) & 0xFF])
        def u16(v):
            v = int(round(v)); v = max(0, min(65535, v))
            return bytes([v & 0xFF, (v >> 8) & 0xFF])
        a = build_frame(T_ANGLE_SET, s16(pitch_deg * 100) + s16(yaw_deg * 100))
        m = build_frame(T_MEAS_SET, bytes([1]) + u16(dist_m * 10) + s16(0) + s16(0) +
                        s16(0) + bytes([main & 0xFF, alt & 0xFF]))
        k = build_frame(T_KEY, bytes([0, 0]))
        return self.write(a + m + k, 3)

    def src(self, which=0):
        return self.send(T_MEAS_SRC, bytes([1 if which else 0]))

    def param(self, name, val):
        nb = name.encode('ascii')[:15]
        v = int(val)
        payload = bytes([len(nb)]) + nb + bytes([v & 0xFF, (v >> 8) & 0xFF])
        return self.send(T_PARAM_SET, payload)

    def ping(self):
        return self.send(T_PING)

    def state(self):
        with self.lock:
            return {
                'online': self.online,
                'fb': self.fb.hex(),
                'slots': {k: {'state': v[0], 'show': v[0] > 0, 'sel': v[1], 'text': v[2]}
                          for k, v in self.slots.items()},
                'params': dict(self.params),
                'page': self.page,
                'phase': self.phase,
                'busy': self.busy,
                'rec': dict(self.rec),
                'keys': dict(self.keys),
                'rx': self.rx,
                'tx': self.tx,
                'bad': self.parser.bad,
                'ack': self.ack[-3:],
            }


def make_handler(link: SimLink, page_path: str):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code=200, body=b'', ctype='application/json'):
            self.send_response(code)
            self.send_header('Content-Type', ctype)
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode('utf-8'))

        def do_OPTIONS(self):
            self.send_response(204)
            self.send_header('Access-Control-Allow-Origin', '*')
            self.send_header('Access-Control-Allow-Methods', 'GET,POST,OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type')
            self.end_headers()

        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}

            if u.path in ('/', '/index.html'):
                try:
                    with open(page_path, 'rb') as f:
                        self._send(200, f.read(), 'text/html; charset=utf-8')
                except FileNotFoundError:
                    self._send(404, b'page not found', 'text/plain')
                return

            if u.path == '/raw':
                """波形上位机取原始字节，只读不占用串口：/raw?since=<offset>"""
                try:
                    since = int(q.get('since', '0') or 0)
                except ValueError:
                    since = 0
                with link.raw_lock:
                    total = link.raw_total
                    base = total - len(link.raw_buf)
                    start = since if since > base else base
                    if start < 0:
                        start = 0
                    chunk = bytes(link.raw_buf[start - base:])
                if len(chunk) > 65536:
                    chunk = chunk[:65536]
                self._json({'total': start + len(chunk), 'from': start, 'hex': chunk.hex()})
                return

            if u.path == '/api/state':
                self._json(link.state())
                return

            if u.path == '/api/pattern':
                if 'elem' in q:
                    el = int(q.get('elem', '0') or 0) & 0xFFFF
                    ok = link.send(0x0D, bytes([3, el & 0xFF, (el >> 8) & 0xFF]))
                    self._json({'ok': bool(ok), 'mode': 3, 'elem': el})
                elif 'seg' in q:
                    seg = int(q.get('seg', '0') or 0) & 0xFFFF
                    ok = link.send(0x0D, bytes([2, seg & 0xFF, (seg >> 8) & 0xFF]))
                    self._json({'ok': bool(ok), 'mode': 2, 'seg': seg})
                else:
                    on = 0 if q.get('on', '1') in ('0', 'false', '') else 1
                    ok = link.send(0x0D, bytes([on]))
                    self._json({'ok': bool(ok), 'on': on})
                return

            if u.path == '/api/params':
                ok = link.send(T_PARAMS_REQ)
                self._json({'ok': ok})
                return

            if u.path == '/api/slots':
                ok = link.send(T_SLOTS_REQ)
                self._json({'ok': ok})
                return

            if u.path == '/api/page':
                """调试跳页：/api/page?id=POWER_OFF"""
                pid = q.get('id', '').encode('ascii', 'ignore')[:15]
                self._json({'ok': link.send(T_PAGE_GOTO, pid)})
                return

            if u.path == '/api/keylevel':
                """按键电平：/api/keylevel?k=0&down=1（组合键要能按住 SHOT）"""
                ok = link.send(T_KEY_LEVEL, bytes([int(q.get('k', 0)) & 0xFF,
                                                   int(q.get('down', 0)) & 0xFF]))
                self._json({'ok': ok})
                return

            if u.path == '/api/event':
                """投语义事件：/api/event?ev=5（5=CAL_ENTER，6=COMBO_EXIT）"""
                ok = link.send(T_EVENT, bytes([int(q.get('ev', 0)) & 0xFF]))
                self._json({'ok': ok})
                return

            if u.path == '/api/key':
                ok = link.key(int(q.get('k', 0)), int(q.get('e', 0)))
                self._json({'ok': ok})
            if u.path == '/api/meas':
                ok = link.meas(float(q.get('dist', 150.0)), float(q.get('two', 39.2)),
                               float(q.get('h', 10.5)), float(q.get('slope', 1.0)),
                               int(q.get('main', 7)), int(q.get('alt', 6)),
                               int(q.get('ok', 1)))
                self._json({'ok': ok})
                return

            if u.path == '/api/shot':
                ok = link.shot(float(q.get('dist', 150.0)),
                               float(q.get('pitch', 0.0)), float(q.get('yaw', 0.0)),
                               int(q.get('main', -1)), int(q.get('alt', -1)))
                self._json({'ok': ok})
                return

            if u.path == '/api/angle':
                ok = link.angle(float(q.get('pitch', 0.0)), float(q.get('yaw', 0.0)))
                self._json({'ok': ok})
                return

            if u.path == '/api/two':
                ok = link.two(float(q.get('d1', 150)), float(q.get('p1', 0)), float(q.get('y1', 0)),
                              float(q.get('d2', 160)), float(q.get('p2', 0)), float(q.get('y2', 3)))
                self._json({'ok': ok})
                return

            if u.path == '/api/keys':
                self._json(link.state().get('keys', {}))
                return

            if u.path == '/api/src':
                ok = link.src(int(q.get('src', 0)))
                self._json({'ok': ok})
                return

            if u.path == '/api/param':
                ok = link.param(q.get('name', ''), q.get('val', 0))
                self._json({'ok': ok})
                return

            if u.path == '/api/ping':
                self._json({'ok': link.ping()})
                return

            self._json({'error': 'not found'}, 404)

        def do_POST(self):
            self.do_GET()

    return H


def selftest():
    """编解码自检：和固件 dump_frames 的输出逐字节比对"""
    expect = {
        'KEY':   'aa5501020000c00d0a',
        'MEAS':  'aa55020b01d204f4016aff2d0003058e0d0a',
        'PARAM': 'aa55030a07756e69745f79640100f50d0a',
        'PING':  'aa550400540d0a',
    }

    def s16(v):
        v = int(round(v))
        return bytes([v & 0xFF, (v >> 8) & 0xFF])

    frames = {
        'KEY': build_frame(T_KEY, bytes([0, 0])),
        'MEAS': build_frame(T_MEAS_SET, bytes([1]) + s16(1234) + s16(500) + s16(-150) + s16(45) + bytes([3, 5])),
        'PARAM': build_frame(T_PARAM_SET, bytes([7]) + b'unit_yd' + s16(1)),
        'PING': build_frame(T_PING),
    }

    bad = 0
    for k, want in expect.items():
        got = frames[k].hex()
        ok = got == want
        print(f"[{'PASS' if ok else 'FAIL'}] {k:6s} {got}")
        if not ok:
            print(f"        期望 {want}")
            bad += 1

    # 解析回环：把固件可能发来的 FB 帧塞进解析器
    p = FrameParser()
    payload = bytes((i * 7) & 0xFF for i in range(FB_BYTES))
    got = p.feed(b'\x00\xff' + build_frame(T_FB, payload) + b'\xaa')
    ok = len(got) == 1 and got[0][0] == T_FB and got[0][1] == payload
    print(f"[{'PASS' if ok else 'FAIL'}] FB 解析回环")
    bad += 0 if ok else 1

    # 坏 CRC 必须丢弃
    f = bytearray(build_frame(T_PING))
    f[-3] ^= 0xFF
    p2 = FrameParser()
    got2 = p2.feed(bytes(f))
    ok = len(got2) == 0 and p2.bad >= 1
    print(f"[{'PASS' if ok else 'FAIL'}] 坏 CRC 丢弃")
    bad += 0 if ok else 1

    print(f'\n结论：{"全部通过" if bad == 0 else f"失败 {bad} 项"}')
    return 0 if bad == 0 else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', default=None, help='串口，如 COM23；不填则只开网页')
    ap.add_argument('--baud', type=int, default=115200)
    ap.add_argument('--http', type=int, default=8899)
    ap.add_argument('--page', default=PAGE_DEFAULT)
    ap.add_argument('--selftest', action='store_true')
    a = ap.parse_args()

    if a.selftest:
        raise SystemExit(selftest())

    link = SimLink(a.port, a.baud)
    srv = ThreadingHTTPServer(('127.0.0.1', a.http), make_handler(link, a.page))
    print(f'[桥] 网页：http://127.0.0.1:{a.http}/   （串口 {"已连" if a.port else "未连"}）')
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\n[桥] 退出')


if __name__ == '__main__':
    main()
