#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
merge_hex.py —— 把「boot（0x08000000 起）」和「app（0x08004000 起）」两份 hex 合成一份

为什么需要：
    本项目 app 是链接到 0x08004000 的（前面 16KB 是 boot + 升级逻辑），
    但 dsh 的 flash 阶段固定 -e chip（整片擦除），
    只烧 app 会把 boot 擦掉 → 上电没输出、像死机。
    合成一份覆盖 0x08000000 的完整镜像再烧，才能一次烧完、上电就跑。

用法：
    python tools/merge_hex.py boot.hex app.hex out.hex
    python tools/merge_hex.py boot.hex app.hex out.hex --check
"""
import sys


def parse_hex(path):
    """读 Intel HEX，返回 {地址: 字节}"""
    mem = {}
    ext = 0
    for line in open(path, 'r', encoding='utf-8', errors='ignore'):
        line = line.strip()
        if not line.startswith(':'):
            continue
        raw = bytes.fromhex(line[1:])
        n, addr, typ = raw[0], (raw[1] << 8) | raw[2], raw[3]
        payload = raw[4:4 + n]
        if typ == 0:
            for i, b in enumerate(payload):
                mem[ext + addr + i] = b
        elif typ == 4:
            ext = ((payload[0] << 8) | payload[1]) << 16
        elif typ == 1:
            break
    return mem


def write_hex(path, mem):
    """按 16 字节一行写 Intel HEX（扩展线性地址）"""
    out = []
    addrs = sorted(mem)
    i = 0
    cur_ext = None
    while i < len(addrs):
        a = addrs[i]
        ext = a >> 16
        if ext != cur_ext:
            cur_ext = ext
            rec = [0x02, 0x00, 0x00, 0x04, (ext >> 8) & 0xFF, ext & 0xFF]
            out.append(':' + bytes(rec).hex().upper() + '00')  # 校验位稍后统一算
            out[-1] = _rec(rec)
        chunk = []
        start = a
        while i < len(addrs) and len(chunk) < 16 and addrs[i] == start + len(chunk) and (addrs[i] >> 16) == ext:
            chunk.append(mem[addrs[i]])
            i += 1
        rec = [len(chunk), (start >> 8) & 0xFF, start & 0xFF, 0x00] + chunk
        out.append(_rec(rec))
    out.append(':00000001FF')
    open(path, 'w', encoding='ascii', newline='\n').write('\n'.join(out) + '\n')


def _rec(rec):
    s = sum(rec) & 0xFF
    chk = (0x100 - s) & 0xFF
    return ':' + bytes(rec + [chk]).hex().upper()


def main():
    if len(sys.argv) < 4:
        print(__doc__)
        return 1

    boot = parse_hex(sys.argv[1])
    app = parse_hex(sys.argv[2])
    out = sys.argv[3]

    boot_lo = min(boot) if boot else None
    app_lo = min(app) if app else None
    print(f'boot: {hex(boot_lo)}..{hex(max(boot))}  {len(boot)} 字节')
    print(f'app : {hex(app_lo)}..{hex(max(app))}  {len(app)} 字节')

    merged = dict(boot)
    overlap = [a for a in app if a in merged]
    if overlap:
        print(f'!! 有 {len(overlap)} 字节重叠（app 会覆盖 boot），例如 {hex(overlap[0])}')
    merged.update(app)

    write_hex(out, merged)
    lo, hi = min(merged), max(merged)
    print(f'合并：{hex(lo)}..{hex(hi)}  {len(merged)} 字节 → {out}')

    if '--check' in sys.argv:
        # 向量表自检：0x08000000 应该是合法栈顶，0x08000004 应该是复位向量（Thumb）
        sp = int.from_bytes(bytes(merged[i] for i in range(0x08000000, 0x08000004)), 'little')
        rv = int.from_bytes(bytes(merged[i] for i in range(0x08000004, 0x08000008)), 'little')
        ok_sp = 0x20000000 <= sp <= 0x20010000
        ok_rv = (rv & 1) == 1 and lo <= rv <= hi
        print(f'自检 栈顶={hex(sp)} {"OK" if ok_sp else "异常"}  复位向量={hex(rv)} {"OK" if ok_rv else "异常"}')
        if not (ok_sp and ok_rv):
            return 2
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
