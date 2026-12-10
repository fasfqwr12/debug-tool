@echo off
setlocal
cd /d "%~dp0"
set GL_FORCE_WEBVIEW=1
set GL_WEBVIEW_DEBUG=1
start "" "GreenLaser_Tool.exe" desktop
endlocal
