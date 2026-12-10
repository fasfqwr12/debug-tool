@echo off
setlocal
cd /d "%~dp0"
if not exist logs mkdir logs
set GL_FORCE_WEBVIEW=1
set GL_WEBVIEW_DEBUG=1
set PYTHONFAULTHANDLER=1
echo ==== %date% %time% ==== >> logs\desktop_trace.log
echo GL_FORCE_WEBVIEW=%GL_FORCE_WEBVIEW% >> logs\desktop_trace.log
echo GL_WEBVIEW_DEBUG=%GL_WEBVIEW_DEBUG% >> logs\desktop_trace.log
echo PYTHONFAULTHANDLER=%PYTHONFAULTHANDLER% >> logs\desktop_trace.log
"GreenLaser_Tool.exe" >> logs\desktop_trace.log 2>&1
echo exit_code=%errorlevel% >> logs\desktop_trace.log
pause
endlocal
