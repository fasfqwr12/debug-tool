@echo off
setlocal
set "ROOT_DIR=%~dp0"
set "APP_START="
for /d %%D in ("%ROOT_DIR%*") do (
  if exist "%%~fD\start_portable.cmd" set "APP_START=%%~fD\start_portable.cmd"
)
if not defined APP_START (
  echo Cannot find start_portable.cmd in subfolders.
  echo Copy the whole package folder and do not remove subfolders.
  pause
  exit /b 1
)
call "%APP_START%"
exit /b %ERRORLEVEL%
