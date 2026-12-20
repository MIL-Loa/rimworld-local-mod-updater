@echo off
setlocal
set "cpu=%PROCESSOR_ARCHITECTURE%"
if defined PROCESSOR_ARCHITEW6432 set "cpu=%PROCESSOR_ARCHITEW6432%"
if /i "%cpu%"=="AMD64" goto amd64
if /i "%cpu%"=="ARM64" goto arm64
echo This release requires 64-bit Windows.
pause
exit /b 1
:amd64
set "engine=%~dp0runtime\amd64\pythonw.exe"
goto run
:arm64
set "engine=%~dp0runtime\arm64\pythonw.exe"
:run
if not exist "%engine%" goto missing
if not exist "%~dp0updater.pyw" goto missing
if not exist "%~dp0SHA256SUMS.txt" goto missing
start "" /d "%~dp0." "%engine%" -B -X utf8 "%~dp0updater.pyw"
exit /b
:missing
echo Extract the entire archive to a new folder and check Windows Security.
pause
exit /b 1
