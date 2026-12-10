@echo off
setlocal
cd /d "%~dp0"
set GL_NO_WEBVIEW=1
start "" "GreenLaser_Tool.exe" browser
endlocal
