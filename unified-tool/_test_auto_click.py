#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自动测试: 截取测试工具的运行按钮 -> 图像识别 -> 自动点击 -> 验证"""

import time
import os
import pyautogui

pyautogui.FAILSAFE = False

try:
    import pygetwindow as gw
except ImportError:
    gw = None

TEMPLATE = os.path.join(os.path.dirname(__file__), "button_template.png")


def find_test_window():
    """找到测试按钮工具窗口"""
    if gw is None:
        print("[!] 未安装 pygetwindow, 使用默认坐标 (500,200,400,300)")
        return 500, 200, 400, 300
    wins = [w for w in gw.getAllWindows() if "测试按钮工具" in (w.title or "")]
    if not wins:
        print("[!] 未找到测试窗口, 使用默认坐标")
        return 500, 200, 400, 300
    w = wins[0]
    print(f"[1] 找到测试窗口: ({w.left},{w.top}) {w.width}x{w.height}")
    return w.left, w.top, w.width, w.height


def locate_blue_button(left, top, width, height):
    """在窗口截图中按颜色 #4299e1 定位运行按钮, 返回屏幕坐标区域"""
    win_shot = pyautogui.screenshot(region=(left, top, width, height))
    px = win_shot.load()
    # 按行统计蓝色像素, 只保留蓝色密集的行(按钮宽 ~200px, 每行应有大量匹配)
    row_hits = {}
    for y in range(0, win_shot.height):
        xs_row = []
        for x in range(0, win_shot.width):
            r, g, b = px[x, y][:3]
            if abs(r - 0x42) < 15 and abs(g - 0x99) < 15 and abs(b - 0xe1) < 15:
                xs_row.append(x)
        if len(xs_row) > 50:  # 行内蓝色像素足够多才算按钮行
            row_hits[y] = (min(xs_row), max(xs_row))
    if not row_hits:
        return None
    ys = sorted(row_hits.keys())
    by0, by1 = ys[0], ys[-1]
    bx0 = min(v[0] for v in row_hits.values())
    bx1 = max(v[1] for v in row_hits.values())
    return (left + bx0, top + by0, bx1 - bx0 + 1, by1 - by0 + 1)


def main():
    print("=== 自动测试开始 ===")

    # 1. 定位测试窗口
    left, top, width, height = find_test_window()

    # 2. 按颜色精确定位"运行"按钮并截取模板
    btn_region = locate_blue_button(left, top, width, height)
    if btn_region is None:
        print("    [失败] 窗口内未找到蓝色按钮")
        return
    region = btn_region
    btn_cy = region[1] + region[3] // 2
    print(f"[2] 颜色定位按钮区域: {region}")
    shot = pyautogui.screenshot(region=region)
    shot.save(TEMPLATE)
    print(f"    模板已保存: {TEMPLATE}")

    # 3. 截取点击前的计数区域 (按钮下方 ~70px)
    count_region = (left + 50, btn_cy + 45, width - 100, 40)
    before = pyautogui.screenshot(region=count_region)
    before.save(os.path.join(os.path.dirname(__file__), "_test_count_before.png"))

    # 4. 图像识别查找按钮
    print("[3] 在屏幕上识别按钮...")
    try:
        location = pyautogui.locateOnScreen(TEMPLATE, confidence=0.8)
    except Exception as e:
        print(f"    识别异常: {e}")
        location = None

    if location is None:
        print("    [失败] 未识别到按钮")
        return

    center = pyautogui.center(location)
    print(f"    [成功] 识别到按钮: {location}, 中心: {center}")

    # 5. 自动点击
    print(f"[4] 自动点击 {center} ...")
    pyautogui.click(center)
    time.sleep(0.8)

    # 6. 验证: 比较点击前后计数区域像素
    after = pyautogui.screenshot(region=count_region)
    after.save(os.path.join(os.path.dirname(__file__), "_test_count_after.png"))

    if list(before.getdata()) != list(after.getdata()):
        print("[5] [验证通过] 点击后计数区域发生变化 -> 按钮被成功点击!")
    else:
        print("[5] [验证存疑] 计数区域未变化, 请人工确认测试窗口的点击次数")

    print("=== 自动测试结束 ===")


if __name__ == "__main__":
    main()
