#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
浮窗运行按钮工具
用于解决框选区域失败时无法点击运行按钮的问题
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import pyautogui
import time
import threading
import os
from typing import Optional
from PIL import Image, ImageTk

# 禁用 pyautogui 的安全检查（仅用于开发调试）
pyautogui.FAILSAFE = False

class FloatingRunTool:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("运行按钮工具")
        self.root.attributes('-topmost', True)  # 始终置顶
        self.root.overrideredirect(True)  # 无边框窗口
        
        # 设置窗口大小和位置
        self.root.geometry("230x560+100+100")
        
        # 拖拽相关变量
        self._drag_data = {"x": 0, "y": 0}
        
        # 监控状态
        self.monitoring = False
        self.monitor_thread = None
        self.button_template_path = None
        self.confidence = 0.8  # 图像识别置信度
        
        # 创建UI
        self.create_widgets()
        
        # 绑定事件
        self.setup_events()
        
        # 按钮坐标配置（可手动调整）
        self.button_positions = {
            "algo_run": None,  # 算法迭代台的运行按钮
            "ui_test_run": None,  # UI测试的运行按钮
            "cal_start": None,  # 校准的开始按钮
            "custom": None,  # 自定义位置
        }
        
    def create_widgets(self):
        """创建界面组件"""
        # 标题栏（用于拖拽）
        title_bar = tk.Frame(self.root, bg="#2d3748", relief="raised", bd=1)
        title_bar.pack(fill="x")
        
        title_label = tk.Label(
            title_bar,
            text="🚀 运行按钮工具",
            bg="#2d3748",
            fg="#ffffff",
            font=("Microsoft YaHei", 10, "bold")
        )
        title_label.pack(side="left", padx=5, pady=3)
        
        # 关闭按钮
        close_btn = tk.Button(
            title_bar,
            text="×",
            bg="#2d3748",
            fg="#ffffff",
            relief="flat",
            command=self.close_window,
            font=("Arial", 12, "bold")
        )
        close_btn.pack(side="right", padx=5)
        
        # 主内容区
        main_frame = tk.Frame(self.root, bg="#1a202c", padx=10, pady=10)
        main_frame.pack(fill="both", expand=True)
        
        # 按钮样式
        btn_style = {
            "font": ("Microsoft YaHei", 9),
            "relief": "flat",
            "cursor": "hand2",
            "pady": 8
        }
        
        # 图像识别区域
        tk.Label(
            main_frame,
            text="📷 图像识别模式",
            bg="#1a202c",
            fg="#63b3ed",
            font=("Microsoft YaHei", 9, "bold")
        ).pack(pady=2)
        
        # 选择模板图片
        select_img_btn = tk.Button(
            main_frame,
            text="📁 选择按钮模板",
            bg="#718096",
            fg="white",
            command=self.select_template_image,
            **btn_style
        )
        select_img_btn.pack(fill="x", pady=3)
        
        # 截取模板
        capture_btn = tk.Button(
            main_frame,
            text="✂️ 截取按钮模板",
            bg="#ed8936",
            fg="white",
            command=self.capture_button_template,
            **btn_style
        )
        capture_btn.pack(fill="x", pady=3)
        
        # 开始/停止监控
        self.monitor_btn = tk.Button(
            main_frame,
            text="▶️ 开始监控",
            bg="#48bb78",
            fg="white",
            command=self.toggle_monitor,
            **btn_style
        )
        self.monitor_btn.pack(fill="x", pady=3)
        
        # 置信度滑块
        tk.Label(
            main_frame,
            text="识别灵敏度:",
            bg="#1a202c",
            fg="#a0aec0",
            font=("Microsoft YaHei", 8)
        ).pack(pady=(5,0))
        
        self.confidence_scale = tk.Scale(
            main_frame,
            from_=0.5,
            to=1.0,
            resolution=0.05,
            orient="horizontal",
            bg="#1a202c",
            fg="#a0aec0",
            highlightthickness=0,
            command=self.update_confidence
        )
        self.confidence_scale.set(0.8)
        self.confidence_scale.pack(fill="x")
        
        # 状态显示
        self.status_label = tk.Label(
            main_frame,
            text="就绪",
            bg="#1a202c",
            fg="#a0aec0",
            font=("Microsoft YaHei", 8)
        )
        self.status_label.pack(side="bottom", pady=5)
        
        # 模板图片预览
        self.template_preview_label = tk.Label(
            main_frame,
            text="未加载模板",
            bg="#2d3748",
            fg="#a0aec0",
            font=("Microsoft YaHei", 8),
            width=20,
            height=3
        )
        self.template_preview_label.pack(fill="x", pady=(5,0))
        
    def setup_events(self):
        """设置事件绑定"""
        # 标题栏拖拽
        self.root.bind("<ButtonPress-1>", self.on_drag_start)
        self.root.bind("<B1-Motion>", self.on_drag_motion)
        
        # 右键关闭
        self.root.bind("<Button-3>", lambda e: self.close_window())
        
    def on_drag_start(self, event):
        """开始拖拽"""
        self._drag_data["x"] = event.x
        self._drag_data["y"] = event.y
        
    def on_drag_motion(self, event):
        """拖拽中"""
        x = self.root.winfo_x() + (event.x - self._drag_data["x"])
        y = self.root.winfo_y() + (event.y - self._drag_data["y"])
        self.root.geometry(f"+{x}+{y}")
        
    def close_window(self):
        """关闭窗口"""
        self.root.destroy()
        
    def set_custom_position(self):
        """设置自定义点击位置（5秒后点击鼠标位置）"""
        self.status_label.config(text="5秒后点击目标位置...", fg="#ecc94b")
        self.root.update()
        
        def delayed_capture():
            for i in range(5, 0, -1):
                self.status_label.config(text=f"{i}秒后点击目标位置...", fg="#ecc94b")
                self.root.update()
                time.sleep(1)
            
            # 获取当前鼠标位置
            x, y = pyautogui.position()
            self.button_positions["custom"] = (x, y)
            self.status_label.config(text=f"已设置: ({x}, {y})", fg="#48bb78")
            
        threading.Thread(target=delayed_capture, daemon=True).start()
        
    def click_button(self, button_type: str):
        """点击指定按钮"""
        pos = self.button_positions.get(button_type)
        
        if pos is None:
            # 如果未设置位置，提示用户
            self.status_label.config(text="请先设置位置", fg="#fc8181")
            return
        
        x, y = pos
        self.status_label.config(text=f"点击: ({x}, {y})", fg="#63b3ed")
        
        def do_click():
            time.sleep(0.5)  # 延迟以便移动鼠标
            pyautogui.click(x, y)
            time.sleep(0.2)
            self.status_label.config(text="完成", fg="#48bb78")
            
        threading.Thread(target=do_click, daemon=True).start()
    
    def select_template_image(self):
        """选择按钮模板图片"""
        file_path = filedialog.askopenfilename(
            title="选择按钮模板图片",
            filetypes=[
                ("图片文件", "*.png *.jpg *.jpeg *.bmp"),
                ("所有文件", "*.*")
            ]
        )
        
        if file_path:
            self.button_template_path = file_path
            self.status_label.config(text=f"已加载: {os.path.basename(file_path)}", fg="#48bb78")
            self.update_template_preview(file_path)
    
    def capture_button_template(self):
        """截取按钮模板"""
        print("截取按钮模板被点击")
        self.status_label.config(text="3秒后截图，请将鼠标移到按钮上", fg="#ecc94b")
        self.root.update()
        
        def delayed_capture():
            print("延迟截图线程启动")
            for i in range(3, 0, -1):
                self.root.after(0, lambda: self.status_label.config(text=f"{i}秒后截图...", fg="#ecc94b"))
                self.root.after(0, self.root.update)
                time.sleep(1)
            
            # 获取鼠标位置
            x, y = pyautogui.position()
            print(f"鼠标位置: {x}, {y}")
            
            # 截取按钮区域（假设按钮大小约为100x40）
            try:
                screenshot = pyautogui.screenshot(region=(x - 50, y - 20, 100, 40))
                print("截图成功")
                
                # 保存模板
                template_path = os.path.join(os.path.dirname(__file__), "button_template.png")
                screenshot.save(template_path)
                print(f"模板已保存到: {template_path}")
                
                self.button_template_path = template_path
                self.root.after(0, lambda: self.status_label.config(text="模板已保存", fg="#48bb78"))
                self.root.after(0, lambda: self.update_template_preview(template_path))
                
            except Exception as e:
                print(f"截图失败: {str(e)}")
                self.root.after(0, lambda: self.status_label.config(text=f"截图失败: {str(e)}", fg="#fc8181"))
        
        thread = threading.Thread(target=delayed_capture, daemon=True)
        thread.start()
        print("截图线程已启动")
    
    def update_template_preview(self, image_path):
        """更新模板预览"""
        try:
            img = Image.open(image_path)
            img = img.resize((180, 60), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            self.template_preview_label.config(image=photo, text="")
            self.template_preview_label.image = photo
        except Exception as e:
            self.template_preview_label.config(text="预览失败", fg="#fc8181")
    
    def update_confidence(self, value):
        """更新识别置信度"""
        self.confidence = float(value)
    
    def toggle_monitor(self):
        """切换监控状态"""
        if self.monitoring:
            self.stop_monitor()
        else:
            self.start_monitor()
    
    def start_monitor(self):
        """开始监控"""
        if self.button_template_path is None:
            self.status_label.config(text="请先选择或截取模板", fg="#fc8181")
            return
        
        if not os.path.exists(self.button_template_path):
            self.status_label.config(text="模板文件不存在", fg="#fc8181")
            return
        
        self.monitoring = True
        self.monitor_btn.config(text="⏹️ 停止监控", bg="#fc8181")
        self.status_label.config(text="监控中...", fg="#48bb78")
        
        # 启动监控线程
        self.monitor_thread = threading.Thread(target=self.monitor_loop, daemon=True)
        self.monitor_thread.start()
    
    def stop_monitor(self):
        """停止监控"""
        self.monitoring = False
        self.monitor_btn.config(text="▶️ 开始监控", bg="#48bb78")
        self.status_label.config(text="监控已停止", fg="#a0aec0")
    
    def monitor_loop(self):
        """监控循环"""
        click_count = 0
        while self.monitoring:
            # 1. 查找按钮: 找不到是正常情况, 静默继续扫描
            location = None
            try:
                location = pyautogui.locateOnScreen(
                    self.button_template_path,
                    confidence=self.confidence
                )
            except pyautogui.ImageNotFoundException:
                location = None  # 屏幕上没有按钮, 正常, 继续等
            except Exception as e:
                # 真正的异常(如模板文件损坏)才提示, 不中断监控
                print(f"识别异常: {e}")
                location = None

            if location is not None:
                # 2. 找到按钮才点击
                try:
                    center = pyautogui.center(location)
                    pyautogui.click(center)
                    click_count += 1
                    self.root.after(0, lambda c=click_count, p=center: self.status_label.config(
                        text=f"已点击 {c} 次, 位置: ({p.x},{p.y})", fg="#48bb78"))
                    # 点击后冷却, 避免重复点击
                    time.sleep(2)
                except Exception as e:
                    print(f"点击异常: {e}")
                    time.sleep(1)
            else:
                # 3. 没找到: 显示监控中, 不点击不报错
                self.root.after(0, lambda c=click_count: self.status_label.config(
                    text=f"监控中... (已点击 {c} 次)", fg="#63b3ed"))
                time.sleep(0.5)
    
    def run(self):
        """运行应用"""
        self.root.mainloop()

def main():
    """主函数"""
    print("启动浮窗运行按钮工具...")
    print("使用说明：")
    print("1. 拖拽标题栏移动窗口")
    print("2. 图像识别模式：")
    print("   - 点击'截取按钮模板'，3秒后将鼠标移到运行按钮上")
    print("   - 或点击'选择按钮模板'加载已有图片")
    print("   - 调整识别灵敏度（0.5-1.0）")
    print("   - 点击'开始监控'，当屏幕出现按钮时自动点击")
    print("3. 手动模式：点击'设置当前位置'设置固定坐标")
    print("4. 右键或点击×关闭窗口")
    
    app = FloatingRunTool()
    app.run()

if __name__ == "__main__":
    main()
