@echo off
chcp 65001 >nul
cd /d "%~dp0"

rem 优先用已打包的 EXE（免装 Python），没有再用源码启动
if exist "dist\i2_电压标定与限距.exe" (
    start "" "dist\i2_电压标定与限距.exe"
    exit /b 0
)

echo ================================================
echo   i2 电压标定 / 限距 测试工具（源码模式）
echo ================================================
echo.

python -c "import serial, tkinter" >nul 2>nul
if errorlevel 1 (
    echo [缺少依赖] 当前电脑的 Python 没有 pyserial 或 tkinter。
    echo 请先执行：  pip install pyserial
    echo.
    pause
    exit /b 1
)

where pythonw >nul 2>nul
if errorlevel 1 (
    start "" python "i2_bias_range_tester.py"
) else (
    start "" pythonw "i2_bias_range_tester.py"
)
exit /b 0
