@echo off
chcp 65001 >nul
cd /d %~dp0
rem 后台启动服务 (已在运行则忽略报错), 然后用 Edge App 模式开独立窗口
tasklist /FI "WINDOWTITLE eq repo-dashboard-server*" 2>nul | find /i "cmd.exe" >nul
if errorlevel 1 (
    start /min "repo-dashboard-server" cmd /c "python main.py --no-browser"
    timeout /t 2 /nobreak >nul
)
start "" msedge --app=http://127.0.0.1:8866/
