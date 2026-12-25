@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
title Spinning Mist
rem No arguments: launch the native desktop app (Windows ARM64).
rem Pass --web (or legacy browser-launcher arguments) to use the browser UI.
if not "%~1"=="" goto webui
set "DIST=%~dp0dist\llama-ccp-win32-arm64"
rem Start the desktop app in this console: cmd invokes Electron directly (CreateProcess),
rem which avoids the SmartScreen prompt for the unsigned local Electron runtime.
if exist "%~dp0start-desktop.cmd" (
  call "%~dp0start-desktop.cmd"
  endlocal & exit /b 0
)
rem Prefer the already-trusted Electron runtime on this machine (no SmartScreen prompt).
set "TRUSTED="
for /d %%D in ("%~dp0..\Alice*") do if exist "%%D\node_modules\electron\dist\electron.exe" set "TRUSTED=%%D\node_modules\electron\dist\electron.exe"
if defined TRUSTED if exist "%DIST%\resources\app" (
  set "ELECTRON_RUN_AS_NODE="
  start "" "%TRUSTED%" "%DIST%\resources\app"
  endlocal & exit /b 0
)
if exist "%DIST%\electron.exe" if exist "%DIST%\resources\app" (
  set "ELECTRON_RUN_AS_NODE="
  start "" "%DIST%\electron.exe" "%DIST%\resources\app"
  endlocal & exit /b 0
)
:webui
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "PYEXE="
where python >nul 2>nul
if not errorlevel 1 set "PYEXE=python"
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python313\python.exe"
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
if not defined PYEXE if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" set "PYEXE=%LOCALAPPDATA%\Programs\Python\Python311\python.exe"
if not defined PYEXE if exist "%ProgramFiles%\Python313\python.exe" set "PYEXE=%ProgramFiles%\Python313\python.exe"
if not defined PYEXE if exist "D:\Dev\Python\python.exe" set "PYEXE=D:\Dev\Python\python.exe"
if not defined PYEXE (
  echo.
  echo Python 3.11 or newer was not found.
  echo Please install Python or add python.exe to PATH, then run this launcher again.
  echo.
  pause
  exit /b 1
)
"%PYEXE%" -u -X utf8 "%~dp0tools\launch_workbench.py" %*
set "EXITCODE=%ERRORLEVEL%"
if not "%EXITCODE%"=="0" (
  echo.
  echo Workbench exited with code %EXITCODE%.
  echo.
  pause
)
endlocal & exit /b %EXITCODE%
