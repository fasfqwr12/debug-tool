@echo off
setlocal
cd /d "%~dp0"
call "%~dp0start_diagnostic.cmd" browser
endlocal
