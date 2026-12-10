@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

REM ============================================================
REM 桌面版 (pywebview 内嵌 WebView2) + F12 DevTools
REM ============================================================
REM 启动后, 在窗口里:
REM   1. 按 F12, 或者
REM   2. 右键 -> "检查" / "Inspect element"
REM 即可调出开发者工具 (Console / Network / DOM 等)
REM ============================================================

echo [info] Killing any leftover main_web.py / GreenLaser_Tool.exe instances...
taskkill /F /IM "GreenLaser_Tool.exe" /T 2>nul
for /f "tokens=2" %%i in ('tasklist /FI "IMAGENAME eq python.exe" /FO CSV /NH ^| findstr /I "python.exe"') do (
    REM 只 kill 跑 main_web.py 的 python (留下其他 python 进程)
    wmic process where "ProcessId=%%~i" get CommandLine 2>nul | findstr /I "main_web.py" >nul
    if not errorlevel 1 (
        echo [info] killing python PID %%~i (running main_web.py)
        taskkill /F /PID %%~i /T 2>nul
    )
)

REM 强制 webview (而不是浏览器), 强制 devtools
set "GL_FORCE_WEBVIEW=1"
set "GL_NO_WEBVIEW="
set "GL_WEBVIEW_DEBUG=1"
set "GL_LOG_LEVEL=INFO"

if not exist logs mkdir logs

echo [info] launching desktop GUI with F12 DevTools enabled...
echo [info] env: GL_FORCE_WEBVIEW=%GL_FORCE_WEBVIEW% GL_WEBVIEW_DEBUG=%GL_WEBVIEW_DEBUG%
echo.
echo 提示:
echo   F12 或右键 ^"检查^" 打开 DevTools
echo   关闭程序: 直接关窗口或 Ctrl+C 这个 cmd
echo.

python main_web.py

endlocal
