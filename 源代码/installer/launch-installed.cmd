@echo off
setlocal
set "HERE=%~dp0"
set "ELECTRON_RUN_AS_NODE="
if not exist "%HERE%runtime\electron.exe" goto missing
"%HERE%runtime\electron.exe" "%HERE%runtime\resources\app"
exit /b 0
:missing
echo runtime\electron.exe not found. Please reinstall llama-ccp.
pause
