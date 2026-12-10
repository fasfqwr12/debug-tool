@echo off
chcp 65001 >nul
cd /d "%~dp0"

echo ================================================
echo   重新打包 EXE：i2_电压标定与限距.exe
echo ================================================
echo.

python -c "import PyInstaller" >nul 2>nul
if errorlevel 1 (
    echo [缺少依赖] 先执行： pip install pyinstaller
    pause
    exit /b 1
)

python -m PyInstaller --noconfirm --clean --onefile --windowed ^
    --name "i2_电压标定与限距" ^
    --icon "%~dp0app.ico" ^
    --distpath "%~dp0dist" ^
    --workpath "%~dp0build" ^
    --specpath "%~dp0build" ^
    "%~dp0i2_bias_range_tester.py"

if errorlevel 1 (
    echo.
    echo [打包失败] 看上面的报错
    pause
    exit /b 1
)

echo.
echo [完成] 产物： dist\i2_电压标定与限距.exe
echo 自检： dist\i2_电压标定与限距.exe --selftest
echo.
pause
