@echo off
setlocal
set "TOOL_DIR=%~dp0"
if "%TOOL_DIR:~-1%"=="\" set "TOOL_DIR=%TOOL_DIR:~0,-1%"
cd /d "%TOOL_DIR%"
set "PYTHON_EXE=%TOOL_DIR%\_internal\python.exe"
set "LOG_FILE=%TOOL_DIR%\launcher_fix.log"
>>"%LOG_FILE%" echo [%DATE% %TIME%] === start_portable.cmd ===
>>"%LOG_FILE%" echo [%DATE% %TIME%] TOOL_DIR="%TOOL_DIR%"
>>"%LOG_FILE%" echo [%DATE% %TIME%] PYTHON_EXE="%PYTHON_EXE%"
if not exist "%PYTHON_EXE%" (
  >>"%LOG_FILE%" echo [%DATE% %TIME%] ERROR missing portable python
  echo Missing portable Python runtime:
  echo "%PYTHON_EXE%"
  echo Copy the whole tool folder, including _internal.
  pause
  exit /b 1
)
>>"%LOG_FILE%" echo [%DATE% %TIME%] starting portable python
"%PYTHON_EXE%" "%TOOL_DIR%\launcher_fix.py"
set "ERR=%ERRORLEVEL%"
>>"%LOG_FILE%" echo [%DATE% %TIME%] portable python exited: %ERR%
pause
exit /b %ERR%
