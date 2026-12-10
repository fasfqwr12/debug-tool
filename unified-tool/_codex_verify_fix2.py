"""
验证假设: 升级交互前先 upgrade_start (挂起 raw 读线程), 握手/info/status 是否就稳。
对照前: 不 start 直接发 -> 握手/status 间歇失败。
顺序: upgrade_start -> 握手x3 -> info -> status -> upgrade_end
"""
import json
import time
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


def magic(hexs):
    p = payload(hexs)
    return int.from_bytes(p[:4], 'big') if len(p) >= 4 else None


HS = frame(0x01, bytes.fromhex('12345678'))

print('1) upgrade_start (挂起读线程):', json.dumps(call('upgrade_start', [], 5), ensure_ascii=False))
print('   status:', json.dumps(call('debug_get_status', [], 5), ensure_ascii=False))

results = []
try:
    for i in range(3):
        r = call('upgrade_send_and_wait', [HS, 3000], 10)
        m = magic(r.get('data', '')) if r.get('success') else None
        ok = (m == 0x87654321) or (m == 0xAA55AA55)
        results.append(ok)
        print('   握手#%d:' % (i + 1), 'OK' if r.get('success') else 'FAIL',
              '| magic=%s' % (hex(m) if m else None))
        time.sleep(0.2)

    ri = call('upgrade_send_and_wait', [frame(0x02), 3000], 10)
    print('   读info:', 'OK' if ri.get('success') else 'FAIL', '| raw=', ri.get('data', '')[:70])

    rs = call('upgrade_send_and_wait', [frame(0x09), 3000], 10)
    print('   读status:', 'OK' if rs.get('success') else 'FAIL', '| raw=', rs.get('data', ''))
finally:
    print('2) upgrade_end (恢复读线程):', json.dumps(call('upgrade_end', [], 5), ensure_ascii=False))

allok = all(results) and len(results) == 3
print('\nRESULT:', 'PASS - 先 upgrade_start 后握手稳定' if allok else 'STILL FLAKY')
