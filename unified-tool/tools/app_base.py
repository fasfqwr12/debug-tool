#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
app_base.py —— 在「有 boot 的产线镜像」和「直连 0x08000000 的调试镜像」之间切换

为什么要有这个脚本：
    板子上 0x08000000~0x08003FFF 是 boot，app 必须链接到 0x08004000；
    调试时想让 MCU 直接从 app 启动（不要 boot 校验），就得把 app 挪到 0x08000000。
    手改 Keil 内存布局容易忘、容易点错，所以用脚本切，并且带备份和状态查询。

用法：
    python tools/app_base.py status
    python tools/app_base.py boot      # 链接到 0x08004000（产线，配合 boot）
    python tools/app_base.py debug     # 链接到 0x08000000（调试，直启）

注意：
    - 只改 GD32F30X_CL 这一组（实际在编的 target），其它 target 不动；
    - 切换后必须重新编译，出来的 hex 起始地址才跟着变；
    - 调试镜像会覆盖 boot，调完记得烧回整包或切回 boot 再灌 app。
"""
import re
import shutil
import sys
import os

TEMPLATE_DIR = os.environ.get(
    'J51_TEMPLATE',
    r'E:\tof\xuRxuG\danguangzi\daimai\GD32F30x_Firmware_Library_V2.2.0_A379'
    r'\GD32F30x_Firmware_Library_V2.2.0\Template')
UVPROJX = os.path.join(TEMPLATE_DIR, 'Keil_project', 'Project.uvprojx')

# 两个布局：起始地址、大小（0x18000=96KB 给 boot 版；0x20000=128KB 直启版）
BASES = {
    'boot':  ('0x8004000', '0x18000'),
    'debug': ('0x8000000', '0x20000'),
}


def read(path):
    with open(path, 'r', encoding='utf-8', errors='replace') as f:
        return f.read()


def target_block(text, name='GD32F30X_CL'):
    """取某个 target 的整段 XML"""
    parts = re.split(r'(?=<Target>)', text)
    for part in parts[1:]:
        if '<TargetName>%s</TargetName>' % name in part:
            return part
    raise SystemExit('找不到 target %s' % name)


def current_base(text):
    block = target_block(text)
    r4 = re.search(r'<OCR_RVCT4>(.*?)</OCR_RVCT4>', block, re.S)
    start = re.search(r'<StartAddress>(.*?)</StartAddress>', r4.group(1)).group(1)
    size = re.search(r'<Size>(.*?)</Size>', r4.group(1)).group(1)
    return start, size


def set_base(text, start, size):
    block = target_block(text)
    old = re.search(r'<OCR_RVCT4>.*?</OCR_RVCT4>', block, re.S).group(0)
    new = old
    new = re.sub(r'<StartAddress>.*?</StartAddress>', '<StartAddress>%s</StartAddress>' % start, new)
    new = re.sub(r'<Size>.*?</Size>', '<Size>%s</Size>' % size, new)
    return text.replace(old, new)


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ('status', 'boot', 'debug'):
        print(__doc__)
        return 1

    cmd = sys.argv[1]
    text = read(UVPROJX)
    start, size = current_base(text)

    if cmd == 'status':
        mode = '未知'
        for k, (s, z) in BASES.items():
            if s.lower() == start.lower() and z.lower() == size.lower():
                mode = k
        print('当前链接布局: start=%s size=%s  (%s)' % (start, size, mode))
        return 0

    want_start, want_size = BASES[cmd]
    if start.lower() == want_start.lower() and size.lower() == want_size.lower():
        print('已经是 %s 布局（%s/%s），不用改' % (cmd, want_start, want_size))
        return 0

    shutil.copyfile(UVPROJX, UVPROJX + '.bak-switch')
    with open(UVPROJX, 'w', encoding='utf-8', newline='') as f:
        f.write(set_base(text, want_start, want_size))
    print('已切换到 %s 布局: %s / %s（备份 %s.bak-switch）'
          % (cmd, want_start, want_size, os.path.basename(UVPROJX)))
    print('记得重新编译，hex 起始地址才会跟着变')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
