"""
端到端验证前端修复: 模拟升级对话框现在走的路径 (同源 HTTP /api/call),
跑 握手 -> 读info -> 读status, 确认都能拿到回包。只读, 不擦不写。
"""
import json
import urllib.request


BASE = 'http://127.0.0.1:8766/api/call'


def call(method, params=None, timeout=15):
    body = json.dumps({'method': method, 'params': params or []}).encode('utf-8')
    req = urllib.request.Request(BASE, data=body, headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8', 'replace'))


def crc16(d):
    c = 0xFFFF
    for x in d:
        c ^= x
        for _ in range(8):
            c = ((c >> 1) ^ 0xA001) if (c & 1) else (c >> 1)
            c &= 0xFFFF
    return c


def frame(cmd, p=b''):
    body = bytes([cmd, len(p) >> 8, len(p) & 255]) + p
    c = crc16(body)
    return (b'\xAA' + body + bytes([c >> 8, c & 255, 0x55])).hex().upper()


def payload(hexs):
    b = bytes.fromhex((hexs or '').replace(' ', ''))
    if len(b) < 7 or b[0] != 0xAA:
        return b''
    ln = (b[2] << 8) | b[3]
    return b[4:4 + ln]


HS = frame(0x01, bytes.fromhex('12345678'))

print('--- 模拟升级对话框 (HTTP /api/call -> upgrade_send_and_wait) ---')

r = call('upgrade_send_and_wait', [HS, 3000], 10)
p = payload(r.get('data', '')) if r.get('success') else b''
magic = int.from_bytes(p[:4], 'big') if len(p) >= 4 else None
print('握手  :', 'OK' if r.get('success') else 'FAIL',
      '| magic=%s' % (hex(magic) if magic else None), '| raw=', r.get('data', ''))
mode = 'BOOT' if magic == 0x87654321 else ('APP' if magic == 0xAA55AA55 else '?')
print('       设备模式 =', mode)

r2 = call('upgrade_send_and_wait', [frame(0x02), 3000], 10)
print('读info:', 'OK' if r2.get('success') else 'FAIL', '| raw=', r2.get('data', '')[:80])

r3 = call('upgrade_send_and_wait', [frame(0x09), 3000], 10)
print('读stat:', 'OK' if r3.get('success') else 'FAIL', '| raw=', r3.get('data', ''))

ok = r.get('success') and r2.get('success') and r3.get('success')
print('\nRESULT:', 'PASS - 升级交互链路通过修复后的路径全部成功' if ok else 'FAIL')
