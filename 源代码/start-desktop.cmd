@echo off
rem llama-ccp desktop launcher. Pure ASCII so cmd.exe handles it in any code page.
rem Electron is started directly from cmd.exe (CreateProcess, no ShellExecute), which
rem avoids the SmartScreen prompt for the unsigned local Electron runtime. A minimized
rem console stays as the parent while the app is open; closing the app ends it.
setlocal
cd /d "%~dp0"
set "DIST=%~dp0dist\llama-ccp-win32-arm64"
set "TRUSTED="
for /d %%D in ("%~dp0..\Alice*") do if exist "%%D\node_modules\electron\dist\electron.exe" set "TRUSTED=%%D\node_modules\electron\dist\electron.exe"
set "ELECTRON_RUN_AS_NODE="
if defined TRUSTED if exist "%DIST%\resources\app" (
  "%TRUSTED%" "%DIST%\resources\app"
  exit /b %ERRORLEVEL%
)
if exist "%DIST%\electron.exe" if exist "%DIST%\resources\app" (
  "%DIST%\electron.exe" "%DIST%\resources\app"
  exit /b %ERRORLEVEL%
)
exit /b 1
