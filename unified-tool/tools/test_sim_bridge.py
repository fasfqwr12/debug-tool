#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_sim_bridge.py —— 桥的端到端自测（不需要板子）

用 pyserial 的 loop:// 当虚拟串口：
    浏览器/HTTP → 桥 → 串口(loop) → 回环 → 桥的解析器
能验的：
    1) 网页能取到（GET / 返回 HTML）
    2) 命令能组帧发出（tx 增长）
    3) 帧能被自己的解析器按同一规则收回（rx 增长，说明帧头/长度/CRC/帧尾自洽）
    4) 参数/测距/按键接口都可调用且不报错

用法：python tools/test_sim_bridge.py
"""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = 8897
BASE = f'http://127.0.0.1:{PORT}'

fails = []


def ck(name, ok, detail=''):
    print(f"[{'PASS' if ok else 'FAIL'}] {name} {detail}")
    if not ok:
        fails.append(name)


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=5) as r:
        return r.read()


def post(path):
    req = urllib.request.Request(BASE + path, method='POST')
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.loads(r.read())


def main():
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / 'tools' / 'oled_sim_bridge.py'),
         '--port', 'loop://', '--http', str(PORT)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        time.sleep(1.5)

        html = get('/').decode('utf-8', 'ignore')
        ck('网页可取', 'OLED1312' in html and 'canvas' in html, f'{len(html)} 字节')

        s0 = json.loads(get('/api/state'))
        ck('初始状态', s0['fb'] == '00' * 48 and s0['online'] is True, '')

        ck('测距注入接口', post('/api/meas?dist=12.34&two=5&h=-1.5&slope=4.5&main=3&alt=5')['ok'], '')
        ck('按键接口', post('/api/key?k=0&e=0')['ok'], '')
        ck('参数接口', post('/api/param?name=unit_yd&val=1')['ok'], '')
        ck('PING 接口', post('/api/ping')['ok'], '')

        time.sleep(0.6)
        s1 = json.loads(get('/api/state'))
        ck('发送计数', s1['tx'] >= 4, f"tx={s1['tx']}")
        ck('回环收帧', s1['rx'] >= 4, f"rx={s1['rx']}")
        ck('无坏帧', s1['bad'] == 0, f"bad={s1['bad']}")
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()

    print(f"\n结论：{'全部通过' if not fails else '失败 ' + ', '.join(fails)}")
    return 0 if not fails else 1


if __name__ == '__main__':
    raise SystemExit(main())
