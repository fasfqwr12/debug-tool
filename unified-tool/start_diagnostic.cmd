@echo off
setlocal EnableExtensions
cd /d "%~dp0"

if not exist "logs" mkdir "logs"
for /f %%I in ('powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-Date -Format yyyyMMdd-HHmmss"') do set TS=%%I
set "LAUNCH_LOG=%CD%\logs\launch_%TS%.log"
set "RUNTIME_LOG=%CD%\logs\runtime_%TS%.log"

set "GL_NO_WEBVIEW="
set "GL_WEBVIEW_DEBUG=1"
set "GL_LOG_LEVEL=DEBUG"
set "GL_FORCE_WEBVIEW=1"
if /I "%~1"=="browser" set "GL_NO_WEBVIEW=1"
if /I "%~1"=="--browser" set "GL_NO_WEBVIEW=1"
if /I "%~1"=="/browser" set "GL_NO_WEBVIEW=1"
if defined GL_NO_WEBVIEW set "GL_FORCE_WEBVIEW="
if /I "%~1"=="desktop" set "GL_NO_WEBVIEW="
if /I "%~1"=="desktop" set "GL_FORCE_WEBVIEW=1"
if /I "%~1"=="webview" set "GL_NO_WEBVIEW="
if /I "%~1"=="webview" set "GL_FORCE_WEBVIEW=1"

echo GreenLaser Tool diagnostic launch>"%LAUNCH_LOG%"
echo Time: %DATE% %TIME%>>"%LAUNCH_LOG%"
echo CWD: %CD%>>"%LAUNCH_LOG%"
echo Args: %*>>"%LAUNCH_LOG%"
echo Computer: %COMPUTERNAME%>>"%LAUNCH_LOG%"
echo User: %USERNAME%>>"%LAUNCH_LOG%"
echo PROCESSOR_ARCHITECTURE: %PROCESSOR_ARCHITECTURE%>>"%LAUNCH_LOG%"
echo GL_NO_WEBVIEW: %GL_NO_WEBVIEW%>>"%LAUNCH_LOG%"
echo GL_FORCE_WEBVIEW: %GL_FORCE_WEBVIEW%>>"%LAUNCH_LOG%"
echo GL_WEBVIEW_DEBUG: %GL_WEBVIEW_DEBUG%>>"%LAUNCH_LOG%"
echo.>>"%LAUNCH_LOG%"

echo [Files]>>"%LAUNCH_LOG%"
if exist "GreenLaser_Tool.exe" (echo OK GreenLaser_Tool.exe>>"%LAUNCH_LOG%") else (echo MISS GreenLaser_Tool.exe>>"%LAUNCH_LOG%")
if exist "_internal\web\js\api.js" (echo OK _internal\web\js\api.js>>"%LAUNCH_LOG%") else (echo MISS _internal\web\js\api.js>>"%LAUNCH_LOG%")
if exist "data\devices\j5a10_f_1200m\protocols\commands.json" (echo OK data\devices\j5a10_f_1200m\protocols\commands.json>>"%LAUNCH_LOG%") else (echo MISS data\devices\j5a10_f_1200m\protocols\commands.json>>"%LAUNCH_LOG%")
if exist "_internal\data\devices\j5a10_f_1200m\protocols\commands.json" (echo OK _internal\data\devices\j5a10_f_1200m\protocols\commands.json>>"%LAUNCH_LOG%") else (echo MISS _internal\data\devices\j5a10_f_1200m\protocols\commands.json>>"%LAUNCH_LOG%")
if exist "data\settings.json" (echo OK data\settings.json>>"%LAUNCH_LOG%") else (echo MISS data\settings.json>>"%LAUNCH_LOG%")
echo.>>"%LAUNCH_LOG%"

echo [System/WebView2/Ports]>>"%LAUNCH_LOG%"
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ErrorActionPreference='Continue';" ^
  "Get-ComputerInfo | Select-Object WindowsProductName,WindowsVersion,OsArchitecture | Format-List;" ^
  "'WebView2 paths:';" ^
  "$roots=@($env:ProgramFiles+'\Microsoft\EdgeWebView\Application', ${env:ProgramFiles(x86)}+'\Microsoft\EdgeWebView\Application');" ^
  "foreach($r in $roots){ if(Test-Path $r){ Get-ChildItem $r -Directory | Select-Object FullName } else { 'MISS '+$r } };" ^
  "'Port check:';" ^
  "Get-NetTCPConnection -LocalPort 8766,8767 -ErrorAction SilentlyContinue | Select-Object LocalPort,State,OwningProcess | Format-Table -AutoSize" ^
  >>"%LAUNCH_LOG%" 2>>&1

echo.>>"%LAUNCH_LOG%"
echo [Launch] runtime log: %RUNTIME_LOG%>>"%LAUNCH_LOG%"
echo Starting GreenLaser_Tool.exe...
echo Diagnostic log: "%LAUNCH_LOG%"
echo Runtime log:    "%RUNTIME_LOG%"
echo.

"%CD%\GreenLaser_Tool.exe" %* >>"%RUNTIME_LOG%" 2>&1
set "EXIT_CODE=%ERRORLEVEL%"

echo.>>"%LAUNCH_LOG%"
echo ExitCode: %EXIT_CODE%>>"%LAUNCH_LOG%"
echo EndTime: %DATE% %TIME%>>"%LAUNCH_LOG%"

echo.
echo GreenLaser_Tool exited with code %EXIT_CODE%.
echo Logs:
echo   "%LAUNCH_LOG%"
echo   "%RUNTIME_LOG%"
echo.
pause
exit /b %EXIT_CODE%
