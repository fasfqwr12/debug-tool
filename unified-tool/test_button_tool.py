#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
测试按钮工具
用于测试浮窗工具的图像识别和点击功能
"""

import tkinter as tk
from tkinter import ttk
import random

class TestButtonTool:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("测试按钮工具")
        self.root.geometry("400x300+500+200")
        self.root.attributes('-topmost', True)
        
        # 创建UI
        self.create_widgets()
        
    def create_widgets(self):
        """创建界面组件"""
        # 标题
        title_label = tk.Label(
            self.root,
            text="🧪 测试按钮工具",
            font=("Microsoft YaHei", 16, "bold"),
            fg="#333333"
        )
        title_label.pack(pady=20)
        
        # 说明
        info_label = tk.Label(
            self.root,
            text="点击下方按钮测试浮窗工具的识别功能",
            font=("Microsoft YaHei", 10),
            fg="#666666"
        )
        info_label.pack(pady=10)
        
        # 测试按钮（模拟运行按钮）
        self.test_btn = tk.Button(
            self.root,
            text="▶ 运行",
            font=("Microsoft YaHei", 14, "bold"),
            bg="#4299e1",
            fg="white",
            relief="flat",
            cursor="hand2",
            padx=30,
            pady=10,
            command=self.on_click
        )
        self.test_btn.pack(pady=20)
        
        # 点击计数
        self.click_count = 0
        self.count_label = tk.Label(
            self.root,
            text="点击次数: 0",
            font=("Microsoft YaHei", 12),
            fg="#333333"
        )
        self.count_label.pack(pady=10)
        
        # 随机位置按钮（测试识别能力）
        move_btn = tk.Button(
            self.root,
            text="🔄 随机移动按钮位置",
            font=("Microsoft YaHei", 10),
            bg="#718096",
            fg="white",
            relief="flat",
            cursor="hand2",
            padx=20,
            pady=5,
            command=self.move_button
        )
        move_btn.pack(pady=10)
        
    def on_click(self):
        """按钮点击事件"""
        self.click_count += 1
        self.count_label.config(text=f"点击次数: {self.click_count}")
        
        # 改变按钮颜色作为反馈
        colors = ["#4299e1", "#48bb78", "#ed8936", "#9f7aea", "#fc8181"]
        self.test_btn.config(bg=random.choice(colors))
        
    def move_button(self):
        """随机移动按钮位置"""
        # 移除按钮
        self.test_btn.pack_forget()
        
        # 重新添加按钮（会自动居中）
        self.test_btn.pack(pady=20)
        
    def run(self):
        """运行应用"""
        self.root.mainloop()

def main():
    """主函数"""
    print("启动测试按钮工具...")
    print("使用说明：")
    print("1. 使用浮窗工具截取这个'运行'按钮作为模板")
    print("2. 点击'开始监控'")
    print("3. 点击'运行'按钮测试识别和点击功能")
    print("4. 点击'随机移动按钮位置'测试识别的鲁棒性")
    
    app = TestButtonTool()
    app.run()

if __name__ == "__main__":
    main()
